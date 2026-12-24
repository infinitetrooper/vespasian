'use strict';
// The off-pool / rarely-seen warning (written before the code; docs/verification/phase-8.md, Part B; check 8.3b).
//
//   showdown-live/src/warning.js
//     WARNING_PREFIX = 'Outside my training or rarely seen in it: '   (the same text as showdown_live/chat.py)
//     warningEntries(team, {table = exposure.load(), pool = the frozen pool}) -> [display name, ...]
//         team: packed or sets. Species outside the frozen pool, and any species, item, ability or move the
//         training-exposure table (4.27) marks never or rare, in team order, each once.
//     warningLine(team, opts) -> WARNING_PREFIX + entries.join(', ') | null when there are none

const test = require('node:test');
const assert = require('node:assert/strict');
const path = require('node:path');

const FX = path.join(__dirname, '../../engine/test/fixtures/bot-teams');

test('the prefix is the chat template the leak check allows', () => {
	const {WARNING_PREFIX} = require('../src/warning');
	assert.equal(WARNING_PREFIX, 'Outside my training or rarely seen in it: ');
});

test('each off-pool fixture team lists exactly its entries', () => {
	const {warningEntries, warningLine, WARNING_PREFIX} = require('../src/warning');
	const teams = require(path.join(FX, 'offpool.json'));
	assert.equal(teams.length, 5);
	for (const t of teams) {
		assert.deepEqual(warningEntries(t.team), t.entries, t.name);
		assert.equal(warningLine(t.team), WARNING_PREFIX + t.entries.join(', '));
	}
});

test('an all-pool, commonly seen team gets no line', () => {
	const {warningLine, warningEntries} = require('../src/warning');
	const t = require(path.join(FX, 'common.json'));
	assert.deepEqual(warningEntries(t.team), []);
	assert.equal(warningLine(t.team), null);
});

test('a planted rare entry is listed (the table is read, not guessed)', () => {
	const {warningEntries} = require('../src/warning');
	const exposure = require('../../engine/src/exposure');
	const {Teams} = require('pokemon-showdown');
	const t = require(path.join(FX, 'common.json'));
	const table = JSON.parse(JSON.stringify(exposure.load()));
	const sets = Teams.unpack(t.team);
	const id = String(sets[3].item).toLowerCase().replace(/[^a-z0-9]+/g, '');
	table.categories.items[id] = {count: 1, share: 1e-6, never: false, rare: true};
	const out = warningEntries(t.team, {table});
	assert.equal(out.length, 1);
	assert.equal(out[0].toLowerCase().replace(/[^a-z0-9]+/g, ''), id);
});
