#!/usr/bin/env node
// Phase 0, investigation 0.7 (throwaway measurement script, not product code): one Node worker for
// the bridge-cost test. Launched N at a time by tools/phase0/inv07_bridge.py, which is also the one
// Python process at the other end of the bridge (a do-nothing policy).
//
// usage: inv07_worker.js '<json config>'
//   config: {kind: 'e2e'|'synth', transport: 'none'|'uds'|'tcp'|'pipe', worker, quota (messages
//            this worker sends, or decisions it makes when transport is 'none'), games (games or
//            message slots in flight), frameBytes, formatid, teamsFile, seed, startAt (epoch ms),
//            snapEveryMs, warmupMs, udsPath, tcpPort, resultFile, rttSamples (synth only)}
//
// kind 'e2e':   real Showdown games (direct calls on the battle object, random-vs-random, the 0.5/0.6
//               decision code copied from inv05_worker.js), `games` of them in flight. Every decision
//               (both seats, forced ones included) sends one observation-sized frame to Python and
//               waits for the action frame back before the choice is submitted. transport 'none' is
//               the same loop with no bridge at all (the in-session baseline).
// kind 'synth': no simulator. `games` message slots; each reply immediately triggers the next frame
//               for that slot. Measures what the transport alone can carry.
//
// Frame Node -> Python (little-endian): 32-byte header + payload
//   u32 magic 0x50534556 ('VESP') | u32 frameBytes | u16 worker | u16 slot | u32 seq | u32 crc32(payload)
//   | u16 nLegal | u16 side | u32 0 | u32 0
//   payload = observation (16 tokens x 256 float32 = 16,384 B, the input shape the ~5M model was
//   benchmarked at, bench/framework/common.py) + legal-action mask (2 slots x 64 = 128 B). Every
//   byte of the payload is rewritten for every message from (worker, seq), so a stale or mixed-up
//   buffer shows up as a checksum mismatch.
// Frame Python -> Node: 20 bytes
//   u32 magic 0x31544341 ('ACT1') | u16 worker | u16 slot | u32 seq | u32 crc echo | u16 action | u16 status
// A reply is "ok" only if magic, worker, slot, seq (must be outstanding), crc echo, action (0, the
// do-nothing policy's answer) and status (0 = Python verified the payload checksum) all match.
'use strict';

const fs = require('fs');
const net = require('net');
const zlib = require('zlib');
const {performance} = require('perf_hooks');

const cfg = JSON.parse(process.argv[2]);
const MAGIC_OBS = 0x50534556;
const MAGIC_ACT = 0x31544341;
const HDR = 32;
const REPLY = 20;
const FRAME = cfg.frameBytes;
const PAYLOAD = FRAME - HDR;

// ------------------------------------------------------------------ counters and schedule
const C = {
	sent: 0, repliesOk: 0, repliesBad: 0, decisions: 0, rejected: 0, rejectedInvalid: 0,
	gamesFinished: 0, decisionsFinished: 0, turnsFinished: 0, ties: 0, crashes: 0, hangs: 0,
	encodeMs: 0, bytesOut: 0, bytesIn: 0, writes: 0, dataEvents: 0, poolAllocs: 0,
};
const perfStart = performance.now() + (cfg.startAt - Date.now());
const snaps = [];
let nextSnap = perfStart + cfg.snapEveryMs;
const cpu0 = process.cpuUsage();
function snapshot(tag) {
	const t = performance.now();
	const cpu = process.cpuUsage(cpu0);
	const mem = process.memoryUsage();
	snaps.push({tag, tMs: t - perfStart, ...C, cpuS: (cpu.user + cpu.system) / 1e6, cpuUserS: cpu.user / 1e6,
		cpuSysS: cpu.system / 1e6, rssMB: mem.rss / 1048576, externalMB: mem.external / 1048576});
}
function tick() {
	const t = performance.now();
	while (t >= nextSnap) { snapshot('periodic'); nextSnap += cfg.snapEveryMs; }
}

