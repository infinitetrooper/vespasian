'use strict';
// V3's inputs builder gives today's inputs, byte for byte: a few games of engine/src/harness/inputs_identity.js in every
// mode and with every kind of team. The full comparison, and what it found, are in docs/inputs.md. Contract of the builder:
// engine/src/inputs/index.js. Skipped where the builder was not built (nothing uses it yet, so vespasian.ops.bootstrap
// does not build it): python -m vespasian.rsinputs.build.

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const identity = require('../src/harness/inputs_identity');
const inputs = require('../src/inputs');

const built = {skip: !fs.existsSync(inputs.ADDON) && 'the inputs builder is not built'};

test('the same legal choices, input rows, and places as today', built, async () => {
	const r = await identity.run({games: 18, seed: 11});
	assert.deepEqual(r.examples.filter(e => e.what !== 'refused by both'), []);
	assert.equal(identity.failed(r), false);
	assert.ok(r.hidden > 0 && r.previews === 36);
	for (const mode of identity.MODES) assert.ok(r.by[mode] > 50, `${mode}: ${r.by[mode]} decisions`);
});

for (const control of Object.keys(identity.CONTROLS)) {
	test(`the comparison sees a fault put in on purpose: ${control}`, built, async () => {
		// what only guesses or refusals show needs games with them
		const r = await identity.run({games: control === 'reset' ? 8 : 4, seed: 9, control,
			modes: ['belief', 'reset'].includes(control) ? ['believed'] : identity.MODES, teams: ['generator', 'legal']});
		assert.ok(identity.failed(r));
	});
}

test('an add-on built from other sources is refused', () => {
	const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'inputs-'));
	try {
		const addonPath = path.join(dir, 'old.js');
		fs.writeFileSync(addonPath, "exports.buildHash = () => 'another';");
		assert.throws(() => inputs.load({addonPath}), /built from other sources/);
		assert.throws(() => inputs.load({addonPath: path.join(dir, 'none.node')}), /does not exist/);
	} finally {
		fs.rmSync(dir, {recursive: true});
	}
});

test('a seat refuses what it cannot write, and says why', built, () => {
	const seat = inputs.load().seat({side: 'p1', closed: false, hideNames: false});
	assert.throws(() => seat.encode(null, null), /./);
	assert.throws(() => seat.reset('x'), /./);
});
