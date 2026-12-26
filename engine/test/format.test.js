'use strict';
// Checks 1.1b, 1.1c, 1.1d (fast part). Product modules are required inside each test so a missing
// module fails that test only, after the test's own Showdown-side preconditions have run.

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('fs');
const path = require('path');
const {Dex, TeamValidator, FORMAT, mon, validated} = require('./helpers/showdown');

const ROOT = path.resolve(__dirname, '../..');
const PINNED = '54ec6f0868122a11932f820f89494ad6acb0f733';
const REGMC = 'gen9championsvgc2026regmc'; // removed from Showdown; its bans are kept in config.js
const {REGMC_SPEC} = require('../src/config');

/** Independent derivation (test oracle): items banned by M-C's rule table and not by M-D's. */
function oracleRegmdOnlyItems() {
	const mc = Dex.formats.getRuleTable(Dex.formats.get(REGMC_SPEC));
	const md = Dex.formats.getRuleTable(Dex.formats.get(FORMAT));
	const dex = Dex.forFormat(Dex.formats.get(FORMAT));
	const out = [];
	for (const item of dex.items.all()) {
		if (!item.exists) continue;
		const bannedMC = mc.isBanned(`item:${item.id}`);
		const bannedMD = md.isBanned(`item:${item.id}`);
		if (bannedMC && !bannedMD) out.push(item.id);
	}
	return out.sort();
}

test('1.1b: the installed Showdown is the pinned commit (package.json and pnpm-lock agree)', () => {
	const pkg = JSON.parse(fs.readFileSync(path.join(ROOT, 'package.json'), 'utf8'));
	assert.match(pkg.dependencies['pokemon-showdown'], new RegExp(`#${PINNED}$`));
	const {installedShowdownCommit} = require('../src/format');
	assert.equal(installedShowdownCommit(), PINNED);
	const {SHOWDOWN_COMMIT} = require('../src/config');
	assert.equal(SHOWDOWN_COMMIT, PINNED);
});

test('1.1c: the run configuration accepts only gen9championsvgc2026regmd', () => {
	const {FORMAT_ID, assertFormatId} = require('../src/config');
	assert.equal(FORMAT_ID, FORMAT);
	assert.doesNotThrow(() => assertFormatId(FORMAT));
	for (const bad of [REGMC, 'gen9championsvgc2026regmdbo3', 'gen9championsrandomdoublesbattle', '', undefined]) {
		assert.throws(() => assertFormatId(bad), `${bad} must be rejected`);
	}
});

test('1.1c: a Game refuses any other format and reads the format back from the battle object', () => {
	const {Game} = require('../src/game');
	const {TeamSource} = require('../src/teams');
	const src = new TeamSource({seed: 5});
	const teams = {p1: src.next(), p2: src.next()};
	assert.throws(() => new Game({gameId: 'x', seed: 1, teams, formatid: REGMC}));
	const g = new Game({gameId: 'g1', seed: 1, teams});
	assert.equal(g.formatid, FORMAT, 'format id read back from battle.format.id');
});

test('1.1d: items Reg M-C bans and Reg M-D allows come from Showdown format data, not a typed list', () => {
	const oracle = oracleRegmdOnlyItems();
	// If Showdown's data shows no such item the workflow must stop and ask (plan, 1.1); fail loudly here.
	assert.ok(oracle.length > 0, 'Showdown data shows no item banned in M-C and allowed in M-D: STOP AND ASK');
	const {regmdOnlyItems} = require('../src/format');
	const got = regmdOnlyItems().map(i => i.id).sort();
	assert.deepEqual(got, oracle);
});

test('1.1d: a fixture team holding an M-D-only item is rejected by M-C, accepted by M-D, and plays 20/20 games', () => {
	const oracle = oracleRegmdOnlyItems();
	const dex = Dex.forFormat(Dex.formats.get(FORMAT));
	// pick the first M-D-only item a fixture attacker can hold (not a Mega Stone, so any holder works)
	const itemId = oracle.find(id => !dex.items.get(id).megaStone);
	assert.ok(itemId, 'need a non-Mega-Stone M-D-only item');
	const item = dex.items.get(itemId).name;
	const team = [
		mon('Garchomp', {item, ability: 'Rough Skin', moves: ['Earthquake', 'Dragon Claw', 'Protect', 'Rock Slide']}),
		mon('Incineroar', {item: 'Sitrus Berry', ability: 'Intimidate', moves: ['Fake Out', 'Flare Blitz', 'Protect', 'Parting Shot']}),
		mon('Sylveon', {item: 'Leftovers', ability: 'Pixilate', moves: ['Protect', 'Hyper Voice', 'Moonblast', 'Quick Attack']}),
		mon('Farigiraf', {item: 'Focus Sash', ability: 'Armor Tail', moves: ['Protect', 'Psychic', 'Trick Room', 'Hyper Voice']}),
		mon('Kingambit', {item: 'Lum Berry', ability: 'Defiant', moves: ['Protect', 'Kowtow Cleave', 'Sucker Punch', 'Iron Head']}),
		mon('Whimsicott', {item: 'Mental Herb', ability: 'Prankster', moves: ['Protect', 'Tailwind', 'Moonblast', 'Helping Hand']}),
	];
	const mcProblems = TeamValidator.get(REGMC_SPEC).validateTeam(JSON.parse(JSON.stringify(team)));
	assert.ok(mcProblems && mcProblems.length > 0, `Reg M-C validator must reject ${item}`);
	const mdTeam = validated(team, FORMAT); // throws if the run's validator rejects it

	const {Game} = require('../src/game');
	const {TeamSource} = require('../src/teams');
	const {RandomBot} = require('../src/bots/random');
	const {decide} = require('../src/decide');
	const src = new TeamSource({seed: 77});
	let finished = 0;
	for (let i = 0; i < 20; i++) {
		const g = new Game({gameId: `item-${i}`, seed: 1000 + i, teams: {p1: mdTeam, p2: src.next()}});
		const bots = {p1: new RandomBot({seed: 2 * i}), p2: new RandomBot({seed: 2 * i + 1})};
		let guard = 0;
		while (!g.ended && guard++ < 5000) {
			for (const side of g.waiting()) decide(g, side, bots[side]);
		}
		assert.equal(g.refusals.invalid, 0);
		if (g.ended) finished++;
	}
	assert.equal(finished, 20);
});
