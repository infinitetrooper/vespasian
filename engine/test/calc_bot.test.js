'use strict';
// Check 3.8 (written before the code; it passes only after the last unit, which runs after every other
// Phase 3 check has passed). The max-damage bot is switched from Smogon's calculator (its Phase 1 build) to
// the verified Rust calculator and frozen as yardstick v1.
//
// engine/src/bots/maxdamage.js: VERSION === 'v1'; uses the fact calculator (engine/src/calc/index.js);
//   never loads @smogon/calc.
// engine/src/bots/maxdamage_spec.js: an independent check of the C3 rules from calculator output:
//   check({positions}) -> {decisions, agree, disagreements: [...]}

const test = require('node:test');
const assert = require('node:assert/strict');
const path = require('node:path');
const {spawnSync} = require('node:child_process');

const ROOT = path.resolve(__dirname, '..', '..');

test('3.8 the bot is tagged yardstick v1', () => {
	assert.equal(require('../src/bots/maxdamage').VERSION, 'v1');
});

test('3.8 the frozen bot makes no use of Smogon\'s calculator', () => {
	const code = `require(${JSON.stringify(path.join(ROOT, 'engine/src/bots/maxdamage'))});
		process.stdout.write(JSON.stringify(Object.keys(require.cache)));`;
	const r = spawnSync(process.execPath, ['-e', code], {encoding: 'utf8', cwd: ROOT});
	assert.equal(r.status, 0, r.stderr);
	for (const p of JSON.parse(r.stdout)) assert.ok(!p.includes(path.join('@smogon', 'calc')), p);
});

test('3.8 the bot\'s choices match the C3 spec computed from the verified calculator (fixture positions)', () => {
	const {POSITIONS} = require('./fixtures/maxdamage_positions');
	const r = require('../src/bots/maxdamage_spec').check({positions: POSITIONS});
	assert.ok(r.decisions > 0);
	assert.equal(r.agree, r.decisions, JSON.stringify(r.disagreements).slice(0, 400));
});
