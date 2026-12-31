'use strict';
// Checks 3.17c-e, 3.19a-b and 3.21 at small counts (written before the code).
//
// engine/src/calc/binding.js:
//   load({mode = 'production', addonPath = DEFAULT_ADDON, manifestPath = MANIFEST_PATH} = {}) -> calc
//     mode 'production': calc/manifest.json must match the installed Showdown (commit and every file's
//       sha256) and the addon's build hash; mode 'verify' (Phase 3 harnesses only): the installed Showdown
//       must match the port list calc/data/sources.json. Any failure throws CalcLoadError with .code
//       'ADDON' (addon missing or unloadable), 'MANIFEST' (Showdown differs) or 'BUILD' (build hash differs).
//   calc.binding === 'napi-rs'; calc.buildHash(); calc.planted === false; calc.damage(input, request)
// engine/src/calc/manifest.js:
//   showdownState(files) -> {showdown_commit, files: {relPath: sha256}}   (of the installed Showdown)
//   checkManifest({manifest, showdownDir?, buildHash?}) -> {ok, reasons: string[]}
//   SOURCES_PATH (calc/data/sources.json: {showdown_commit, files: {relPath: sha256}})
// engine/src/calc/buildhash.js: buildHash(root) -> 64 hex characters (same as vespasian/calc/buildhash.py)
// engine/src/worker.js: config {facts: {mode, addon?, manifest?}} -> the calculator is loaded at start-up;
//   if it can't be, the worker writes a clear message naming the fact calculator to stderr and exits with a
//   non-zero code before playing anything (never plays on without facts).

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
require('./helpers/tmp'); // os.tmpdir() is in the repo's tmp/
const {spawnSync} = require('node:child_process');
const {Worker} = require('node:worker_threads');
const {turnOne} = require('./helpers/calc_fixtures');

const ROOT = path.resolve(__dirname, '..', '..');
const binding = () => require('../src/calc/binding');
const manifest = () => require('../src/calc/manifest');
const buildhash = () => require('../src/calc/buildhash');
const state = () => require('../src/calc/state');

function tmpdir() { return fs.mkdtempSync(path.join(os.tmpdir(), 'vesp-calc-')); }

test('3.17d a missing addon is refused with a clear error (code ADDON, names the path)', () => {
	const missing = path.join(tmpdir(), 'missing.node');
	const {load, CalcLoadError} = binding();
	assert.throws(() => load({mode: 'production', addonPath: missing}), err => {
		assert.ok(err instanceof CalcLoadError);
		assert.equal(err.code, 'ADDON');
		assert.match(err.message, /missing\.node/);
		return true;
	});
});

test('3.19a / 3.19b an altered checksum or an altered commit is refused, with a clear reason', () => {
	const m = manifest();
	const sources = JSON.parse(fs.readFileSync(m.SOURCES_PATH, 'utf8'));
	const files = Object.keys(sources.files);
	assert.ok(files.length > 0, 'the port list names the Showdown files the calculator was ported from');
	const current = m.showdownState(files);
	assert.equal(current.showdown_commit, '54ec6f0868122a11932f820f89494ad6acb0f733');
	assert.equal(m.checkManifest({manifest: current}).ok, true, 'the installed Showdown matches its own state');

	const altered = JSON.parse(JSON.stringify(current));
	altered.files[files[0]] = '0'.repeat(64);
	const r1 = m.checkManifest({manifest: altered});
	assert.equal(r1.ok, false);
	assert.ok(r1.reasons.some(x => x.includes(files[0])), 'the reason names the file');

	const other = JSON.parse(JSON.stringify(current));
	other.showdown_commit = 'f'.repeat(40);
	const r2 = m.checkManifest({manifest: other});
	assert.equal(r2.ok, false);
	assert.ok(r2.reasons.some(x => /commit/i.test(x)), 'the reason names the commit');
});

test('3.19a production load refuses a manifest that does not match (code MANIFEST)', () => {
	const m = manifest();
	const sources = JSON.parse(fs.readFileSync(m.SOURCES_PATH, 'utf8'));
	const current = m.showdownState(Object.keys(sources.files));
	const bad = {...current, showdown_commit: 'f'.repeat(40), build_hash: buildhash().buildHash(ROOT)};
	const p = path.join(tmpdir(), 'manifest.json');
	fs.writeFileSync(p, JSON.stringify(bad));
	const {load, CalcLoadError} = binding();
	assert.throws(() => load({mode: 'production', manifestPath: p}), err => {
		assert.ok(err instanceof CalcLoadError);
		assert.equal(err.code, 'MANIFEST');
		return true;
	});
});

test('3.17d a worker that cannot load the calculator stops with a clear message and plays nothing', () => {
	const cfg = {mode: 'play', worker: 0, gen: 0, host: '127.0.0.1', port: 9, seed: 1, games: 1, teams: 1,
		facts: {mode: 'production', addon: path.join(tmpdir(), 'missing.node')}};
	const r = spawnSync(process.execPath, [path.join(ROOT, 'engine/src/worker.js'), JSON.stringify(cfg)],
		{encoding: 'utf8', timeout: 30000});
	assert.notEqual(r.status, 0);
	assert.match(r.stderr, /fact calculator/i);
	assert.match(r.stderr, /missing\.node/);
});

test('3.17e / 3.21 the verify-mode handle is the napi-rs addon and carries the source build hash', () => {
	const calc = binding().load({mode: 'verify'});
	assert.equal(calc.binding, 'napi-rs');
	assert.equal(calc.planted, false);
	assert.match(calc.buildHash(), /^[0-9a-f]{64}$/);
	assert.equal(calc.buildHash(), buildhash().buildHash(ROOT), 'the loaded build is the source tree\'s build');
});

test('3.17c same input, same output: three runs and two worker threads, bit for bit', async () => {
	const b = turnOne();
	const input = state().readState(b.battle, 'p1', {trueSpreads: true});
	const req = {attacker: 'p1a', target: 'p2a', move: 'dragonclaw'};
	const calc = binding().load({mode: 'verify'});
	const outs = [0, 1, 2].map(() => JSON.stringify(calc.damage(input, req)));
	assert.equal(outs[1], outs[0]);
	assert.equal(outs[2], outs[0]);
	const code = `
		const {parentPort, workerData} = require('node:worker_threads');
		const calc = require(${JSON.stringify(path.join(ROOT, 'engine/src/calc/binding'))}).load({mode: 'verify'});
		parentPort.postMessage(JSON.stringify(calc.damage(workerData.input, workerData.req)));`;
	const fromThread = () => new Promise((resolve, reject) => {
		const w = new Worker(code, {eval: true, workerData: {input, req}});
		w.once('message', resolve);
		w.once('error', reject);
	});
	const [t1, t2] = await Promise.all([fromThread(), fromThread()]);
	assert.equal(t1, outs[0]);
	assert.equal(t2, outs[0]);
});
