'use strict';
// Check 3.8 (U14): the max-damage bot, switched to the verified calculator and frozen as yardstick v1, plays
// max-damage vs max-damage games; every turn decision it makes is judged by the independent statement of the C3
// rule (engine/src/bots/maxdamage_spec.js) on the same player-view calculator input. Also a CLI printing one JSON
// summary (vespasian/verify/phase3.py `bot()` runs up to 8 of these, each on its share of the games):
//   node engine/src/harness/calc_bot.js --games 300 --seed 123 [--start 0] [--worker 0 --workers 8] [--phase1 0|1]
//     [--plant nocap]
//
// run({games, seed, start = 0, worker = 0, workers = 1, phase1 = true, plant = null, calculator = null}) ->
//   {games: [{i, gameSeed, turns, winner, calls, marks, phase1Marks, disagreements}], v1: {...}, phase1: {...}}
//   Games: game i (0-based, start <= i < games) is played by the process with i % workers === worker. Each game's
//   teams, battle seed and bot seeds come from its own generator, seeded from (seed, i), so a game is the same
//   whichever process plays it: two Phase 3 provisional teams (engine/src/calc/teams3.js), then the battle seed, then each bot's
//   seed. Bots: two MaxDamageBot v1 with the production spread provider (engine/src/spreads.js); decisions go
//   through engine/src/decide.js as in every game.
//   marks: one character per counted decision, in the game's decision order: 'A' the bot's choice is one the rule
//   allows, 'D' it is not. A counted decision is a turn decision ('move' request) asked before any refusal of that
//   decision (a [C1] retry plays the next of the same ranking and is not judged again). Forced switches and team
//   preview are random by rule and not counted. judgedTies: counted decisions where the rule leaves a tie to the
//   bot's random shuffle; illusionDecisions: counted decisions whose opponent's sheet holds an Illusion user not
//   known to have fainted (the calculator then marks every damage into that side 'not computed' [C12], so the
//   bot scores those options as no damage).
//   Pass 1 (v1 and the rule): the process loads no Smogon calculator; at the end of pass 1 the module cache is
//   read and v1.smogonLoaded must be false (so v1 made 0 calls to it).
//   Pass 2 (phase1: information only): each game is replayed choice for choice (the same battle, as recorded in
//   pass 1), and the Phase 1 build of the bot (engine/src/reference/maxdamage_phase1.js, TEST ONLY, on Smogon's
//   calculator), with the same seeds and spreads, is asked at every decision; it only watches (the recorded choice
//   is played). phase1Marks: per counted decision '=' it chose the same as v1, 'x' differently. The replay must end
//   as pass 1 did (phase1.replayMismatches counts games where it did not).
//   plant 'nocap' (the harness's self-test): v1 is replaced by a planted bot whose option score is uncapped (the
//   100% cap of rule 1 dropped); the rule must then disagree on some decisions.

const {Game} = require('../game');
const {Teams3} = require('../calc/teams3');
const {MaxDamageBot, VERSION, botCalculator} = require('../bots/maxdamage');
const {judge} = require('../bots/maxdamage_spec');
const {spreads} = require('../spreads');
const {decide} = require('../decide');
const {Rng} = require('../rng');

const SIDES = ['p1', 'p2'];
const MAX_EXAMPLES = 5;

/** The game's own generator: teams, battle seed and bot seeds of game i of a run with this seed. */
function gameSetup(seed, i) {
	const rng = new Rng((seed + Math.imul(i + 1, 0x9e3779b9)) >>> 0);
	const teams = new Teams3({seed: rng.u32()});
	const t1 = teams.next(), t2 = teams.next();
	return {gameSeed: rng.u32(), teams: {p1: t1, p2: t2}, botSeeds: {p1: rng.u32(), p2: rng.u32()}};
}

class NoCapBot extends MaxDamageBot {
	_slotValue(ctx, slot, o) {
		const v = super._slotValue(ctx, slot, o);
		return v.raw === v.score ? v : {...v, score: v.raw};
	}
}

function playV1(setup, i, calc, plant) {
	const g = new Game({gameId: `bot${i}`, seed: setup.gameSeed, teams: setup.teams});
	const Bot = plant === 'nocap' ? NoCapBot : MaxDamageBot;
	const bots = {};
	for (const s of SIDES) bots[s] = new Bot({seed: setup.botSeeds[s], spreads, calc});
	const marks = [];
	const v1Choices = [];   // per counted decision
	const counted = [];     // per decide call: true when counted
	const disagreements = [];
	let judgedTies = 0, illusionDecisions = 0;
	const deciders = {};
	for (const s of SIDES) {
		deciders[s] = {
			decide(input) {
				const out = bots[s].decide(input);
				const isCounted = input.legal.kind === 'move' && input.exclude.length === 0;
				counted.push(isCounted);
				if (isCounted) {
					const fi = input.factInput();
					const j = judge({calc, input: fi, request: input.request, legal: input.legal, spreads, choice: out.choice});
					if (fi.sides[s === 'p1' ? 'p2' : 'p1'].illusion) illusionDecisions++;
					marks.push(j.agree ? 'A' : 'D');
					v1Choices.push(out.choice);
					if (j.acceptable.length > 1) judgedTies++;
					if (!j.agree && disagreements.length < MAX_EXAMPLES) {
						disagreements.push({game: i, side: s, turn: g.battle.turn, choice: out.choice,
							acceptable: j.acceptable.slice(0, 8)});
					}
				}
				return out;
			},
		};
	}
	while (!g.ended) {
		for (const s of g.waiting()) {
			decide(g, s, deciders[s]);
			if (g.ended) break;
		}
	}
	const stats = {};
	for (const s of SIDES) for (const [k, x] of Object.entries(bots[s].stats)) stats[k] = (stats[k] || 0) + x;
	return {game: g, marks: marks.join(''), v1Choices, counted, disagreements, judgedTies, illusionDecisions, stats};
}

