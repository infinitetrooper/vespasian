'use strict';
// TEST ONLY. Checks 3.6a-c, 3.17a and 3.17c (U10): the production fact path (engine/src/calc/index.js
// computeFacts, the player's own view, no true spreads) never disturbs the game, needs nothing outside its own
// process, and gives the same answer for the same input everywhere.
//
// Games: the phase's provisional teams (engine/src/calc/teams3.js) between two bots of one source, alternating
// random and max-damage bots, driven through the engine's Game; "a decision" is one side owing a choice
// (Game.waiting), and the facts are those of that side, computed just before its bot chooses.
//
//   replayOnOff({games, seed, off = true, onProgress}) -> {games, identical, differing: [...], decisions, facts,
//       copies: {fromJSON, toJSON}, damageCalls, processes, messages, childrenAfter}
//     3.6b: each game played twice from the same seed, teams and bot seeds, once with facts computed at every
//     decision and once without; the protocol logs and results must be identical. 3.6c: while computeFacts runs,
//     Battle.fromJSON, Battle.prototype.toJSON and BattleActions.getDamage (the prototype's and the live battle's)
//     are counted: 0 copies and 0 calls into the simulator's damage code. 3.17a (with off = false): while
//     computeFacts runs, every way a Node process starts another process or thread (child_process' spawn, fork,
//     exec, execFile and their sync forms; worker_threads' Worker) and every way it sends a message to another
//     process (process.send, a socket or pipe write: net.Socket.prototype.write, which carries stdout and stderr
//     too; MessagePort.postMessage) is counted: 0 and 0. After the run, the operating system's list of this
//     process's children must be empty (childrenAfter).
//   stateChecks({checks, seed, onProgress}) -> {checks, unchanged, changed: [...]}   (3.6a)
//     at every decision, the battle's full state (toJSON) and its random-number state before and after
//     computeFacts must be identical.
//   determinism({decisions, share, seed, common}) -> {share, decisions, digest, common: {decisions, digest}}  (3.17c)
//     plays the games of share `share` (seeds derived from `seed` and the share) until `decisions` decisions, and
//     digests the facts of every decision in order (sha256 of their JSON); `common` decisions of a set every job
//     plays (seed `seed`, share 'common') are digested apart. The verify command runs the shares on 8 processes, 3
//     times, rotating which process computes which share, and requires every digest of a share, and every common
//     digest, to be equal: same input, same output, across runs and across workers.

const crypto = require('node:crypto');
const {Game} = require('../game');
const {Teams3} = require('../calc/teams3');
const {RandomBot} = require('../bots/random');
const {MaxDamageBot} = require('../bots/maxdamage');
const {forBots} = require('./bot_calc');
const {spreads} = require('../spreads');
const {decide} = require('../decide');
const {Rng} = require('../rng');
const facts = require('../calc/index');

function makeBots(source, rng, calc) {
	if (source === 'maxdamage') {
		return {p1: new MaxDamageBot({seed: rng.u32(), spreads, calc}), p2: new MaxDamageBot({seed: rng.u32(), spreads, calc})};
	}
	return {p1: new RandomBot({seed: rng.u32()}), p2: new RandomBot({seed: rng.u32()})};
}

/** The game plans of a seed: [{gameSeed, teams, botSeed, source}] (drawn the same way every time). */
function gamePlans(seed, games) {
	const rng = new Rng(seed >>> 0);
	const teams = new Teams3({seed: rng.u32()});
	const out = [];
	for (let i = 0; i < games; i++) {
		out.push({gameId: `pg${i}`, gameSeed: rng.u32(), teams: {p1: teams.next(), p2: teams.next()}, botSeed: rng.u32(),
			source: i % 2 ? 'maxdamage' : 'random'});
	}
	return out;
}

/** Plays one game; at every decision `onDecision(g, side)` runs first (when given). botCalc: the bots' calculator. */
function play(plan, onDecision = null, botCalc = forBots(true)) {
	const g = new Game({gameId: plan.gameId, seed: plan.gameSeed, teams: plan.teams});
	const bots = makeBots(plan.source, new Rng(plan.botSeed), botCalc);
	while (!g.ended) {
		for (const side of g.waiting()) {
			if (onDecision) onDecision(g, side);
			decide(g, side, bots[side]);
			if (g.ended) break;
		}
	}
	return g;
}

// ---- spies (installed only while computeFacts runs) ----

function makeSpies() {
	const {Battle} = require('pokemon-showdown/dist/sim/battle');
	const {BattleActions} = require('pokemon-showdown/dist/sim/battle-actions');
	const cp = require('node:child_process');
	const wt = require('node:worker_threads');
	const net = require('node:net');
	const counts = {fromJSON: 0, toJSON: 0, damageCalls: 0, processes: 0, messages: 0};
	let on = false;
	const wrap = (obj, key, counter) => {
		const orig = obj[key];
		if (typeof orig !== 'function') return;
		obj[key] = function (...args) {
			if (on) counts[counter]++;
			return orig.apply(this, args);
		};
	};
	wrap(Battle, 'fromJSON', 'fromJSON');
	wrap(Battle.prototype, 'toJSON', 'toJSON');
	wrap(BattleActions.prototype, 'getDamage', 'damageCalls');
	for (const k of ['spawn', 'spawnSync', 'fork', 'exec', 'execSync', 'execFile', 'execFileSync']) wrap(cp, k, 'processes');
	const OrigWorker = wt.Worker;
	wt.Worker = class extends OrigWorker {
		constructor(...args) {
			if (on) counts.processes++;
			super(...args);
		}
	};
	wrap(net.Socket.prototype, 'write', 'messages');
	wrap(wt.MessagePort.prototype, 'postMessage', 'messages');
	if (typeof process.send === 'function') wrap(process, 'send', 'messages');
	return {
		counts,
		/** runs fn with the spies on; the live battle's own getDamage is watched too */
		during(battle, fn) {
			const own = Object.hasOwn(battle.actions, 'getDamage') ? battle.actions.getDamage : null;
			if (own) {
				battle.actions.getDamage = function (...args) {
					counts.damageCalls++;
					return own.apply(this, args);
				};
			}
			on = true;
			try {
				return fn();
			} finally {
				on = false;
				if (own) battle.actions.getDamage = own;
			}
		},
	};
}

