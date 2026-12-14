'use strict';
// Check 1.1d at its formal count: the items Reg M-C bans and Reg M-D allows, found by comparing the two
// formats' rule tables in Showdown's own format data (engine/src/format.js regmdOnlyItems; never a typed
// list); a fixture team holding one of them is rejected by the Reg M-C validator, accepted by the run's
// (Reg M-D) validator, and plays `games` games to a finish in the run's engine.
//
// run({games = 20, seed}) -> {items: [{id, name, megaStone}], itemUsed, regmcRejected, regmcProblems,
//                             regmdAccepted, regmdProblems, games, finished, invalid, unavailable, results,
//                             formatIds, seed, seconds}
// If Showdown's data shows no such item, `items` is empty and the check fails: the plan then says the
// workflow stops and asks (C15's amendment would have nothing to act on).
// The fixture team is the one of engine/test/format.test.js; its holder carries the first item of the list
// that is not a Mega Stone (so any holder can carry it). Opponents come from the Phase 1 team source.
// CLI: node engine/src/harness/items.js --games 20 --seed 1

const {TeamValidator} = require('pokemon-showdown');
const {Game} = require('../game');
const {TeamSource, validateTeam} = require('../teams');
const {RandomBot} = require('../bots/random');
const {decide} = require('../decide');
const {regmdOnlyItems} = require('../format');
const {FORMAT_ID, REGMC_FORMAT_ID} = require('../config');
const {Rng} = require('../rng');
const {main} = require('./cli');

const MAX_DECISIONS_PER_GAME = 5000;

function mon(species, item, ability, moves) {
	return {name: '', species, item, ability, moves, nature: 'Serious', gender: '',
		evs: {hp: 2, atk: 32, def: 0, spa: 0, spd: 0, spe: 32},
		ivs: {hp: 31, atk: 31, def: 31, spa: 31, spd: 31, spe: 31}, level: 50};
}

function fixtureTeam(item) {
	return [
		mon('Garchomp', item, 'Rough Skin', ['Earthquake', 'Dragon Claw', 'Protect', 'Rock Slide']),
		mon('Incineroar', 'Sitrus Berry', 'Intimidate', ['Fake Out', 'Flare Blitz', 'Protect', 'Parting Shot']),
		mon('Sylveon', 'Leftovers', 'Pixilate', ['Protect', 'Hyper Voice', 'Moonblast', 'Quick Attack']),
		mon('Farigiraf', 'Focus Sash', 'Armor Tail', ['Protect', 'Psychic', 'Trick Room', 'Hyper Voice']),
		mon('Kingambit', 'Lum Berry', 'Defiant', ['Protect', 'Kowtow Cleave', 'Sucker Punch', 'Iron Head']),
		mon('Whimsicott', 'Mental Herb', 'Prankster', ['Protect', 'Tailwind', 'Moonblast', 'Helping Hand']),
	];
}

function run({games = 20, seed} = {}) {
	if (!(Number.isInteger(games) && games >= 1)) throw new Error(`items: bad games ${games}`);
	if (!Number.isFinite(seed)) throw new Error('items: a numeric seed is required');
	const t0 = Date.now();
	const items = regmdOnlyItems();
	const out = {items, itemUsed: null, regmcRejected: false, regmcProblems: [], regmdAccepted: false,
		regmdProblems: [], games: 0, finished: 0, invalid: 0, unavailable: 0, results: {win: 0, tie: 0, turncap: 0},
		formatIds: {}, seed, seconds: 0};
	const holdable = items.find(i => !i.megaStone);
	if (!holdable) {
		out.seconds = (Date.now() - t0) / 1000;
		return out;
	}
	out.itemUsed = holdable.name;
	const team = fixtureTeam(holdable.name);
	const mc = TeamValidator.get(REGMC_FORMAT_ID).validateTeam(JSON.parse(JSON.stringify(team)));
	out.regmcProblems = mc || [];
	out.regmcRejected = !!(mc && mc.length);
	const md = validateTeam(team, TeamValidator.get(FORMAT_ID));
	out.regmdAccepted = md.ok;
	out.regmdProblems = md.ok ? [] : md.problems;
	if (!md.ok) {
		out.seconds = (Date.now() - t0) / 1000;
		return out;
	}
	if (!md.team.some(s => s.item === holdable.name)) throw new Error(`validator output lost ${holdable.name}`);
	const rng = new Rng(seed);
	const src = new TeamSource({seed: rng.u32()});
	for (let i = 0; i < games; i++) {
		// the fixture team plays p1 in even games and p2 in odd ones
		const fixtureSide = i % 2 ? 'p2' : 'p1';
		const teams = fixtureSide === 'p1' ? {p1: md.team, p2: src.next()} : {p1: src.next(), p2: md.team};
		const g = new Game({gameId: `item-${i}`, seed: rng.u32(), teams});
		out.formatIds[g.formatid] = (out.formatIds[g.formatid] || 0) + 1;
		const bots = {p1: new RandomBot({seed: rng.u32()}), p2: new RandomBot({seed: rng.u32()})};
		let n = 0;
		while (!g.ended && n < MAX_DECISIONS_PER_GAME) {
			for (const side of g.waiting()) {
				decide(g, side, bots[side]);
				n++;
				if (g.ended) break;
			}
		}
		out.games++;
		out.invalid += g.refusals.invalid;
		out.unavailable += g.refusals.unavailable;
		if (g.ended) {
			out.finished++;
			out.results[g.result.reason] = (out.results[g.result.reason] || 0) + 1;
		}
	}
	out.seconds = (Date.now() - t0) / 1000;
	return out;
}

module.exports = {run, fixtureTeam};

if (require.main === module) {
	main(a => run({games: a.games || 20, seed: a.seed === undefined ? 1 : a.seed}));
}