// ------------------------------------------------------------------ frames
let rng = 0;
function fillFrame(buf, off, slot, seq, side, nLegal) {
	const t0 = performance.now();
	const u32 = new Uint32Array(buf.buffer, buf.byteOffset + off + HDR, PAYLOAD >>> 2);
	let x = ((cfg.worker + 1) * 0x9E3779B1 ^ (seq * 0x85EBCA6B)) >>> 0 || 1;
	for (let i = 0; i < u32.length; i++) { // xorshift32: every payload word rewritten per message
		x ^= x << 13; x >>>= 0; x ^= x >>> 17; x ^= x << 5; x >>>= 0;
		u32[i] = x;
	}
	rng = x;
	const crc = zlib.crc32(buf.subarray(off + HDR, off + FRAME));
	buf.writeUInt32LE(MAGIC_OBS, off);
	buf.writeUInt32LE(FRAME, off + 4);
	buf.writeUInt16LE(cfg.worker, off + 8);
	buf.writeUInt16LE(slot, off + 10);
	buf.writeUInt32LE(seq, off + 12);
	buf.writeUInt32LE(crc, off + 16);
	buf.writeUInt16LE(nLegal & 0xffff, off + 20);
	buf.writeUInt16LE(side, off + 22);
	buf.writeUInt32LE(0, off + 24);
	buf.writeUInt32LE(0, off + 28);
	C.encodeMs += performance.now() - t0;
	return crc;
}

// ------------------------------------------------------------------ connection
let writeFn = null;
let onReply = null; // (slot, seq, ok) => void
const outstanding = new Map(); // seq -> {slot, crc, t}
const rtt = cfg.rttSamples ? new Float64Array(cfg.quota) : null;
let rttN = 0;
let pending = []; // frames queued this tick: [{slot, side, nLegal, cb}]
let flushScheduled = false;
const POOL_FRAMES = 64;
const freeBufs = [];

function queueFrame(slot, side, nLegal) {
	pending.push({slot, side, nLegal});
	if (!flushScheduled) { flushScheduled = true; queueMicrotask(flush); }
}
function flush() {
	flushScheduled = false;
	if (!pending.length) return;
	const n = pending.length;
	// Write buffers come from a reuse pool (returned when the write callback fires), as a real bridge
	// would do; attempt 1 allocated a fresh buffer per batch, and the external-memory churn
	// (16.5 GB per run) made each decision cost ~22% more Node CPU.
	const whole = n <= POOL_FRAMES ? (freeBufs.pop() || (C.poolAllocs++, Buffer.allocUnsafeSlow(POOL_FRAMES * FRAME))) : Buffer.allocUnsafeSlow(n * FRAME);
	const buf = whole.subarray(0, n * FRAME);
	const now = performance.now();
	for (let i = 0; i < n; i++) {
		const p = pending[i];
		const seq = C.sent++;
		if (cfg.injectSkipSeqEvery && seq % cfg.injectSkipSeqEvery === cfg.injectSkipSeqEvery - 1) C.sent++; // self-test only
		const crc = fillFrame(buf, i * FRAME, p.slot, seq, p.side, p.nLegal);
		if (cfg.injectCorruptEvery && seq % cfg.injectCorruptEvery === cfg.injectCorruptEvery - 1) buf[i * FRAME + HDR + 100] ^= 0x40; // self-test only
		outstanding.set(seq, {slot: p.slot, crc, t: now});
	}
	pending = [];
	C.bytesOut += buf.length;
	C.writes++;
	writeFn(buf, () => { if (whole.length === POOL_FRAMES * FRAME) freeBufs.push(whole); });
}

let inBuf = Buffer.alloc(0);
function onData(chunk) {
	C.dataEvents++;
	C.bytesIn += chunk.length;
	inBuf = inBuf.length ? Buffer.concat([inBuf, chunk]) : chunk;
	let off = 0;
	const now = performance.now();
	while (inBuf.length - off >= REPLY) {
		const magic = inBuf.readUInt32LE(off);
		const worker = inBuf.readUInt16LE(off + 4);
		const slot = inBuf.readUInt16LE(off + 6);
		const seq = inBuf.readUInt32LE(off + 8);
		const crc = inBuf.readUInt32LE(off + 12);
		const action = inBuf.readUInt16LE(off + 16);
		const status = inBuf.readUInt16LE(off + 18);
		off += REPLY;
		const o = outstanding.get(seq);
		const ok = magic === MAGIC_ACT && worker === cfg.worker && o && o.slot === slot && o.crc === crc &&
			action === 0 && status === 0;
		if (o) outstanding.delete(seq);
		if (ok) {
			C.repliesOk++;
			if (rtt && rttN < rtt.length) rtt[rttN++] = now - o.t;
		} else {
			C.repliesBad++;
		}
		if (o) onReply(o.slot, seq, ok);
	}
	inBuf = off === inBuf.length ? Buffer.alloc(0) : inBuf.subarray(off);
	maybeFinish();
}

