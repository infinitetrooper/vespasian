'use strict';
// Random legal teams for the closed-path checks (docs/v2-plan.md, package W6): any six forms of the legal list, each with
// any legal item, ability, moves and spread, checked by Showdown's own validator. The same rule as the team builder's
// random_team (vespasian/teambuilder/generate.py), in Node so that a check needs no Python.
//
//   load(file = the tiny pack's universe.json) -> universe
//   randomTeam(universe, rng) -> team (the validator's output)

const fs = require('node:fs');
const path = require('node:path');
const {validateTeam} = require('../teams');

const UNIVERSE = path.resolve(__dirname, '../../../tests/v2/fixtures/tiny-pack/universe.json');
const STATS = ['hp', 'atk', 'def', 'spa', 'spd', 'spe'];
const MAX_DRAWS = 200;

function load(file = UNIVERSE) {
	return JSON.parse(fs.readFileSync(file, 'utf8'));
}

function randomSet(u, s, held, rng) {
	const stone = s.stones.length && ![...held].some(i => u.stones.includes(i)) && rng.float() < 0.5;
	const items = stone ? s.stones : u.items.filter(i => !held.has(i));
	const item = items[rng.int(items.length)];
	const left = s.moves.slice(), moves = [];
	while (moves.length < 4 && left.length) moves.push(left.splice(rng.int(left.length), 1)[0]);
	const evs = Object.fromEntries(STATS.map(x => [x, 0]));
	for (let i = 0; i < u.sp_total; i++) {
		const open = STATS.filter(x => evs[x] < u.sp_max);
		evs[open[rng.int(open.length)]]++;
	}
	return {name: '', species: s.name, item, ability: s.abilities[rng.int(s.abilities.length)], moves,
		nature: u.natures[rng.int(u.natures.length)], evs, level: 50};
}

function randomTeam(u, rng) {
	for (let n = 0; n < MAX_DRAWS; n++) {
		const team = [], bases = new Set(), held = new Set();
		while (team.length < 6) {
			const s = u.species[rng.int(u.species.length)];
			if (bases.has(s.base)) continue;
			bases.add(s.base);
			const set = randomSet(u, s, held, rng);
			held.add(set.item);
			team.push(set);
		}
		const v = validateTeam(team);
		if (v.ok) return v.team;
	}
	throw new Error(`no valid random team in ${MAX_DRAWS} draws`);
}

module.exports = {load, randomTeam};
