'use strict';
// Check 1.6a: the random bot picks uniformly from the legal list.
//
// Contracts:
//   engine/src/stats.js  chiSquareP(stat, df) -> upper-tail p-value; chiSquareUniform(counts) -> {stat, df, p}
//   engine/src/bots/random.js  new RandomBot({seed}).decide({request, view, legal, exclude}) -> {choice}
//     (seeded, so a run is repeatable; picks uniformly among legal.actions minus `exclude`)
// Fixed states (reading logged in decisions.md): a team preview, a turn with both slots free, and a
// forced switch; 10,000 draws at each; each p > 0.01. The formal run repeats this inside `verify phase-1`.

const test = require('node:test');
const assert = require('node:assert/strict');
const {mon, RawBattle} = require('./helpers/showdown');

test('chi-square p-value matches table values', () => {
	const {chiSquareP} = require('../src/stats');
	const close = (a, b) => assert.ok(Math.abs(a - b) < 1e-4, `${a} vs ${b}`);
	close(chiSquareP(3.841459, 1), 0.05);
	close(chiSquareP(5.991465, 2), 0.05);
	close(chiSquareP(23.209251, 10), 0.01);
	close(chiSquareP(135.806723, 100), 0.01);
	close(chiSquareP(0, 5), 1);
});

test('chiSquareUniform: a perfectly even table has p = 1; a lopsided one has p < 0.01', () => {
	const {chiSquareUniform} = require('../src/stats');
	const even = chiSquareUniform([100, 100, 100, 100]);
	assert.equal(even.df, 3);
	assert.ok(Math.abs(even.p - 1) < 1e-9);
	assert.ok(chiSquareUniform([160, 80, 80, 80]).p < 0.01);
});

const T1 = [
	mon('Indeedee-F', {item: 'Focus Sash', ability: 'Own Tempo', moves: ['Healing Wish', 'Protect', 'Psychic', 'Helping Hand']}),
	mon('Garchomp', {item: 'Life Orb', ability: 'Rough Skin', moves: ['Earthquake', 'Dragon Claw', 'Protect', 'Rock Slide']}),
	mon('Sylveon', {item: 'Sitrus Berry', ability: 'Pixilate', moves: ['Protect', 'Hyper Voice', 'Moonblast', 'Quick Attack']}),
	mon('Kingambit', {item: 'Leftovers', ability: 'Defiant', moves: ['Protect', 'Kowtow Cleave', 'Sucker Punch', 'Iron Head']}),
	mon('Toxtricity', {item: 'Lum Berry', ability: 'Punk Rock', moves: ['Protect', 'Overdrive', 'Sludge Bomb', 'Boomburst']}),
	mon('Whimsicott', {item: 'Mental Herb', ability: 'Infiltrator', moves: ['Protect', 'Tailwind', 'Moonblast', 'Helping Hand']}),
];
const T2 = [
	mon('Farigiraf', {item: 'Sitrus Berry', ability: 'Armor Tail', moves: ['Protect', 'Psychic', 'Trick Room', 'Hyper Voice']}),
	mon('Milotic', {item: 'Focus Sash', ability: 'Competitive', moves: ['Protect', 'Scald', 'Recover', 'Ice Beam']}),
	mon('Clefable', {item: 'Lum Berry', ability: 'Magic Guard', moves: ['Healing Wish', 'Protect', 'Moonblast', 'Follow Me']}),
	mon('Hatterene', {item: 'Leftovers', ability: 'Magic Bounce', moves: ['Healing Wish', 'Protect', 'Psychic', 'Dazzling Gleam']}),
	mon('Charizard', {item: 'Charizardite Y', ability: 'Blaze', moves: ['Heat Wave', 'Protect', 'Flamethrower', 'Inferno']}),
	mon('Incineroar', {item: 'Charcoal', ability: 'Intimidate', moves: ['Flare Blitz', 'Fake Out', 'Protect', 'Parting Shot']}),
];

function fixedStates() {
	const b = new RawBattle({p1: T1, p2: T2, seed: 61});
	const preview = b.request('p1');
	b.turn('team 1234', 'team 1234');
	const free = b.request('p1');
	// p2 protects with both (fix of 2026-12-14, U1: was 'move 2, move 2', which Showdown refuses because
	// Farigiraf's Psychic needs a target; p2's choice plays no part in the forced switch being set up)
	b.turn('move 1, move 3', 'move 1, move 1'); // Indeedee-F Healing Wish faints -> forced switch
	const forced = b.request('p1');
	assert.deepEqual(forced.forceSwitch, [true, false], 'precondition: forced switch');
	return {preview, free, forced};
}

test('1.6a: random bot is uniform at three fixed states (10,000 draws each, p > 0.01)', () => {
	const {legalActions} = require('../src/actions');
	const {RandomBot} = require('../src/bots/random');
	const {chiSquareUniform} = require('../src/stats');
	const states = fixedStates();
	for (const [name, request] of Object.entries(states)) {
		const legal = legalActions(request);
		assert.ok(legal.actions.length >= 2, `${name}: need a choice`);
		const index = new Map(legal.actions.map((a, i) => [a.choice, i]));
		const counts = new Array(legal.actions.length).fill(0);
		const bot = new RandomBot({seed: 1234});
		for (let i = 0; i < 10000; i++) {
			const {choice} = bot.decide({request, view: '', legal, exclude: []});
			assert.ok(index.has(choice), `${name}: ${choice} not on the list`);
			counts[index.get(choice)]++;
		}
		const r = chiSquareUniform(counts);
		assert.ok(r.p > 0.01, `${name}: p = ${r.p}`);
	}
});

test('random bot never picks an excluded option, and is repeatable for a seed', () => {
	const {legalActions} = require('../src/actions');
	const {RandomBot} = require('../src/bots/random');
	const {free: request} = fixedStates();
	const legal = legalActions(request);
	const exclude = legal.actions.slice(0, Math.floor(legal.actions.length / 2)).map(a => a.choice);
	const a = new RandomBot({seed: 9}), b = new RandomBot({seed: 9});
	for (let i = 0; i < 500; i++) {
		const x = a.decide({request, view: '', legal, exclude}).choice;
		assert.ok(!exclude.includes(x));
		assert.equal(b.decide({request, view: '', legal, exclude}).choice, x);
	}
});
