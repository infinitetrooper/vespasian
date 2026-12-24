'use strict';
// Look-ahead LA4 (docs/think-ahead-plan.md 4.5): the look-ahead inside a real worker. This test plays the Python side over a
// TCP socket with a fake model (values from a hash of each block).

const test = require('node:test');
const assert = require('node:assert/strict');
const crypto = require('node:crypto');
const fs = require('node:fs');
const net = require('node:net');
const os = require('node:os');
const path = require('node:path');
const {spawn, spawnSync} = require('node:child_process');
const {Teams} = require('pokemon-showdown');
const {encode, FrameDecoder} = require('../src/protocol');
const {teamFromSeed} = require('../src/teamgen');

const FACTS = {mode: 'verify'};
const CFG = {depth: 1, opp_width: 2, worlds: 1, opp_model: 'seat', max_leaves: 150, budget_ms: 0};

const hasIllusion = t => t.team.some(m => /illusion/i.test(m.ability));
function game(g, seed, la, more = {}) {
	const pick = k => {
		for (let s = k; ; s += 1000) {
			const t = teamFromSeed(s >>> 0);
			if (more.illusion ? k !== seed || hasIllusion(t) : !hasIllusion(t)) return Teams.pack(t.team);
		}
	};
	const {illusion, ...rest} = more;
	return {g, seed, teams: {p1: pick(seed), p2: pick(seed + 500)}, players: {p1: 'py', p2: 'py'}, botSeeds: {p1: 0, p2: 0}, shuffle: true,
		record: true, purpose: 'evaluation', ...(la ? {la} : {}), ...rest};
}

const unit = (b, k) => crypto.createHash('sha256').update(b).update(String(k)).digest().readUInt32BE(0) / 2 ** 32;
function model(m) { // la_eval -> la_val
	const top = m.want === 'value' ? null : Array.from({length: Math.min(m.m, m.want === 'predict' ? m.on : m.n)}, (_, i) => [i, Math.log(0.4 / (i + 1))]);
	return {t: 'la_val', w: m.w, q: m.q, id: m.id, v: m.want === 'policy' || m.want === 'predict' ? null : unit(m.enc, 0), top};
}

/** Runs one worker over the games. look(m): how many candidates a decide gets (0: act at once). */
function run(games, {look = () => 0, val = model, onDone = null, advice = false, config = {}, env = {}} = {}) {
	return new Promise((resolve, reject) => {
		const frames = [];
		const server = net.createServer(sock => {
			const dec = new FrameDecoder();
			let ended = 0;
			const send = (...objs) => sock.write(Buffer.concat(objs.map(encode)));
			const act = (m, a) => ({t: 'act', w: m.w, g: m.g, s: m.s, q: m.q, a});
			const raw = m => Math.floor(unit(Buffer.from(`${m.g}|${m.s}|${m.rq}`), 1) * m.n);
			const asked = new Map();
			sock.on('data', chunk => {
				for (const m of dec.push(chunk)) {
					frames.push(m);
					if (m.t === 'ready') send({t: 'go'}, ...games.map(g => ({t: 'game', ...g})));
					else if (m.t === 'decide') {
						const k = look(m);
						if (!k) send(act(m, raw(m)));
						else {
							const cand = Array.from({length: Math.min(k, m.n)}, (_, i) => i);
							const la = {t: 'la', w: m.w, g: m.g, s: m.s, q: m.q, cand, value: 0.5, seed: `${m.g}|${m.q}`, mode: advice ? 'advice' : 'play'};
							asked.set(m.q, m);
							if (advice) send(la, act(m, raw(m)));
							else send(la);
						}
					} else if (m.t === 'la_eval') {
						const a = val(m);
						if (a) send(a);
					} else if (m.t === 'la_done') {
						if (onDone) onDone(m);
						if (!advice) send(act(m, m.skipped ? raw(asked.get(m.q)) : 0));
					} else if (m.t === 'end' && ++ended === games.length) setTimeout(() => send({t: 'stop'}), 50);
				}
			});
			sock.on('error', () => {});
		});
		server.listen(0, '127.0.0.1', () => {
			const cfg = {mode: 'match', worker: 0, gen: 0, host: '127.0.0.1', port: server.address().port, seed: 1, facts: FACTS,
				encoder: {rules: 'open', purpose: 'evaluation'}, ...config};
			const child = spawn(process.execPath, [path.resolve(__dirname, '../src/worker.js'), JSON.stringify(cfg)],
				{stdio: ['ignore', 'ignore', 'pipe'], env: {...process.env, ...env}});
			let err = '';
			child.stderr.on('data', d => { err += d; });
			const timer = setTimeout(() => { child.kill('SIGKILL'); reject(new Error(`timeout; stderr: ${err}`)); }, 240000);
			child.on('exit', () => { clearTimeout(timer); server.close(); resolve({frames, err}); });
		});
	});
}
const of = (frames, t) => frames.filter(m => m.t === t);

