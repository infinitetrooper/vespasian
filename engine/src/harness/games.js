'use strict';
// Game runs in team-swapped pairs across worker processes: checks 1.1a and 1.1c (random vs random),
// 1.6d, 1.6e, 1.6f (sanity results and their two halves) and 1.8b (draw and cap rate).
//
// run(opts) -> summary          (synchronous: runs the coordinator in a child process and waits for it)
// runAsync(opts) -> Promise<summary>
//   opts: {matchup: 'random-random' | 'maxdamage-random', pairs, seed, workers = 8, watchdogMs = 60000,
//          records?: path of a JSON-lines file to write every game's replay record to,
//          spreadsModule?: path of a module exporting the max-damage bot's spread provider
//                          (a function, or an object with a `spreads` function; default: the bot's own fallback),
//          plant?: 'hang' | 'crash' | 'exit' (watchdog / crash self-test: the first game hangs, throws, or
//                  kills its worker process)}
//   summary: {matchup, games, finished, crashes, hangs, invalid, unavailable, formatChecked, formatIds,
//             wins: {A, B}, winsBySeat: {p1, p2} (information: any seat advantage), draws, ties, turncaps, drawRate, capRate, summary (pairs.summarize: rateA,
//             firstHalf, secondHalf, halfDiff, ...), turns: {mean, max}, decisions, botStats: {A, B},
//             workers, workerRestarts, seed, examples, seconds}
//
// Side A is the first-named player (the max-damage bot in 'maxdamage-random'). The schedule is
// pairs.pairSchedule(pairs): each pair draws two teams from the Phase 1 team source; A plays team 0 in the
// pair's first game and team 1 in its second; A keeps its seat within a pair and seats alternate between
// pairs (decisions.md, "Team-swapped pairs"). Every seed (teams, battle, bots) is drawn from `seed`.
// Each game runs in one of `workers` Node processes (8 in the formal runs, the frozen worker count), one
// game at a time per process. Per-game watchdog (decisions.md, "Watchdog and seeds"): a game with no result
// after `watchdogMs` of wall time is a hang; its process is killed and replaced. A game that throws, or
// whose process dies, is a crash. Crashed and hung games are not replaced (the checks need 0 of each).
//   finished       games that ended with a win or a draw (an engine tie or the 150-turn cap) [C2]
//   formatChecked  games whose worker read the format id back from the battle object and found
//                  gen9championsvgc2026regmd (1.1c)
//   invalid / unavailable  choices Showdown refused as invalid (must be 0) / unavailable (handled) [C1]
//   drawRate = draws / finished, capRate = turncaps / finished (1.8b)
// CLI: node engine/src/harness/games.js --matchup random-random --pairs 5000 --seed 1 [--workers 8]
//      [--records runs/phase-1/records.jsonl] [--spreadsModule path] [--watchdogMs 60000] [--plant hang]

const fs = require('fs');
const path = require('path');
const {fork, spawnSync} = require('child_process');
const {pairSchedule, summarize} = require('../pairs');
const {Rng} = require('../rng');
const {main} = require('./cli');

const MATCHUPS = {
	'random-random': {A: 'random', B: 'random'},
	'maxdamage-random': {A: 'maxdamage', B: 'random'},
};
const PLANTS = ['hang', 'crash', 'exit'];

function checkOpts(o) {
	if (!MATCHUPS[o.matchup]) throw new Error(`games: unknown matchup ${o.matchup}`);
	if (!(Number.isInteger(o.pairs) && o.pairs >= 1)) throw new Error(`games: bad pairs ${o.pairs}`);
	if (!Number.isFinite(o.seed)) throw new Error('games: a numeric seed is required');
	if (!(Number.isInteger(o.workers) && o.workers >= 1)) throw new Error(`games: bad workers ${o.workers}`);
	if (o.plant && !PLANTS.includes(o.plant)) throw new Error(`games: unknown plant ${o.plant}`);
}

/** The jobs, in schedule order, with every seed drawn from the run seed. */
function jobs({matchup, pairs, seed, plant}) {
	const rng = new Rng(seed);
	const teamSeeds = [];
	return pairSchedule(pairs).map((s, index) => {
		if (s.half === 0) teamSeeds[s.pair] = rng.u32();
		return {index, gameId: `${matchup}.${s.pair}.${s.half}`, pair: s.pair, half: s.half, teamOf: s.teamOf,
			seatOf: s.seatOf, teamSeed: teamSeeds[s.pair], battleSeed: rng.u32(),
			botSeeds: {A: rng.u32(), B: rng.u32()}, bots: MATCHUPS[matchup],
			plant: plant && index === 0 ? plant : null};
	});
}

// ------------------------------------------------------------------------------------------- worker side

