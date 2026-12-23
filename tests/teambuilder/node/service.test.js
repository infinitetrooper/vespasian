'use strict';
// The team builder's Node service (docs/team-builder-plan.md 3.5): validate, export, import.

const test = require('node:test');
const assert = require('node:assert/strict');
const path = require('node:path');
const {spawnSync} = require('node:child_process');
const ROOT = path.resolve(__dirname, '../../..');
const SERVICE = path.join(ROOT, 'engine/src/teambuilder/service.js');
const {handle} = require(SERVICE);
const {Teams} = require(path.join(ROOT, 'node_modules/pokemon-showdown'));

const mon = (species, item, ability, moves, sp = [32, 0, 0, 32, 0, 2], nature = 'modest') =>
	({species, item, ability, moves, nature, sp});
const TEAM = {mons: [
	mon('dondozo', 'rockyhelmet', 'unaware', ['curse', 'earthquake', 'protect', 'wavecrash'], [32, 32, 2, 0, 0, 0], 'adamant'),
	mon('floetteeternal', 'floettite', 'flowerveil', ['dazzlinggleam', 'lightofruin', 'moonblast', 'protect']),
	mon('greninjabond', 'focussash', 'battlebond', ['darkpulse', 'icebeam', 'protect', 'surf'], [0, 0, 1, 32, 1, 32], 'timid'),
	mon('heatran', 'leftovers', 'flashfire', ['earthpower', 'flashcannon', 'heatwave', 'protect']),
	mon('indeedeef', 'sitrusberry', 'psychicsurge', ['followme', 'helpinghand', 'protect', 'psychic'], [32, 0, 32, 0, 2, 0], 'bold'),
	mon('tatsugiridroopy', 'choicescarf', 'commander', ['dracometeor', 'icywind', 'muddywater', 'protect']),
]};
const one = (op, key, x) => handle({op, id: 1, [key]: [x]}).results[0];

test('validate: a legal team comes back packed at level 50 with every point in place', () => {
	const r = one('validate', 'teams', TEAM);
	assert.deepEqual(r.problems, []);
	assert.equal(r.ok, true);
	assert.equal(r.outside_judge_pool, 4);
	const sets = Teams.unpack(r.packed);
	assert.equal(sets.length, 6);
	assert.equal(sets[3].species, 'Heatran');
	assert.deepEqual(sets[3].evs, {hp: 32, atk: 0, def: 0, spa: 32, spd: 0, spe: 2});
	for (const s of sets) assert.equal(s.level, 50);
});

test('validate: a broken rule is reported, never thrown', () => {
	const t = structuredClone(TEAM);
	t.mons[3].item = 'sitrusberry';
	const r = one('validate', 'teams', t);
	assert.equal(r.ok, false);
	assert.equal(r.packed, null);
	assert.match(r.problems.join(' '), /Sitrus Berry/);
	t.mons[3].item = 'leftovers';
	t.mons[3].sp = [32, 0, 0, 32, 0, 3];
	assert.equal(one('validate', 'teams', t).ok, false);
	t.mons[3].species = 'mewtwo';
	assert.equal(one('validate', 'teams', t).ok, false);
});

test('export then import gives the same packed team and the same plain team', () => {
	const {packed} = one('validate', 'teams', TEAM);
	const text = one('export', 'teams', packed);
	assert.match(text, /Heatran @ Leftovers/);
	const back = one('import', 'texts', text);
	assert.deepEqual(back.problems, []);
	assert.equal(back.packed, packed);
	assert.deepEqual(back.team, TEAM);
});

test('an unknown op is an error reply, and the process goes on', () => {
	const p = spawnSync('node', [SERVICE], {encoding: 'utf8', input:
		JSON.stringify({op: 'fly', id: 1}) + '\n' + JSON.stringify({op: 'validate', id: 2, teams: [TEAM]}) + '\n'});
	const [a, b] = p.stdout.trim().split('\n').map(x => JSON.parse(x));
	assert.equal(a.id, 1);
	assert.match(a.error, /fly/);
	assert.equal(b.id, 2);
	assert.equal(b.results[0].ok, true);
	assert.equal(p.status, 0);
});