let SPIES = null;
const spies = () => (SPIES ||= makeSpies());

function childrenOfThisProcess() {
	// the operating system's view: processes whose parent is this one (pgrep lists none of its own)
	const {spawnSync} = require('node:child_process');
	const r = spawnSync('pgrep', ['-P', String(process.pid)], {encoding: 'utf8'});
	return (r.stdout || '').split('\n').map(s => s.trim()).filter(Boolean).filter(pid => Number(pid) !== r.pid);
}

function replayOnOff({games, seed, off = true, calculator = null, onProgress = null}) {
	const calc = calculator || facts.openCalculator({mode: 'verify'});
	const botCalc = forBots(!!calculator, calc);
	const sp = spies();
	const before = {...sp.counts};
	const out = {games: 0, identical: 0, differing: [], decisions: 0, facts: 0, factsNotComputed: 0};
	const plans = gamePlans(seed, games);
	for (let i = 0; i < plans.length; i++) {
		const plan = plans[i];
		const gOn = play(plan, (g, side) => {
			const f = sp.during(g.battle, () => facts.computeFacts(calc, g.battle, side));
			out.decisions++;
			for (const l of Object.values(f.groups)) {
				if (!l) continue;
				out.facts += l.length;
				out.factsNotComputed += l.filter(x => x.notComputed).length;
			}
		}, botCalc);
		out.games++;
		if (off) {
			const gOff = play(plan, null, botCalc);
			const same = JSON.stringify(gOn.protocolLog()) === JSON.stringify(gOff.protocolLog()) &&
				JSON.stringify(gOn.result) === JSON.stringify(gOff.result);
			if (same) out.identical++;
			else if (out.differing.length < 20) out.differing.push({gameId: plan.gameId, logOn: gOn.protocolLog().length, logOff: gOff.protocolLog().length});
		}
		// onProgress returns true to stop at a checkpoint (formal calls and hunt slices: calc_verify.js, progress.js)
		if (onProgress && onProgress(i + 1, out) === true) break;
	}
	const c = sp.counts;
	out.copies = {fromJSON: c.fromJSON - before.fromJSON, toJSON: c.toJSON - before.toJSON};
	out.damageCalls = c.damageCalls - before.damageCalls;
	out.processes = c.processes - before.processes;
	out.messages = c.messages - before.messages;
	out.childrenAfter = childrenOfThisProcess();
	return out;
}

function snapshotOf(battle) {
	return JSON.stringify(battle.toJSON()) + '|' + JSON.stringify(battle.prng.getSeed());
}

function stateChecks({checks, seed, calculator = null, onProgress = null}) {
	const calc = calculator || facts.openCalculator({mode: 'verify'});
	const out = {checks: 0, unchanged: 0, changed: []};
	let gi = 0;
	const rng = new Rng(seed >>> 0);
	while (out.checks < checks) {
		const [plan] = gamePlans(rng.u32(), 1);
		plan.gameId = `sc${gi++}`;
		play(plan, (g, side) => {
			if (out.checks >= checks) return;
			const b = snapshotOf(g.battle);
			facts.computeFacts(calc, g.battle, side);
			const a = snapshotOf(g.battle);
			out.checks++;
			if (a === b) out.unchanged++;
			else if (out.changed.length < 20) out.changed.push({gameId: plan.gameId, turn: g.battle.turn, side});
		});
		if (onProgress && onProgress(out.checks, out) === true) break; // checkpoint stop (formal calls and hunt slices)
	}
	return out;
}

function digestGames(calc, seed, decisions, prefix, onProgress = null) {
	const h = crypto.createHash('sha256');
	let n = 0;
	const rng = new Rng(seed >>> 0);
	let gi = 0;
	while (n < decisions) {
		const [plan] = gamePlans(rng.u32(), 1);
		plan.gameId = `${prefix}${gi++}`;
		play(plan, (g, side) => {
			if (n >= decisions) return;
			const f = facts.computeFacts(calc, g.battle, side);
			h.update(JSON.stringify(f));
			h.update('\n');
			n++;
		});
		if (onProgress) onProgress(n);
	}
	return {decisions: n, digest: h.digest('hex')};
}

function shareSeed(seed, share) {
	return crypto.createHash('sha256').update(`${seed}:3.17c:${share}`).digest().readUInt32LE(0);
}

function determinism({decisions, share, seed, common = 0, calculator = null, onProgress = null}) {
	const calc = calculator || facts.openCalculator({mode: 'verify'});
	const mine = digestGames(calc, shareSeed(seed, share), decisions, `d${share}g`, onProgress);
	const out = {share, ...mine};
	if (common > 0) out.common = digestGames(calc, shareSeed(seed, 'common'), common, 'dcg', onProgress && (n => onProgress(decisions + n)));
	return out;
}

module.exports = {replayOnOff, stateChecks, determinism, gamePlans, play, childrenOfThisProcess};
