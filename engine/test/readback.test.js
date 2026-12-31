'use strict';
// Check 9.11's per-worker readback (engine/src/readback.js; engine/src/worker.js with VESPASIAN_READBACK_DIR).
// Contract:
//   start({worker, gen, mode, purpose, dir, everyMs}) -> rb; rb.setCalc(calc); rb.watchFacts(facts);
//   rb.noteGame(game); rb.snapshot(); rb.write() -> DIR/worker-<w>-gen<gen>-pid<pid>.json
//   snapshot: format_ids {id read back from game.battle.format.id: games}, calculator_build_hash (the loaded
//   handle's), manifest_ok (production mode and calc/manifest.json's build equals the loaded one),
//   other_fact_calls (calls into Showdown's getDamage while the fact session runs; never outside it),
//   smogon_calc_loaded, caching 'off'.
//   A worker started with VESPASIAN_READBACK_DIR writes its readback there at its stop; without it, nothing.

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const net = require('node:net');
const os = require('node:os');
const path = require('node:path');
require('./helpers/tmp'); // os.tmpdir() is in the repo's tmp/
const {spawn} = require('node:child_process');

const ROOT = path.resolve(__dirname, '../..');
const MANIFEST = path.join(ROOT, 'calc/manifest.json');
const {calcMode, switchOn} = require('../src/calc/mode');
const FORMAT_ID = 'gen9championsvgc2026regmd';

function tmp() {
	return fs.mkdtempSync(path.join(os.tmpdir(), 'readback-'));
}

function newGame(seed) {
	const {Game} = require('../src/game');
	const {TeamSource} = require('../src/teams');
	const src = new TeamSource({seed});
	return new Game({gameId: `rb${seed}`, seed, teams: {p1: src.next(), p2: src.next()}});
}

test('the readback counts games under the format read from the battle, and names the loaded calculator', () => {
	const dir = tmp();
	const rb = require('../src/readback').start({worker: 3, gen: 2, mode: 'match', purpose: 'training', dir,
		everyMs: 3600000});
	const manifestBuild = fs.existsSync(MANIFEST) ? JSON.parse(fs.readFileSync(MANIFEST, 'utf8')).build_hash : 'x';
	rb.setCalc({mode: 'production', buildHash: () => manifestBuild});
	rb.noteGame(newGame(5));
	rb.noteGame(newGame(6));
	let s = rb.snapshot();
	assert.deepEqual(s.format_ids, {[FORMAT_ID]: 2});
	assert.equal(s.games, 2);
	assert.equal(s.calculator_build_hash, manifestBuild);
	assert.equal(s.manifest_ok, fs.existsSync(MANIFEST));
	assert.equal(s.other_fact_calls, 0);
	assert.equal(s.smogon_calc_loaded, false);
	assert.equal(s.caching, 'off');
	assert.equal(s.worker, 3);
	assert.equal(s.gen, 2);
	// another build than the manifest's, or verify mode: not ok
	rb.setCalc({mode: 'production', buildHash: () => 'f'.repeat(64)});
	assert.equal(rb.snapshot().manifest_ok, false);
	rb.setCalc({mode: 'verify', buildHash: () => manifestBuild});
	assert.equal(rb.snapshot().manifest_ok, false);
	rb.setCalc(null);
	s = rb.snapshot();
	assert.equal(s.calculator_build_hash, null);
	assert.equal(s.manifest_ok, false);
	rb.write();
	const got = JSON.parse(fs.readFileSync(rb.file, 'utf8'));
	assert.equal(path.basename(rb.file), `worker-3-gen2-pid${process.pid}.json`);
	assert.equal(got.games, 2);
	assert.deepEqual(fs.readdirSync(dir), [path.basename(rb.file)]);
});

