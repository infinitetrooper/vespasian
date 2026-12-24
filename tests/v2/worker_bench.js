'use strict';
// One real game worker playing the tiny pack's teams with random choices: its speed in open, closed and mixed games, and its
// memory over a long run (docs/verification/v2/w8.md).
//
//   node tests/v2/worker_bench.js --games 100 --rounds 9 [--in-flight 32]     decisions a second for open, closed and half and half:
//                                 each round plays the same games in the three ways, in changing order. toOpen: the middle
//                                 round's share of open's speed in the same round, by the clock and by the worker's own
//                                 processor time (another busy process slows the clock)
//   node tests/v2/worker_bench.js --memory 3000 [--rules closed]     the worker's memory while it plays that many games
// A decision is one that the bridge answers (more than one option). The encoder reads the real description vectors.

const fs = require('node:fs');
const path = require('node:path');
const {parseArgs} = require('node:util');
const {Teams} = require('pokemon-showdown');
const {Rng} = require('../../engine/src/rng');
const {packTeams} = require('../../engine/src/harness/closed_play');
const D = require('./worker_drive');

const TINY = 'tests/v2/fixtures/tiny-pack';
const CONFIG = {facts: {...D.FACTS}, encoder: {rules: 'open', purpose: 'training', echo: false},
	profiles: {tiny: {buckets: `${TINY}/buckets.json.gz`, sets: `${TINY}/sets.json.gz`, closed: 'believed'}}, defaultProfile: 'tiny'};
const teams = packTeams().map(t => Teams.pack(t));
const MIB = 1 << 20;

function* games(count, seed, rules) {
	const rng = new Rng(seed), team = () => teams[rng.int(teams.length)];
	for (let i = 0; i < count; i++) {
		yield {g: `b${i}`, seed: rng.u32(), teams: {p1: team(), p2: team()}, players: {p1: 'py', p2: 'py'}, shuffle: true, rules: rules[i % rules.length]};
	}
}

/** Processor seconds of a process so far (Linux). */
function cpuOf(pid) {
	const f = fs.readFileSync(`/proc/${pid}/stat`, 'utf8').replace(/^.*\) /, '').split(' ');
	return (Number(f[11]) + Number(f[12])) / 100;
}

/** What the worker said of games it discarded, without their records. */
function complaints(r, seed) {
	for (const l of r.stderr.split('\n')) if (l && !l.includes(' discarded ')) console.log(`seed ${seed}: ${l}`);
}

async function speed(count, seed, rules, inFlight) {
	let pid, t0, cpu0, decisions = 0, end;
	const r = await D.drive({config: CONFIG, inFlight, games: games(count, seed, rules), onFrame(m) {
		if (m.t === 'hello') pid = m.pid;
		else if (m.t === 'ready') [t0, cpu0] = [process.hrtime.bigint(), cpuOf(pid)];
		else if (m.t === 'decide') decisions++;
		else if (m.t === 'end') end = [Number(process.hrtime.bigint() - t0) / 1e9, cpuOf(pid) - cpu0];
	}});
	if (r.code) throw new Error(`the worker ended with ${r.code}: ${r.stderr.slice(0, 2000)}`);
	complaints(r, seed);
	return {decisions, wall: end[0], cpu: end[1], closed: r.stats.closed};
}

async function main() {
	const {values: a} = parseArgs({options: {games: {type: 'string', default: '300'}, rounds: {type: 'string', default: '3'}, memory: {type: 'string'},
		'in-flight': {type: 'string', default: '32'}, rules: {type: 'string', default: 'closed'}, seed: {type: 'string', default: '1'}}});
	const inFlight = Number(a['in-flight']);
	if (a.memory) {
		let ends = 0, next = 0;
		const count = Number(a.memory);
		const r = await D.drive({config: CONFIG, inFlight, statsEveryMs: 1000, games: games(count, 5, a.rules.split(',')), onFrame(m) {
			if (m.t === 'end') ends++;
			if (m.t !== 'stats' || ends < next) return;
			next += Math.ceil(count / 15);
			console.log(`${String(ends).padStart(6)} games  rss ${Math.round(m.rss / MIB)}  heap ${Math.round(m.heapUsed / MIB)}  external ${Math.round(m.external / MIB)} MiB`);
		}});
		complaints(r, 5);
		return console.log(JSON.stringify({ends, crashes: r.stats.c.crashes, closed: r.stats.closed, rss: Math.round(r.stats.rss / MIB)}));
	}
	const kinds = {open: ['open'], closed: ['closed'], half: ['open', 'closed']}, names = Object.keys(kinds);
	const rounds = [], round = x => Math.round(x * 1000) / 1000;
	const middle = list => list.slice().sort((x, y) => x - y)[list.length >> 1];
	for (let i = 0; i < Number(a.rounds); i++) {
		const got = {};
		for (let j = 0; j < 3; j++) {
			const k = names[(i + (i % 2 ? 2 * j : j)) % 3];
			got[k] = await speed(Number(a.games), Number(a.seed) + i, kinds[k], inFlight);
		}
		rounds.push(got);
		console.log(`round ${i + 1}`, names.map(k => `${k} ${(got[k].decisions / got[k].cpu).toFixed(1)}`).join('  '), 'decisions per processor second');
	}
	for (const k of names) {
		const total = f => rounds.reduce((x, r) => x + f(r[k]), 0), share = f => middle(rounds.map(r => (r[k].decisions / f(r[k])) / (r.open.decisions / f(r.open))));
		const made = total(r => r.closed.decisions);
		console.log(k.padEnd(7), JSON.stringify({decisions: total(r => r.decisions), perSecond: round(total(r => r.decisions) / total(r => r.wall)),
			perCpuSecond: round(total(r => r.decisions) / total(r => r.cpu)), toOpen: round(share(r => r.wall)), toOpenCpu: round(share(r => r.cpu)),
			believedInputsMs: made ? round(total(r => r.closed.ns) / made / 1e6) : null}));
	}
}

main();
