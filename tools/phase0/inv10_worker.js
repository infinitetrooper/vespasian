#!/usr/bin/env node
// Phase 0, investigation 0.10 (throwaway measurement script, not product code): one Node simulator
// worker for the combined-load test. Launched N at a time by tools/phase0/inv10_combined.py, whose
// main process is the bridge server and batched-inference process at the other end.
//
// Derived from inv07_worker.js (0.7). Changes for 0.10:
//   - runs for a fixed time (warm-up + measured duration) instead of a message quota, then drains;
//   - the observation is 16 x 256 float32 values in [-1, 1) (not raw random bits, which can be NaN),
//     and the 2 x 64 legal-action mask holds 0/1 bytes with at least one legal action per slot, so
//     the real model can run on it;
//   - the reply carries the model's sampled action per slot (any value 0..63 accepted); the game's
//     choice itself still comes from the 0.5/0.6/0.7 random bot (the synthetic model's actions don't
//     map onto Showdown choices).
//
// usage: inv10_worker.js '<json config>'
//   config: {transport: 'tcp'|'pipe', worker, games (in flight), frameBytes, formatid, teamsFile, seed,
//            startAt (epoch ms), endAt (epoch ms: stop starting new requests, drain, exit),
//            snapEveryMs, tcpPort, resultFile}
//
// Frame Node -> Python (little-endian): 32-byte header + payload
//   u32 magic 0x50534556 | u32 frameBytes | u16 worker | u16 slot | u32 seq | u32 crc32(payload)
//   | u16 nLegal | u16 side | u32 0 | u32 0
//   payload = observation (16 x 256 float32 = 16,384 B) + mask (2 x 64 bytes)
// Frame Python -> Node: 20 bytes
//   u32 magic 0x31544341 | u16 worker | u16 slot | u32 seq | u32 crc echo | u8 action0 | u8 action1 | u16 status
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
const OBS_FLOATS = 16 * 256;
const MASK_BYTES = PAYLOAD - OBS_FLOATS * 4; // 128

const C = {
	sent: 0, repliesOk: 0, repliesBad: 0, decisions: 0, rejected: 0, rejectedInvalid: 0,
	gamesFinished: 0, decisionsFinished: 0, turnsFinished: 0, ties: 0, crashes: 0, hangs: 0,
	encodeMs: 0, bytesOut: 0, bytesIn: 0, writes: 0, dataEvents: 0, poolAllocs: 0, actionSum: 0,
};
const perfStart = performance.now() + (cfg.startAt - Date.now());
const perfEnd = performance.now() + (cfg.endAt - Date.now());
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
function pastEnd() { return performance.now() >= perfEnd; }