test('Showdown damage calls are counted only while the fact session runs', () => {
	const rb = require('../src/readback').start({worker: 0, gen: 0, mode: 'match', dir: tmp(), everyMs: 3600000});
	const g = newGame(7);
	const {BattleActions} = require('pokemon-showdown/dist/sim/battle-actions');
	assert.equal(Object.hasOwn(g.battle.actions, 'getDamage'), false, 'the battle uses the prototype\'s getDamage');
	const call = () => {
		try {
			g.battle.actions.getDamage(null, null, null);
		} catch (e) { /* bad arguments: the call itself is what counts */ }
	};
	call(); // the simulator's own use (outside the fact session): not a fact
	assert.equal(rb.snapshot().other_fact_calls, 0);
	const facts = {
		startGame() { return 'started'; },
		decide(game, side) { call(); call(); return {text: side}; },
		endGame() { throw new Error('boom'); },
	};
	rb.watchFacts(facts);
	assert.equal(facts.startGame(g), 'started');
	assert.deepEqual(facts.decide(g, 'p1'), {text: 'p1'});
	assert.equal(rb.snapshot().other_fact_calls, 2);
	assert.throws(() => facts.endGame(g), /boom/);
	call(); // after a throw inside the fact session the flag is cleared
	assert.equal(rb.snapshot().other_fact_calls, 2);
	assert.equal(typeof BattleActions.prototype.getDamage, 'function');
});

function playOneGame(env) {
	const {encode, FrameDecoder} = require('../src/protocol');
	return new Promise((resolve, reject) => {
		const server = net.createServer(sock => {
			const dec = new FrameDecoder();
			sock.on('data', chunk => {
				for (const m of dec.push(chunk)) {
					if (m.t === 'ready') sock.write(encode({t: 'go'}));
					else if (m.t === 'decide') sock.write(encode({t: 'act', w: m.w, g: m.g, s: m.s, q: m.q, a: 0}));
					else if (m.t === 'end') sock.write(encode({t: 'stop'}));
				}
			});
		});
		server.listen(0, '127.0.0.1', () => {
			const cfg = {mode: 'play', worker: 5, gen: 1, host: '127.0.0.1', port: server.address().port, seed: 11,
				games: 1, teams: 2, facts: {mode: calcMode()}};
			const child = spawn(process.execPath, [path.join(ROOT, 'engine/src/worker.js'), JSON.stringify(cfg)],
				{stdio: ['ignore', 'ignore', 'pipe'], env});
			let err = '';
			child.stderr.on('data', d => { err += d; });
			const timer = setTimeout(() => { child.kill('SIGKILL'); reject(new Error(`timeout; stderr: ${err}`)); }, 180000);
			child.on('exit', code => { clearTimeout(timer); server.close(); resolve({code, err, pid: child.pid}); });
		});
	});
}

test('a worker with VESPASIAN_READBACK_DIR writes its readback; without it, nothing', async () => {
	const dir = tmp();
	const r = await playOneGame({...process.env, VESPASIAN_READBACK_DIR: dir});
	assert.equal(r.code, 0, r.err);
	const files = fs.readdirSync(dir).filter(f => f.endsWith('.json'));
	assert.deepEqual(files, [`worker-5-gen1-pid${r.pid}.json`]);
	const s = JSON.parse(fs.readFileSync(path.join(dir, files[0]), 'utf8'));
	assert.equal(s.format_ids[FORMAT_ID] >= 1, true, JSON.stringify(s));
	assert.deepEqual(Object.keys(s.format_ids), [FORMAT_ID]);
	assert.match(s.calculator_build_hash, /^[0-9a-f]{64}$/);
	if (switchOn()) {
		// development, a build that may not be approved: the readback names the build it loaded and never calls it approved
		assert.equal(s.calc_mode, 'verify');
		assert.equal(s.calculator_build_hash, require('../src/calc/buildhash').buildHash(ROOT));
		assert.equal(s.manifest_ok, false);
	} else if (fs.existsSync(MANIFEST)) {
		assert.equal(s.calc_mode, 'production');
		assert.equal(s.calculator_build_hash, JSON.parse(fs.readFileSync(MANIFEST, 'utf8')).build_hash);
		assert.equal(s.manifest_ok, true);
	}
	assert.equal(s.other_fact_calls, 0);
	assert.equal(s.smogon_calc_loaded, false);
	assert.equal(s.mode, 'play');

	const env = {...process.env};
	delete env.VESPASIAN_READBACK_DIR;
	const none = tmp();
	const r2 = await playOneGame(env);
	assert.equal(r2.code, 0, r2.err);
	assert.deepEqual(fs.readdirSync(none), []);
});
