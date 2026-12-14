'use strict';
// Checks 1.3a, 1.3b, 1.3c at small counts (the formal 1,000 games / 200 pairs run in `verify phase-1`).
//
// Contract (engine/src/view.js):
//   playerView(log: string[], side) -> string   Showdown's log as that player receives it: public lines,
//       that side's own |split| lines (never the other side's), no wall-clock |t:| lines, and the
//       opponent's |showteam| entry with every nature removed [B2]. Joined with '\n'.
//   filterOpponentNature(line, side) -> line   only touches '|showteam|<opponent>|' lines.
// Harness (engine/src/harness/views.js):
//   run({games, seed})  -> {games, natureAbsent, ownSheetUnchanged, sheetFieldsMatch}
//   pairs({pairs, seed, plant?: 'nofilter'}) -> {pairs, identical}

const test = require('node:test');
const assert = require('node:assert/strict');
const {Teams, mon, RawBattle} = require('./helpers/showdown');

const TEAM = (nature, evs) => [
	mon('Garchomp', {item: 'Life Orb', ability: 'Rough Skin', moves: ['Earthquake', 'Dragon Claw', 'Protect', 'Rock Slide'], nature, evs}),
	mon('Kingambit', {item: 'Leftovers', ability: 'Defiant', moves: ['Protect', 'Kowtow Cleave', 'Sucker Punch', 'Iron Head'], nature, evs}),
	mon('Sylveon', {item: 'Sitrus Berry', ability: 'Pixilate', moves: ['Protect', 'Hyper Voice', 'Moonblast', 'Quick Attack'], nature, evs}),
	mon('Farigiraf', {item: 'Focus Sash', ability: 'Armor Tail', moves: ['Protect', 'Psychic', 'Trick Room', 'Hyper Voice'], nature, evs}),
	mon('Toxtricity', {item: 'Lum Berry', ability: 'Punk Rock', moves: ['Protect', 'Overdrive', 'Sludge Bomb', 'Boomburst'], nature, evs}),
	mon('Whimsicott', {item: 'Mental Herb', ability: 'Infiltrator', moves: ['Protect', 'Tailwind', 'Moonblast', 'Helping Hand'], nature, evs}),
];
const SP_A = {hp: 32, atk: 32, def: 2, spa: 0, spd: 0, spe: 0};
const SP_B = {hp: 2, atk: 0, def: 0, spa: 32, spd: 0, spe: 32};

function sheet(text, side) {
	const line = text.split('\n').find(l => l.startsWith(`|showteam|${side}|`));
	assert.ok(line, `no |showteam|${side}| line`);
	return {line, sets: Teams.unpack(line.slice(`|showteam|${side}|`.length))};
}

test('1.3a: the opponent sheet in the player view has no nature; the own sheet is unchanged', () => {
	const b = new RawBattle({p1: TEAM('Jolly', SP_A), p2: TEAM('Modest', SP_B), seed: 41});
	const {playerView} = require('../src/view');
	const v = playerView(b.log, 'p1');
	const opp = sheet(v, 'p2');
	for (const s of opp.sets) assert.equal(s.nature || '', '', `${s.species}: opponent nature must be absent`);
	const ownInView = sheet(v, 'p1').line;
	const ownOriginal = b.log.find(l => l.startsWith('|showteam|p1|'));
	assert.equal(ownInView, ownOriginal, 'own sheet byte-identical to what Showdown sent');
	assert.ok(!v.includes('|t:|'), 'no wall-clock lines in the player view');
});

test('1.3c: open-sheet fields (species, item, ability, moves) match the true team', () => {
	const p2 = TEAM('Modest', SP_B);
	const b = new RawBattle({p1: TEAM('Jolly', SP_A), p2, seed: 42});
	const {playerView} = require('../src/view');
	const opp = sheet(playerView(b.log, 'p1'), 'p2').sets;
	const truth = b.teams.p2;
	assert.equal(opp.length, 6);
	opp.forEach((s, i) => {
		assert.equal(s.species, truth[i].species);
		assert.equal(s.item, truth[i].item);
		assert.equal(s.ability, truth[i].ability);
		assert.deepEqual(s.moves, truth[i].moves);
	});
});

test('player view never contains the other side\'s private |split| lines', () => {
	const b = new RawBattle({p1: TEAM('Jolly', SP_A), p2: TEAM('Modest', SP_B), seed: 43});
	b.turn('team 1234', 'team 1234');
	const {playerView} = require('../src/view');
	const v1 = playerView(b.log, 'p1');
	// p2's private switch line carries exact HP (e.g. 185/185); p1 must only see the percentage line
	assert.ok(v1.includes('|switch|p2a: Garchomp|Garchomp, L50, F|100/100') || /\|switch\|p2a: Garchomp\|[^|]+\|100\/100/.test(v1));
	assert.ok(!/\|switch\|p2a: Garchomp\|[^|]+\|185\/185/.test(v1), 'no exact opponent HP');
	// Fix of 2026-12-14, U1: the own exact HP was written as 185/185, which is p2's Garchomp (2 HP Stat
	// Points); p1's Garchomp has 32 HP Stat Points. Both HP figures are now read from Showdown itself.
	const ownHp = b.battle.p1.pokemon.find(p => p.species.name === 'Garchomp').maxhp;
	const oppHp = b.battle.p2.pokemon.find(p => p.species.name === 'Garchomp').maxhp;
	assert.notEqual(ownHp, 100, 'precondition: exact HP differs from the percentage');
	assert.equal(oppHp, 185, 'precondition: the exact opponent HP checked above');
	assert.ok(v1.includes(`|switch|p1a: Garchomp|`) && new RegExp(`\\|switch\\|p1a: Garchomp\\|[^|]+\\|${ownHp}/${ownHp}`).test(v1), 'own exact HP is shown');
	assert.ok(!v1.includes('|split|'), 'split markers are resolved');
});

test('1.3b (small): games identical except for the opponent\'s hidden spread give byte-identical player data at preview', () => {
	const {playerView} = require('../src/view');
	const mk = (nat, sp) => new RawBattle({p1: TEAM('Jolly', SP_A), p2: TEAM(nat, sp), seed: 44});
	const a = mk('Modest', SP_B);
	const b = mk('Adamant', SP_A);
	const c = mk('Modest', SP_A);
	const data = x => JSON.stringify({request: x.request('p1'), view: playerView(x.log, 'p1')});
	assert.equal(data(a), data(b), 'nature and Stat Points differ');
	assert.equal(data(a), data(c), 'Stat Points differ');
});

test('1.3a/b/c harness (small): 20 games and 10 pairs; the planted no-filter control is caught', () => {
	const views = require('../src/harness/views');
	const r = views.run({games: 20, seed: 45});
	assert.equal(r.games, 20);
	assert.equal(r.natureAbsent, 20);
	assert.equal(r.ownSheetUnchanged, 20);
	assert.equal(r.sheetFieldsMatch, 20);
	const p = views.pairs({pairs: 10, seed: 46});
	assert.equal(p.identical, 10);
	const bad = views.pairs({pairs: 10, seed: 46, plant: 'nofilter'});
	assert.ok(bad.identical < 10, 'without the nature filter, pairs differing in nature must differ');
});
