'use strict';
// 3.14d (U11, TEST ONLY): every batched spread guess of the hidden Pokémon compared with Showdown run with that
// spread. From the viewer's own view (no true spreads) the calculator gives each bucket representative's values
// (calc.hiddenPair, every bucket); each is compared, field for field, with SpreadReference (Showdown's own damage
// on a copy of the battle with the representative's spread set): the kind, every roll and critical-hit roll, the
// type effectiveness and the accuracy; for a hidden attacker at every HP its shown percentage allows with that
// spread, the values after the damage step too; for a hidden target, the values after the damage step at every
// such HP (the calculator's band). Values the calculator marks 'not computed' are counted apart.
//
// compareGuesses({calc, table, battle, input, request, anyRow = false}) -> {compared, mismatches, notComputed, noGuess,
//   staleSpeed, examples}  anyRow: a hidden species with no usage row is guessed with a pool row's representatives (below)
//   battle: the live Showdown battle (or a snapshot string); input: the viewer's fact input (calc/input.js) of it;
//   request: {attacker, target, move, hit}. noGuess = 1 when no Pokémon of the request is a hidden opponent with a
//   usage row (nothing to compare).

const odds = require('../calc/odds');

function same(a, b) {
	return JSON.stringify(a) === JSON.stringify(b);
}

function parseRep(text) {
	const [nature, rest] = text.split(':');
	const v = rest.split('/').map(Number);
	return {nature, evs: {hp: v[0], atk: v[1], def: v[2], spa: v[3], spd: v[4], spe: v[5]}};
}

function compareGuesses({calc, table, battle, input, request, anyRow = false}) {
	const {SpreadReference} = require('../reference/spread');
	odds.attach(calc, table);
	const out = {compared: 0, mismatches: 0, notComputed: 0, noGuess: 0, staleSpeed: 0, examples: []};
	const probe = calc.hiddenPair(input, request, {row: null, range: false});
	if (!probe.hidden) { out.noGuess = 1; return out; }
	const slot = probe.hidden.role === 'attacker' ? request.attacker : request.target;
	const mon = odds.slotMonOf(input, slot);
	const species = mon.sheetSpecies;
	let row = odds.rowOf(species, table);
	if (!row && anyRow) {
		// a species with no usage row (the differential draws from the whole dex): the guesses are spreads (a nature
		// and Stat Points), which apply to any species, so a pool row's representatives are used, picked by the
		// species name (deterministic)
		const pool = table.pool;
		let h = 0;
		for (const ch of species) h = (h * 31 + ch.charCodeAt(0)) >>> 0;
		row = pool[h % pool.length];
	}
	if (!row) { out.noGuess = 1; return out; }
	const pair = calc.hiddenPair(input, request, {row, which: [], range: false, band: true});
	if (pair.notComputed || !Array.isArray(pair.buckets)) {
		out.notComputed += table.rows[row].length;
		return out;
	}
	const role = probe.hidden.role;
	// a constructed battle whose Pokemon.speed is out of date (set after its last update; about 0.6% of
	// differential situations, never at a real game's move action) cannot be given a guess (reference/spread.js
	// setSpread): counted apart, with the cause
	const live = (typeof battle === 'string' ? null : battle);
	if (live) {
		const p = live.sides[Number(slot[1]) - 1].active['abcdef'.indexOf(slot[2])];
		if (p && p.speed !== p.getActionSpeed() && p.speed !== p.storedStats.spe) {
			out.staleSpeed = table.rows[row].length;
			return out;
		}
	}
	const pct = mon.hpPercent, mark = mon.hpMark || '';
	table.rows[row].forEach((bucket, b) => {
		const bv = pair.buckets[b];
		if (!bv || !bv.values || bv.values.notComputed) { out.notComputed++; return; }
		const c = bv.values;
		const rep = parseRep(bucket.rep);
		for (const h of odds.band(bv.stats[0], pct, mark)) {
			const ref = new SpreadReference(battle, {slot}, rep, {hp: role === 'attacker' ? h : undefined})
				.damage({...request, targetHp: role === 'target' ? h : undefined});
			let ok = ref.kind === c.kind && same(ref.rolls, c.rolls) && same(ref.critRolls, c.critRolls) &&
				ref.typeMod === c.typeMod && ref.accuracy === c.accuracy;
			if (ok && c.kind === 'damage') {
				if (role === 'attacker') {
					ok = same(ref.dealt, c.dealt) && same(ref.critDealt, c.critDealt);
				} else {
					const e = (bv.band || []).find(x => x.hp === h);
					ok = !!e && same(e.dealt, ref.dealt) && same(e.critDealt, ref.critDealt);
				}
			}
			out.compared++;
			if (!ok) {
				out.mismatches++;
				if (out.examples.length < 10) {
					out.examples.push({request, role, row, bucket: b, rep: bucket.rep, hp: h, calc: c, band: bv.band,
						ref: {kind: ref.kind, rolls: ref.rolls, critRolls: ref.critRolls, dealt: ref.dealt, critDealt: ref.critDealt,
							typeMod: ref.typeMod, accuracy: ref.accuracy}});
				}
			}
		}
	});
	return out;
}

module.exports = {compareGuesses};
