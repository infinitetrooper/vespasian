'use strict';
// Check 1.6a at its formal count: the random bot's action frequencies are uniform over the legal list
// (chi-square p > 0.01 on 10,000 decisions at each of three fixed states; decisions.md, "Check 1.6a fixed
// states": a team preview, a turn with both slots free, and a forced switch).
//
// run({draws = 10000, seed}) -> {states: {preview, free, forced: {options, draws, stat, df, p, minCount,
//                               maxCount, offList}}, draws, seed, seconds}
// The three states are the ones of engine/test/bots_random.test.js (same fixture teams, same battle seed
// 61, built with the test helper that drives Showdown directly), so they are fixed; the bot's seed is
// drawn from `seed`, so each formal run uses fresh draws. offList counts choices not on the list (must be 0).
// CLI: node engine/src/harness/randomchi.js --draws 10000 --seed 1

const {mon, RawBattle} = require('../../test/helpers/showdown');
const {legalActions} = require('../actions');
const {RandomBot} = require('../bots/random');
const {chiSquareUniform} = require('../stats');
const {Rng} = require('../rng');
const {main} = require('./cli');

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
	b.turn('move 1, move 3', 'move 1, move 1'); // Indeedee-F's Healing Wish faints it -> forced switch
	const forced = b.request('p1');
	if (!forced || JSON.stringify(forced.forceSwitch) !== JSON.stringify([true, false])) {
		throw new Error('randomchi: the forced-switch state was not reached');
	}
	return {preview, free, forced};
}

function run({draws = 10000, seed} = {}) {
	if (!(Number.isInteger(draws) && draws >= 1)) throw new Error(`randomchi: bad draws ${draws}`);
	if (!Number.isFinite(seed)) throw new Error('randomchi: a numeric seed is required');
	const t0 = Date.now();
	const rng = new Rng(seed);
	const out = {states: {}, draws, seed, seconds: 0};
	for (const [name, request] of Object.entries(fixedStates())) {
		const legal = legalActions(request);
		const index = new Map(legal.actions.map((a, i) => [a.choice, i]));
		const counts = new Array(legal.actions.length).fill(0);
		const bot = new RandomBot({seed: rng.u32()});
		let offList = 0;
		for (let i = 0; i < draws; i++) {
			const {choice} = bot.decide({request, view: '', legal, exclude: []});
			if (index.has(choice)) counts[index.get(choice)]++;
			else offList++;
		}
		const r = chiSquareUniform(counts);
		out.states[name] = {options: legal.actions.length, draws, stat: r.stat, df: r.df, p: r.p,
			minCount: Math.min(...counts), maxCount: Math.max(...counts), offList};
	}
	out.seconds = (Date.now() - t0) / 1000;
	return out;
}

module.exports = {run, fixedStates};

if (require.main === module) {
	main(a => run({draws: a.draws || 10000, seed: a.seed === undefined ? 1 : a.seed}));
}
