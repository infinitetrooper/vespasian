'use strict';
// The focused Illusion re-check (user decision 2026-12-21: "just limit to illusion tests only, limited focused
// test"; docs/decisions.md, "Path to launch"): every game holds an Illusion user. Written before the code.
//
// engine/src/harness/illusion_teams.js:
//   new IllusionPairs({seed, normal}) -> .pair(gi) -> {p1, p2, forcedSide}
//     forcedSide alternates p1 (even gi), p2 (odd gi); that side's team is a Teams3 team (own stream, from `seed`)
//     holding an Illusion user; the other side is `normal.next()`, exactly as the harness draws without the option.
//   .stats {pairs, forcedP1, forcedP2, bothSides, rawDraws, rawWithIllusion}
//   illusionEvents(battle) -> {sides, tookField, broken, shownAsItself, disguisedFaints, shownBack} (from the log)
//   new IllusionEvents(): .step(battle) at every decision round counts disguisedSwitchIns (stays that start
//     disguised, from the live battle); .end(battle) adds illusionEvents; .counts summed over games
// calc_narrow.run({..., illusion: true}) and calc_state.run({..., illusion: true}) use it and report
// `illusion: {teams: stats, events}`; without the option nothing changes.

const test = require('node:test');
const assert = require('node:assert/strict');

const {Teams3} = require('../src/calc/teams3');
const toID = s => String(s || '').toLowerCase().replace(/[^a-z0-9]+/g, '');
const holds = team => team.some(s => toID(s.ability) === 'illusion');

test('every pair holds an Illusion user on the forced side, alternating p1/p2; the other side is the normal draw', () => {
	const {IllusionPairs} = require('../src/harness/illusion_teams');
	const normal = new Teams3({seed: 4242001});
	const twin = new Teams3({seed: 4242001}); // what the harness would have drawn for the other side
	const src = new IllusionPairs({seed: 4242001, normal});
	for (let gi = 0; gi < 6; gi++) {
		const p = src.pair(gi);
		const side = gi % 2 === 0 ? 'p1' : 'p2';
		const other = side === 'p1' ? 'p2' : 'p1';
		assert.equal(p.forcedSide, side);
		assert.ok(holds(p[side]), `game ${gi}: the forced side holds no Illusion user`);
		assert.equal(p[side].length, 6);
		assert.deepEqual(p[other], twin.next(), `game ${gi}: the other side is not the normal draw`);
	}
	assert.equal(src.stats.pairs, 6);
	assert.equal(src.stats.forcedP1, 3);
	assert.equal(src.stats.forcedP2, 3);
	assert.ok(src.stats.rawDraws >= src.stats.rawWithIllusion && src.stats.rawWithIllusion >= 6);
});

test('the same seed gives the same pairs; a different seed different forced teams', () => {
	const {IllusionPairs} = require('../src/harness/illusion_teams');
	const a = new IllusionPairs({seed: 77, normal: new Teams3({seed: 1})});
	const b = new IllusionPairs({seed: 77, normal: new Teams3({seed: 1})});
	const c = new IllusionPairs({seed: 78, normal: new Teams3({seed: 1})});
	const pa = [0, 1, 2].map(i => a.pair(i)), pb = [0, 1, 2].map(i => b.pair(i)), pc = [0, 1, 2].map(i => c.pair(i));
	assert.deepEqual(pa, pb);
	assert.notDeepEqual(pa.map(p => p[p.forcedSide]), pc.map(p => p[p.forcedSide]));
});

test('bringIllusion: the forced side always brings its Illusion user; other decisions are the bot\'s own', () => {
	const {bringIllusion} = require('../src/harness/illusion_teams');
	const team = [{ability: 'Intimidate'}, {ability: 'Static'}, {ability: 'Illusion'}, {ability: 'Blaze'},
		{ability: 'Torrent'}, {ability: 'Overgrow'}];
	const seen = [];
	const first = {decide: ({legal}) => { seen.push(legal.actions.length); return {choice: legal.actions[0].choice}; }};
	const bot = bringIllusion(first, team);
	const actions = [{choice: 'team 1245', bring: [1, 2, 4, 5], lead: [1, 2]},
		{choice: 'team 3412', bring: [1, 2, 3, 4], lead: [3, 4]}, {choice: 'team 1356', bring: [1, 3, 5, 6], lead: [1, 3]}];
	assert.equal(bot.decide({legal: {kind: 'preview', actions}}).choice, 'team 3412');
	assert.deepEqual(seen, [2]);
	const moves = [{choice: 'move 1, move 1'}, {choice: 'move 2, move 1'}];
	assert.equal(bot.decide({legal: {kind: 'move', actions: moves}}).choice, 'move 1, move 1');
	assert.deepEqual(seen, [2, 2]);
});

