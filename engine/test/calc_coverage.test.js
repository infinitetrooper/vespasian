'use strict';
// Checks 3.1b, 3.1c, 3.15c and 3.19d (written before the code).
//
// engine/tools/calc_gen.js (exports as well as a CLI):
//   handlerRows() -> [{kind: 'item'|'ability'|'move'|'condition', id, events: string[]}] generated from the
//     pinned Showdown's Champions data: every entry with a handler on a damage- or speed-affecting event
//   DAMAGE_SPEED_EVENTS: string[] (the event list the rows are generated from)
// calc/data/handler-table.json: {generatedFrom: {showdown_commit}, rows: [{kind, id, events, status, ...}]}
//   status 'ported'        -> source: {file, handler} (where in Showdown it was ported from), reads: [field paths]
//   status 'not_computed'  -> cause (why it can't be made exact) [C12]
//   status 'not_affecting' -> reason (why it doesn't change damage or speed)
// calc/data/handler-review.json: {tableSha256, reviewer, rows: {"kind:id": {confirmed: true, note}}} written by
//   the independent reviewer agent for the not_affecting rows (3.1c)
// engine/src/harness/calc_coverage.js:
//   coverage() -> {required: [{kind, id, from}], missing: [{kind, id, from}]}   (3.1b)
//   fieldsMissing() -> [{row, field}]  fields read by ported rows that the state reader doesn't provide (3.15c)

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const crypto = require('node:crypto');

const ROOT = path.resolve(__dirname, '..', '..');
const TABLE = path.join(ROOT, 'calc/data/handler-table.json');
const REVIEW = path.join(ROOT, 'calc/data/handler-review.json');
const SOURCES = path.join(ROOT, 'calc/data/sources.json');

const gen = () => require('../tools/calc_gen');
const coverage = () => require('../src/harness/calc_coverage');
const readJson = p => JSON.parse(fs.readFileSync(p, 'utf8'));
const key = r => `${r.kind}:${r.id}`;

test('the handler table regenerates from Showdown\'s data with the same rows', () => {
	const committed = readJson(TABLE);
	assert.equal(committed.generatedFrom.showdown_commit, '24c80eefdadc02bbcac1d3a3e69c9f89dad244f7');
	const fresh = gen().handlerRows().map(r => [key(r), [...r.events].sort().join(',')]).sort();
	const rows = committed.rows.map(r => [key(r), [...r.events].sort().join(',')]).sort();
	assert.deepEqual(rows, fresh);
	assert.ok(gen().DAMAGE_SPEED_EVENTS.includes('BasePower'));
	assert.ok(gen().DAMAGE_SPEED_EVENTS.includes('ModifySpe'));
});

test('3.1b / 3.1c every row has exactly one valid status with what that status needs', () => {
	const {rows} = readJson(TABLE);
	assert.ok(rows.length > 0);
	for (const r of rows) {
		assert.ok(['ported', 'not_computed', 'not_affecting'].includes(r.status), `${key(r)} status ${r.status}`);
		if (r.status === 'ported') {
			assert.ok(r.source && r.source.file && r.source.handler, `${key(r)} names its Showdown source`);
			assert.ok(Array.isArray(r.reads), `${key(r)} lists the fields it reads`);
		}
		if (r.status === 'not_computed') assert.ok(r.cause && r.cause.length > 0, `${key(r)} has a cause`);
		if (r.status === 'not_affecting') assert.ok(r.reason && r.reason.length > 0, `${key(r)} has a reason`);
	}
});

test('3.1b coverage: everything the pool can carry and everything legal in Reg M-D is covered', () => {
	const c = coverage().coverage();
	assert.ok(c.required.length > 0);
	const froms = new Set(c.required.map(x => x.from));
	for (const f of ['stats-table', 'random-sets', 'regmd-only-items', 'regmd-legal']) {
		assert.ok(froms.has(f), `required list includes the source ${f}`);
	}
	// The required list holds every entry from those sources (with or without a handler); the 12 items Reg M-D
	// allows and Reg M-C bans (found in 1.1d from Showdown's own rule tables) must all be on it.
	for (const {id} of require('../src/format').regmdOnlyItems()) {
		assert.ok(c.required.some(x => x.kind === 'item' && x.id === id && x.from === 'regmd-only-items'), id);
	}
	assert.deepEqual(c.missing, [], 'every required entry with a handler is in a scenario or not computed');
});

test('3.1c the independent review confirms every not-affecting row of the current table', () => {
	const tableSha = crypto.createHash('sha256').update(fs.readFileSync(TABLE)).digest('hex');
	const review = readJson(REVIEW);
	assert.equal(review.tableSha256, tableSha, 'the review is of the current table');
	for (const r of readJson(TABLE).rows.filter(x => x.status === 'not_affecting')) {
		assert.equal(review.rows[key(r)] && review.rows[key(r)].confirmed, true, `${key(r)} confirmed by the reviewer`);
	}
});

test('3.15c every field a ported handler reads is in the calculator\'s input', () => {
	assert.deepEqual(coverage().fieldsMissing(), []);
});

test('3.19d the port list names every Showdown file a ported row was ported from', () => {
	const sources = readJson(SOURCES);
	for (const r of readJson(TABLE).rows.filter(x => x.status === 'ported')) {
		assert.ok(sources.files[r.source.file], `${key(r)}: ${r.source.file} is in sources.json`);
	}
	assert.ok(sources.files['sim/battle-actions.ts'], 'the core formula\'s file is listed');
});
