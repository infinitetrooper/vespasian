'use strict';
// TEST ONLY. The what-if fact check of 3.9a and 3.9b (U10): one fact of a what-if group (engine/src/calc/index.js)
// against Showdown's own result on a copy of the battle on which the what-if was really carried out
// (engine/src/reference/whatif.js: withSwitch with effects = false, withMega, or both; at team preview both
// players' entries switched in). Three things are compared, each exactly:
//   values  the reference (Showdown's damage function on the copy) and the fact: kind, the 16 rolls, the 16
//           critical-hit rolls, the values after the damage step, type multiplier and accuracy (compareDamage with
//           {dealt: true}; the fact's exact values exist when every spread involved is known: the trueSpreads mode)
//   speed   the fact's faster / slower (1 or 0 when exact) and the action speeds Showdown gives the two on the copy
//           (engine/src/reference/speed.js)
//   input   (an added check) the what-if input the fact path built (index.js applyWhatIf) equals the state
//           reader's input of the copy, field by field (sheet order restored: a copy lists the team in its own
//           order)
//
//   new WhatIfChecker(calc)
//   checker.position(battle, side, input)   start a new position (the copies of the last one are dropped)
//   checker.check(fact) -> {status: 'equal' | 'mismatch' | 'notComputed' | 'noCopy', diffs, cause, otherRandom,
//     speedNotComputed (the cause when the fact's faster / slower is marked 'not computed' [C12]; counted apart)}
//     noCopy: the fact is about an opponent's entry that is not in the battle (left behind at team preview), so
//     no copy can carry it out; its values are the guaranteed range over its legal spreads (counted apart).

const {Reference} = require('../reference/damage');
const {referenceSpeeds} = require('../reference/speed');
const RW = require('../reference/whatif');
const {readState} = require('../calc/state');
const {compareDamage} = require('../calc/compare');
const {applyWhatIf} = require('../calc/index');

const LETTERS = 'abcdef';

function findIn(battle, s, set) {
	return battle[s].pokemon.findIndex(p => p.set.name === set.name && p.set.species === set.species);
}

/** The copy's input in the original's sheet order (gender as the original read it; the copy has no preview log). */
function remap(ci, copy, orig, base) {
	const out = JSON.parse(JSON.stringify(base));
	for (const k of ['side', 'turn', 'preview', 'field']) out[k] = ci[k];
	const maps = {};
	for (const s of ['p1', 'p2']) {
		maps[s] = copy[s].team.map(set => orig[s].team.findIndex(o => o.species === set.species && o.name === set.name));
	}
	for (const s of ['p1', 'p2']) {
		const sd = out.sides[s], cd = ci.sides[s];
		for (const k of Object.keys(cd)) if (k !== 'active' && k !== 'mons') sd[k] = cd[k];
		sd.active = cd.active.map(j => (j === null ? null : maps[s][j]));
		cd.mons.forEach((m, j) => {
			m.gender = sd.mons[maps[s][j]].gender;
			for (const a of m.attackedBy || []) a.index = maps[a.side][a.index];
			sd.mons[maps[s][j]] = m;
		});
	}
	return out;
}

function diffPaths(a, b, path = '', out = []) {
	if (JSON.stringify(a) === JSON.stringify(b)) return out;
	if (a && b && typeof a === 'object' && typeof b === 'object' && Array.isArray(a) === Array.isArray(b) &&
		(!Array.isArray(a) || a.length === b.length)) {
		for (const k of new Set([...Object.keys(a), ...Object.keys(b)])) diffPaths(a[k], b[k], `${path}.${k}`, out);
	} else {
		out.push({path, mine: a, copy: b});
	}
	return out;
}

class WhatIfChecker {
	constructor(calc) {
		this.calc = calc;
		this.copies = new Map();
	}

	position(battle, side, input) {
		this.battle = battle;
		this.side = side;
		this.input = input;
		this.copies = new Map();
	}

