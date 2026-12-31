'use strict';
// V3's inputs builder gives today's inputs, byte for byte: a few games of engine/src/harness/inputs_identity.js in every
// mode and with every kind of team. The full comparison, and what it found, are in docs/inputs.md. Contract of the builder:
// engine/src/inputs/index.js. Skipped where the builder was not built (vespasian.ops.bootstrap does not build it): python -m vespasian.rsinputs.build.

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
require('./helpers/tmp'); // os.tmpdir() is in the repo's tmp/
const identity = require('../src/harness/inputs_identity');
const inputs = require('../src/inputs');

const PACK = path.join(__dirname, '../../data/packs/md-v2');
const files = {buckets: path.join(PACK, 'buckets.json.gz'), sets: path.join(PACK, 'sets.json.gz')};
const built = {skip: !fs.existsSync(inputs.ADDON) && 'the inputs builder is not built'};

test('the same reading of every line, legal choices, input rows, and places as today', built, async () => {
	const r = await identity.run({games: 24, seed: 11});
	assert.deepEqual(r.examples, []);
	assert.equal(identity.failed(r), false);
	assert.ok(r.hidden > 0 && r.previews === 48 && r.states.same > 5000);
	for (const mode of identity.MODES) assert.ok(r.by[mode] > 50, `${mode}: ${r.by[mode]} decisions`);
});

for (const control of Object.keys(identity.CONTROLS)) {
	test(`the comparison sees a fault put in on purpose: ${control}`, built, async () => {
		// (what a player chose shows by itself where it is not what the lines say)
		const r = await identity.run(control === 'choice' ? {games: 16, seed: 9, control, teams: ['illusion', 'rare']} :
			{games: 4, seed: 9, control, teams: ['generator', 'legal']});
		assert.ok(identity.failed(r));
	});
}

test('an add-on built from other sources is refused', () => {
	const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'inputs-'));
	try {
		const addonPath = path.join(dir, 'old.js');
		fs.writeFileSync(addonPath, "exports.buildHash = () => 'another';");
		assert.throws(() => inputs.load({...files, addonPath}), /built from other sources/);
		assert.throws(() => inputs.load({...files, addonPath: path.join(dir, 'none.node')}), /does not exist/);
	} finally {
		fs.rmSync(dir, {recursive: true});
	}
});

test('a player refuses what it cannot read, and says why', built, () => {
	const next = inputs.load(files);
	assert.throws(() => next.player({side: 'p1', team: 'Nobody|', closed: false, hideNames: false}).rows(), /./);
	const player = next.player({side: 'p1', team: 'Milotic||leftovers|marvelscale|scald||||||50|', closed: false, hideNames: false});
	assert.throws(() => player.ask(null), /./);
});
