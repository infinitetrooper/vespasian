'use strict';
// Check 3.7, smoke only (written before the code). The pass mark (≥ F = 800 (was 978) decisions per second that carry
// facts, uncached, 8 workers, full load, 10 minutes) is applied only in the formal run, through Phase 1's
// throughput setup with the facts option (vespasian/bench/throughput.py); this test checks the in-worker
// measurement runs and reports what the plan asks for.
//
// engine/src/harness/calc_bench.js:
//   run({seconds, seed}) -> {factDecisions, factDecisionsPerS, allDecisionsPerS, caching: false,
//     costSplit: {stateRead, modifiers, rolls, probabilities, narrowing} (microseconds per fact decision)}
//   Every decision with more than one legal option gets the whole C10/C11 fact scope, uncached.

const test = require('node:test');
const assert = require('node:assert/strict');

const bench = () => require('../src/harness/calc_bench');

test('3.7 smoke: facts are computed uncached at every model decision and the cost is split as the plan asks', async () => {
	const r = await bench().run({seconds: 3, seed: 1});
	assert.equal(r.caching, false);
	assert.ok(r.factDecisions > 0);
	assert.ok(r.factDecisionsPerS > 0);
	assert.ok(r.allDecisionsPerS >= r.factDecisionsPerS);
	assert.deepEqual(Object.keys(r.costSplit).sort(), ['modifiers', 'narrowing', 'probabilities', 'rolls', 'stateRead']);
	for (const v of Object.values(r.costSplit)) assert.ok(Number.isFinite(v) && v >= 0);
});
