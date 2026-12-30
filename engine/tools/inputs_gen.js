'use strict';
// Writes inputs/data/dex.json: the fixed data of the pinned Showdown (Champions) that the Rust inputs builder reads, asked
// of Showdown's own Dex, name by name, with the calls engine/src/tracker.js, obs.js, obs4/ and bot/protocol_state.js make. And
// inputs/data/facts.json: the calculator's fact data (engine/src/calc/factdata.js) without the bucket weights, which come
// with the bucket table.
//
//   node engine/tools/inputs_gen.js           writes both files
//   build() -> dex.json's text, facts() -> facts.json's (engine/test/inputs_gen.test.js)
//
// dex.json: {ids, species, items, abilities, moves, conditions, names}. ids: every id the builder can tell apart without a list
// of its own, sorted, '' first; an id's number is its place. The rest are rows that name ids by number:
//   species     [id asked, id, base species, types, base stats, abilities, flags, the calculator's id for it, weight]
//               flags: 1 Mega, 2 cosmetic form, 4 can have Illusion, 8 can have Klutz, 16 a form taken in battle
//   items       [id asked, id, flags, Mega Stone: [[species, Mega form], ...]]   flags: 1 a berry, 2 a Mega Stone, 4 does
//               something when eaten, 8 weakens a hit
//   abilities   [id asked, id]
//   moves       [id asked, id, target, flags, type, priority, volatile it adds]   flags: MOVE_FLAGS, in order
//   conditions  [id, flags, turns or 0]   flags: 1 Baton Pass hands it on, 2 a status
//   names       [base species, its name]
// 'id asked' is what the lines or a sheet can write (an alias included), 'id' what Showdown's get gives for it.

const fs = require('node:fs');
const path = require('node:path');
const {Dex} = require('pokemon-showdown');
const factdata = require('../src/calc/factdata');

const DEX = Dex.mod('champions');
const FILE = path.resolve(__dirname, '..', '..', 'inputs/data/dex.json');
const FACTS = path.join(path.dirname(FILE), 'facts.json');
const CALC = require('../../calc/data/dex.json').species;
const STATS = ['hp', 'atk', 'def', 'spa', 'spd', 'spe'];
const MOVE_FLAGS = [
	m => m.stallingMove,
	m => m.self && m.self.volatileStatus === 'lockedmove', // (Outrage)
	m => m.category === 'Status',
	m => m.boosts,
	m => m.callsMove,
	m => m.flags.heal,
	m => m.flags.bypasssub,
	m => m.infiltrates !== false,
	m => m.smartTarget,
	m => m.multihit || m.id === 'beatup' || m.smartTarget,
	m => m.damage || m.damageCallback || m.ohko, // its damage does not go through the formula
	m => m.thawsTarget,
	m => m.onTryMove,
];
const toID = s => String(s || '').toLowerCase().replace(/[^a-z0-9]+/g, '');

function build() {
	const asked = new Set();
	const add = s => { if (toID(s)) asked.add(toID(s)); };
	for (const sp of DEX.species.all()) {
		for (const s of [sp.id, sp.name, sp.baseSpecies, ...sp.types, ...(sp.cosmeticFormes || [])]) add(s);
	}
	for (const kind of ['items', 'abilities', 'moves', 'types']) for (const x of DEX[kind].all()) { add(x.id); add(x.name); }
	for (const id of Object.keys(DEX.data.Conditions)) add(id);
	for (const id of DEX.loadAliases().keys()) add(id);
	for (let n = 0; n < 10; n++) add(`perish${n}`);
	for (const s of ['brn', 'par', 'slp', 'frz', 'psn', 'tox', 'fnt', 'recharge', 'typechange']) add(s);
	// what a name leads to is in the list too
	const kinds = ['species', 'items', 'abilities', 'moves'];
	for (const id of [...asked]) for (const kind of kinds) { const x = DEX[kind].get(id); if (x.exists) add(x.id); }
	const ids = ['', ...[...asked].sort()];
	const at = new Map(ids.map((id, i) => [id, i]));
	const n = s => {
		const i = at.get(toID(s));
		if (i === undefined) throw new Error(`inputs_gen: ${s} is not in the list`);
		return i;
	};
	const each = (kind, row) => ids.flatMap(id => {
		const x = id ? DEX[kind].get(id) : null;
		return x && x.exists ? [row(n(id), x)] : [];
	});
	const bits = list => list.reduce((x, on, i) => x | (on ? 1 << i : 0), 0);
	return JSON.stringify({
		ids,
		species: each('species', (a, x) => {
			const abilities = Object.values(x.abilities);
			const calc = !CALC[x.id] && x.isCosmeticForme ? x.baseSpecies : x.id; // (protocol_state.js calcName)
			return [a, n(x.id), n(x.baseSpecies), x.types.map(n), STATS.map(s => x.baseStats[s]), abilities.map(n),
				bits([x.isMega || /^Mega/.test(x.forme || ''), x.isCosmeticForme, abilities.includes('Illusion'),
					abilities.some(y => toID(y) === 'klutz'), x.battleOnly]), n(calc), x.weighthg];
		}),
		items: each('items', (a, x) => [a, n(x.id), bits([x.isBerry, x.megaStone, x.onEat, x.onSourceModifyDamage]),
			Object.entries(x.megaStone || {}).map(([from, to]) => [n(from), n(to)])]),
		abilities: each('abilities', (a, x) => [a, n(x.id)]),
		moves: each('moves', (a, x) => [a, n(x.id), x.target, bits(MOVE_FLAGS.map(f => f(x))), n(x.type), x.priority, n(x.volatileStatus)]),
		conditions: ids.flatMap(id => {
			const c = DEX.conditions.get(/^perish\d$/.test(id) ? 'perishsong' : id);
			return id && c.exists ? [[n(id), bits([!c.noCopy, c.effectType === 'Status']), Number.isInteger(c.duration) ? c.duration : 0]] : [];
		}),
		names: [...new Set(DEX.species.all().map(x => x.baseSpecies))].sort().map(name => [n(name), name]),
	}).replace(/\],\[(?=\d+,\d+,)/g, '],\n[') + '\n';
}

const facts = () => factdata.build({rows: {}}).json + '\n';

module.exports = {build, facts, FILE, FACTS};

if (require.main === module) {
	fs.mkdirSync(path.dirname(FILE), {recursive: true});
	fs.writeFileSync(FILE, build());
	fs.writeFileSync(FACTS, facts());
}
