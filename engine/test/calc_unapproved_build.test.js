'use strict';
// The harnesses that prove a new calculator build run before calc/manifest.json names it (decisions.md 2026-12-22, "Test
// harnesses give the max-damage bot the calculator they test"; written before the change was run). Here the manifest names
// another build than the add-on's: a stand-in file, put in place before the modules that read its path are loaded.
//   - every harness that plays max-damage games runs on the unnamed build;
//   - production loading of that same build is still refused, by the loader and by the bot on its own.

delete process.env.VESPASIAN_CALC_VERIFY; // production loading is what is tested here, not the development switch

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
require('./helpers/tmp'); // os.tmpdir() is in the repo's tmp/

const manifest = require('../src/calc/manifest');
const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'vespasian-unapproved-'));
test.after(() => fs.rmSync(dir, {recursive: true, force: true}));
const sources = JSON.parse(fs.readFileSync(manifest.SOURCES_PATH, 'utf8'));
manifest.MANIFEST_PATH = path.join(dir, 'manifest.json');
fs.writeFileSync(manifest.MANIFEST_PATH, JSON.stringify({...manifest.showdownState(Object.keys(sources.files)), build_hash: 'f'.repeat(64)}));

const {load, CalcLoadError} = require('../src/calc/binding');
const {MaxDamageBot, botCalculator} = require('../src/bots/maxdamage');
const refused = e => e instanceof CalcLoadError && e.code === 'BUILD';
const SOURCES = ['maxdamage'];

test('a build the manifest does not name: production loading is refused, for the loader and for the bot on its own', () => {
	assert.throws(() => load(), refused);
	assert.throws(() => load({mode: 'production'}), refused);
	assert.throws(() => botCalculator(), refused);
	assert.throws(() => new MaxDamageBot({seed: 1}).calc, refused);
});

test('a build the manifest does not name: the harnesses play max-damage games on it', async () => {
	const n = await require('../src/harness/calc_narrow').run({games: 1, seed: 31, sources: SOURCES, refCheck: false});
	assert.ok(n.observations > 0);
	assert.equal(n.errors, 0);
	const g = await require('../src/harness/calc_games').run({games: 1, seed: 32, sources: SOURCES});
	assert.ok(g.attacks.compared > 0);
	assert.equal(g.attacks.errors + g.attacks.mismatches, 0);
	const s = require('../src/harness/calc_state').run({points: 4, seed: 33, sources: SOURCES});
	assert.ok(s.points >= 4);
	const {gamePlans, play, replayOnOff} = require('../src/harness/calc_purity');
	assert.ok(play(gamePlans(34, 2)[1]).ended); // game 1 of a plan is a max-damage game
	const p = replayOnOff({games: 2, seed: 34});
	assert.equal(p.identical, 2);
	// and the refusal still stands after them, in the same process
	assert.throws(() => load({mode: 'production'}), refused);
	assert.throws(() => botCalculator(), refused);
});

test('a harness given its own calculator (a stub, a planted or a wrapped one) does not hand it to the bot', () => {
	const {forBots} = require('../src/harness/bot_calc');
	const mine = {binding: 'stub'}, real = load({mode: 'verify'});
	assert.equal(forBots(false, real), real);
	assert.notEqual(forBots(true, mine), mine);
	assert.equal(forBots(true, mine).mode, 'verify');
	assert.equal(forBots(true, mine).buildHash(), real.buildHash());
});