test('games with one seat looking ahead: every look-ahead reports, the battle is untouched, steps are the replay\'s', async () => {
	const games = [game('a', 11, {p1: CFG, p2: null}), game('b', 12, {p1: null, p2: {...CFG, depth: 2, worlds: 2}})];
	const seat = {a: 'p1', b: 'p2'};
	const {frames, err} = await run(games, {look: m => (m.kind === 'move' && seat[m.g] === m.s ? 4 : 0),
		config: {countSteps: true, games: 1}, env: {NODE_OPTIONS: `--require ${path.resolve(__dirname, '../src/harness/lookahead_probe.js')}`}});
	const ends = of(frames, 'end'), dones = of(frames, 'la_done');
	assert.deepEqual(ends.map(e => e.reason).filter(r => !['win', 'tie', 'turncap'].includes(r)), [], err);
	const asked = of(frames, 'decide').filter(m => m.kind === 'move' && seat[m.g] === m.s);
	assert.ok(asked.length > 8);
	assert.deepEqual(dones.map(d => d.q).sort((x, y) => x - y), asked.map(m => m.q));
	assert.ok(dones.filter(d => !d.skipped).length > 0.9 * dones.length, JSON.stringify(dones.map(d => d.skipped)));
	for (const d of dones) {
		const n = asked.find(m => m.q === d.q).n;
		assert.deepEqual(d.cand, Array.from({length: Math.min(4, n)}, (_, i) => i));
		const rows = of(frames, 'la_eval').filter(m => m.q === d.q);
		assert.equal(rows.length, d.rows);
		assert.ok(rows.every(m => m.enc.length > 100 && m.id > 0));
		assert.ok(d.check.text && d.check.run !== false, JSON.stringify(d.check));
	}
	assert.ok(dones.filter(d => d.check.run === true).length > 0.5 * dones.length);
	const replay = spawnSync(process.execPath, [path.resolve(__dirname, '../tools/steps5.js')],
		{input: ends.map(e => JSON.stringify(e.record)).join('\n') + '\n', encoding: 'utf8'});
	const again = replay.stdout.trim().split('\n').map(l => JSON.parse(l));
	ends.forEach((e, i) => {
		assert.ok(again[i].outcomesMatch);
		assert.equal(e.steps, again[i].steps, 'the real battle takes the replay\'s steps'); // 5.12f
		assert.equal(e.copies, 0);
		assert.ok(e.la.steps > 0 && e.la.battles > 0, JSON.stringify(e.la));
	});
});

test('without a look-ahead seat no frame has a new field and the modules are never loaded (5.12e)', async () => {
	const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'la-readback-'));
	const {frames} = await run([game('a', 21)], {env: {VESPASIAN_READBACK_DIR: dir}, config: {countSteps: true, games: 1}});
	assert.equal(of(frames, 'end').length, 1);
	assert.deepEqual([...new Set(frames.map(m => m.t))].sort(), ['begin', 'decide', 'end', 'hello', 'ready', 'stats']);
	assert.ok(!('la' in of(frames, 'end')[0]));
	const s = JSON.parse(fs.readFileSync(path.join(dir, fs.readdirSync(dir)[0]), 'utf8'));
	assert.equal(s.lookahead_loaded, false);
	const dir2 = fs.mkdtempSync(path.join(os.tmpdir(), 'la-readback-'));
	await run([game('a', 21, {p1: CFG, p2: null})], {env: {VESPASIAN_READBACK_DIR: dir2}}); // (the readback is not blind)
	assert.equal(JSON.parse(fs.readFileSync(path.join(dir2, fs.readdirSync(dir2)[0]), 'utf8')).lookahead_loaded, true);
});

test('a look-ahead that cannot be made or fails is reported, and the game goes on', async () => {
	const look = m => (m.kind === 'move' && m.s === 'p1' ? 3 : 0);
	const la = {p1: CFG, p2: null};
	const closed = await run([game('c', 31, la, {rules: 'closed'})], {look});
	assert.ok(of(closed.frames, 'la_done').every(d => d.skipped === 'unsupported:closed' && d.rows === 0));
	assert.equal(of(closed.frames, 'end')[0].reason, 'win');
	const illusion = await run([game('i', 41, la, {illusion: true})], {look});
	assert.ok(of(illusion.frames, 'la_done').length && of(illusion.frames, 'la_done').every(d => d.skipped === 'unsupported:illusion'));
	assert.equal(of(illusion.frames, 'end')[0].reason, 'win');
	let k = 0;
	const bad = await run([game('b', 31, la)], {look, val: m => (++k % 5 ? model(m) : {...model(m), v: null, top: null})});
	const errors = of(bad.frames, 'la_done').filter(d => d.skipped);
	assert.ok(errors.length && errors.every(d => /^error:.*model's answer/.test(d.skipped)), JSON.stringify(errors.map(d => d.skipped)));
	assert.equal(of(bad.frames, 'end')[0].reason, 'win');
});

test('advice: the act goes on at once, and the game\'s end waits for the reports', async () => {
	let slow = [];
	const val = m => model(m);
	const {frames} = await run([game('a', 51, {p1: CFG, p2: CFG})], {look: m => (m.kind === 'move' ? 3 : 0), advice: true, val,
		onDone: m => slow.push(m.q)});
	const asked = of(frames, 'decide').filter(m => m.kind === 'move').map(m => m.q);
	assert.deepEqual([...slow].sort((a, b) => a - b), asked);
	assert.equal(frames.filter(m => m.t !== 'stats').at(-1).t, 'end');
	assert.ok(['win', 'tie', 'turncap'].includes(of(frames, 'end')[0].reason));
	const firstDone = frames.findIndex(m => m.t === 'la_done');
	assert.ok(frames.slice(0, firstDone).filter(m => m.t === 'decide' && m.kind === 'move').length >= 2);
	const plain = await run([game('a', 51)]); // the same choices without advice: the same game
	assert.deepEqual(of(plain.frames, 'end')[0].record.choices, of(frames, 'end')[0].record.choices);
});

test('a game discarded in the middle of a look-ahead sends nothing after its end', async () => {
	const {frames} = await run([game('a', 61, {p1: CFG, p2: null})], {look: m => (m.kind === 'move' && m.s === 'p1' ? 3 : 0), val: () => null,
		config: {lostMs: 1500}});
	assert.equal(of(frames, 'end')[0].reason, 'lost');
	assert.ok(of(frames, 'la_eval').length > 0);
	assert.ok(!frames.slice(frames.findIndex(m => m.t === 'end') + 1).some(m => /^la/.test(m.t)));
});
