'use strict';
// Look-ahead LA1.2 (docs/think-ahead-plan.md): the samples of what a player cannot see.

const test = require('node:test');
const assert = require('node:assert/strict');
const {Game} = require('../src/game');
const odds = require('../src/calc/odds');
const {shownHealth} = require('../src/calc/state');
const {FactSession} = require('../src/calc/session');
const {teamFromSeed} = require('../src/teamgen');
const {Rng} = require('../src/rng');
const {makeRoot} = require('../src/harness/lookahead_fidelity');
const {sampleHidden, sampleSpread, hpValues, maxHpOf, HiddenError} = require('../src/lookahead/world');

const table = odds.loadTable();
const calc = require('../src/calc/binding').load({mode: 'verify'});

/** The root object of p1 at the last turn decision reached within `turns` turns of a random game. */
function position(seed, turns) {
	const rng = new Rng(seed);
	const teams = {p1: teamFromSeed(rng.u32()).team, p2: teamFromSeed(rng.u32()).team};
	const game = new Game({gameId: `w${seed}`, seed: rng.u32(), teams});
	const session = new FactSession({calc, costCounters: false});
	const narrow = session.startGame(game);
	let root = null;
	while (!game.ended) {
		const turn = game.battle.requestState === 'move';
		if (turn) root = JSON.parse(JSON.stringify(makeRoot(game, 'p1', narrow.narrowing('p1'))));
		if (turn && game.battle.turn >= turns) break;
		for (const s of game.waiting()) {
			const exclude = [];
			for (;;) {
				const {choice} = rng.pick(game.legal(s, exclude).actions);
				if (game.choose(s, choice).ok) break;
				exclude.push(choice);
			}
			if (game.ended) break;
		}
	}
	session.endGame(game);
	return root;
}

const POSITIONS = [[11, 1], [12, 2], [13, 3], [14, 5], [15, 7]].map(([s, t]) => position(s, t));

/** Upper 99.9% point of chi-square with k degrees (Wilson-Hilferty). */
const chiLimit = k => k * (1 - 2 / (9 * k) + 3.0902 * Math.sqrt(2 / (9 * k))) ** 3;

test('LA1.2 spreads come only from the remaining buckets, by weight (chi-square, 100,000 draws on 5 positions)', () => {
	POSITIONS.forEach((root, n) => {
		const mons = root.input.sides.p2.mons;
		const k = mons.findIndex((m, i) => odds.rowOf(m.sheetSpecies, table) && root.input.sides.p2.active.includes(i));
		assert.ok(k >= 0, `position ${n} has an active Pokémon with a row`);
		const buckets = table.rows[odds.rowOf(mons[k].sheetSpecies, table)];
		const remaining = root.remaining[k] || buckets.map((_, i) => i);
		const total = remaining.reduce((a, i) => a + buckets[i].weight, 0);
		// expected share of each spread, a spread of several buckets added up
		const expected = new Map();
		for (const i of remaining) {
			for (const text of buckets[i].members) {
				expected.set(text, (expected.get(text) || 0) + buckets[i].weight / total / buckets[i].members.length);
			}
		}
		const rng = new Rng(900 + n);
		const seen = new Map();
		const N = 100000;
		for (let i = 0; i < N; i++) {
			const s = sampleSpread(mons[k].sheetSpecies, remaining, rng, table);
			const text = `${s.nature}:${['hp', 'atk', 'def', 'spa', 'spd', 'spe'].map(x => s.evs[x]).join('/')}`;
			assert.ok(expected.has(text), `${text} is not in a remaining bucket`);
			seen.set(text, (seen.get(text) || 0) + 1);
		}
		let chi = 0, cells = 0, restE = 0, restO = 0;
		for (const [text, p] of expected) {
			const e = p * N, o = seen.get(text) || 0;
			if (e < 5) {
				restE += e;
				restO += o;
			} else {
				chi += (o - e) ** 2 / e;
				cells++;
			}
		}
		if (restE >= 5) {
			chi += (restO - restE) ** 2 / restE;
			cells++;
		}
		if (cells > 1) assert.ok(chi < chiLimit(cells - 1), `position ${n}: chi-square ${chi.toFixed(1)} over ${cells} cells`);
	});
});

test('LA1.2 the brought four hold every Pokémon seen, the active ones first; the rest vary', () => {
	for (const root of POSITIONS) {
		const them = root.input.sides.p2;
		const active = them.active.filter(k => k !== null);
		const seen = them.mons.map((_, k) => k).filter(k => them.mons[k].inPlay);
		const rng = new Rng(5);
		const picked = new Set();
		for (let i = 0; i < 500; i++) {
			const {order} = sampleHidden(root, rng);
			assert.equal(new Set(order).size, 4);
			assert.deepEqual(order.slice(0, active.length), active);
			for (const k of seen) assert.ok(order.includes(k));
			order.forEach(k => picked.add(k));
		}
		assert.equal(picked.size, seen.length === 4 ? 4 : 6);
	}
});