function replayPhase1(setup, i, rec, Phase1Bot) {
	const g = new Game({gameId: `bot${i}r`, seed: setup.gameSeed, teams: setup.teams});
	const shadows = {};
	for (const s of SIDES) shadows[s] = new Phase1Bot({seed: setup.botSeeds[s], spreads});
	const queue = {p1: [], p2: []};
	for (const c of rec.game.record().choices) queue[c.side].push(c.choice);
	let call = 0, k = 0;
	const marks = [];
	const examples = [];
	const deciders = {};
	for (const s of SIDES) {
		deciders[s] = {
			decide(input) {
				const shadow = shadows[s].decide({request: input.request, view: input.view, legal: input.legal,
					exclude: input.exclude});
				const played = queue[s].shift();
				if (played === undefined) throw new Error(`calc_bot: replay of game ${i} ran past its record`);
				if (rec.counted[call++]) {
					const v1 = rec.v1Choices[k++];
					const same = shadow.choice === v1;
					marks.push(same ? '=' : 'x');
					if (!same && examples.length < MAX_EXAMPLES) examples.push({game: i, side: s, turn: g.battle.turn, phase1: shadow.choice, v1});
				}
				return {choice: played};
			},
		};
	}
	while (!g.ended) {
		for (const s of g.waiting()) {
			decide(g, s, deciders[s]);
			if (g.ended) break;
		}
	}
	const r0 = rec.game.result, r1 = g.result;
	const same = r0 && r1 && r0.winner === r1.winner && r0.turns === r1.turns && call === rec.counted.length &&
		k === rec.v1Choices.length;
	return {marks: marks.join(''), examples, same};
}

function run({games, seed, start = 0, worker = 0, workers = 1, phase1 = true, plant = null, calculator = null} = {}) {
	if (!(Number.isInteger(games) && games >= 1)) throw new Error(`calc_bot: bad games ${games}`);
	if (!(Number.isInteger(start) && start >= 0 && start < games)) throw new Error(`calc_bot: bad start ${start}`);
	if (!Number.isInteger(seed)) throw new Error('calc_bot: an integer seed is required');
	if (!(Number.isInteger(workers) && workers >= 1 && Number.isInteger(worker) && worker >= 0 && worker < workers)) {
		throw new Error(`calc_bot: bad worker ${worker} of ${workers}`);
	}
	if (plant && plant !== 'nocap') throw new Error(`calc_bot: unknown plant ${plant}`);
	const calc = calculator || botCalculator();
	const t0 = Date.now();
	const played = [];
	const stats = {};
	for (let i = start; i < games; i++) {
		if (i % workers !== worker) continue;
		const setup = gameSetup(seed, i);
		const rec = playV1(setup, i, calc, plant);
		for (const [k, x] of Object.entries(rec.stats)) stats[k] = (stats[k] || 0) + x;
		played.push({i, setup, rec});
	}
	const v1Seconds = (Date.now() - t0) / 1000;
	const smogon = Object.keys(require.cache).filter(p => /[\\/]@smogon[\\/]calc[\\/]/.test(p));
	const reference = Object.keys(require.cache).filter(p => /[\\/]engine[\\/]src[\\/]reference[\\/]/.test(p));
	const out = {
		seed, start, games, worker, workers, plant, version: VERSION, calcMode: calc.mode, buildHash: calc.buildHash(),
		v1: {seconds: v1Seconds, decisions: 0, smogonLoaded: smogon.length > 0, smogonModules: smogon.slice(0, 5),
			referenceLoaded: reference.length > 0, stats},
		games: [],
	};
	let Phase1Bot = null;
	if (phase1) ({MaxDamageBot: Phase1Bot} = require('../reference/maxdamage_phase1'));
	const t1 = Date.now();
	let replayMismatches = 0;
	for (const {i, setup, rec} of played) {
		const row = {i, gameSeed: setup.gameSeed, turns: rec.game.result.turns, winner: rec.game.result.winner,
			reason: rec.game.result.reason, marks: rec.marks, judgedTies: rec.judgedTies, illusionDecisions: rec.illusionDecisions,
			disagreements: rec.disagreements};
		out.v1.decisions += rec.marks.length;
		if (Phase1Bot) {
			const r = replayPhase1(setup, i, rec, Phase1Bot);
			row.phase1Marks = r.marks;
			row.phase1Examples = r.examples;
			if (!r.same) replayMismatches++;
		}
		out.games.push(row);
	}
	if (Phase1Bot) out.phase1 = {seconds: (Date.now() - t1) / 1000, replayMismatches};
	return out;
}

module.exports = {run, gameSetup, NoCapBot};

if (require.main === module) {
	require('./cli').main(a => run({games: a.games, seed: a.seed, start: a.start || 0, worker: a.worker || 0, workers: a.workers || 1,
		phase1: a.phase1 === undefined ? true : !!a.phase1, plant: a.plant || null}));
}
