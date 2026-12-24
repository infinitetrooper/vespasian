'use strict';
// The legal list (docs/team-builder-plan.md 3.3, check C1). Run: node --test tests/teambuilder/node/*.test.js

const test = require('node:test');
const assert = require('node:assert/strict');
const path = require('node:path');
const ROOT = path.resolve(__dirname, '../../..');
const {buildUniverse, serialise} = require(path.join(ROOT, 'engine/src/teambuilder/legality'));
const {Dex, TeamValidator} = require(path.join(ROOT, 'node_modules/pokemon-showdown'));
const {FORMAT_ID, SHOWDOWN_COMMIT} = require(path.join(ROOT, 'engine/src/config'));
const {poolEntry, table} = require(path.join(ROOT, 'engine/src/teamgen/spreads'));
const dictionary = require(path.join(ROOT, 'data/dictionary.json'));

const u = buildUniverse();
const byId = new Map(u.species.map(s => [s.id, s]));

test('two builds serialise to the same bytes, and the sha256 is over the rest', () => {
	assert.equal(serialise(buildUniverse()), serialise(u));
	const {sha256, ...rest} = u;
	assert.equal(require('node:crypto').createHash('sha256').update(JSON.stringify(rest)).digest('hex'), sha256);
	assert.equal(u.format, FORMAT_ID);
	assert.equal(u.showdown_commit, SHOWDOWN_COMMIT);
});

test('no Mega, battle-only, cosmetic or Gigantamax form is listed; every id is live in the dictionary', () => {
	const dex = Dex.forFormat(FORMAT_ID);
	const live = Object.fromEntries(['species', 'moves', 'items', 'abilities'].map(k =>
		[k, new Set(dictionary.categories[k].entries.map(e => e.key))]));
	for (const s of u.species) {
		const sp = dex.species.get(s.id);
		assert.ok(!sp.isMega && !sp.battleOnly && !sp.isCosmeticForme && !sp.name.endsWith('-Gmax'), s.id);
		assert.ok(live.species.has(s.id), s.id);
		for (const m of s.moves) assert.ok(live.moves.has(m), m);
		for (const a of s.abilities) assert.ok(live.abilities.has(a), a);
		for (const i of s.stones) assert.ok(u.stones.includes(i), i);
	}
	for (const i of [...u.items, ...u.stones]) assert.ok(live.items.has(i), i);
	assert.equal(u.items.length, 93);
	assert.equal(u.stones.length, 85);
	assert.equal(u.natures.length, 25);
});

test('only forms that no rule of the game tells apart are merged', () => {
	assert.deepEqual(u.aliases, {
		polteageistantique: 'polteageist', sinistchamasterpiece: 'sinistcha', squawkabillyblue: 'squawkabilly',
		squawkabillywhite: 'squawkabillyyellow', vivillonfancy: 'vivillon', vivillonpokeball: 'vivillon',
	});
	// weight differs (Heavy Slam, Low Kick); Order Up raises a different stat for each Tatsugiri
	for (const id of ['mausholdfour', 'tatsugiridroopy', 'tatsugiristretchy']) assert.ok(byId.has(id), id);
	// 295 before merging: every one is listed or an alias of a listed form
	assert.equal(u.species.length + Object.keys(u.aliases).length, 295);
});

test('each form\'s moves are exactly those the validator lets it learn, and each ability passes', () => {
	const v = TeamValidator.get(FORMAT_ID);
	for (const id of ['ditto', 'heatran', 'greninjabond', 'floetteeternal', 'indeedeef']) {
		const sp = v.dex.species.get(id), sources = v.allSources(sp);
		const want = v.dex.moves.all().filter(m => m.exists && !m.isNonstandard &&
			!v.checkCanLearn(m, sp, sources, {species: sp.name, moves: []})).map(m => m.id).sort();
		assert.deepEqual(byId.get(id).moves, want, id);
	}
	assert.equal(byId.get('ditto').moves.length, 1);
	assert.deepEqual(byId.get('greninjabond').abilities, ['battlebond']);
	assert.deepEqual(byId.get('greninja').abilities, ['protean', 'torrent'], 'the validator makes a Battle Bond Greninja Greninja-Bond');
});

test('stones, judge pool and generator flags', () => {
	assert.deepEqual(byId.get('charizard').stones, ['charizarditex', 'charizarditey']);
	assert.deepEqual(byId.get('heatran').stones, ['heatranite']);
	for (const s of u.species) assert.equal(s.in_default_judge_pool, poolEntry(s.name) !== null, s.id);
	for (const name of table().pool) assert.ok(u.species.some(s => s.name === name), name);
	assert.equal(byId.get('heatran').has_generator_sets, false);
	assert.equal(byId.get('garchomp').has_generator_sets, true);
});