let finished = false;
let draining = false;
let endTransport = () => {};
function maybeFinish() {
	if (finished || !draining || outstanding.size || pending.length) return;
	finished = true;
	snapshot('final');
	const out = {worker: cfg.worker, pid: process.pid, kind: cfg.kind, transport: cfg.transport, snaps,
		outstandingAtEnd: outstanding.size};
	if (rtt) {
		const s = Array.from(rtt.subarray(0, rttN)).sort((a, b) => a - b);
		const q = p => s[Math.min(s.length - 1, Math.floor(p * s.length))];
		out.rttMs = {n: s.length, p50: q(0.5), p90: q(0.9), p99: q(0.99), p999: q(0.999), max: s[s.length - 1],
			mean: s.reduce((a, b) => a + b, 0) / s.length};
	}
	fs.writeFileSync(cfg.resultFile, JSON.stringify(out) + '\n');
	endTransport();
}

function connect(cb) {
	if (cfg.transport === 'none') { cb(); return; }
	if (cfg.transport === 'pipe') {
		process.stdin.on('data', onData);
		writeFn = (b, cb) => process.stdout.write(b, cb);
		endTransport = () => { process.stdout.write(Buffer.alloc(0), () => process.exit(0)); };
		cb();
		return;
	}
	const sock = cfg.transport === 'uds' ? net.createConnection(cfg.udsPath) : net.createConnection(cfg.tcpPort, '127.0.0.1');
	sock.on('connect', () => {
		if (cfg.transport === 'tcp') sock.setNoDelay(true);
		const hello = Buffer.alloc(8);
		hello.writeUInt32LE(0x4f4c4548, 0); // 'HELO'
		hello.writeUInt32LE(cfg.worker, 4);
		sock.write(hello);
		cb();
	});
	sock.on('data', onData);
	sock.on('error', e => { process.stderr.write(`socket error ${e}\n`); process.exit(4); });
	writeFn = (b, cb) => sock.write(b, cb);
	endTransport = () => { sock.end(() => process.exit(0)); };
}

function waitStart(cb) {
	const f = () => (performance.now() >= perfStart ? cb() : setTimeout(f, Math.min(20, Math.max(1, perfStart - performance.now()))));
	f();
}

// ------------------------------------------------------------------ synth
function runSynth() {
	const quota = cfg.quota;
	onReply = slot => {
		tick();
		if (C.sent + pending.length < quota) queueFrame(slot, 0, 0);
		else draining = true;
	};
	for (let s = 0; s < cfg.games && s < quota; s++) queueFrame(s, 0, 0);
	if (cfg.games >= quota) draining = true;
}

