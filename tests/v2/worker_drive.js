'use strict';
// Plays the Python end of the bridge for one real game worker (engine/src/worker.js, match mode), so that a test can see
// every frame. Used by engine/test/v2_worker_profiles.test.js and by the command below.
//
//   await drive({config, games, inFlight = 1, answer, onFrame, restMs}) -> {hello, frames, ends, stats, stderr, code}
//     config    added to the worker's own configuration (facts, encoder, profiles, defaultProfile, ...)
//     games     the game frames without `t`, or a generator of them; `inFlight` of them run at a time
//     answer    (decide frame) -> index; default: drawn from the frame's game, side and round
//     onFrame   (frame) => void; without it every frame but the stats is kept in `frames`
//   exit code 4 (the worker refused to start) and any other early end: `code` and `stderr` say why
//   seededGames({count, seed, players, rules, purpose}) -> game frames with teams of the version 1 generator
//   frameHash(frames) -> sha256 over every frame in order: its JSON head and its block
//
// The frames without profiles, recorded before package W8 changed the worker (tests/v2/fixtures/w8-frames.json):
//   node tests/v2/worker_drive.js --record        writes the file (only for a wanted change of the frames)

const crypto = require('node:crypto');
const fs = require('node:fs');
const net = require('node:net');
const path = require('node:path');
const {spawn} = require('node:child_process');
const {FrameDecoder, encode} = require('../../engine/src/protocol');

const WORKER = path.resolve(__dirname, '../../engine/src/worker.js');
const FIXTURE = path.join(__dirname, 'fixtures/w8-frames.json');
const NEVER = 2000000000;

const number = text => crypto.createHash('sha256').update(text).digest().readUInt32BE(0);
const drawn = m => number(`${m.g}|${m.s}|${m.rq}|${m.q}`) % (m.n === undefined ? m.actions.length : m.n);

function drive({config = {}, games, inFlight = 1, answer = drawn, onFrame = null, statsEveryMs = NEVER, env = {}}) {
	return new Promise((resolve, reject) => {
		const out = {hello: null, frames: [], ends: [], stats: null, stderr: '', code: null};
		const next = games[Symbol.iterator]();
		let child = null, open = 0, dry = false;
		const server = net.createServer(sock => {
			sock.setNoDelay(true);
			sock.on('error', () => {});
			const dec = new FrameDecoder();
			const fill = () => {
				while (!dry && open < inFlight) {
					const {value, done} = next.next();
					if (done) dry = true;
					else {
						open++;
						sock.write(encode({t: 'game', ...value}));
					}
				}
				if (dry && open === 0) sock.write(encode({t: 'stop'}));
			};
			sock.on('data', chunk => {
				try {
					for (const m of dec.push(chunk)) {
						if (m.t === 'stats') out.stats = m;
						if (m.t === 'hello') out.hello = m;
						if (onFrame) onFrame(m);
						else if (m.t !== 'stats' && m.t !== 'hello' && m.t !== 'ready') out.frames.push(m);
						if (m.t === 'ready') {
							sock.write(encode({t: 'go'}));
							fill();
						} else if (m.t === 'decide') {
							sock.write(encode({t: 'act', w: m.w, g: m.g, s: m.s, q: m.q, a: answer(m)}));
						} else if (m.t === 'end') {
							out.ends.push(m);
							open--;
							fill();
						}
					}
				} catch (e) {
					child.kill();
					reject(e);
				}
			});
		});
		server.on('error', reject);
		server.listen(0, '127.0.0.1', () => {
			const cfg = {mode: 'match', worker: 0, gen: 0, port: server.address().port, seed: 1, games: inFlight, statsEveryMs, ...config};
			child = spawn(process.execPath, [WORKER, JSON.stringify(cfg)], {stdio: ['ignore', 'ignore', 'pipe'], env: {...process.env, VESPASIAN_CALC_VERIFY: '1', ...env}});
			child.stderr.on('data', x => { out.stderr += x; });
			child.on('error', reject);
			child.on('close', code => {
				out.code = code;
				server.close();
				resolve(out);
			});
		});
	});
}

const at = (x, i) => (Array.isArray(x) ? x[i % x.length] : x);

function* seededGames({count, seed, players = {p1: 'py', p2: 'py'}, rules = null, purpose = null, name = 'g'}) {
	const {Teams} = require('pokemon-showdown');
	const {TeamGenerator} = require('../../engine/src/teamgen');
	const gen = new TeamGenerator({seed});
	const team = () => Teams.pack(gen.next().team);
	for (let i = 0; i < count; i++) {
		const m = {g: `${name}${i}`, seed: number(`${seed}|${i}`), teams: {p1: team(), p2: team()}, players: at(players, i),
			botSeeds: {p1: 2 * i, p2: 2 * i + 1}, shuffle: true};
		if (rules) m.rules = at(rules, i);
		if (purpose) m.purpose = at(purpose, i);
		yield m;
	}
}

function frameHash(frames) {
	const h = crypto.createHash('sha256');
	for (const {enc, ...head} of frames) {
		h.update(JSON.stringify(head));
		if (enc) h.update(enc);
	}
	return h.digest('hex');
}

const FACTS = {mode: 'verify', costCounters: false};
const PLAYERS = [{p1: 'py', p2: 'py'}, {p1: 'py', p2: 'maxdamage'}, {p1: 'random', p2: 'py'}, {p1: 'py', p2: 'py'}];
/** The recorded runs: no profiles anywhere. */
const RUNS = {
	encoder: {config: {facts: FACTS, encoder: {rules: 'open', purpose: 'training', echo: false}},
		games: {count: 20, seed: 8001, players: PLAYERS, rules: ['open', 'open', 'closed', 'closed', 'open'], purpose: ['training', 'evaluation']}},
	echo: {config: {facts: FACTS, encoder: {rules: 'closed', purpose: 'evaluation', echo: true}}, games: {count: 6, seed: 8002, rules: ['closed', 'open']}},
	plain: {config: {}, games: {count: 6, seed: 8003, players: PLAYERS}},
};

/** {run: {game: {frames, sha256}}} */
async function recordedRuns() {
	const out = {};
	for (const [name, {config, games}] of Object.entries(RUNS)) {
		const r = await drive({config, games: seededGames(games)});
		if (r.code !== 0) throw new Error(`worker ended with ${r.code}: ${r.stderr}`);
		out[name] = {};
		for (const e of r.ends) {
			const mine = r.frames.filter(m => m.g === e.g);
			out[name][e.g] = {reason: e.reason, frames: mine.length, sha256: frameHash(mine)};
		}
	}
	return out;
}

module.exports = {drive, seededGames, frameHash, recordedRuns, number, FACTS, FIXTURE};

if (require.main === module) {
	recordedRuns().then(r => {
		if (process.argv.includes('--record')) fs.writeFileSync(FIXTURE, `${JSON.stringify(r, null, 1)}\n`);
		else console.log(JSON.stringify(r, null, 1));
	});
}
