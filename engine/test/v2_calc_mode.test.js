'use strict';
// V2 package W0b: engine/src/calc/mode.js, the one place in JavaScript that reads VESPASIAN_CALC_VERIFY (development
// only). Written before the code. Contract:
//   switchOn() -> true only when the variable is exactly '1'
//   calcMode() -> 'verify' with the switch; without it 'production' once calc/manifest.json exists, else 'verify'
//   asked(mode) -> 'verify' with the switch; without it the mode asked for
// Every place that picks the calculator's mode gives the same answer as calcMode, in a process of its own here, once
// with a manifest that names another build (production must refuse it) and once with one that names this build.

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
require('./helpers/tmp'); // os.tmpdir() is in the repo's tmp/
const {spawnSync} = require('node:child_process');

const ROOT = path.resolve(__dirname, '..', '..');
const SWITCH = 'VESPASIAN_CALC_VERIFY';
const manifest = require('../src/calc/manifest');
const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'vespasian-calc-mode-'));
test.after(() => fs.rmSync(dir, {recursive: true, force: true}));

function write(name, buildHash) {
	const sources = JSON.parse(fs.readFileSync(manifest.SOURCES_PATH, 'utf8'));
	const p = path.join(dir, name);
	fs.writeFileSync(p, JSON.stringify({...manifest.showdownState(Object.keys(sources.files)), build_hash: buildHash}));
	return p;
}
const OTHER = write('other.json', 'f'.repeat(64));
const NAMED = write('named.json', require('../src/calc/buildhash').buildHash(ROOT));
const NONE = path.join(dir, 'none.json');

/** Runs `body` (an expression giving the mode, or throwing) with the manifest at `file` and the variable at `value`. */
function modeIn(body, file, value) {
	const env = {...process.env};
	delete env[SWITCH];
	if (value !== null) env[SWITCH] = value;
	const r = spawnSync(process.execPath, ['-e', `
		require('./engine/src/calc/manifest').MANIFEST_PATH = ${JSON.stringify(file)};
		const binding = require('./engine/src/calc/binding'), load = binding.load;
		// the loader's own default was read before the path was changed: pass it on; the mode is the caller's
		binding.load = o => load({...o, manifestPath: ${JSON.stringify(file)}});
		let out;
		try { out = ${body}; } catch (e) { out = 'refused ' + e.code; }
		process.stdout.write('RESULT ' + out);`], {cwd: ROOT, env, encoding: 'utf8'});
	const m = /RESULT (.*)$/.exec(r.stdout) ||
		(r.status === 4 && /not be loaded: fact calculator not loaded \((\w+)\)/.exec(r.stderr) || []).map(x => `refused ${x}`);
	// (the builder's service does not throw: it says why and ends with exit code 4)
	assert.ok(m[1], r.stdout + r.stderr);
	return m[1];
}

const PLACES = {
	'the max-damage bot': "require('./engine/src/bots/maxdamage').botCalculator().mode",
	'the bot\'s fact path': "require('./engine/src/bot/factpath').loadCalc().mode",
	'the bot\'s fact path, asked for production': "require('./engine/src/bot/factpath').loadCalc('production').mode",
	'the position tools': "require('./engine/tools/positions4').facts().calc.mode",
	'the builder\'s judge': "require('./engine/src/teambuilder/service').loadEngine().session.calc.mode",
	'the encoder comparison': "require('./engine/tools/encoder_identity').factSession().calc.mode",
};

for (const [name, body] of Object.entries(PLACES)) {
	test(`${name}: verify mode only with the switch, and production still refuses another build`, () => {
		for (const value of [null, '', '0', 'true']) {
			assert.equal(modeIn(body, OTHER, value), 'refused BUILD', `value ${value}`);
		}
		assert.equal(modeIn(body, NAMED, null), 'production');
		assert.equal(modeIn(body, OTHER, '1'), 'verify');
		assert.equal(modeIn(body, NAMED, '1'), 'verify');
	});
}

test('the mode helper: only the value 1, and no manifest gives verify as before', () => {
	const calcMode = "require('./engine/src/calc/mode').calcMode()";
	const asked = "['production', 'verify'].map(require('./engine/src/calc/mode').asked).join()";
	for (const value of [null, '', '0', 'true', '11']) {
		assert.equal(modeIn(calcMode, OTHER, value), 'production');
		assert.equal(modeIn(calcMode, NONE, value), 'verify');
		assert.equal(modeIn(asked, OTHER, value), 'production,verify');
	}
	assert.equal(modeIn(calcMode, OTHER, '1'), 'verify');
	assert.equal(modeIn(asked, OTHER, '1'), 'verify,verify');
});

test('the loader itself does not read the switch: asked for production it refuses another build', () => {
	const body = "require('./engine/src/calc/binding').load({mode: 'production'}).mode";
	assert.equal(modeIn(body, OTHER, '1'), 'refused BUILD');
	assert.equal(modeIn(body, NAMED, '1'), 'production');
});

test('no other source reads the variable', () => {
	const found = [];
	(function walk(d) {
		for (const e of fs.readdirSync(d, {withFileTypes: true})) {
			const p = path.join(d, e.name);
			if (e.isDirectory()) walk(p);
			else if (e.name.endsWith('.js') && new RegExp(`^[^/]*\\b${SWITCH}\\b`, 'm').test(fs.readFileSync(p, 'utf8'))) found.push(path.relative(ROOT, p));
		}
	})(path.join(ROOT, 'engine/src'));
	assert.deepEqual(found, ['engine/src/calc/mode.js']); // comments left out
});
