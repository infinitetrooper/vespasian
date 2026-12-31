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
require('./helpers/tmp'); // os.tmpdir() is in the repo's tmp/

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

test('4.27: the builder counts the same teams as the verify batch job for the same seed', () => {
	const {execFileSync} = require('node:child_process');
	const {count} = require('../tools/exposure_build');
	const root = path.join(__dirname, '../..');
	const out = execFileSync('node', ['engine/src/harness/teamgen.js', '--job', 'batch', '--seed', '4271', '--start', '0',
		'--count', '12'], {cwd: root, encoding: 'utf8'});
	const batch = JSON.parse(out.trim().split('\n').filter(l => l.startsWith('{')).pop());
	assert.deepEqual(count(4271, 12), batch.exposure);
});

test('4.27: an id that is not a dictionary entry is refused; flags follow the counts', () => {
	const {build} = require('../src/exposure');
	assert.throws(() => build({teams: 1, exposure: {moves: {notamove: 1}}}), /not a dictionary entry/);
	const t = build({teams: 20000, exposure: {species: {garchomp: 11, incineroar: 12}, moves: {protect: 1}}});
	assert.equal(t.team_slots, 120000);
	assert.equal(t.categories.species.garchomp.rare, true); // 11 / 120,000 < 1 / 10,000
	assert.equal(t.categories.species.incineroar.rare, false); // 12 / 120,000 = 1 / 10,000: not below
	assert.equal(t.categories.moves.protect.rare, true);
	assert.equal(t.categories.items.leftovers.never, true);
	assert.equal(t.categories.species.garchompmega.battle_only, true);
});

test('4.27: load() refuses a tampered table', () => {
	const os = require('node:os');
	const {build, write, load} = require('../src/exposure');
	const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'exposure-'));
	const f = path.join(dir, 'exposure-table.json');
	write(build({teams: 1, exposure: {}}), f);
	assert.equal(load(f).teams, 1);
	fs.appendFileSync(f, ' ');
	assert.throws(() => load(f), /checksum mismatch/);
	fs.rmSync(dir, {recursive: true});
});