test('LA1.2 the sampled HP always shows the percentage and mark of the root', () => {
	for (const root of POSITIONS) {
		const them = root.input.sides.p2;
		const rng = new Rng(6);
		for (let i = 0; i < 1000; i++) {
			const h = sampleHidden(root, rng);
			for (const k of h.order) {
				const m = them.mons[k];
				const max = maxHpOf(m.baseSpeciesId, h.spreads[k].evs);
				if (!m.inPlay) assert.equal(h.hp[k], max);
				else assert.deepEqual(shownHealth(h.hp[k], max), {pct: m.hpPercent, mark: m.hpMark});
			}
		}
	}
});

test('a percentage only some spreads can show draws one of those; one no spread can show is refused', () => {
	const mine = table.rows[odds.rowOf('dragapult', table)];
	const root = JSON.parse(JSON.stringify(POSITIONS[0]));
	const k = root.input.sides.p2.active.find(x => x !== null);
	Object.assign(root.input.sides.p2.mons[k], {sheetSpecies: 'dragapult', baseSpeciesId: 'shedinja', hpPercent: 50, hpMark: 'g'});
	root.remaining[k] = null;
	const maxes = new Set(mine.flatMap(b => b.members).map(t => 76 + Number(t.split(':')[1].split('/')[0])));
	const able = [...maxes].filter(x => hpValues(50, 'g', x).length);
	assert.ok(able.length > 0 && able.length < maxes.size, 'some maxima can show it and some cannot');
	const rng = new Rng(8);
	for (let i = 0; i < 300; i++) {
		const h = sampleHidden(root, rng);
		assert.deepEqual(shownHealth(h.hp[k], 76 + h.spreads[k].evs.hp), {pct: 50, mark: 'g'});
	}
	Object.assign(root.input.sides.p2.mons[k], {hpMark: 'x'});
	assert.throws(() => sampleHidden(root, rng), /hp-percentage/);
});

test('LA1.2 hpValues lists exactly the HP values shown the same, for every maximum and value', () => {
	for (let max = 76; max <= 363; max += 7) {
		const groups = new Map();
		for (let h = 1; h <= max; h++) {
			const s = shownHealth(h, max);
			const key = `${s.pct}|${s.mark}`;
			if (!groups.has(key)) groups.set(key, []);
			groups.get(key).push(h);
		}
		for (const [key, list] of groups) {
			const [pct, mark] = key.split('|');
			assert.deepEqual(hpValues(Number(pct), mark, max), list, `${key} of ${max}`);
		}
	}
});

test('LA1.2 the same root and seed give the same sample, byte for byte; another seed another one', () => {
	for (const root of POSITIONS) {
		const text = JSON.stringify(root);
		const a = JSON.stringify(sampleHidden(root, new Rng(77)));
		assert.equal(JSON.stringify(sampleHidden(JSON.parse(text), new Rng(77))), a);
		assert.equal(JSON.stringify(root), text, 'the root is not changed');
		assert.notEqual(JSON.stringify(sampleHidden(root, new Rng(78))), a);
	}
});

test('sleep and confusion counters follow Showdown\'s draw odds given the turns seen', () => {
	const root = JSON.parse(JSON.stringify(POSITIONS[0]));
	const k = root.input.sides.p1.active.find(x => x !== null);
	const m = root.input.sides.p1.mons[k], t = root.timers.mons.p1[k];
	m.status = 'slp';
	m.volatiles.push({id: 'confusion', layers: null, stat: '', move: '', count: null, multiplier: null});
	t.vol.confusion = {seq: 1, left: null, ticks: 0, by: null, slot: '', effect: '', count: null, hits: 3, move: ''};
	const share = seen => {
		t.status = {id: 'slp', seen, fixed: null, stage: 0, by: null};
		const rng = new Rng(3);
		const n = {};
		for (let i = 0; i < 6000; i++) {
			const c = sampleHidden(root, rng).counters.p1[k];
			n[c.sleep] = (n[c.sleep] || 0) + 1;
			assert.ok(c.confusion === 1 || c.confusion === 2); // drawn 4 or 5, three tries over
		}
		return n;
	};
	const fresh = share(0);
	assert.deepEqual(Object.keys(fresh), ['2', '3']);
	assert.ok(Math.abs(fresh[3] / 6000 - 2 / 3) < 0.03);
	assert.deepEqual(share(2), {1: 6000}); // only a sleep of three is still asleep
});

test('closed sheets: without beliefs a named refusal, with them the believed sets', () => {
	const root = {...POSITIONS[0], rules: 'closed'};
	assert.throws(() => sampleHidden(root, new Rng(1)), e => e instanceof HiddenError && e.message === 'closed-sheets:no-beliefs');
	const sets = {0: {item: 'Leftovers', ability: 'Pressure', moves: ['protect', {id: 'uturn', p: 0.4}]}};
	assert.deepEqual(sampleHidden({...root, beliefs: {sets, odds: {}}}, new Rng(1)).sets[0],
		{item: 'Leftovers', ability: 'Pressure', moves: ['protect', 'uturn']});
});