// ------------------------------------------------------------------ frames
function fillFrame(buf, off, slot, seq, side, nLegal) {
	const t0 = performance.now();
	const f32 = new Float32Array(buf.buffer, buf.byteOffset + off + HDR, OBS_FLOATS);
	let x = ((cfg.worker + 1) * 0x9E3779B1 ^ (seq * 0x85EBCA6B)) >>> 0 || 1;
	for (let i = 0; i < OBS_FLOATS; i++) { // xorshift32 -> float in [-1, 1); every value rewritten per message
		x ^= x << 13; x >>>= 0; x ^= x >>> 17; x ^= x << 5; x >>>= 0;
		f32[i] = (x >>> 8) * 1.1920928955078125e-7 - 1;
	}
	const mOff = off + HDR + OBS_FLOATS * 4;
	const half = MASK_BYTES >>> 1;
	for (let s = 0; s < 2; s++) {
		const k = 1 + ((x >>> (s * 8)) % half); // 1..64 legal actions in this slot
		for (let i = 0; i < half; i++) buf[mOff + s * half + i] = i < k ? 1 : 0;
	}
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
let onReply = null;
const outstanding = new Map(); // seq -> {slot, crc, t}
let pending = [];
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
	const whole = n <= POOL_FRAMES ? (freeBufs.pop() || (C.poolAllocs++, Buffer.allocUnsafeSlow(POOL_FRAMES * FRAME))) : Buffer.allocUnsafeSlow(n * FRAME);
	const buf = whole.subarray(0, n * FRAME);
	const now = performance.now();
	for (let i = 0; i < n; i++) {
		const p = pending[i];
		const seq = C.sent++;
		const crc = fillFrame(buf, i * FRAME, p.slot, seq, p.side, p.nLegal);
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
	while (inBuf.length - off >= REPLY) {
		const magic = inBuf.readUInt32LE(off);
		const worker = inBuf.readUInt16LE(off + 4);
		const slot = inBuf.readUInt16LE(off + 6);
		const seq = inBuf.readUInt32LE(off + 8);
		const crc = inBuf.readUInt32LE(off + 12);
		const a0 = inBuf[off + 16];
		const a1 = inBuf[off + 17];
		const status = inBuf.readUInt16LE(off + 18);
		off += REPLY;
		const o = outstanding.get(seq);
		const ok = magic === MAGIC_ACT && worker === cfg.worker && o && o.slot === slot && o.crc === crc &&
			a0 < 64 && a1 < 64 && status === 0;
		if (o) outstanding.delete(seq);
		if (ok) { C.repliesOk++; C.actionSum += a0 + a1; } else { C.repliesBad++; }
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
	fs.writeFileSync(cfg.resultFile, JSON.stringify({worker: cfg.worker, pid: process.pid, transport: cfg.transport,
		snaps, outstandingAtEnd: outstanding.size}) + '\n');
	endTransport();
}

function connect(cb) {
	if (cfg.transport === 'pipe') {
		process.stdin.on('data', onData);
		writeFn = (b, cb) => process.stdout.write(b, cb);
		endTransport = () => { process.stdout.write(Buffer.alloc(0), () => process.exit(0)); };
		cb();
		return;
	}
	const sock = net.createConnection(cfg.tcpPort, '127.0.0.1');
	sock.on('connect', () => {
		sock.setNoDelay(true);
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

// ------------------------------------------------------------------ games (Showdown direct mode)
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
	let frozenCount = 0;
	function freeze(g) {
		if (g.frozen) return;
		g.frozen = true;
		if (++frozenCount === games.length) { draining = true; maybeFinish(); }
	}

	function finishGame(g) {
		const b = g.battle;
		C.gamesFinished++;
		C.decisionsFinished += g.decisions;
		C.turnsFinished += b.turn;
		if (!b.winner) C.ties++;
	}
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
	function step(g) {
		for (;;) {
			const b = g.battle;
			if (pastEnd()) { freeze(g); return; }
			if (b.ended) {
				finishGame(g);
				g = games[g.slot] = newGame(g.slot);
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
			const decided = need.map(s => [s, g.deciders[s].decide(b.sides[s].activeRequest, b, s)]);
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
	onReply = (slot, seq, ok) => {
		tick();
		const g = games[slot];
		if (!ok) { C.crashes++; games[slot] = newGame(slot); step(games[slot]); return; }
		if (--g.waiting > 0) return;
		for (let s = 0; s < 2; s++) {
			if (g.choices[s] === null) continue;
			if (submit(g, s, g.choices[s]) === 'crash') { C.crashes++; games[slot] = newGame(slot); step(games[slot]); return; }
		}
		step(g);
	};
	for (const g of games) step(g);
	// a game whose reply arrives after endAt is frozen in step(); also catch a worker whose games are
	// all idle at endAt (none can be: every game always has a frame outstanding until frozen)
}

require('pokemon-showdown');
require('pokemon-showdown/dist/sim/battle');
connect(() => waitStart(() => {
	snapshot('start');
	nextSnap = performance.now() + cfg.snapEveryMs;
	runE2E();
}));
process.on('uncaughtException', e => { process.stderr.write(String(e && e.stack || e) + '\n'); process.exit(3); });
