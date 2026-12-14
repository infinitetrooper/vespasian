#!/usr/bin/env node
// Phase 0, investigation 0.5 (throwaway measurement script, not product code): one simulator worker.
//
// Plays games back to back (one game in flight) for a fixed wall-clock schedule and reports counters
// at each boundary. Launched N at a time by tools/phase0/inv05_speed.py.
//
// usage: inv05_worker.js '<json config>'
//   config: {mode: 'stream'|'direct', matchup: 'random'|'maxdamage', formatid, teamsFile,
//            seed (sodium seed for this worker's master PRNG), worker, startAt (epoch ms),
//            boundariesMs: [10000, 70000, 130000, 190000] (offsets from startAt), gamesFile}
//
// Driving modes (the two the plan asks for):
//   stream: Showdown's stream interface. BattleStream + getPlayerStreams; each bot is a
//           BattlePlayer that receives |request| JSON from its player stream and writes its choice
//           back, exactly as Showdown's own examples and RandomPlayerAI are driven.
//   direct: direct calls on the battle object. new Battle({formatid, seed}); setPlayer(); the loop
//           reads side.activeRequest (the request object Showdown builds; no JSON, no streams) and
//           calls battle.choose(sideid, choice).
// Both modes use the same bot code (deciders below), the same teams and the same instrumentation.
//
// Bots:
//   random:    Showdown's own RandomPlayerAI decision code (sim/tools/random-player-ai), options
//              move=0.8, mega=0.5, random team-preview order: the same player 0.1 used.
//   maxdamage: minimal max-damage bot: for each active slot, the move with the highest
//              basePower x STAB x type effectiveness x attack/defence stat ratio against the best
//              foe target (spread moves: 0.75 x sum over foes); Mega Evolves when offered; never
//              switches voluntarily; forced switches and team preview as the random bot.
//   Both read the true trapped/disabled state from the battle (0.1's "trueLegal" mode), so they only
//   send choices Showdown accepts. Every rejected choice is still counted.
// matchup random = random vs random; maxdamage = max-damage vs random, max-damage on p1 in even games
// and p2 in odd games.
'use strict';

const fs = require('fs');
const {performance} = require('perf_hooks');
const {Teams, PRNG} = require('pokemon-showdown');
const {Battle} = require('pokemon-showdown/dist/sim/battle');
const BattleStreams = require('pokemon-showdown/dist/sim/battle-stream');
const {RandomPlayerAI} = require('pokemon-showdown/dist/sim/tools/random-player-ai');

const cfg = JSON.parse(process.argv[2]);
const MAX_DECISIONS_PER_GAME = 20000; // hang guard (a 1000-turn game is ~2,000-4,000 decisions)

function seedFrom(prng) {
	let hex = '';
	for (let i = 0; i < 8; i++) hex += prng.random(65536).toString(16).padStart(4, '0');
	return `sodium,${hex}`;
}

// ------------------------------------------------------------------ counters and schedule
const C = {
	decisions: 0, forced: 0, teamPreview: 0, rejected: 0, rejectedInvalid: 0,
	gamesFinished: 0, turnsFinished: 0, decisionsFinished: 0, forcedFinished: 0,
	ties: 0, turnLimitTies: 0, maxDamageWins: 0, hangs: 0, crashes: 0,
};
const snapshots = [];
const perfStart = performance.now() + (cfg.startAt - Date.now());
const boundaries = cfg.boundariesMs.map(b => perfStart + b);
let nextB = 0;
let stopped = false;
let onStop = null;
const cpu0 = process.cpuUsage();

function snapshot(tPerf) {
	const mem = process.memoryUsage();
	const cpu = process.cpuUsage(cpu0);
	snapshots.push({
		boundary: nextB, tMs: tPerf - perfStart, ...C,
		rssMB: mem.rss / 1048576, heapUsedMB: mem.heapUsed / 1048576,
		cpuUserS: cpu.user / 1e6, cpuSysS: cpu.system / 1e6,
	});
}
/** Called before every decision. Returns true when the schedule is over. */
function tick() {
	if (stopped) return true;
	const t = performance.now();
	while (nextB < boundaries.length && t >= boundaries[nextB]) {
		snapshot(t);
		nextB++;
	}
	if (nextB >= boundaries.length) {
		stopped = true;
		if (onStop) onStop();
		return true;
	}
	return false;
}