test('illusionEvents reads a scripted log: disguised switch-in, broken, disguised faint, shown back', () => {
	const {illusionEvents} = require('../src/harness/illusion_teams');
	const mon = (name, ability, fainted = false, sw = 1) => ({name, set: {name, ability}, fainted, previouslySwitchedIn: sw});
	const battle = {
		p1: {team: [{name: 'Zoroark', ability: 'Illusion'}, {name: 'Garchomp', ability: 'Rough Skin'}],
			pokemon: [mon('Zoroark', 'Illusion', true), mon('Garchomp', 'Rough Skin')]},
		p2: {team: [{name: 'Pikachu', ability: 'Static'}], pokemon: [mon('Pikachu', 'Static')]},
		log: [
			'|switch|p1a: Garchomp|Garchomp, L50|100/100', // disguised switch-in (Zoroark as Garchomp)
			'|replace|p1a: Zoroark|Zoroark-Hisui, L50', // broken
			'|switch|p1a: Garchomp|Garchomp, L50|100/100', // the real Garchomp
			'|switch|p1b: Garchomp|Garchomp, L50|100/100', // Zoroark disguised again (not a new reveal)
			'|split|p1', '|faint|p1b: Garchomp', '|faint|p1b: Garchomp', // disguised faint (split: counted once)
			'|switch|p1a: Garchomp|Garchomp, L50|100/100', // the imitated one shown back
		],
	};
	const e = illusionEvents(battle);
	assert.equal(e.sides, 1);
	assert.equal(e.tookField, 1);
	assert.equal(e.broken, 1);
	assert.equal(e.shownAsItself, 1);
	assert.equal(e.disguisedFaints, 1);
	assert.equal(e.shownBack, 1);
});

test('IllusionEvents.step counts each stay that starts disguised (live battle state)', () => {
	const {IllusionEvents} = require('../src/harness/illusion_teams');
	const u = {name: 'Zoroark', set: {ability: 'Illusion'}, isActive: false, illusion: null};
	const battle = {p1: {pokemon: [u]}, p2: {pokemon: []}};
	const ev = new IllusionEvents();
	ev.step(battle);
	u.isActive = true; u.illusion = {name: 'Garchomp'};
	ev.step(battle); ev.step(battle); // the same stay
	u.illusion = null; // broken
	ev.step(battle);
	u.isActive = false; ev.step(battle);
	u.isActive = true; u.illusion = {name: 'Pikachu'}; ev.step(battle); // a second disguised stay
	u.isActive = true; u.illusion = null; ev.step(battle);
	u.isActive = false; ev.step(battle);
	u.isActive = true; ev.step(battle); // a stay as itself: not counted
	assert.equal(ev.counts.disguisedSwitchIns, 2);
});

test('calc_narrow.run with illusion: every game holds an Illusion user; the summary reports it', async () => {
	const {run} = require('../src/harness/calc_narrow');
	const r = await run({games: 2, seed: 9100777, refCheck: false, illusion: true});
	assert.equal(r.games, 2);
	assert.equal(r.errors, 0);
	assert.equal(r.illusion.teams.pairs, 2);
	assert.equal(r.illusion.teams.forcedP1, 1);
	assert.equal(r.illusion.teams.forcedP2, 1);
	assert.ok(r.illusion.events.sides >= 2);
	const plain = await run({games: 1, seed: 9100777, refCheck: false});
	assert.equal(plain.illusion, undefined);
});

test('calc_state.run with illusion: every game holds an Illusion user; the summary reports it', () => {
	const {run} = require('../src/harness/calc_state');
	const r = run({points: 40, seed: 9100778, illusion: true});
	assert.equal(r.errors, 0);
	assert.ok(r.games >= 1);
	assert.ok(r.illusion.teams.pairs >= r.games);
	assert.equal(r.illusion.teams.pairs, r.illusion.teams.forcedP1 + r.illusion.teams.forcedP2);
	assert.ok(r.illusionSideReads > 0, 'no point read an opponent side holding an Illusion user');
	assert.ok(r.illusion.events.sides >= r.games, 'a game whose forced side did not bring its Illusion user');
	const plain = run({points: 10, seed: 9100778});
	assert.equal(plain.illusion, undefined);
});
