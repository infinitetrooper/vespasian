'use strict';
// TEST ONLY. Does another Showdown commit play Reg M-D the same? Two checkouts of this project, each with its own installed
// Showdown, play the same games side by side in one process: same teams, same seeds, same choices. After every choice both
// battles' whole logs (every event with its numbers), both players' requests, every Pokemon's exact HP and the random number
// state must be equal. It stops at the first difference. (engine/src/harness/speed_games.js compares what this project makes of a
// battle: its state input, facts and narrowing.)
//
//   node engine/src/harness/showdown_same.js --old <checkout> --games N --seed S [--source v1|legal] [--teams N] [--plant 1]
//     --source   v1: the teams V1 trains and is benchmarked on (each checkout makes its own, and they must be equal too);
//                legal: any legal form, item, ability, moves and spread (legal_teams.js), V2's whole range
//     --teams    this many random teams, half of them damaged on purpose, put to both validators: same verdict, same reasons,
//                same team left behind
//     --plant    the control: the new Showdown's Earthquake gets 5 more power, so the run must find a difference
// Prints one JSON line {passed, where, totals, oldShowdown, newShowdown, ...}; exit 0 also when it did not pass.
const path = require('node:path');
const {main} = require('./cli');

const NEW = path.resolve(__dirname, '..', '..', '..');
const SIDES = ['p1', 'p2'];

function tree(root) {
	const R = p => require(path.join(root, p));
	return {root, R, Game: R('engine/src/game').Game, commit: R('engine/src/format').installedShowdownCommit(root),
		showdown: require(require.resolve('pokemon-showdown', {paths: [root]})), format: R('engine/src/config').FORMAT_ID};
}

/** The first place two texts differ, with a little of what is around it. */
function around(a, b) {
	let i = 0;
	while (i < a.length && a[i] === b[i]) i++;
	return {old: a.slice(Math.max(0, i - 80), i + 120), new: b.slice(Math.max(0, i - 80), i + 120)};
}

class Difference extends Error {}
function same(a, b, where) {
	if (a === b) return;
	const e = new Difference('a difference');
	e.found = {...where, ...around(String(a), String(b))};
	throw e;
}

function seen(g) {
	const b = g.battle;
	return JSON.stringify({ended: b.ended, winner: b.winner, turn: b.turn, prng: b.prng.getSeed(),
		requests: b.sides.map(s => s.activeRequest || null),
		mons: b.sides.map(s => s.pokemon.map(p => [p.species.id, p.hp, p.maxhp, p.status, p.item, p.ability, p.position,
			Object.keys(p.volatiles), p.boosts, p.moveSlots.map(m => m.pp)]))});
}

