'use strict';
// The event shortcut (engine/src/eventshortcut.js) by hand (decisions.md "Showdown event lookup speed work").
//
//   node engine/tools/event_shortcut.js identity --games N --seed S [--from I]
//        N games, each played with the shortcut on and off: the same requests, view lines, options, facts, wire blocks,
//        choice outcomes, protocol log, result and battle RNG at the end. Exit 1 on any difference.
//   node engine/tools/event_shortcut.js check --games N --seed S [--from I]
//        N games in self-check mode: at every event the shortcut's handler list and Showdown's own must be the same.
//   node engine/tools/event_shortcut.js timing --pairs N --decisions D --seed S [--warmup 1000] [--arms off,on]
//        CPU milliseconds of a real worker process (all its threads: facts, encoder, frames) per decision with more than
//        one option: engine/src/worker.js in play mode with 32 games in flight, answered from here with a fixed rule. One
//        worker at a time; a pair plays the same decisions in every arm (checked by a digest of all frames), and every
//        other pair runs the arms in reverse. An arm is off or on, with +semi<MB> for node's --max-semi-space-size
//        (on+semi64). The CPU is read when the worker is idle, after --warmup decisions and after D more.
//
// One JSON line on stdout; a line per arm on stderr.

const path = require('node:path');
const fs = require('node:fs');
const net = require('node:net');
const {execFileSync, spawn} = require('node:child_process');

function args(argv) {
	const out = {_: []};
	for (let i = 0; i < argv.length; i++) {
		if (!argv[i].startsWith('--')) out._.push(argv[i]);
		else if (argv[i + 1] === undefined || argv[i + 1].startsWith('--')) out[argv[i].slice(2)] = true;
		else out[argv[i].slice(2)] = argv[++i];
	}
	return out;
}

const median = xs => {
	const s = [...xs].sort((a, b) => a - b);
	const m = s.length >> 1;
	return s.length % 2 ? s[m] : (s[m - 1] + s[m]) / 2;
};

function identity({games, seed, from}) {
	const {EventGames} = require('../src/harness/event_games');
	const E = new EventGames({seed});
	const diffs = [];
	let decisions = 0, turns = 0;
	for (let i = from; i < from + games; i++) {
		const r = E.compare(i);
		decisions += r.decisions;
		turns += r.turns;
		if (r.diff) diffs.push(r.diff);
	}
	return {games, seed, from, decisions, turns, different_games: diffs.length, first: diffs.slice(0, 5), passed: !diffs.length};
}

function check({games, seed, from}) {
	const {EventGames} = require('../src/harness/event_games');
	const shortcut = require('../src/eventshortcut');
	const E = new EventGames({seed, full: false});
	let decisions = 0, events = 0, fallbacks = 0;
	for (let i = from; i < from + games; i++) {
		decisions += E.play(i, 'check').decisions; // throws at the first event that differs
		events += shortcut.stats().checked;
		fallbacks += shortcut.stats().fallbacks;
	}
	return {games, seed, from, decisions, events, fallbacks, passed: events > 0 && fallbacks === 0};
}

const GAMES_IN_FLIGHT = 32;
const QUIET_MS = 400;

/** CPU seconds a process has used, all threads, user and system. */
function cpuSeconds(pid) {
	if (process.platform === 'linux') {
		const f = fs.readFileSync(`/proc/${pid}/stat`, 'utf8').split(') ')[1].split(' ');
		return (Number(f[11]) + Number(f[12])) / 100; // USER_HZ is 100 on every Linux this runs on
	}
	const t = execFileSync('ps', ['-o', 'cputime=', '-p', String(pid)], {encoding: 'utf8'}).trim(); // [hh:]mm:ss.cc
	return t.split(/[:-]/).reduce((a, x) => a * 60 + Number(x), 0);
}