// ------------------------------------------------------------------ option counting (forced share)
// A decision is "forced" when the side has exactly one legal joint choice. Per active slot:
// pass (fainted/commanding) = 1; else sum over usable moves of their target choices
// (x2 for each when Mega Evolution is offered) plus one per possible switch-in when not trapped.
// Joint options = product over slots. Team preview is never forced.
function countOptions(req, battle, sideIdx) {
	if (req.teamPreview) return 2;
	const pokemon = req.side.pokemon;
	const bench = pokemon.filter((p, j) => j >= (req.active ? req.active.length : req.forceSwitch.length) &&
		!p.condition.endsWith(' fnt')).length;
	if (req.forceSwitch) {
		const n = req.forceSwitch.filter(Boolean).length;
		if (!n || !bench) return 1;
		const k = Math.min(n, bench);
		let perm = 1;
		for (let j = 0; j < k; j++) perm *= bench - j;
		let comb = 1;
		for (let j = 0; j < k; j++) comb = comb * (n - j) / (j + 1);
		return perm * comb;
	}
	const foe = battle.sides[1 - sideIdx];
	const foesAlive = foe.active.filter(p => p && !p.fainted).length;
	let total = 1;
	req.active.forEach((a, i) => {
		if (pokemon[i].condition.endsWith(' fnt') || pokemon[i].commanding) return;
		const allyAlive = req.active.length > 1 && pokemon[i ^ 1] && !pokemon[i ^ 1].condition.endsWith(' fnt') ? 1 : 0;
		let moveOpts = 0;
		for (const m of a.moves) {
			if (m.disabled) continue;
			if (!m.target) { moveOpts += 1; continue; } // locked move: no target choice
			switch (m.target) {
			case 'normal': case 'any': moveOpts += Math.max(1, foesAlive + allyAlive); break;
			case 'adjacentFoe': moveOpts += Math.max(1, foesAlive); break;
			case 'adjacentAllyOrSelf': moveOpts += 1 + allyAlive; break;
			default: moveOpts += 1;
			}
		}
		if (a.canMegaEvo) moveOpts *= 2;
		const sw = a.trapped ? 0 : bench;
		total *= Math.max(1, moveOpts + sw);
	});
	return total;
}

// ------------------------------------------------------------------ deciders (shared by both modes)
// 0.1's "trueLegal" patch, copy-on-write so Showdown's own activeRequest object is never mutated.
function applyTrueLegality(req, battle, sideIdx) {
	if (!req.active) return req;
	const side = battle.sides[sideIdx];
	let out = req;
	req.active.forEach((a, i) => {
		const pokemon = side.active[i];
		if (!pokemon) return;
		let na = null;
		if (pokemon.trapped && !a.trapped) {
			na = {...a, trapped: true};
			delete na.maybeTrapped;
		}
		if (a.moves && !a.maxMoves) {
			const truly = a.moves.map(m => {
				if (m.disabled) return true;
				const slot = pokemon.moveSlots.find(ms => ms.id === m.id);
				return !!(slot && slot.disabled);
			});
			const newly = truly.some((d, j) => d && !a.moves[j].disabled);
			if (newly && truly.some(d => !d)) {
				na = na || {...a};
				na.moves = a.moves.map((m, j) => (truly[j] && !m.disabled ? {...m, disabled: true} : m));
			}
		}
		if (na) {
			if (out === req) out = {...req, active: req.active.slice()};
			out.active[i] = na;
		}
	});
	return out;
}

class CapturingRandomAI extends RandomPlayerAI {
	choose(choice) { this.captured = choice; }
	chooseTeamPreview(team) {
		const order = team.map((_, i) => i + 1);
		this.prng.shuffle(order);
		return `team ${order.join(',')}`;
	}
}

class RandomDecider {
	constructor(seed) {
		this.ai = new CapturingRandomAI(null, {move: 0.8, mega: 0.5, seed});
		this.prng = this.ai.prng;
	}
	decide(req, battle, sideIdx) {
		req = applyTrueLegality(req, battle, sideIdx);
		this.ai.captured = null;
		this.ai.receiveRequest(req);
		return this.ai.captured;
	}
}