	_copy(whatIf) {
		const key = JSON.stringify(whatIf);
		if (this.copies.has(key)) return this.copies.get(key);
		const b = this.battle;
		const out = {battle: null, otherRandom: 0, error: null, input: null, inputDiffs: null};
		try {
			const s = whatIf.side;
			const set = b[s].team[whatIf.index];
			const slot = s + LETTERS[whatIf.pos];
			let cur = {battle: b, otherRandom: 0};
			const place = (bt, side, idx, pos) => {
				const sset = b[side].team[idx];
				const i = findIn(bt, side, sset);
				if (i < 0) return null;
				const p = bt[side].pokemon[i];
				if (p.isActive && p.position === pos) return {battle: bt, otherRandom: 0};
				return RW.withSwitch(bt, {slot: side + LETTERS[pos], bench: i, effects: false});
			};
			if (whatIf.other) {
				// team preview: both leads placed through Showdown's own team order and switch-in
				const o = whatIf.other;
				const i = findIn(b, s, set), j = findIn(b, o.side, b[o.side].team[o.index]);
				if (i < 0 || j < 0) {
					out.noCopy = true;
				} else {
					const c = RW.withLeads(b, {[s]: i, [o.side]: j});
					out.battle = c.battle;
					out.otherRandom = c.otherRandom;
				}
			} else if (findIn(b, s, set) < 0) {
				out.noCopy = true;
			} else {
				const c1 = place(b, s, whatIf.index, whatIf.pos);
				cur = {battle: c1.battle, otherRandom: c1.otherRandom};
				if (whatIf.mega) {
					const c3 = RW.withMega(cur.battle, slot);
					cur = {battle: c3.battle, otherRandom: cur.otherRandom + c3.otherRandom};
				}
				if (!out.noCopy) {
					out.battle = cur.battle;
					out.otherRandom = cur.otherRandom;
					if (out.battle === b) throw new Error('whatif: no copy was made');
				}
			}
		} catch (e) {
			out.error = e;
		}
		if (out.battle) {
			const mine = applyWhatIf(this.calc, this.input, whatIf);
			if (mine.input) {
				const truth = remap(readState(out.battle, this.side, {trueSpreads: true}), out.battle, this.battle, mine.input);
				out.inputDiffs = diffPaths(mine.input, truth);
			} else {
				out.inputNotComputed = mine.notComputed;
			}
		}
		this.copies.set(key, out);
		return out;
	}

	_slot(label, whatIf) {
		const m = /^(p[12]):(\d)$/.exec(label);
		if (!m) return label;
		if (whatIf.side === m[1] && whatIf.index === Number(m[2])) return m[1] + LETTERS[whatIf.pos];
		const o = whatIf.other;
		if (o && o.side === m[1] && o.index === Number(m[2])) return m[1] + LETTERS[o.pos];
		throw new Error(`whatif: label ${label} is not the fact's what-if Pokémon`);
	}

	check(fact) {
		if (fact.notComputed) return {status: 'notComputed', cause: fact.notComputed.cause};
		const w = fact.whatIf;
		if (!w) throw new Error('whatif: the fact has no what-if');
		const c = this._copy(w);
		if (c.noCopy) {
			if (fact.rolls !== null) return {status: 'mismatch', diffs: [{field: 'copy', note: 'exact values for an entry not in the battle'}]};
			return {status: 'noCopy'};
		}
		if (c.error) return {status: 'mismatch', diffs: [{field: 'copy', error: String(c.error && c.error.stack || c.error).slice(0, 400)}]};
		const diffs = [];
		if (c.inputNotComputed) diffs.push({field: 'input', note: `the fact is computed but its input is not: ${c.inputNotComputed.cause}`});
		else if (c.inputDiffs.length) diffs.push({field: 'input', diffs: c.inputDiffs.slice(0, 5)});
		const attacker = this._slot(fact.attacker, w), target = this._slot(fact.target, w);
		const ref = new Reference(c.battle).damage({attacker, target, move: fact.move});
		const out = {kind: fact.kind, rolls: fact.rolls, critRolls: fact.critRolls, dealt: fact.dealt, critDealt: fact.critDealt,
			typeMod: fact.typeMod, accuracy: fact.accuracy, notComputed: false};
		const cmp = compareDamage(ref, out, {dealt: true});
		if (!cmp.counted || !cmp.equal) diffs.push({field: 'values', counted: cmp.counted, reason: cmp.reason, diffs: (cmp.diffs || []).slice(0, 5)});
		if (fact.faster && !fact.faster.notComputed) {
			if (!c.speeds) c.speeds = referenceSpeeds(c.battle);
			const x = c.speeds.speeds[attacker], y = c.speeds.speeds[target];
			const want = {faster: x.actionSpeed > y.actionSpeed ? 1 : 0, slower: x.actionSpeed < y.actionSpeed ? 1 : 0};
			if (want.faster !== fact.faster.faster || want.slower !== fact.faster.slower) {
				diffs.push({field: 'faster', fact: fact.faster, ref: {attacker: x, target: y}});
			}
		}
		const speedNotComputed = fact.faster && fact.faster.notComputed ? fact.faster.notComputed.cause : null;
		// otherRandom: Showdown drew a random number while carrying the what-if out (an exact speed tie between two
		// handlers of one event is shuffled); the copy keeps that draw's result and the fact is still compared with it
		// (a difference counts as a mismatch), the count is reported
		return {status: diffs.length ? 'mismatch' : 'equal', diffs, speedNotComputed, otherRandom: c.otherRandom};
	}
}

module.exports = {WhatIfChecker, remap, diffPaths};
