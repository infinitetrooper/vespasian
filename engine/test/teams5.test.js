'use strict';
// Phase 5 team stream (checks 5.5's reduced pool and 5.9a's hold-out; 5.10's full pool). Written before the code.
//
// Contract (engine/tools/teams5.js, part C), one long-lived process per run:
//   node engine/tools/teams5.js stream --seed S [--pool a,b,c] [--require-any x,y] [--count N]
//     Writes one JSON line per team: {i, seed, packed, species: [6 pool entries], source}, the i-th team of the
//     Phase 4 generator's stream (TeamGenerator({seed: S, pool})); --pool = the reduced-pool list (frozen pool entry
//     names) or absent for the full 100-entry pool; --require-any keeps only teams with at least one listed entry (5.9's
//     evaluation teams; the skipped teams are counted on stderr, never changed). Without --count it writes a team for
//     every line read on stdin ("more"), so Python asks for teams as it needs them.
//   Every team is exactly the generator's team for that index (no change of any set).

const test = require('node:test');
const assert = require('node:assert/strict');
const path = require('node:path');
const {spawnSync} = require('node:child_process');

const SEED = 5901;
const TOOL = path.join(__dirname, '..', 'tools', 'teams5.js');

function run(args) {
	const r = spawnSync(process.execPath, [TOOL, ...args], {encoding: 'utf8', maxBuffer: 64 << 20});
	assert.equal(r.status, 0, r.stderr);
	return r.stdout.trim().split('\n').map(l => JSON.parse(l));
}

// Any n frozen pool entries (the real top 25 by rank is chosen in Python, vespasian/teams5.py top25()).
function top(n) {
	const {table} = require('../src/teamgen/spreads');
	return table().pool.slice(0, n);
}

test('5.5: a reduced-pool stream only holds listed species and equals the generator', () => {
	const {TeamGenerator} = require('../src/teamgen');
	const {Teams} = require('pokemon-showdown');
	const pool = top(25).slice(3);
	const rows = run(['stream', '--seed', String(SEED), '--pool', pool.join(','), '--count', '12']);
	assert.equal(rows.length, 12);
	const gen = new TeamGenerator({seed: SEED, pool});
	rows.forEach((r, i) => {
		assert.equal(r.i, i);
		const t = gen.next();
		assert.equal(r.packed, Teams.pack(t.team));
		assert.deepEqual(r.species, t.mons.map(m => m.pool));
		for (const s of r.species) assert.ok(pool.includes(s), s);
	});
});

test('5.9: --require-any keeps only teams with a held-out species', () => {
	const pool = top(25);
	const held = pool.slice(0, 3);
	const rows = run(['stream', '--seed', String(SEED + 1), '--pool', pool.join(','), '--require-any', held.join(','),
		'--count', '6']);
	assert.equal(rows.length, 6);
	for (const r of rows) assert.ok(r.species.some(s => held.includes(s)), r.species.join(','));
	assert.ok(rows.every((r, k) => k === 0 || r.i > rows[k - 1].i));
});

test('5.10: without --pool the stream is the full-pool generator', () => {
	const {TeamGenerator} = require('../src/teamgen');
	const {Teams} = require('pokemon-showdown');
	const rows = run(['stream', '--seed', String(SEED + 2), '--count', '4']);
	const gen = new TeamGenerator({seed: SEED + 2});
	for (const r of rows) assert.equal(r.packed, Teams.pack(gen.next().team));
});