class MaxDamageDecider extends RandomDecider {
	decide(req, battle, sideIdx) {
		if (!req.active) return super.decide(req, battle, sideIdx); // team preview, forced switch
		req = applyTrueLegality(req, battle, sideIdx);
		const dex = battle.dex;
		const side = battle.sides[sideIdx];
		const foes = battle.sides[1 - sideIdx].active;
		const pokemon = req.side.pokemon;
		let megaUsed = false;
		const choices = req.active.map((a, i) => {
			if (pokemon[i].condition.endsWith(' fnt') || pokemon[i].commanding) return 'pass';
			const user = side.active[i];
			const hasAlly = req.active.length > 1 && pokemon[i ^ 1] && !pokemon[i ^ 1].condition.endsWith(' fnt');
			let best = null;
			let fallback = null;
			a.moves.forEach((m, j) => {
				if (m.disabled) return;
				let choice = `move ${j + 1}`;
				if (!m.target) { // locked move (no target choice)
					if (!best) best = {score: 1, choice};
					return;
				}
				const move = dex.moves.get(m.id);
				let score = 0;
				if (['normal', 'any', 'adjacentFoe'].includes(m.target)) {
					let bestK = -1;
					foes.forEach((f, k) => {
						const s = dmgScore(dex, user, move, f);
						if (s > score) { score = s; bestK = k; }
					});
					if (bestK >= 0) choice += ` ${bestK + 1}`;
				} else if (m.target === 'allAdjacentFoes' || m.target === 'allAdjacent') {
					score = 0.75 * foes.reduce((acc, f) => acc + dmgScore(dex, user, move, f), 0);
				} else if (m.target === 'randomNormal') {
					score = foes.reduce((acc, f) => acc + dmgScore(dex, user, move, f), 0) / 2;
				}
				if (score > 0 && (!best || score > best.score)) best = {score, choice};
				if (!fallback) {
					let c = `move ${j + 1}`;
					if (['normal', 'any', 'adjacentFoe'].includes(m.target)) c += foes[0] && !foes[0].fainted ? ' 1' : ' 2';
					else if (m.target === 'adjacentAlly') { if (!hasAlly) return; c += ` -${(i ^ 1) + 1}`; }
					else if (m.target === 'adjacentAllyOrSelf') c += ` -${i + 1}`;
					fallback = c;
				}
			});
			let c = best ? best.choice : fallback;
			if (!c) c = 'move 1';
			if (a.canMegaEvo && !megaUsed) { c += ' mega'; megaUsed = true; }
			return c;
		});
		return choices.join(', ');
	}
}

function dmgScore(dex, user, move, target) {
	if (!target || target.fainted || move.category === 'Status') return 0;
	let bp = move.basePower || 60; // variable-power moves: a flat guess
	if (move.ohko) bp = 30;
	const types = target.addedType ? [...target.types, target.addedType] : target.types;
	if (!dex.getImmunity(move.type, types)) return 0;
	const eff = 2 ** dex.getEffectiveness(move.type, types);
	const stab = (user.types.includes(move.type) || user.addedType === move.type) ? 1.5 : 1;
	const phys = move.category === 'Physical';
	const atk = user.storedStats[phys ? 'atk' : 'spa'];
	const def = target.storedStats[phys ? 'def' : 'spd'];
	const hits = Array.isArray(move.multihit) ? (move.multihit[0] + move.multihit[1]) / 2 : (move.multihit || 1);
	return bp * eff * stab * hits * atk / Math.max(1, def);
}

// ------------------------------------------------------------------ per-game bookkeeping
const games = [];
function newGameSpec(master, teams, index) {
	const a = master.random(teams.length);
	let b = master.random(teams.length - 1);
	if (b >= a) b++;
	const spec = {
		index, battleSeed: seedFrom(master), botSeeds: [seedFrom(master), seedFrom(master)],
		teamIdx: [a, b], maxDamageSide: cfg.matchup === 'maxdamage' ? index % 2 : -1,
	};
	return spec;
}
function makeDeciders(spec) {
	return [0, 1].map(s => (s === spec.maxDamageSide ? new MaxDamageDecider(spec.botSeeds[s]) : new RandomDecider(spec.botSeeds[s])));
}
function recordDecision(g, req, battle, sideIdx) {
	const forced = countOptions(req, battle, sideIdx) === 1;
	g.decisions++;
	C.decisions++;
	if (forced) { g.forced++; C.forced++; }
	if (req.teamPreview) C.teamPreview++;
}
function finishGame(g, battle) {
	const tie = battle.ended && !battle.winner;
	C.gamesFinished++;
	C.turnsFinished += battle.turn;
	C.decisionsFinished += g.decisions;
	C.forcedFinished += g.forced;
	if (tie) C.ties++;
	if (tie && battle.turn >= 1000) C.turnLimitTies++;
	let winnerSide = -1;
	if (battle.winner) winnerSide = battle.sides.findIndex(s => s.name === battle.winner);
	if (g.spec.maxDamageSide >= 0 && winnerSide === g.spec.maxDamageSide) C.maxDamageWins++;
	games.push({...g.spec, turns: battle.turn, winnerSide, tie, decisions: g.decisions, forced: g.forced});
}