// ------------------------------------------------------------------ e2e (Showdown)
function runE2E() {
	const {PRNG} = require('pokemon-showdown');
	const {Battle} = require('pokemon-showdown/dist/sim/battle');
	const {RandomPlayerAI} = require('pokemon-showdown/dist/sim/tools/random-player-ai');
	const teams = JSON.parse(fs.readFileSync(cfg.teamsFile, 'utf8')).teams;
	const master = new PRNG(cfg.seed);
	const MAX_DECISIONS_PER_GAME = 20000;

	function seedFrom(prng) {
		let hex = '';
		for (let i = 0; i < 8; i++) hex += prng.random(65536).toString(16).padStart(4, '0');
		return `sodium,${hex}`;
	}
	// --- copied unchanged from inv05_worker.js (0.1's trueLegal patch and the random bot) ---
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
		constructor(seed) { this.ai = new CapturingRandomAI(null, {move: 0.8, mega: 0.5, seed}); }
		decide(req, battle, sideIdx) {
			req = applyTrueLegality(req, battle, sideIdx);
			this.ai.captured = null;
			this.ai.receiveRequest(req);
			return this.ai.captured;
		}
	}
	// --- end of copied code ---

	let gameIndex = 0;
	function newGame(slot) {
		const a = master.random(teams.length);
		let b = master.random(teams.length - 1);
		if (b >= a) b++;
		const battleSeed = seedFrom(master);
		const botSeeds = [seedFrom(master), seedFrom(master)];
		const battle = new Battle({formatid: cfg.formatid, seed: battleSeed, send: () => {}});
		battle.setPlayer('p1', {name: 'Bot 1', team: teams[a]});
		battle.setPlayer('p2', {name: 'Bot 2', team: teams[b]});
		return {slot, index: gameIndex++, battle, deciders: botSeeds.map(s => new RandomDecider(s)),
			decisions: 0, waiting: 0, choices: [null, null], rejectsInRow: 0, frozen: false};
	}
	const games = [];
	const bridged = cfg.transport !== 'none';

	function finishGame(g) {
		const b = g.battle;
		C.gamesFinished++;
		C.decisionsFinished += g.decisions;
		C.turnsFinished += b.turn;
		if (!b.winner) C.ties++;
	}
	function quotaLeft() { return cfg.quota - C.sent - pending.length; }
	function submit(g, s, choice) {
		const side = g.battle.sides[s];
		C.decisions++;
		g.decisions++;
		if (!g.battle.choose(side.id, choice)) {
			C.rejected++;
			if (!/^\[Unavailable/.test(side.choice.error || '') && !side.activeRequest?.update) C.rejectedInvalid++;
			if (++g.rejectsInRow > 5) return 'crash';
		} else {
			g.rejectsInRow = 0;
		}
		return 'ok';
	}
	/** Advance game g until it needs the bridge (or forever when unbridged, one step). */
	function step(g) {
		for (;;) {
			const b = g.battle;
			if (b.ended) {
				finishGame(g);
				if (!bridged && C.decisions >= cfg.quota) { g.frozen = true; return; }
				g = games[g.slot] = newGame(g.slot);
				if (!bridged) return; // round-robin: next visit plays the new game
				continue;
			}
			if (g.decisions > MAX_DECISIONS_PER_GAME) { C.hangs++; games[g.slot] = newGame(g.slot); g = games[g.slot]; continue; }
			const need = [];
			for (let s = 0; s < 2; s++) {
				const side = b.sides[s];
				const req = side.activeRequest;
				if (!req || req.wait || side.isChoiceDone()) continue;
				need.push(s);
			}
			if (!need.length) { C.crashes++; games[g.slot] = newGame(g.slot); g = games[g.slot]; continue; }
			// decide every seat that is waiting (both seats choose at the same time in a turn)
			const decided = need.map(s => [s, g.deciders[s].decide(b.sides[s].activeRequest, b, s)]);
			if (!bridged) {
				tick();
				for (const [s, choice] of decided) {
					if (submit(g, s, choice) === 'crash') { C.crashes++; games[g.slot] = newGame(g.slot); return; }
				}
				return; // one step per visit (round-robin over the games in flight)
			}
			if (quotaLeft() < decided.length) { g.frozen = true; draining = true; return; }
			g.waiting = decided.length;
			g.choices = [null, null];
			for (const [s, choice] of decided) {
				g.choices[s] = choice;
				const req = b.sides[s].activeRequest;
				const nLegal = req.active ? req.active.length : (req.forceSwitch ? req.forceSwitch.length : 6);
				queueFrame(g.slot, s, nLegal);
			}
			return;
		}
	}

	for (let s = 0; s < cfg.games; s++) games.push(newGame(s));
	if (!bridged) {
		// in-session baseline: the same games-in-flight loop, no bridge
		let s = 0;
		while (C.decisions < cfg.quota) {
			const g = games[s];
			if (!g.frozen) step(g);
			s = (s + 1) % games.length;
		}
		draining = true;
		maybeFinish();
		return;
	}
	onReply = (slot, seq, ok) => {
		tick();
		const g = games[slot];
		if (!ok) { C.crashes++; games[slot] = newGame(slot); return; } // a bad reply would be reported, never used
		if (--g.waiting > 0) return;
		for (let s = 0; s < 2; s++) {
			if (g.choices[s] === null) continue;
			if (submit(g, s, g.choices[s]) === 'crash') { C.crashes++; games[slot] = newGame(slot); step(games[slot]); return; }
		}
		step(g);
	};
	for (const g of games) step(g);
}

// ------------------------------------------------------------------ main
const kindRun = cfg.kind === 'synth' ? runSynth : runE2E;
if (cfg.kind === 'e2e') {
	// load Showdown before the common start so start-up is not timed
	require('pokemon-showdown');
	require('pokemon-showdown/dist/sim/battle');
}
connect(() => waitStart(() => {
	snapshot('start');
	nextSnap = performance.now() + cfg.snapEveryMs;
	kindRun();
}));
process.on('uncaughtException', e => { process.stderr.write(String(e && e.stack || e) + '\n'); process.exit(3); });
