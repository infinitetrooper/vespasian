'use strict';
// Checks 3.11a-f, 3.16a and 3.16c at small counts (written before the code). Formal: 5,000 games, both
// seats, every observation; ≥ 30 named scenarios; 200 view pairs.
//
// calc/scenarios/narrowing/<name>.json: {name, topic, setup, observations, expected: {...}} computed with
// Showdown's own code (engine/tools/calc_scenarios.js), never typed by hand.
// engine/src/harness/calc_narrow.js:
//   TOPICS: the plan's 17 named topics for 3.11
//   runNamed(scenario) -> {passed, details}
//   run({games, seed, calculator = 'verify'}) -> {games, observations, truthRuledOut, unusual: {checked,
//     notContained}, resets: {events, nonFinite, empty}, rangeChanged, refMismatch (3.16c), bucketValues:
//     {compared, mismatches} (3.16a), passed}
//   viewPairs({pairs, seed}) -> {pairs, identical}

const test = require('node:test');
const assert = require('node:assert/strict');
const path = require('node:path');
require('./helpers/tmp'); // os.tmpdir() is in the repo's tmp/

const ROOT = path.resolve(__dirname, '..', '..');
const narrow = () => require('../src/harness/calc_narrow');
const scenarios = () => require('../src/calc/scenarios');

const PLAN_TOPICS = ['tailwind', 'trick_room', 'paralysis', 'speed_items', 'speed_abilities', 'stat_changes',
	'priority', 'speed_ties', 'move_order_effects', 'damage_rolls', 'critical_hits', 'spread_reduction', 'screens',
	'weather', 'terrain', 'damage_items_abilities', 'multi_hit'];

// 3.11d (the named scenarios) is in calc_narrowing_named.test.js: a file of its own, so that Node runs it
// beside this file's small run (the fast suite's time; merge of U9, U11 and U13). Moved unchanged.

test('3.11a-c, 3.11f, 3.16a, 3.16c small run: truth never ruled out, resets sound, range unchanged, exact', async () => {
	const r = await narrow().run({games: 3, seed: 9});
	assert.ok(r.observations > 0);
	assert.equal(r.truthRuledOut, 0, '3.11a');
	assert.equal(r.unusual.notContained, 0, '3.11b');
	assert.equal(r.resets.nonFinite, 0, '3.11c');
	assert.equal(r.resets.empty, 0, '3.11c');
	assert.equal(r.rangeChanged, 0, '3.11f');
	assert.equal(r.refMismatch, 0, '3.16c');
	assert.ok(r.bucketValues.compared > 0);
	assert.equal(r.bucketValues.mismatches, 0, '3.16a');
	assert.equal(r.passed, true);
});

test('3.0c: the narrowing job writes progress while a game runs (not only per finished game); results unchanged', async () => {
	// one long game must not leave a gap over 300 s between progress lines (3.0c's watch rule): the job also writes a
	// line at least every progressEveryS while a game runs. With progressEveryS 0 every turn writes one.
	const fs = require('node:fs');
	const os = require('node:os');
	const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'cn-progress-'));
	const progressPath = path.join(dir, 'progress.jsonl');
	const timeless = x => JSON.parse(JSON.stringify(x, (k, v) => (/^(seconds|ms)$/.test(k) ? undefined : v)));
	try {
		// (refCheck off: the reference's battle copies take a minute a game and are not what is tested here)
		const plain = await narrow().run({games: 1, seed: 9, refCheck: false});
		const watched = await narrow().run({games: 1, seed: 9, refCheck: false, progressPath, progressEveryS: 0});
		assert.deepEqual(timeless(watched), timeless(plain), 'progress lines changed a result');
		const lines = require('../src/calc/progress').read(progressPath);
		const during = lines.filter(l => l.done === 0);
		assert.ok(during.length >= 2, `only ${during.length} progress lines while the game ran`);
		assert.ok(during.every(l => l.target === 1 && Number.isInteger(l.situations)), JSON.stringify(during[0]));
		assert.equal(lines[lines.length - 1].done, 1);
	} finally {
		fs.rmSync(dir, {recursive: true, force: true});
	}
});

test('3.11e pairs differing only in what the player hasn\'t observed give identical odds', async () => {
	const r = await narrow().viewPairs({pairs: 5, seed: 10});
	assert.equal(r.pairs, 5);
	assert.equal(r.identical, 5);
});
