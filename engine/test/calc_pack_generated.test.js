'use strict';
// The packer generated from SCHEMA (engine/src/calc/pack.js packState) against the packer as first written
// (packStateChecked), written before the code: on real inputs, on damaged ones (a field removed, added, retyped or moved
// to the prototype, the same fields in another order, a list made longer, shorter or something else) and on lists far
// longer than its scratch buffer. The same ints and strings, or the same refusal word for word; and no answer changes
// when a later input is packed. Fixed seeds.

const test = require('node:test');
const assert = require('node:assert/strict');
const {Teams} = require('pokemon-showdown');
const {Game} = require('../src/game');
const {TeamGenerator} = require('../src/teamgen');
const {Rng} = require('../src/rng');
const state = require('../src/calc/state');
const {packState, packStateChecked, withGuessPacked} = require('../src/calc/pack');
const {withGuess} = require('../src/calc/speedsource');

const INPUTS = 300, MUTATIONS = 40;

/** What a packer makes of an input: its ints and strings, or its refusal. */
function answer(packer, input) {
	try {
		const p = packer(input);
		return {ints: Buffer.from(p.ints.buffer, p.ints.byteOffset, p.ints.byteLength).toString('hex'), strings: p.strings.slice(), dict: p.dictSha256};
	} catch (e) {
		return {refused: e.message};
	}
}

function nodesOf(input) {
	const out = [];
	(function walk(v, parent, key) {
		if (!v || typeof v !== 'object') return;
		out.push({v, parent, key});
		for (const k of Object.keys(v)) walk(v[k], v, k);
	})(input, null, null);
	return out;
}

const BAD = [() => undefined, () => null, () => 1.5, () => NaN, () => 2147483648, () => 2147483647, () => -2147483648, () => -2147483647, () => 'x',
	() => '', () => true, () => [], () => ({}), () => [1], () => ({a: 1}), () => 0, () => -1, () => Infinity, () => 'a name not in the dictionary'];

/** One damage to the input, in place; its name, or null when it does not apply to the node drawn. */
function damage(input, rng) {
	const nodes = nodesOf(input);
	const {v, parent, key} = nodes[rng.int(nodes.length)];
	const keys = Object.keys(v), k = keys.length ? keys[rng.int(keys.length)] : null;
	const isObject = parent !== null && !Array.isArray(v);
	const bad = () => BAD[rng.int(BAD.length)]();
	switch (rng.int(9)) {
	case 0: if (k === null || Array.isArray(v)) return null; delete v[k]; return 'removed';
	case 1: v[`extra${rng.int(3)}`] = bad(); return 'added';
	case 2: if (k === null) return null; v[k] = bad(); return 'retyped';
	case 3: {
		if (!isObject || k === null) return null;
		const moved = {[k]: v[k]};
		delete v[k];
		Object.setPrototypeOf(v, moved);
		return 'to the prototype';
	}
	case 4: if (!isObject) return null; parent[key] = Object.fromEntries(Object.entries(v).reverse()); return 'reordered';
	case 5: if (!isObject) return null; Object.setPrototypeOf(v, {inherited: 1}); return 'inherited extra';
	case 6: if (!Array.isArray(v)) return null; v.push(v.length ? structuredClone(v[0]) : bad()); return 'longer list';
	case 7: if (!Array.isArray(v) || !v.length) return null; v.length = rng.int(v.length); return 'shorter list';
	default: if (parent === null) return null; parent[key] = bad(); return 'replaced';
	}
}

/** Views of generated games, both players', now and then with the true spreads. */
function* inputs(seed, want) {
	const rng = new Rng(seed);
	const gen = new TeamGenerator({seed});
	for (let n = 0, gi = 0; n < want; gi++) {
		const g = new Game({gameId: `pg${seed}-${gi}`, seed: rng.u32(), teams: {p1: Teams.pack(gen.next().team), p2: Teams.pack(gen.next().team)}});
		while (!g.ended && n < want) {
			const side = g.waiting()[0];
			const {legal} = g.requestAndLegal(side);
			if (rng.int(3) === 0) {
				yield state.readState(g.battle, rng.int(2) ? 'p1' : 'p2', {trueSpreads: rng.int(4) === 0});
				n++;
			}
			g.choose(side, legal.actions[rng.int(legal.actions.length)].choice);
		}
	}
}

test('the generated packer packs or refuses real and damaged inputs exactly as the checked packer', () => {
	const rng = new Rng(4101);
	const seen = {}, count = {accepted: 0, refused: 0, guesses: 0};
	for (const input of inputs(4101, INPUTS)) {
		const real = answer(packState, input);
		assert.ok(!real.refused, real.refused);
		assert.deepEqual(real, answer(packStateChecked, input));
		for (let m = 0; m < MUTATIONS; m++) {
			const x = structuredClone(input);
			const done = [];
			for (let i = 0, times = 1 + rng.int(3); i < times; i++) {
				const what = damage(x, rng);
				if (what) done.push(what);
			}
			const got = answer(packState, x);
			assert.deepEqual(got, answer(packStateChecked, x), done.join(', '));
			for (const what of done) seen[what] = (seen[what] || 0) + 1;
			count[got.refused ? 'refused' : 'accepted']++;
			if (!got.refused && m % 8 === 0 && !done.some(what => /prototype|inherited/.test(what))) {
				// the stats positions, through a guess set on the packed form (withGuess copies an object's own fields only)
				const side = rng.int(2) ? 'p1' : 'p2';
				if (!x.sides[side].mons.length) continue;
				const guess = {side, index: rng.int(x.sides[side].mons.length), stats: [150, 101, 102, 103, 104, 105]};
				assert.deepEqual(answer(y => withGuessPacked(packState(y), guess), x), answer(packStateChecked, withGuess(x, guess)));
				count.guesses++;
			}
		}
	}
	assert.equal(Object.keys(seen).length, 9, JSON.stringify(seen));
	for (const [what, n] of Object.entries(seen)) assert.ok(n > 100, `${what}: ${n}`);
	assert.ok(count.accepted > 1000 && count.refused > 5000 && count.guesses > 100, JSON.stringify(count));
});

test('an input longer than the scratch buffer is packed whole, and no answer changes when another is packed', () => {
	const volatile = i => ({id: `made up ${i % 50}`, layers: null, stat: '', move: '', count: i, multiplier: null});
	const kept = [];
	for (const input of inputs(4102, 12)) {
		const long = structuredClone(input);
		long.sides.p2.mons[1].volatiles = Array.from({length: 2000 * (1 + kept.length % 5)}, (_, i) => volatile(i));
		for (const x of [input, long, input]) {
			const packed = packState(x);
			kept.push({packed, want: answer(packStateChecked, x)});
		}
	}
	for (const {packed, want} of kept) assert.deepEqual(answer(() => packed, null), want);
	assert.ok(kept.some(({packed}) => packed.ints.length > 50000));
});
