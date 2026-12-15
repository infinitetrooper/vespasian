'use strict';
// Phase 2 engine-side tools and harnesses (U4): sample_positions.js (encoder tests), dex_dump.js (the
// encoder's vocabulary), fixed_teams.js (check 2.0a), harness/listsizes.js (check 2.2f) and
// harness/rqchoices.js (check 2.9a's independent source).
//
// Contracts:
//   node engine/tools/sample_positions.js --seed S --games N
//     random-vs-random games (Phase 1's team source and random bot); one JSON line per decision of either side:
//     {g, side, rq, kind, obs, opts, actions, chosen, forced, opp}; opp = the opponent's decision in the same
//     round {opts, actions, request, chosen} or null.
//   node engine/tools/dex_dump.js -> one JSON object {species, moves, items, abilities, types}: sorted id lists
//     of everything in Showdown's Champions data.
//   node engine/tools/fixed_teams.js validate   stdin: JSON array of packed teams -> stdout: JSON array of
//     problem lists (empty = accepted by the gen9championsvgc2026regmd validator); the validator's output team
//     is also returned when asked with `pack` (stdin: JSON array of set arrays -> [{packed, problems}]).
//   harness/listsizes.js run({games, seed}) -> {games, decisions, multiDecisions, max, median, maxMulti,
//     medianMulti, seed}: joint-list sizes over random-vs-random games played by Phase 1's code.
//   harness/rqchoices.js fromRecord(record) -> [{side, rq, choice, outcome}] by replaying a Game record with
//     Showdown and reading the round of each choice (engine/src/game.js roundOf).

const test = require('node:test');
const assert = require('node:assert/strict');
const path = require('path');
const {execFileSync} = require('child_process');

const ROOT = path.resolve(__dirname, '../..');
const node = (args, input) => execFileSync(process.execPath, args, {cwd: ROOT, encoding: 'utf8', input, maxBuffer: 256 << 20});

test('sample_positions.js prints consistent decisions', () => {
	const rows = node(['engine/tools/sample_positions.js', '--seed', '3', '--games', '2']).trim().split('\n').map(JSON.parse);
	assert.ok(rows.length > 20);
	for (const r of rows) {
		assert.ok(['p1', 'p2'].includes(r.side) && Number.isInteger(r.rq));
		assert.equal(r.opts.length, r.actions.length);
		assert.ok(r.actions.includes(r.chosen));
		assert.equal(r.forced, r.actions.length === 1);
		if (r.kind === 'preview') assert.equal(r.actions.length, 90);
		if (r.opp) assert.ok(r.opp.actions.includes(r.opp.chosen) && r.opp.opts.length === r.opp.actions.length);
	}
	const pre = rows.filter(r => r.kind === 'preview');
	assert.ok(pre.length >= 2 && pre.every(r => r.opp && r.opp.actions.length === 90));
});

test('dex_dump.js lists Champions ids, sorted', () => {
	const d = JSON.parse(node(['engine/tools/dex_dump.js']));
	for (const k of ['species', 'moves', 'items', 'abilities', 'types']) {
		assert.ok(Array.isArray(d[k]) && d[k].length > 0, k);
		assert.deepEqual(d[k], [...d[k]].sort(), k);
	}
	for (const [k, id] of [['species', 'rillaboom'], ['moves', 'fakeout'], ['items', 'garchompitez'], ['abilities', 'grassysurge']]) {
		assert.ok(d[k].includes(id), `${k} ${id}`);
	}
});

test('fixed_teams.js validates packed teams with the Reg M-D validator', () => {
	const {TeamSource} = require('../src/teams');
	const {Teams} = require('pokemon-showdown');
	const good = Teams.pack(new TeamSource({seed: 4}).next());
	const sets = Teams.unpack(good);
	sets[0].moves = [...sets[0].moves, 'Tackle', 'Growl']; // more than four moves
	const bad = Teams.pack(sets);
	const out = JSON.parse(node(['engine/tools/fixed_teams.js', 'validate'], JSON.stringify([good, bad])));
	assert.equal(out.length, 2);
	assert.deepEqual(out[0], []);
	assert.ok(out[1].length > 0);
	const packed = JSON.parse(node(['engine/tools/fixed_teams.js', 'pack'], JSON.stringify([Teams.unpack(good)])));
	assert.equal(packed.length, 1);
	assert.deepEqual(packed[0].problems, []);
	assert.equal(typeof packed[0].packed, 'string');
});

test('listsizes.js reports the largest and median joint-list size (2.2f)', () => {
	const {run} = require('../src/harness/listsizes');
	const r = run({games: 10, seed: 7});
	assert.equal(r.games, 10);
	assert.ok(r.decisions >= r.multiDecisions && r.multiDecisions > 0);
	assert.ok(r.max >= r.maxMulti && r.maxMulti >= r.medianMulti && r.medianMulti >= 2);
	assert.ok(r.median >= 1);
});

test('rqchoices.js gives each recorded choice its side, round and outcome', () => {
	const {Game} = require('../src/game');
	const {TeamSource} = require('../src/teams');
	const {RandomBot} = require('../src/bots/random');
	const {decide} = require('../src/decide');
	const {fromRecord} = require('../src/harness/rqchoices');
	const src = new TeamSource({seed: 12});
	const g = new Game({gameId: 'rq', seed: 12, teams: {p1: src.next(), p2: src.next()}});
	const bots = {p1: new RandomBot({seed: 1}), p2: new RandomBot({seed: 2})};
	const seen = [];
	while (!g.ended) {
		for (const s of g.waiting()) {
			const rq = g.roundOf(s);
			const d = decide(g, s, bots[s]);
			seen.push({side: s, rq, choice: d.choice});
		}
	}
	const list = fromRecord(g.record());
	const accepted = list.filter(x => x.outcome === 'accepted').map(({side, rq, choice}) => ({side, rq, choice}));
	assert.deepEqual(accepted, seen);
});

test('obspairs.js (2.0f): identical observations in hidden-information pairs; the planted leak is caught', () => {
	// Added in U4: the formal 2.0f harness and its self-test (as 1.2e is for 1.2d).
	const {run} = require('../src/harness/obspairs');
	const honest = run({pairs: 6, seed: 3});
	assert.equal(honest.pairs, 6);
	assert.equal(honest.identical, 6);
	assert.deepEqual(honest.byKind, {spread: 2, seed: 2, pending: 2});
	const leaky = run({pairs: 6, seed: 3, plant: 'peek'});
	assert.ok(leaky.differing > 0);
});
