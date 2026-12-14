'use strict';
// Check 1.4a: games are replayable [A14] in this process and across a process restart.
//
// run({games, seed, dir?, withRefusals = 0}) -> {games, identical, identicalAfterRestart, outcomesMatch,
//                              outcomesMatchAfterRestart, gamesWithRefusals, refusals, examples, seed, seconds}
//   Plays `games` random-vs-random games, then (if withRefusals > 0) keeps playing and adds that many more
//   games, each one containing at least one refused choice (refusals are rare in random play, about one
//   game in 250), so refused choices are certainly among the replayed ones. Keeps each game's record (seed, validated teams, every choice string
//   with its outcome, refused ones included) and its protocol log (Showdown's log without |t:| lines).
//   identical            replay(record) in this process gives the same log and the same result
//   outcomesMatch        every re-sent choice got its recorded outcome again (accepted / unavailable / invalid)
//   identicalAfterRestart, outcomesMatchAfterRestart: the same, done by a NEW Node process that reads the
//                        records from a file (engine/src/replay.js's replay()); logs are compared by SHA-256
//   The records file is written in `dir` (default: a fresh folder under runs/phase-1/) and deleted after.
// CLI: node engine/src/harness/replays.js --games 200 --seed 1 [--withRefusals 10]
//      (internal) node engine/src/harness/replays.js --child <records.jsonl>: prints one JSON line per record

const crypto = require('crypto');
const fs = require('fs');
const path = require('path');
const {execFileSync} = require('child_process');
const {Game} = require('../game');
const {TeamSource} = require('../teams');
const {RandomBot} = require('../bots/random');
const {decide} = require('../decide');
const {replay} = require('../replay');
const {Rng} = require('../rng');
const {main} = require('./cli');

const ROOT = path.resolve(__dirname, '../../..');
const hashLog = log => crypto.createHash('sha256').update(log.join('\n')).digest('hex');
const resultKey = r => JSON.stringify(r);

function playGame(gameId, rng, src) {
	const g = new Game({gameId, seed: rng.u32(), teams: {p1: src.next(), p2: src.next()}});
	const bots = {p1: new RandomBot({seed: rng.u32()}), p2: new RandomBot({seed: rng.u32()})};
	while (!g.ended) {
		for (const side of g.waiting()) {
			decide(g, side, bots[side]);
			if (g.ended) break;
		}
	}
	return g;
}

function run({games, seed, dir, withRefusals = 0} = {}) {
	if (!(Number.isInteger(games) && games >= 1)) throw new Error(`replays: bad games ${games}`);
	if (!Number.isFinite(seed)) throw new Error('replays: a numeric seed is required');
	const t0 = Date.now();
	const rng = new Rng(seed);
	const src = new TeamSource({seed: rng.u32()});
	const out = {games: 0, identical: 0, identicalAfterRestart: 0, outcomesMatch: 0, outcomesMatchAfterRestart: 0,
		gamesWithRefusals: 0, refusals: 0, examples: [], seed};
	const example = e => { if (out.examples.length < 10) out.examples.push(e); };
	const records = [];
	const truth = new Map();
	let added = 0;
	for (let i = 0; i < games || added < withRefusals; i++) {
		const g = playGame(`rp${i}`, rng, src);
		const rec = g.record();
		if (i >= games) {
			if (!rec.choices.some(c => c.outcome !== 'accepted')) continue;
			added++;
		}
		const log = g.protocolLog();
		const refused = rec.choices.filter(c => c.outcome !== 'accepted').length;
		out.refusals += refused;
		if (refused) out.gamesWithRefusals++;
		truth.set(rec.gameId, {hash: hashLog(log), result: resultKey(rec.result)});
		records.push(rec);
		out.games++;
		const r = replay(JSON.parse(JSON.stringify(rec)));
		if (r.outcomesMatch) out.outcomesMatch++;
		else example({game: rec.gameId, where: 'in-process', mismatches: r.mismatches.slice(0, 3)});
		if (JSON.stringify(r.log) === JSON.stringify(log) && resultKey(r.result) === resultKey(rec.result)) out.identical++;
		else example({game: rec.gameId, where: 'in-process', problem: 'log or result differs'});
	}

	const base = dir || path.join(ROOT, 'runs', 'phase-1');
	fs.mkdirSync(base, {recursive: true});
	const tmp = fs.mkdtempSync(path.join(base, 'replays-'));
	try {
		const file = path.join(tmp, 'records.jsonl');
		fs.writeFileSync(file, records.map(r => JSON.stringify(r)).join('\n') + '\n');
		const text = execFileSync(process.execPath, [__filename, '--child', file],
			{encoding: 'utf8', maxBuffer: 1 << 30});
		const seen = new Set();
		for (const line of text.split('\n')) {
			if (!line.trim()) continue;
			const c = JSON.parse(line);
			const t = truth.get(c.gameId);
			if (!t || seen.has(c.gameId)) continue;
			seen.add(c.gameId);
			if (c.outcomesMatch) out.outcomesMatchAfterRestart++;
			else example({game: c.gameId, where: 'after restart', mismatches: c.mismatches});
			if (c.hash === t.hash && c.result === t.result) out.identicalAfterRestart++;
			else example({game: c.gameId, where: 'after restart', problem: 'log or result differs'});
		}
	} finally {
		fs.rmSync(tmp, {recursive: true, force: true});
	}
	out.seconds = (Date.now() - t0) / 1000;
	return out;
}

/** The fresh process: replays every record in the file and prints {gameId, hash, result, outcomesMatch}. */
function child(file) {
	const lines = fs.readFileSync(file, 'utf8').split('\n').filter(l => l.trim());
	const chunks = [];
	for (const line of lines) {
		const rec = JSON.parse(line);
		const r = replay(rec);
		chunks.push(JSON.stringify({gameId: rec.gameId, hash: hashLog(r.log), result: resultKey(r.result),
			outcomesMatch: r.outcomesMatch, mismatches: r.mismatches.slice(0, 3)}));
	}
	process.stdout.write(chunks.join('\n') + '\n');
}

module.exports = {run};

if (require.main === module) {
	if (process.argv[2] === '--child') child(process.argv[3]);
	else {
		main(a => run({games: a.games || 200, seed: a.seed === undefined ? 1 : a.seed, dir: a.dir,
			withRefusals: a.withRefusals || 0}));
	}
}
