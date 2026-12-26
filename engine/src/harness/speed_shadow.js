'use strict';
// TEST ONLY. The speed re-check: every call into the calculator add-on is also made on the old add-on, and the two
// answers must be the same. Strings by ===, everything else by util.isDeepStrictEqual (NaN, -0 and typed-array kinds
// count); two calls that throw must throw the same message. There is no allowance for any known difference.
//
//   install({oldAddon, plant = null, sameBuild = false}) -> state   before anything loads the calculator (engine/src/calc/binding.js takes
//       the add-on from Node's module cache and calls it by name, so it calls the wrapped functions)
//       plant: the planted-errors add-on with that error on (0: none) is compared instead of the production one
//       sameBuild: a Showdown update keeps the calculator, so both must be one build; what counts then is `showdown`
//   state: {newBuild, oldBuild, compared, mismatches, bothThrew, per: {fn: {calls, mismatches, threw}}, onlyNew,
//       notCompared, examples, reached: {species, abilities, items, moves}}
//   reached: what stood in a compared call as the attacker, the target or the move asked for (damage, hiddenPair,
//       narrowHit, factPair), read from the packed input with the OLD add-on's decoder. A Pokemon that is only on the
//       field or on the bench of a call does not count.

const path = require('node:path');
const util = require('node:util');
const crypto = require('node:crypto');

const ROOT = path.resolve(__dirname, '..', '..', '..');
const NOT_COMPARED = Object.keys(require('./speed_marks.json').notComparedAllowed);
const PAIR_CALLS = new Set(['damage', 'hiddenPair', 'narrowHit', 'factPair']);

function install({oldAddon, plant = null, sameBuild = false}) {
	const binding = path.join(ROOT, 'calc/target/release/', plant === null ? 'vespasian_calc.node' : 'vespasian_calc_planted.node');
	const neu = require(binding);
	const old = require(path.resolve(oldAddon));
	if (neu === old) throw new Error('speed_shadow: the two add-ons are the same file');
	if ((neu.buildHash() === old.buildHash()) !== sameBuild) throw new Error(`speed_shadow: the two add-ons are ${sameBuild ? 'not ' : ''}the same build`);
	if (neu.layout() !== old.layout()) throw new Error('speed_shadow: the two add-ons read different input layouts');
	if (plant !== null) neu.setPlant(plant);
	const {DICT} = require('../calc/pack');
	const decode = old.decodeInput.bind(old);
	const reached = {species: new Set(), abilities: new Set(), items: new Set(), moves: new Set()};
	const st = {newBuild: neu.buildHash(), oldBuild: old.buildHash(), plant, compared: 0, mismatches: 0, bothThrew: 0, per: {},
		onlyNew: [], notCompared: [], examples: [], reached};

	const seen = new Map();
	function sidesOf(ints, strings) {
		const key = crypto.createHash('md5').update(Buffer.from(ints.buffer, ints.byteOffset, ints.byteLength)).update(strings.join('\u0001')).digest('latin1');
		let v = seen.get(key);
		if (v === undefined) {
			v = JSON.parse(decode(ints, strings)).sides;
			if (seen.size > 5000) seen.clear();
			seen.set(key, v);
		}
		return v;
	}
	function reach(args) {
		const [ints, strings, req] = args;
		const sides = sidesOf(ints, strings);
		for (const [side, pos] of [[req[0], req[1]], [req[2], req[3]]]) {
			const s = sides[side ? 'p2' : 'p1'];
			const m = s.mons[s.active[pos]];
			if (!m) continue;
			reached.species.add(m.speciesId);
			if (m.ability) reached.abilities.add(m.ability);
			if (m.item) reached.items.add(m.item);
		}
		reached.moves.add(req[4] > 0 ? DICT[req[4] - 1] : strings[-1 - req[4]]);
	}

	const show = r => util.inspect(r, {depth: 9, maxStringLength: 20000, breakLength: 200});
	for (const name of Object.keys(neu)) {
		const f = neu[name], g = old[name];
		if (typeof f !== 'function') continue;
		if (NOT_COMPARED.includes(name)) { st.notCompared.push(name); continue; }
		if (typeof g !== 'function') { st.onlyNew.push(name); continue; }
		const wrapped = (...args) => {
			let r, r0, e = null, e0 = null;
			try { r0 = g.apply(old, args); } catch (x) { e0 = x; }
			try { r = f.apply(neu, args); } catch (x) { e = x; }
			st.compared++;
			const p = st.per[name] || (st.per[name] = {calls: 0, mismatches: 0, threw: 0});
			p.calls++;
			let same;
			if (e || e0) {
				same = !!e && !!e0 && e.message === e0.message;
				if (e && e0) { st.bothThrew++; p.threw++; }
			} else same = typeof r === 'string' ? r === r0 : util.isDeepStrictEqual(r, r0);
			if (!same) {
				st.mismatches++;
				p.mismatches++;
				if (st.examples.length < 5) st.examples.push({fn: name, args: args.map(a => (ArrayBuffer.isView(a) ? Array.from(a) : a)),
					new: e ? `throws ${e.message}` : show(r), old: e0 ? `throws ${e0.message}` : show(r0)});
			}
			if (PAIR_CALLS.has(name) && !e) reach(args);
			if (e) throw e;
			return r;
		};
		Object.defineProperty(neu, name, {value: wrapped, writable: true, configurable: true, enumerable: true});
		if (neu[name] !== wrapped) throw new Error(`speed_shadow: ${name} could not be wrapped`);
	}
	for (const name of Object.keys(old)) if (!(name in neu)) throw new Error(`speed_shadow: the new add-on has no ${name}`);
	return st;
}

/** The state as plain JSON, species under one id per set of looks (data/dictionary.json's aliases). */
function report(st) {
	const {canonical} = require('./speed_legal');
	const reached = Object.fromEntries(Object.entries(st.reached).map(([k, v]) => [k, [...new Set([...v].map(x => canonical(k, x)))].sort()]));
	return {...st, reached};
}

module.exports = {install, report};