// ------------------------------------------------------------------ direct mode
function playDirect(spec, teams) {
	const deciders = makeDeciders(spec);
	const g = {spec, decisions: 0, forced: 0};
	const battle = new Battle({formatid: cfg.formatid, seed: spec.battleSeed, send: () => {}});
	battle.setPlayer('p1', {name: 'Bot 1', team: teams[spec.teamIdx[0]]});
	battle.setPlayer('p2', {name: 'Bot 2', team: teams[spec.teamIdx[1]]});
	let consecutiveRejects = 0;
	while (!battle.ended) {
		let acted = false;
		for (let s = 0; s < 2; s++) {
			const side = battle.sides[s];
			const req = side.activeRequest;
			if (!req || req.wait || side.isChoiceDone()) continue;
			if (tick()) return 'stopped';
			const choice = deciders[s].decide(req, battle, s);
			recordDecision(g, req, battle, s);
			if (!battle.choose(side.id, choice)) {
				C.rejected++;
				if (!/^\[Unavailable/.test(side.choice.error || '') && !side.activeRequest?.update) C.rejectedInvalid++;
				if (++consecutiveRejects > 5) { C.crashes++; return 'crash'; }
			} else {
				consecutiveRejects = 0;
			}
			acted = true;
			break;
		}
		if (!acted) { C.crashes++; return 'crash'; } // no side has a pending request: stalled
		if (g.decisions > MAX_DECISIONS_PER_GAME) { C.hangs++; return 'hang'; }
	}
	finishGame(g, battle);
	return 'done';
}

// ------------------------------------------------------------------ stream mode
class StreamBot extends BattleStreams.BattlePlayer {
	constructor(stream, decider, sideIdx, g, getBattle, fail) {
		super(stream);
		this.decider = decider;
		this.sideIdx = sideIdx;
		this.g = g;
		this.getBattle = getBattle;
		this.fail = fail;
	}
	receiveRequest(req) {
		if (req.wait) return;
		if (tick()) return;
		const battle = this.getBattle();
		const choice = this.decider.decide(req, battle, this.sideIdx);
		recordDecision(this.g, req, battle, this.sideIdx);
		if (this.g.decisions > MAX_DECISIONS_PER_GAME) { this.fail('hang'); return; }
		this.choose(choice);
	}
	receiveError(err) {
		C.rejected++;
		if (err.message.startsWith('[Unavailable choice]')) return; // a corrected request follows
		C.rejectedInvalid++;
		this.fail('crash');
	}
}

function playStream(spec, teams) {
	return new Promise(resolve => {
		let settled = false;
		const done = r => { if (!settled) { settled = true; resolve(r); } };
		const deciders = makeDeciders(spec);
		const g = {spec, decisions: 0, forced: 0};
		const bs = new BattleStreams.BattleStream();
		const streams = BattleStreams.getPlayerStreams(bs);
		const getBattle = () => bs.battle;
		const fail = why => { if (why === 'hang') C.hangs++; else C.crashes++; done(why); };
		const p1 = new StreamBot(streams.p1, deciders[0], 0, g, getBattle, fail);
		const p2 = new StreamBot(streams.p2, deciders[1], 1, g, getBattle, fail);
		p1.start().catch(() => fail('crash'));
		p2.start().catch(() => fail('crash'));
		onStop = () => done('stopped');
		void streams.omniscient.write(
			`>start ${JSON.stringify({formatid: cfg.formatid, seed: spec.battleSeed})}\n` +
			`>player p1 ${JSON.stringify({name: 'Bot 1', team: teams[spec.teamIdx[0]]})}\n` +
			`>player p2 ${JSON.stringify({name: 'Bot 2', team: teams[spec.teamIdx[1]]})}`);
		(async () => {
			try {
				for await (const chunk of streams.omniscient) void chunk; // drain; bots read their own streams
			} catch (e) {
				fail('crash');
				return;
			}
			if (bs.battle && bs.battle.ended) { finishGame(g, bs.battle); done('done'); } else fail('crash');
		})();
	});
}

// ------------------------------------------------------------------ main
(async () => {
	const teams = JSON.parse(fs.readFileSync(cfg.teamsFile, 'utf8')).teams;
	const master = new PRNG(cfg.seed);
	// wait for the common start time (all workers start together)
	while (performance.now() < perfStart) {
		await new Promise(r => setTimeout(r, Math.min(50, Math.max(1, perfStart - performance.now()))));
	}
	let index = 0;
	while (!stopped) {
		const spec = newGameSpec(master, teams, index++);
		if (cfg.mode === 'direct') playDirect(spec, teams);
		else await playStream(spec, teams);
	}
	if (cfg.gamesFile) fs.writeFileSync(cfg.gamesFile, games.map(x => JSON.stringify(x)).join('\n') + '\n');
	process.stdout.write(JSON.stringify({worker: cfg.worker, pid: process.pid, mode: cfg.mode, matchup: cfg.matchup, snapshots}) + '\n');
	process.exit(0);
})().catch(e => {
	process.stderr.write(String(e && e.stack || e) + '\n');
	process.exit(3);
});
