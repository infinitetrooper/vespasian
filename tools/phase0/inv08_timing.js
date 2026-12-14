#!/usr/bin/env node
// Phase 0, investigation 0.8 (throwaway): time per damage calculation for both candidates.
//
// Input: battle states saved at decision points by inv08_facts.js (timing-states.json).
// One "calculation" = one (attacker, move, defender) pair, giving all 16 roll values, for one crit state.
// Pairs per state: every active Pokemon's damaging moves vs every live opposing active Pokemon.
//
//   A  copy     : Battle.fromJSON of the state (once per decision; the copy is then reused)
//   A  calc     : SimCandidate.predict on that copy (move preparation + 16 rolls + Damage event)
//   B  fresh    : build both calc Pokemon + field from the live battle, then calculateChampions
//   B  cached   : Pokemon and field built once per state and pair; only Move + calculateChampions timed
//
// One warm-up pass over all states, then `reps` measured passes; the median pass is reported.
// usage: inv08_timing.js <timing-states.json> <reps> <out.json>
'use strict';

const fs = require('fs');
const {Battle} = require('pokemon-showdown/dist/sim/battle');
const calc = require('@smogon/calc');
const F = require('./inv08_facts.js');

const [statesFile, repsArg, outFile] = process.argv.slice(2);
const reps = Number(repsArg || 3);
const states = JSON.parse(fs.readFileSync(statesFile, 'utf8'));
const now = () => Number(process.hrtime.bigint()) / 1e6; // ms

function pairsOf(b) {
	const out = [];
	for (const side of b.sides) {
		for (const att of side.active) {
			if (!att || att.fainted || !att.hp) continue;
			for (const ms of att.moveSlots) {
				const m = b.dex.moves.get(ms.id);
				if (m.category === 'Status') continue;
				for (const tgt of side.foe.active) {
					if (!tgt || tgt.fainted || !tgt.hp) continue;
					out.push({att: F.slotOf(att), tgt: F.slotOf(tgt), move: m.id, hp: tgt.hp});
				}
			}
		}
	}
	return out;
}

function calcOnce(b, p, crit, cached) {
	const att = F.slotMon(b, p.att), tgt = F.slotMon(b, p.tgt);
	const dm = b.dex.moves.get(p.move);
	let A, D, field;
	if (cached) ({A, D, field} = cached);
	else { A = F.toCalcMon(b, att, att.hp); D = F.toCalcMon(b, tgt, p.hp); field = F.buildField(b, att, tgt); }
	const opts = {isCrit: crit, ability: A.ability, item: A.item, species: A.name};
	if (dm.multihit) opts.hits = 1;
	const move = new calc.Move(F.GEN0, dm.name, opts);
	return F.calculateChampions(F.GEN0, A, D, move, field).damage;
}

// Pairs per state, computed once. A pair candidate A cannot evaluate (Showdown throws while preparing
// the move, e.g. a sound move under a volatile that blocks it) is dropped from BOTH candidates and counted.
const dropped = [];
const statePairs = states.map((s, i) => {
	const live = Battle.fromJSON(s); live.send = () => {};
	const sim = new F.SimCandidate(s);
	return pairsOf(live).filter(p => {
		try { sim.predict(p.att, p.move, p.tgt, 1, p.hp, false); return true; } catch (e) {
			const att = F.slotMon(live, p.att);
			dropped.push({state: i, ...p, volatiles: Object.keys(att.volatiles), error: String(e.message).slice(0, 80)});
			return false;
		}
	});
});

function pass(measure) {
	const t = {copyMs: 0, copies: 0, simMs: 0, simLeanMs: 0, simCalcs: 0, calcFreshMs: 0, calcCachedMs: 0, calcCalcs: 0, pairs: 0, refreshCopies: 0};
	let sink = 0;
	for (const [si, s] of states.entries()) {
		const live = Battle.fromJSON(s); live.send = () => {};
		const pairs = statePairs[si];
		t.pairs += pairs.length;
		// A: copy
		let t0 = now();
		const sim = new F.SimCandidate(s);
		sim.get();
		t.copyMs += now() - t0; t.copies++;
		const before = sim.copies;
		// A: calculations (non-crit and crit)
		t0 = now();
		for (const p of pairs) for (const crit of [false, true]) {
			const res = sim.predict(p.att, p.move, p.tgt, 1, p.hp, crit);
			sink += res.values.length;
		}
		t.simMs += now() - t0; t.simCalcs += pairs.length * 2;
		t.refreshCopies += sim.copies - before;
		// A lean (a lower bound, NOT the verified path): one preparation per pair and crit state, then 16
		// getDamage calls; no per-roll state-signature check, no 'Damage' event, no re-copy after side effects.
		t0 = now();
		for (const p of pairs) for (const crit of [false, true]) {
			const c = sim.get();
			const att = F.slotMon(c, p.att), tgt = F.slotMon(c, p.tgt);
			let mv = sim.prepare(c, att, tgt, p.move, 1);
			const tr = c.trunc;
			for (let r = 0; r < 16; r++) {
				if (r && mv.allies) mv = sim.prepare(c, att, tgt, p.move, 1); // Beat Up consumes its list per call
				mv.willCrit = crit;
				c.randomizer = bd => tr(tr(bd * (100 - r)) / 100);
				const d = c.actions.getDamage(att, tgt, mv, true);
				sink += typeof d === 'number' ? d : 0;
			}
			delete c.randomizer; c.activeMove = null;
		}
		t.simLeanMs += now() - t0;
		// B: fresh objects
		t0 = now();
		for (const p of pairs) for (const crit of [false, true]) {
			const d = calcOnce(live, p, crit, null); sink += Array.isArray(d) ? d.length : 1;
		}
		t.calcFreshMs += now() - t0;
		// B: cached objects (building them is not timed)
		const caches = pairs.map(p => {
			const att = F.slotMon(live, p.att), tgt = F.slotMon(live, p.tgt);
			return {A: F.toCalcMon(live, att, att.hp), D: F.toCalcMon(live, tgt, p.hp), field: F.buildField(live, att, tgt)};
		});
		t0 = now();
		pairs.forEach((p, i) => { for (const crit of [false, true]) { const d = calcOnce(live, p, crit, caches[i]); sink += Array.isArray(d) ? d.length : 1; } });
		t.calcCachedMs += now() - t0;
		t.calcCalcs += pairs.length * 2;
	}
	t.sink = sink;
	return t;
}

pass(false); // warm-up
const runs = [];
for (let i = 0; i < reps; i++) runs.push(pass(true));
const per = r => ({
	copyUs: 1000 * r.copyMs / r.copies,
	simUsPerCalc: 1000 * r.simMs / r.simCalcs,
	simLeanUsPerCalc: 1000 * r.simLeanMs / r.simCalcs,
	calcFreshUsPerCalc: 1000 * r.calcFreshMs / r.calcCalcs,
	calcCachedUsPerCalc: 1000 * r.calcCachedMs / r.calcCalcs,
	pairsPerState: r.pairs / states.length,
	refreshCopiesPerState: r.refreshCopies / states.length,
});
const perRuns = runs.map(per);
const median = k => perRuns.map(x => x[k]).sort((a, b) => a - b)[Math.floor(perRuns.length / 2)];
const result = {states: states.length, reps, node: process.version, droppedPairs: dropped, perRun: perRuns,
	median: Object.fromEntries(Object.keys(perRuns[0]).map(k => [k, median(k)]))};
fs.writeFileSync(outFile, JSON.stringify(result, null, 1));
console.log(JSON.stringify(result.median, null, 1));
