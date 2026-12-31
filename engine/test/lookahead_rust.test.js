'use strict';
// Look-ahead's simulated turns on the Rust engine give what Showdown gives: the same lines, ends, and input rows, and the same
// tables. Three saved games here; docs/look-ahead.md has the full comparison.

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const {ADDON} = require('../src/lookahead/rust');
const {run} = require('../src/harness/lookahead_rust');

const file = path.resolve(__dirname, 'fixtures/lookahead-games.tsv');
const skip = fs.existsSync(ADDON) ? false : 'python -m vespasian.rsbattles.build has not run';

for (const rules of ['open', 'closed']) {
	test(`${rules} sheets: one simulated turn is the same on both engines`, {skip}, async () => {
		const r = await run({file, games: 3, cells: 2, rules});
		assert.ok(r.cells > 60, `${r.cells} turns`);
		assert.deepEqual([r.endDifferent, r.linesDifferent, r.blocksDifferent, r.refusedByRust], [0, 0, 0, {}], JSON.stringify(r.examples));
	});

	test(`${rules} sheets: a whole look-ahead is the same on both engines`, {skip}, async () => {
		const {whole, examples} = await run({file, games: 1, whole: 1, rules});
		assert.ok(whole.same > 10 && whole.onRust > 10, JSON.stringify(whole));
		assert.equal(whole.different, 0, JSON.stringify(examples));
	});
}
