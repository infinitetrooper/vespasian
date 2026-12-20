'use strict';
// Check 3.11d (written before the code, in calc_narrowing.test.js; moved unchanged into its own file at the merge
// of U9, U11 and U13 so that Node runs it beside the small narrowing run and the fast suite stays near its
// 5-minute target). Formal: >= 30 named scenarios covering the plan's 17 topics.
//
// calc/scenarios/narrowing/<name>.json: {name, topic, setup, observations, expected: {...}} computed with
// Showdown's own code (engine/tools/calc_scenarios.js), never typed by hand.

const test = require('node:test');
const assert = require('node:assert/strict');
const path = require('node:path');

const ROOT = path.resolve(__dirname, '..', '..');
const narrow = () => require('../src/harness/calc_narrow');
const scenarios = () => require('../src/calc/scenarios');

const PLAN_TOPICS = ['tailwind', 'trick_room', 'paralysis', 'speed_items', 'speed_abilities', 'stat_changes',
	'priority', 'speed_ties', 'move_order_effects', 'damage_rolls', 'critical_hits', 'spread_reduction', 'screens',
	'weather', 'terrain', 'damage_items_abilities', 'multi_hit'];

test('3.11d at least 30 named narrowing scenarios covering every topic, all passing', () => {
	assert.deepEqual([...narrow().TOPICS].sort(), [...PLAN_TOPICS].sort());
	const all = scenarios().loadAll(path.join(ROOT, 'calc/scenarios/narrowing'));
	assert.ok(all.length >= 30, `${all.length} named scenarios`);
	const topics = new Set(all.map(x => x.topic));
	for (const t of PLAN_TOPICS) assert.ok(topics.has(t), `topic ${t}`);
	const failed = all.filter(x => !narrow().runNamed(x).passed).map(x => x.name);
	assert.deepEqual(failed, []);
});
