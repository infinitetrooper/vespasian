'use strict';
// The closed path in many games, and its speed beside the open path's (docs/v2-plan.md, package W6).
//
// await run({games, seed}) -> {games, decisions, crashes, examples, narrowingErrors, notComputedFacts, unmarkedFacts, listDifferences,
//     closed: {decisionsPerSecond, cpuDecisionsPerSecond}, open: the same, ratio, cpuRatio, pathRatio, seconds}
//
// Each game has two random legal teams and random legal choices. It is played three times with the same battle seed and the
// same choices: by the simulator alone (which draws the choices), then once with both seats on the closed path (BotPlayer
// with beliefs) and once with both on training's open path (FactSession, Observer4, encoder), these two in turn first.
//   decisions               positions with more than one legal choice: only those compute anything on either path
//   decisionsPerSecond      over the whole game, simulator included, by the clock (another busy process slows it) ...
//   cpuDecisionsPerSecond   ... and by the processor time of this process
//   ratio, cpuRatio         closed / open of those
//   pathRatio               closed / open by processor time with the simulator's own time taken off both
//   crashes                 games in which the closed path threw, or answered with a list other than the game's
// CLI: node engine/src/harness/closed_soak.js --games 2000 --seed 1        exit code 1 when a game crashed

const {Game} = require('../game');
const {Rng} = require('../rng');
const {FactSession} = require('../calc/session');
const {trainingState, trainingDecision} = require('./bot_inputs');
const {setup, Seat, breathe} = require('./closed_play');
const legalTeams = require('./legal_teams');
const {main} = require('./cli');

const MAX_STEPS = 5000;

function timed(clock, fn) {
	const cpu = process.cpuUsage(), t = process.hrtime.bigint();
	try {
		return fn();
	} finally {
		const c = process.cpuUsage(cpu);
		clock.wall += Number(process.hrtime.bigint() - t) / 1e9;
		clock.cpu += (c.user + c.system) / 1e6;
	}
}

/** The choices of a random game: [{side, choice}]. */
function drawn({seed, teams}, rng) {
	const game = new Game({gameId: 'soak', seed, teams});
	const out = [];
	while (!game.ended && out.length < MAX_STEPS) {
		const side = game.waiting()[0];
		const list = game.legal(side).actions;
		const choice = list[rng.int(list.length)].choice;
		out.push({side, choice});
		game.choose(side, choice);
	}
	return out;
}

function closedGame(kit, {seed, teams}, steps, out) {
	const game = new Game({gameId: 'soak', seed, teams});
	const seats = {p1: new Seat(kit, game, 'p1'), p2: new Seat(kit, game, 'p2')};
	for (const {side, choice} of steps) {
		const d = seats[side].look();
		if (JSON.stringify(d.legal) !== JSON.stringify(game.legal(side).actions.map(a => a.choice))) out.listDifferences++;
		if (d.n > 1) {
			out.decisions++;
			out.unmarkedFacts += d.unmarkedFacts;
		}
		seats[side].choose(choice);
	}
	for (const s of ['p1', 'p2']) {
		out.narrowingErrors += seats[s].bot.stats.narrowingErrors;
		out.notComputedFacts += seats[s].bot.stats.notComputedFacts;
	}
}

function openGame(kit, session, {seed, teams}, steps) {
	const game = new Game({gameId: 'soak', seed, teams});
	const state = trainingState(game, {calc: kit.calc, encoder: kit.encoder, facts: session});
	let n = 0;
	for (const {side, choice} of steps) {
		if (trainingDecision(game, side, state).n > 1) n++;
		game.choose(side, choice);
	}
	session.endGame(game);
	return n;
}

async function run({games, seed} = {}) {
	if (!(Number.isInteger(games) && games >= 1)) throw new Error(`closed_soak: bad games ${games}`);
	if (!Number.isFinite(seed)) throw new Error('closed_soak: a numeric seed is required');
	const t0 = Date.now();
	const kit = setup(), universe = legalTeams.load(), rng = new Rng(seed);
	const session = new FactSession({calc: kit.calc, table: kit.table, costCounters: false});
	const out = {games: 0, decisions: 0, crashes: 0, examples: [], narrowingErrors: 0, notComputedFacts: 0, unmarkedFacts: 0, listDifferences: 0};
	const clocks = {simulator: {wall: 0, cpu: 0}, closed: {wall: 0, cpu: 0}, open: {wall: 0, cpu: 0}};
	let openDecisions = 0;
	for (let g = 0; g < games; g++) {
		const start = {teams: {p1: legalTeams.randomTeam(universe, rng), p2: legalTeams.randomTeam(universe, rng)}, seed: rng.u32()};
		const steps = timed(clocks.simulator, () => drawn(start, rng));
		const closed = () => {
			try {
				timed(clocks.closed, () => closedGame(kit, start, steps, out));
			} catch (e) {
				out.crashes++;
				if (out.examples.length < 5) out.examples.push({game: g, error: String((e && e.stack) || e).slice(0, 600)});
			}
		};
		const open = () => { openDecisions += timed(clocks.open, () => openGame(kit, session, start, steps)); };
		for (const play of g % 2 ? [open, closed] : [closed, open]) play();
		out.games++;
		await breathe();
	}
	const speed = (n, c) => ({decisionsPerSecond: Math.round(10 * n / c.wall) / 10, cpuDecisionsPerSecond: Math.round(10 * n / c.cpu) / 10});
	const each = {closed: [out.decisions, clocks.closed], open: [openDecisions, clocks.open]};
	const ratio = f => Math.round(1000 * (out.decisions / f(clocks.closed)) / (openDecisions / f(clocks.open))) / 1000;
	out.closed = speed(...each.closed);
	out.open = speed(...each.open);
	out.ratio = ratio(c => c.wall);
	out.cpuRatio = ratio(c => c.cpu);
	out.pathRatio = ratio(c => c.cpu - clocks.simulator.cpu);
	out.seconds = (Date.now() - t0) / 1000;
	return out;
}

module.exports = {run};

if (require.main === module) {
	main(async a => {
		const r = await run({games: a.games || 2000, seed: a.seed === undefined ? 1 : a.seed});
		if (r.crashes || r.listDifferences) process.exitCode = 1;
		return r;
	});
}
