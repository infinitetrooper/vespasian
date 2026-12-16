'use strict';
// Check 4.27 [C24] (built in the "after" step, Sonnet): the training-exposure table. Written before the code.
// Contract: data/exposure-table.json (+ .sha256), written by engine/tools/exposure_build.js from the formal 100,000
// teams; loader engine/src/exposure.js load() (checks the checksum).
//   {kind: 'vespasian-exposure', version, teams: 100000, team_slots: 600000, rare_below: 0.0001,
//    dictionary_sha256, categories: {species|moves|items|abilities: {<dictionary key>: {count, share, never, rare}}}}
//   never = count 0; rare = 0 < share < rare_below, where share = count / team_slots.

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');

const DATA = path.join(__dirname, '../../data');

test('4.27: the exposure table lists every dictionary entry with its count and flags', () => {
	const {load} = require('../src/exposure');
	const t = load();
	assert.equal(t.kind, 'vespasian-exposure');
	assert.equal(t.teams, 100000);
	assert.equal(t.team_slots, 600000);
	assert.equal(t.rare_below, 1 / 10000);
	const dict = JSON.parse(fs.readFileSync(path.join(DATA, 'dictionary.json'), 'utf8'));
	for (const cat of ['species', 'moves', 'items', 'abilities']) {
		const keys = dict.categories[cat].entries.filter(e => !e.retired).map(e => e.key).sort();
		assert.deepEqual(Object.keys(t.categories[cat]).sort(), keys, cat);
		for (const [k, e] of Object.entries(t.categories[cat])) {
			assert.ok(Number.isInteger(e.count) && e.count >= 0, `${cat}.${k}`);
			assert.equal(e.share, e.count / t.team_slots);
			assert.equal(e.never, e.count === 0);
			assert.equal(e.rare, e.count > 0 && e.share < t.rare_below);
		}
	}
	const crypto = require('node:crypto');
	const line = fs.readFileSync(path.join(DATA, 'exposure-table.json.sha256'), 'utf8').trim();
	const hex = crypto.createHash('sha256').update(fs.readFileSync(path.join(DATA, 'exposure-table.json'))).digest('hex');
	assert.equal(line, `${hex}  exposure-table.json`);
});