/** One arm: a worker answers `warmup` + `decisions` decisions; the CPU of the second part. */
function timingArm(arm, {decisions, warmup, seed}) {
	const {encode, FrameDecoder} = require('../src/protocol');
	const m = /^(on|off)(?:\+semi(\d+))?$/.exec(arm);
	if (!m) throw new Error(`unknown arm ${arm}`);
	const production = fs.existsSync(path.resolve(__dirname, '../../calc/manifest.json'));
	return new Promise((resolve, reject) => {
		const digest = require('node:crypto').createHash('sha256');
		let child, sock, seen = 0, mark = warmup, start = null, crashes = 0, done = false;
		const held = []; // past the mark no decision is answered, so the worker falls idle at the same point in every arm
		const answer = d => sock.write(encode({t: 'act', w: d.w, g: d.g, s: d.s, q: d.q, a: (d.q * 7919) % d.n}));
		const whenIdle = (last, still) => {
			if (done) return;
			const cpu = cpuSeconds(child.pid);
			// the worker's own timers (stats every second) cost far less than a clock tick of 10 ms
			if (cpu !== last || still < 3) return void setTimeout(whenIdle, QUIET_MS / 4, cpu, cpu === last ? still + 1 : 0);
			if (start === null) {
				start = {cpu, seen};
				mark = seen + decisions;
				for (const d of held.splice(0)) answer(d);
				return;
			}
			done = true;
			sock.write(encode({t: 'stop'}));
			if (crashes) reject(new Error(`${crashes} games crashed`));
			else resolve({ms: 1000 * (cpu - start.cpu) / (seen - start.seen), digest: digest.digest('hex').slice(0, 16)});
		};
		const server = net.createServer(s => {
			sock = s;
			const dec = new FrameDecoder();
			s.on('error', () => {});
			s.on('data', chunk => {
				for (const d of dec.push(chunk)) {
					if (done) continue;
					if (d.t === 'ready') s.write(encode({t: 'go'}));
					else if (d.t === 'end') crashes += d.reason === 'crash' || d.reason === 'hang';
					if (d.t !== 'decide') continue;
					seen++;
					digest.update(`${d.g} ${d.s} ${d.q} ${d.n}`).update(d.enc);
					if (seen < mark) {
						answer(d);
						continue;
					}
					held.push(d);
					if (seen === mark) whenIdle(null, 0);
				}
			});
		});
		server.listen(0, '127.0.0.1', () => {
			const cfg = {mode: 'play', worker: 0, gen: 0, host: '127.0.0.1', port: server.address().port, seed,
				games: GAMES_IN_FLIGHT, teams: 100, eventShortcut: m[1], facts: {mode: production ? 'production' : 'verify'},
				encoder: {rules: 'open', purpose: 'training'}};
			child = spawn(process.execPath, [...(m[2] ? [`--max-semi-space-size=${m[2]}`] : []),
				path.join(__dirname, '../src/worker.js'), JSON.stringify(cfg)], {stdio: ['ignore', 'ignore', 'inherit']});
			child.on('exit', code => {
				server.close();
				if (!done) reject(new Error(`the ${arm} arm's worker exited (${code})`));
			});
		});
	});
}

async function timing({pairs, decisions, seed, warmup, arms}) {
	const ms = Object.fromEntries(arms.map(a => [a, []]));
	let same = true;
	for (let p = 0; p < pairs; p++) {
		const digests = new Set();
		for (const arm of p % 2 ? [...arms].reverse() : arms) {
			const r = await timingArm(arm, {decisions, warmup, seed: seed + p});
			ms[arm].push(r.ms);
			digests.add(r.digest);
			process.stderr.write(`pair ${p} ${arm}: ${r.ms.toFixed(3)} ms per decision (frames ${r.digest})\n`);
		}
		same &&= digests.size === 1;
	}
	const [base, ...others] = arms;
	const change = Object.fromEntries(others.map(a => {
		const each = ms[a].map((x, i) => 100 * (x / ms[base][i] - 1));
		return [a, {median_pct: +median(each).toFixed(2), each_pct: each.map(x => +x.toFixed(2))}];
	}));
	return {pairs, decisions, seed, cpu: require('node:os').cpus()[0]?.model, same_frames: same,
		median_ms: Object.fromEntries(arms.map(a => [a, +median(ms[a]).toFixed(4)])), change_vs_first_arm: change, passed: same};
}

async function main() {
	const a = args(process.argv.slice(2));
	const o = {games: Number(a.games || 100), seed: Number(a.seed || 1), from: Number(a.from || 0), pairs: Number(a.pairs || 3),
		decisions: Number(a.decisions || 4000), warmup: Number(a.warmup || 1000), arms: String(a.arms || 'off,on').split(',')};
	const run = {identity, check, timing}[a._[0]];
	if (!run) {
		process.stderr.write(`usage: node ${path.relative(process.cwd(), __filename)} identity | check | timing [options]\n`);
		process.exit(2);
	}
	const out = await run(o);
	process.stdout.write(`${JSON.stringify(out)}\n`);
	process.exitCode = out.passed === false ? 1 : 0;
}

main().catch(e => {
	process.stderr.write(`${e.stack}\n`);
	process.exit(2);
});