function run({old, games = 100, seed, source = 'v1', teams: nTeams = 0, plant = 0} = {}) {
	if (typeof old !== 'string' || !Number.isInteger(seed) || !Number.isInteger(games)) throw new Error('showdown_same: --old, --games and --seed are needed');
	if (!['v1', 'legal'].includes(source)) throw new Error(`showdown_same: unknown source ${source}`);
	const t0 = Date.now();
	const A = tree(path.resolve(old)), B = tree(NEW);
	if (A.showdown === B.showdown) throw new Error('showdown_same: both checkouts load the same Showdown');
	if (plant) {
		const dex = B.showdown.Dex.mod('champions');
		dex.data.Moves.earthquake = {...dex.data.Moves.earthquake, basePower: dex.data.Moves.earthquake.basePower + 5};
		dex.moves.moveCache.delete('earthquake');
	}
	const {Rng} = B.R('engine/src/rng');
	const rng = new Rng(seed >>> 0), pick = new Rng((seed ^ 0x9e3779b9) >>> 0);
	const legal = B.R('engine/src/harness/legal_teams');
	const universe = legal.load();
	const total = {games: 0, choices: 0, turns: 0, logLines: 0, teams: 0, refused: 0, forms: new Set(), moves: new Set(), items: new Set(), abilities: new Set()};
	const out = {passed: true, where: null, diff: null, source, games, seed, plant, oldShowdown: A.commit, newShowdown: B.commit, totals: total};
	const gen = [A, B].map(t => new (t.R('engine/src/teamgen').TeamGenerator)({seed: seed >>> 0}));
	const next = where => {
		if (source === 'legal') return legal.randomTeam(universe, rng);
		const [a, b] = gen.map(g => JSON.stringify(g.next().team));
		same(a, b, {...where, what: 'the generated team'});
		return JSON.parse(b);
	};
	try {
		for (let i = 0; i < nTeams; i++) {
			const team = legal.randomTeam(universe, rng);
			if (i % 2) { // one thing changed at random: another species' move, item, ability, or too many points
				const set = team[rng.int(6)], other = universe.species[rng.int(universe.species.length)];
				const kind = rng.int(5);
				if (kind === 0) set.moves[rng.int(set.moves.length)] = other.moves[rng.int(other.moves.length)];
				else if (kind === 1) set.ability = other.abilities[0];
				else if (kind === 2) set.item = team[(team.indexOf(set) + 1) % 6].item;
				else if (kind === 3) set.evs.hp += 9;
				else team[(team.indexOf(set) + 1) % 6] = JSON.parse(JSON.stringify(set));
			}
			const verdict = [A, B].map(t => {
				const copy = JSON.parse(JSON.stringify(team));
				const problems = t.showdown.TeamValidator.get(t.format).validateTeam(copy);
				return JSON.stringify({problems, copy});
			});
			same(...verdict, {team: i, what: 'the validator'});
			total.teams++;
			if (JSON.parse(verdict[0]).problems) total.refused++;
		}
		for (let gi = 0; gi < games; gi++) {
			const teams = {p1: next({game: gi}), p2: next({game: gi})};
			const gameSeed = rng.u32();
			const g = [A, B].map(t => new t.Game({gameId: `same-${seed}-${gi}`, seed: gameSeed, teams: JSON.parse(JSON.stringify(teams))}));
			let lines = 0;
			for (;;) {
				const where = {game: gi, gameSeed, turn: g[0].battle.turn};
				for (let k = lines; k < Math.max(g[0].battle.log.length, g[1].battle.log.length); k++) {
					// |t:| is the clock
					if (!String(g[0].battle.log[k]).startsWith('|t:|')) same(g[0].battle.log[k], g[1].battle.log[k], {...where, line: k, what: 'the log'});
				}
				lines = g[0].battle.log.length;
				same(...g.map(seen), {...where, what: 'the battle'});
				const needs = g.map(x => x.waiting());
				same(...needs.map(n => JSON.stringify(n)), {...where, what: 'who has to choose'});
				if (!needs[0].length) break;
				for (const side of needs[0]) {
					const lists = g.map(x => x.legal(side));
					same(...lists.map(l => JSON.stringify(l)), {...where, side, what: 'the legal choices'});
					const choice = lists[0].actions[pick.int(lists[0].actions.length)].choice;
					const answers = g.map(x => x.choose(side, choice));
					same(...answers.map(a => JSON.stringify(a)), {...where, side, choice, what: 'the answer to a choice'});
					if (answers[0].kind === 'invalid') throw new Error(`showdown_same: Showdown refused ${choice}: ${answers[0].message}`);
					total.choices++;
				}
			}
			total.games++;
			total.turns += g[0].battle.turn;
			total.logLines += lines;
			for (const side of SIDES) {
				for (const set of teams[side]) {
					total.forms.add(set.species);
					total.items.add(set.item);
					total.abilities.add(set.ability);
					for (const m of set.moves) total.moves.add(m);
				}
			}
		}
	} catch (e) {
		if (!(e instanceof Difference)) throw e;
		out.passed = false;
		out.where = e.found;
	}
	for (const k of ['forms', 'items', 'abilities', 'moves']) total[k] = total[k].size;
	return {...out, seconds: Math.round((Date.now() - t0) / 1000)};
}

module.exports = {run};

if (require.main === module) main(run);
