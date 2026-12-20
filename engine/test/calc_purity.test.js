'use strict';
// Checks 3.6a-c and 3.0e at small counts (written before the code). Formal: 10,000 checks, 500 games.
//
// engine/src/calc/index.js (the fact path used in production; it loads no reference, no Smogon calculator
// and none of Showdown's damage code):
//   openCalculator({mode = 'production' | 'verify', ...}) -> calc   (binding.load with the manifest checks)
//   computeFacts(calc, battle, side) -> facts (engine/src/calc/facts.js shape)
// engine/src/harness/calc_purity.js:
//   replayOnOff({games, seed}) -> {games, identical}: each game played twice from the same seed, teams and
//   players' seeds, once with facts computed at every decision and once without; logs must be identical.

const test = require('node:test');
const assert = require('node:assert/strict');
const path = require('node:path');
const {spawnSync} = require('node:child_process');
const {turnOne, snapshot, Battle} = require('./helpers/calc_fixtures');

const ROOT = path.resolve(__dirname, '..', '..');
const index = () => require('../src/calc/index');
const purity = () => require('../src/harness/calc_purity');

test('3.6a computing facts leaves the battle and its random-number state unchanged', () => {
	const b = turnOne();
	const calc = index().openCalculator({mode: 'verify'});
	for (const side of ['p1', 'p2']) {
		const before = snapshot(b.battle);
		index().computeFacts(calc, b.battle, side);
		assert.equal(snapshot(b.battle), before, side);
	}
});

test('3.6c computing facts makes 0 battle copies and 0 calls into Showdown\'s damage code', () => {
	const {BattleActions} = require('pokemon-showdown/dist/sim/battle-actions');
	const b = turnOne();
	const calc = index().openCalculator({mode: 'verify'});
	const counts = {fromJSON: 0, toJSON: 0, getDamage: 0};
	const saved = {fromJSON: Battle.fromJSON, toJSON: Battle.prototype.toJSON, getDamage: BattleActions.prototype.getDamage};
	Battle.fromJSON = function (...a) { counts.fromJSON++; return saved.fromJSON.apply(this, a); };
	Battle.prototype.toJSON = function (...a) { counts.toJSON++; return saved.toJSON.apply(this, a); };
	BattleActions.prototype.getDamage = function (...a) { counts.getDamage++; return saved.getDamage.apply(this, a); };
	try {
		index().computeFacts(calc, b.battle, 'p1');
		index().computeFacts(calc, b.battle, 'p2');
	} finally {
		Battle.fromJSON = saved.fromJSON;
		Battle.prototype.toJSON = saved.toJSON;
		BattleActions.prototype.getDamage = saved.getDamage;
	}
	assert.deepEqual(counts, {fromJSON: 0, toJSON: 0, getDamage: 0});
});

test('3.6b games replayed with facts on and off give identical logs (small count)', async () => {
	const r = await purity().replayOnOff({games: 3, seed: 3});
	assert.equal(r.games, 3);
	assert.equal(r.identical, 3);
});

test('3.0e the fact path loads no reference, no Smogon calculator and no Showdown damage code', () => {
	const code = `require(${JSON.stringify(path.join(ROOT, 'engine/src/calc/index'))});
		process.stdout.write(JSON.stringify(Object.keys(require.cache)));`;
	const r = spawnSync(process.execPath, ['-e', code], {encoding: 'utf8', cwd: ROOT});
	assert.equal(r.status, 0, r.stderr);
	const loaded = JSON.parse(r.stdout);
	assert.ok(loaded.some(p => p.includes(path.join('engine', 'src', 'calc'))), 'the fact path itself loaded');
	for (const p of loaded) {
		assert.ok(!p.includes(path.join('engine', 'src', 'reference')), p);
		assert.ok(!p.includes(path.join('@smogon', 'calc')), p);
		assert.ok(!p.includes('battle-actions'), p);
	}
});
