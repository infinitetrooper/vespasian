'use strict';
// Check 3.13b: at least 20 deliberately wrong variants of the calculator are each caught (written before
// the code).
//
// The plant points are compiled in only with the cargo feature `planted`, into a separate addon
// (calc/target/release/vespasian_calc_planted.node); the production addon has none.
// engine/src/harness/calc_planted.js:
//   list() -> [{id, description}]   e.g. a rounding step moved, two modifiers swapped, one item left out,
//                                   one roll off by 1, a critical hit ignored, spread reduction skipped
//   run({only?}) -> {plants: [{id, caught, caughtBy}], caught, total}
//     each plant is switched on alone in the planted addon and the suite (scenarios + a small differential
//     run on a fixed development seed) must report at least one mismatch.

const test = require('node:test');
const assert = require('node:assert/strict');

const planted = () => require('../src/harness/calc_planted');
const binding = () => require('../src/calc/binding');

test('3.13b at least 20 distinct planted errors, each described', () => {
	const list = planted().list();
	assert.ok(list.length >= 20, `${list.length} plants`);
	assert.equal(new Set(list.map(p => p.id)).size, list.length);
	for (const p of list) assert.ok(p.description && p.description.length > 0, p.id);
});

test('3.13b every planted error is caught by the suite', () => {
	const r = planted().run();
	assert.ok(r.total >= 20);
	assert.deepEqual(r.plants.filter(p => !p.caught).map(p => p.id), []);
	assert.equal(r.caught, r.total);
});

test('3.13b the production addon carries no plants', () => {
	const calc = binding().load({mode: 'verify'});
	assert.equal(calc.planted, false);
	assert.throws(() => calc.setPlant(1));
});