function workerMain() {
	const {Game} = require('../game');
	const {TeamSource} = require('../teams');
	const {RandomBot} = require('../bots/random');
	const {MaxDamageBot} = require('../bots/maxdamage');
	const {decide} = require('../decide');
	const {FORMAT_ID} = require('../config');
	let spreads;
	const teamCache = new Map();
	const teamsFor = s => {
		if (!teamCache.has(s)) {
			if (teamCache.size > 64) teamCache.delete(teamCache.keys().next().value);
			const src = new TeamSource({seed: s});
			teamCache.set(s, [src.next(), src.next()]);
		}
		return teamCache.get(s);
	};
	const makeBot = (type, seed) => (type === 'maxdamage' ? new MaxDamageBot({seed, spreads}) : new RandomBot({seed}));

	process.on('message', msg => {
		if (msg.type === 'init') {
			if (msg.spreadsModule) {
				const m = require(path.resolve(msg.spreadsModule));
				spreads = typeof m === 'function' ? m : m.spreads;
				if (typeof spreads !== 'function') throw new Error(`${msg.spreadsModule} exports no spreads function`);
			}
			return;
		}
		if (msg.type !== 'job') return;
		const job = msg.job;
		try {
			if (job.plant === 'hang') for (;;) { /* planted hang: the watchdog must catch this */ }
			if (job.plant === 'exit') process.exit(3);
			if (job.plant === 'crash') throw new Error('planted crash');
			const teams = teamsFor(job.teamSeed);
			const seatTeams = {};
			seatTeams[job.seatOf.A] = teams[job.teamOf.A];
			seatTeams[job.seatOf.B] = teams[job.teamOf.B];
			const g = new Game({gameId: job.gameId, seed: job.battleSeed, teams: {p1: seatTeams.p1, p2: seatTeams.p2}});
			const formatid = g.battle.format.id; // read back from the battle object in this worker (1.1c)
			const bots = {};
			bots[job.seatOf.A] = makeBot(job.bots.A, job.botSeeds.A);
			bots[job.seatOf.B] = makeBot(job.bots.B, job.botSeeds.B);
			let decisions = 0;
			while (!g.ended) {
				const waiting = g.waiting();
				if (!waiting.length) throw new Error(`${job.gameId}: nobody to move and the game has not ended`);
				for (const side of waiting) {
					decide(g, side, bots[side]);
					decisions++;
					if (g.ended) break;
				}
			}
			const botStats = {};
			for (const who of ['A', 'B']) {
				const b = bots[job.seatOf[who]];
				if (b.stats) botStats[who] = b.stats;
			}
			process.send({type: 'result', index: job.index, ok: true, formatid, formatOk: formatid === FORMAT_ID && g.formatid === FORMAT_ID,
				result: g.result, refusals: g.refusals, decisions, botStats, record: msg.wantRecord ? g.record() : null});
		} catch (e) {
			process.send({type: 'result', index: job.index, ok: false, error: String(e && e.stack || e).slice(0, 2000)});
		}
	});
}

// -------------------------------------------------------------------------------------- coordinator side

