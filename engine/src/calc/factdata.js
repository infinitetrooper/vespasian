'use strict';
// The data the Rust fact assembly (calc/core/src/facts.rs, whatif.rs) reads besides the battle state (U12, check
// 3.7), handed to it once per process. All of it is read here from the pinned Champions Dex with the U10/U11
// JavaScript rules themselves (index.js moveInfo, whatif.js REACTS / BOOST_REACTS / conditionReactsToBoost and its
// End and Start rules, odds.js weightsOf), so the Rust form reads exactly what the JavaScript form read:
//   moves         [id, damaging, multi, ignoreAbility] for every move (index.js moveInfo; damaging: exists and not a
//                 Status move; multi: multihit, Beat Up or smartTarget)
//   species       [[keys: id, name], id, types, weighthg, first ability's id, base HP] for every species and cosmetic
//                 forme (Dex.species.get by id or name)
//   weather / terrain reactions (abilities, items), stat-change reactions (abilities, items, and every dictionary
//   string that names a condition reacting to a stat change), abilities with an End handler, abilities that cannot
//   be traced, abilities whose Start-type handlers make a Mega's start 'not computed' (with the handler names)
//   the bucket weights of every row as JavaScript parsed them (a Float64Array: the probabilities are the same
//   doubles)
//
//   attach(calc, table = odds.loadTable()) -> calc   loads it into the calculator unless it holds it already;
//                                                    odds.attach(calc, table) too
//   build(table) -> {json, names, offsets, weights}   (tests)

const crypto = require('node:crypto');
const {Dex} = require('pokemon-showdown/dist/sim/dex');
const odds = require('./odds');
const W = require('./whatif');
const pack = require('./pack');

const DEX = Dex.mod('champions');
const toID = s => String(s || '').toLowerCase().replace(/[^a-z0-9]+/g, '');
const START = /^on(Start|Update|SwitchIn|AnySwitchIn|AfterMega|AnyAfterMega)/;

function build(table = odds.loadTable()) {
	const moves = DEX.moves.all().map(d => [d.id, d.exists && d.category !== 'Status' ? 1 : 0,
		!!d.multihit || d.id === 'beatup' || !!d.smartTarget ? 1 : 0, d.ignoreAbility ? 1 : 0]);
	const species = [];
	const add = sp => species.push([[...new Set([sp.id, sp.name])], sp.id, sp.types.slice(), sp.weighthg,
		toID(sp.abilities['0']), sp.baseStats.hp]);
	for (const sp of DEX.species.all()) {
		add(sp);
		for (const c of sp.cosmeticFormes || []) {
			const cs = DEX.species.get(c);
			if (cs.exists) add(cs);
		}
	}
	const split = (set, kind) => [...set].filter(x => x.startsWith(`${kind}:`)).map(x => x.slice(kind.length + 1)).sort();
	const abilities = DEX.abilities.all();
	const data = {
		moves,
		species,
		weatherAbilities: split(W.REACTS.weather, 'ability'),
		weatherItems: split(W.REACTS.weather, 'item'),
		terrainAbilities: split(W.REACTS.terrain, 'ability'),
		terrainItems: split(W.REACTS.terrain, 'item'),
		boostAbilities: [...W.BOOST_REACTS.ability].sort(),
		boostItems: [...W.BOOST_REACTS.item].sort(),
		// whatif.js conditionReactsToBoost asked of every dictionary string (a volatile or side condition id the
		// dictionary lacks names no condition: false, as there)
		boostConditions: pack.DICT.filter(s => s === toID(s) && W.conditionReactsToBoost(s)),
		endAbilities: abilities.filter(a => a.exists && a.onEnd).map(a => a.id).sort(),
		notrace: abilities.filter(a => a.flags && a.flags.notrace).map(a => a.id).sort(),
		startEvents: abilities.map(a => [a.id, Object.keys(a).filter(k => START.test(k))]).filter(x => x[1].length)
			.map(([id, ev]) => [id, ev.join(', ')]),
	};
	const names = Object.keys(table.rows).sort();
	const offsets = [0];
	const w = [];
	for (const n of names) {
		for (const x of odds.weightsOf(table, n)) w.push(x);
		offsets.push(w.length);
	}
	const body = JSON.stringify(data);
	const key = crypto.createHash('sha256').update(body).update(table.stats_table_sha256 || '').update(JSON.stringify(w)).digest('hex');
	return {json: JSON.stringify({key, ...data}), names, offsets, weights: Float64Array.from(w), key};
}

const attached = new WeakMap();
let built = null;
function attach(calc, table = odds.loadTable()) {
	const held = table.shared || table, id = odds.identity(held);
	odds.attach(calc, held);
	const key = odds.holder(calc);
	if (attached.get(key) === id) return calc;
	if (!built || built.id !== id) built = {id, data: build(held)};
	calc.loadFactData(built.data.json, built.data.names, built.data.offsets, built.data.weights);
	attached.set(key, id);
	return calc;
}

module.exports = {build, attach};
