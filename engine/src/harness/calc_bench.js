'use strict';
// Check 3.7, in-worker smoke measurement (U12; decisions.md, "Made during build", rows "Phase 3 what 3.7 counts" and
// "Phase 3 U12 ..."). One process plays games the way a simulator worker in play mode does (Phase 1's team source,
// a uniformly random legal option for every choice, like the do-nothing policy) and computes, at every decision
// with more than one legal option, every fact of the C10/C11 scope for the deciding player, uncached, through the
// production fact path (engine/src/calc/session.js: the state reader, the napi-rs binding, the in-game narrowing
// of both players) and the frame form of the facts. The formal 3.7 figure is not this one: it comes from Phase 1's
// throughput setup with the facts option (vespasian/bench/throughput.py --facts: 8 workers, TCP loopback, full
// load, 10 minutes, both the whole-run mean and the last-5-minute mean >= F = 800 (was 978 until 2026-12-16) fact-carrying decisions/s).
//
//   run({seconds, seed, warmupS = 0, calculator = 'verify', costCounters = true}) -> {
//     factDecisions, factDecisionsPerS, allDecisions, allDecisionsPerS, games, caching: false,
//     costSplit: {stateRead, modifiers, rolls, probabilities, narrowing}   microseconds per fact decision
//     costDetail: {send, total, simulator}                                microseconds per fact decision
//     factsPerDecision, notComputedShare, notComputedIllusionShare, computationsPerDecision, narrowingErrors,
//     narrowing: {observations, ruledOut, resets, evaluations, ...} (both players summed), seconds}
//   CLI: node engine/src/harness/calc_bench.js --seconds 60 --seed 1 [--warmupS 5] [--costCounters 0]

const {performance} = require('node:perf_hooks');
const {Teams} = require('pokemon-showdown');
const {Game} = require('../game');
const {TeamSource} = require('../teams');
const {Rng} = require('../rng');
const {FactSession} = require('../calc/session');

function loadCalculator(calculator) {
	if (calculator && typeof calculator === 'object') return calculator;
	return require('../calc/binding').load({mode: calculator || 'verify'});
}

async function run({seconds, seed, warmupS = 0, calculator = 'verify', costCounters = true, teams = 40} = {}) {
	if (!(seconds > 0)) throw new Error(`calc_bench: bad seconds ${seconds}`);
	if (!Number.isFinite(seed)) throw new Error('calc_bench: a numeric seed is required');
	const calc = loadCalculator(calculator);
	const session = new FactSession({calc, costCounters: !!costCounters});
	const rng = new Rng(seed >>> 0);
	const src = new TeamSource({seed: (seed ^ 0x5bd1e995) >>> 0});
	const pool = [];
	for (let i = 0; i < teams; i++) pool.push(Teams.pack(src.next()));

	let measuring = !(warmupS > 0);
	let base = null;
	let all = 0, factDecisions = 0, games = 0;
	let tStart = performance.now();
	const tWarm = tStart + warmupS * 1000;
	let tEnd = (measuring ? tStart : tWarm) + seconds * 1000;
	let gi = 0;
	let live = null;
	const snapshot = () => ({c: session.countersWith(live ? [live] : []), all, factDecisions, games, t: performance.now()});
	while (performance.now() < tEnd) {
		const a = rng.int(pool.length);
		let b = rng.int(pool.length - 1);
		if (b >= a) b++;
		const g = new Game({gameId: `bench${seed}-${gi++}`, seed: rng.u32(), teams: {p1: pool[a], p2: pool[b]}});
		session.startGame(g);
		live = g;
		while (!g.ended) {
			if (!measuring && performance.now() >= tWarm) {
				measuring = true;
				base = snapshot();
				tStart = base.t;
				tEnd = tStart + seconds * 1000;
			}
			const side = g.waiting()[0];
			const {legal} = g.requestAndLegal(side);
			if (legal.actions.length > 1) {
				session.decide(g, side);
				factDecisions++;
			}
			g.choose(side, legal.actions[rng.int(legal.actions.length)].choice);
			all++;
			if (performance.now() >= tEnd) break;
		}
		session.endGame(g);
		live = null;
		if (g.ended) games++;
	}
	const end = snapshot();
	const b0 = base || {c: {factDecisions: 0, facts: 0, notComputedFacts: 0, notComputedIllusion: 0, computations: 0,
		ns: {total: 0, stateRead: 0, modifiers: 0, rolls: 0, probabilities: 0, narrowing: 0, send: 0}, narrowingErrors: 0},
	all: 0, factDecisions: 0, games: 0, t: tStart};
	const secs = (end.t - b0.t) / 1000;
	const fd = end.factDecisions - b0.factDecisions;
	const per = k => (end.c.ns[k] - b0.c.ns[k]) / 1000 / Math.max(1, fd);
	const totalUs = per('total');
	const factUs = totalUs + per('narrowing');
	const nFacts = end.c.facts - b0.c.facts;
	const stats = {};
	for (const [k, v] of Object.entries(end.c.narrowStats)) stats[k] = v - ((b0.c.narrowStats || {})[k] || 0);
	return {
		factDecisions: fd,
		factDecisionsPerS: fd / secs,
		allDecisions: end.all - b0.all,
		allDecisionsPerS: (end.all - b0.all) / secs,
		games: end.games - b0.games,
		caching: false,
		costSplit: {stateRead: per('stateRead'), modifiers: per('modifiers'), rolls: per('rolls'),
			probabilities: per('probabilities'), narrowing: per('narrowing')},
		costDetail: {send: per('send'), total: totalUs, factsAndNarrowing: factUs,
			simulator: Math.max(0, secs * 1e6 / Math.max(1, fd) - factUs)},
		costCounters: !!costCounters,
		factsPerDecision: nFacts / Math.max(1, fd),
		notComputedShare: (end.c.notComputedFacts - b0.c.notComputedFacts) / Math.max(1, nFacts),
		notComputedIllusionShare: (end.c.notComputedIllusion - b0.c.notComputedIllusion) / Math.max(1, nFacts),
		computationsPerDecision: (end.c.computations - b0.c.computations) / Math.max(1, fd),
		narrowingErrors: end.c.narrowingErrors,
		lastNarrowingError: end.c.lastNarrowingError || null,
		narrowing: stats,
		seconds: secs,
		seed,
		binding: calc.binding,
		buildHash: calc.buildHash ? calc.buildHash() : null,
	};
}

module.exports = {run};

if (require.main === module) {
	require('./cli').main(args => run({seconds: args.seconds || 60, seed: args.seed || 1, warmupS: args.warmupS || 0,
		costCounters: args.costCounters === undefined ? true : !!args.costCounters}));
}