function runAsync(opts) {
	const o = {workers: 8, watchdogMs: 60000, ...opts};
	checkOpts(o);
	const t0 = Date.now();
	const all = jobs(o);
	const out = {matchup: o.matchup, games: all.length, finished: 0, crashes: 0, hangs: 0, invalid: 0, unavailable: 0,
		formatChecked: 0, formatIds: {}, wins: {A: 0, B: 0}, winsBySeat: {p1: 0, p2: 0}, draws: 0, ties: 0, turncaps: 0, drawRate: null,
		capRate: null, summary: null, turns: {mean: null, max: null}, decisions: 0, botStats: {A: {}, B: {}},
		workers: o.workers, workerRestarts: 0, watchdogMs: o.watchdogMs, seed: o.seed, plant: o.plant || null,
		examples: []};
	const example = e => { if (out.examples.length < 10) out.examples.push(e); };
	const results = [];
	let turnsSum = 0;
	const recordsFd = o.records ? fs.openSync(o.records, 'a') : null;

	return new Promise((resolve, reject) => {
		let next = 0, done = 0, closing = false;
		const slots = [];

		const finishJob = () => {
			done++;
			if (done === all.length) finishRun();
			else for (const s of slots) if (!s.job && s.proc) feed(s);
		};

		const finishRun = () => {
			closing = true;
			for (const s of slots) {
				clearTimeout(s.timer);
				if (s.proc) s.proc.kill('SIGKILL');
			}
			if (recordsFd !== null) fs.closeSync(recordsFd);
			out.summary = summarize(results);
			out.drawRate = out.finished ? out.draws / out.finished : null;
			out.capRate = out.finished ? out.turncaps / out.finished : null;
			out.turns.mean = out.finished ? turnsSum / out.finished : null;
			out.seconds = (Date.now() - t0) / 1000;
			resolve(out);
		};

		const fail = (s, kind, detail) => {
			const job = s.job;
			s.job = null;
			clearTimeout(s.timer);
			if (kind === 'hang') out.hangs++;
			else out.crashes++;
			example({game: job.gameId, kind, detail});
			finishJob();
		};

		const spawn = s => {
			const proc = fork(__filename, ['--worker'], {stdio: ['ignore', 'ignore', 'pipe', 'ipc']});
			s.proc = proc;
			s.stderr = '';
			proc.stderr.on('data', d => { s.stderr = (s.stderr + d).slice(-2000); });
			proc.on('message', m => onMessage(s, proc, m));
			proc.on('exit', (code, signal) => {
				if (s.proc !== proc || closing) return;
				s.proc = null;
				if (s.job) fail(s, 'crash', `worker exited (code ${code}, signal ${signal}) ${s.stderr}`.trim());
				if (!closing && done < all.length) {
					out.workerRestarts++;
					spawn(s);
					feed(s);
				}
			});
			proc.send({type: 'init', spreadsModule: o.spreadsModule || null});
		};

		const feed = s => {
			if (s.job || !s.proc || next >= all.length) return;
			const job = all[next++];
			s.job = job;
			s.timer = setTimeout(() => {
				if (s.job !== job) return;
				const proc = s.proc;
				s.proc = null; // its exit is not a crash: the game is counted as a hang
				fail(s, 'hang', `no result after ${o.watchdogMs} ms`);
				if (proc) proc.kill('SIGKILL');
				if (!closing && done < all.length) {
					out.workerRestarts++;
					spawn(s);
					feed(s);
				}
			}, o.watchdogMs);
			s.proc.send({type: 'job', job, wantRecord: recordsFd !== null});
		};

		const onMessage = (s, proc, m) => {
			if (m.type !== 'result' || s.proc !== proc || !s.job || s.job.index !== m.index) return;
			const job = s.job;
			clearTimeout(s.timer);
			if (!m.ok) {
				fail(s, 'crash', m.error);
				return;
			}
			s.job = null;
			const r = m.result;
			out.formatIds[m.formatid] = (out.formatIds[m.formatid] || 0) + 1;
			if (m.formatOk) out.formatChecked++;
			out.invalid += m.refusals.invalid;
			out.unavailable += m.refusals.unavailable;
			out.decisions += m.decisions;
			if (m.refusals.invalid) example({game: job.gameId, kind: 'invalid', count: m.refusals.invalid});
			if (r && (r.reason === 'win' || r.reason === 'tie' || r.reason === 'turncap')) {
				out.finished++;
				turnsSum += r.turns;
				out.turns.max = Math.max(out.turns.max || 0, r.turns);
				if (r.draw) {
					out.draws++;
					if (r.reason === 'turncap') out.turncaps++;
					else out.ties++;
				} else {
					out.winsBySeat[r.winner]++;
					if (r.winner === job.seatOf.A) out.wins.A++;
					else out.wins.B++;
				}
				results.push({pair: job.pair, half: job.half, scoreA: r.score[job.seatOf.A]});
			} else {
				example({game: job.gameId, kind: 'unfinished', result: r});
			}
			for (const who of ['A', 'B']) {
				for (const [k, v] of Object.entries(m.botStats[who] || {})) {
					if (typeof v === 'number') out.botStats[who][k] = (out.botStats[who][k] || 0) + v;
				}
			}
			if (recordsFd !== null && m.record) fs.writeSync(recordsFd, JSON.stringify(m.record) + '\n');
			finishJob();
		};

		try {
			for (let i = 0; i < Math.min(o.workers, all.length); i++) {
				const s = {proc: null, job: null, timer: null, stderr: ''};
				slots.push(s);
				spawn(s);
			}
			for (const s of slots) feed(s);
		} catch (e) {
			reject(e);
		}
	});
}

/** Synchronous form (used by the fast tests): runs the coordinator in a child process. */
function run(opts) {
	checkOpts({workers: 8, ...opts});
	const r = spawnSync(process.execPath, [__filename, '--json', JSON.stringify(opts)],
		{encoding: 'utf8', maxBuffer: 1 << 28});
	if (r.status !== 0) throw new Error(`games harness failed (status ${r.status}): ${(r.stderr || '').slice(-2000)}`);
	const lines = r.stdout.trim().split('\n');
	return JSON.parse(lines[lines.length - 1]);
}

module.exports = {run, runAsync, jobs, MATCHUPS};

if (require.main === module) {
	const argv = process.argv.slice(2);
	if (argv[0] === '--worker') {
		workerMain();
	} else if (argv[0] === '--json') {
		runAsync(JSON.parse(argv[1])).then(r => process.stdout.write(`${JSON.stringify(r)}\n`), e => {
			process.stderr.write(`${e && e.stack || e}\n`);
			process.exitCode = 1;
		});
	} else {
		main(a => runAsync({matchup: a.matchup || 'random-random', pairs: a.pairs || 500,
			seed: a.seed === undefined ? 1 : a.seed, workers: a.workers || 8, watchdogMs: a.watchdogMs || 60000,
			records: a.records, spreadsModule: a.spreadsModule, plant: a.plant}));
	}
}
