'use strict';
// Check 3.4d: the named speed scenarios (written before the code).
//
// calc/scenarios/speed/<name>.json: {name, topic, setup, input (true spreads), packed,
//   expected: {speeds: {slot: {stat, actionSpeed}}, order: [slot, ...]}} — expected values from the
//   reference (engine/src/reference/speed.js: Showdown's getStat('spe') and getActionSpeed on a copy, and the
//   order Showdown's queue sorts the actions into), never typed by hand.
// engine/src/calc/scenarios.js: loadAll('calc/scenarios/speed'), rebuild(scenario)
// calc.speeds(input) -> {speeds: {slot: {stat, actionSpeed}}, order: [slot, ...]} (binding, verify mode)

const test = require('node:test');
const assert = require('node:assert/strict');
const path = require('node:path');

const ROOT = path.resolve(__dirname, '..', '..');
const scenarios = () => require('../src/calc/scenarios');
const binding = () => require('../src/calc/binding');
const refSpeed = () => require('../src/reference/speed');

const NAMED = ['tailwind', 'trick_room', 'paralysis', 'speed_items', 'weather_speed_abilities', 'priority_moves',
	'mega_speed'];

test('3.4d every named speed topic has a scenario, and each passes against Showdown', () => {
	const s = scenarios();
	const all = s.loadAll(path.join(ROOT, 'calc/scenarios/speed'));
	const topics = new Set(all.map(x => x.topic));
	for (const t of NAMED) assert.ok(topics.has(t), `topic ${t}`);
	const calc = binding().load({mode: 'verify'});
	for (const x of all) {
		const {battle} = s.rebuild(x);
		const ref = refSpeed().referenceSpeeds(battle);
		assert.deepEqual(ref, x.expected, `${x.name}: committed values equal a fresh reference run`);
		assert.deepEqual(calc.speeds(x.input), x.expected, `${x.name}: calculator equals Showdown`);
	}
});

// Added in U9: the 'not computed' markers of calc.speeds [C12]. A slot whose stats are hidden (the opponent's
// spread, read without true spreads) and every slot of an opponent side that may hold a disguised Pokémon
// (Illusion) is marked with its cause; the viewer's own slots are still computed and equal Showdown's.
test('3.4 speeds marks hidden stats and a possible Illusion as not computed, with the cause', () => {
	const {buildSituation} = require('../src/calc/gen/situation');
	const {set} = require('../tools/calc_scenarios');
	const calc = binding().load({mode: 'verify'});
	const fill = [set('Pikachu', ['Thunderbolt']), set('Raichu', ['Thunderbolt'])];
	const mk = p2b => ({seed: 3, p1: [set('Garchomp', ['Dragon Claw']), set('Clefable', ['Moonblast']), ...fill],
		p2: [set('Gengar', ['Shadow Ball']), p2b, ...fill], steps: [{op: 'side', side: 'p2', id: 'tailwind'}]});
	// hidden spreads: the opponent's slots
	const a = buildSituation(mk(set('Snorlax', ['Body Slam'])));
	const ref = refSpeed().referenceSpeeds(a.battle);
	const hidden = calc.speeds(a.game.factInput('p1'));
	for (const slot of ['p2a', 'p2b']) assert.match(hidden.speeds[slot].notComputed.cause, /not known/, slot);
	for (const slot of ['p1a', 'p1b']) assert.deepEqual(hidden.speeds[slot], ref.speeds[slot], slot);
	assert.deepEqual(hidden.order, ref.order.filter(s => s.startsWith('p1')));
	// Illusion on the opponent's sheet: its slots are not computed even with true spreads known
	const b = buildSituation(mk(set('Zoroark', ['Night Daze'], {ability: 'Illusion'})));
	const refB = refSpeed().referenceSpeeds(b.battle);
	const ill = calc.speeds(b.game.factInput('p1', {trueSpreads: true}));
	for (const slot of ['p2a', 'p2b']) {
		assert.match(ill.speeds[slot].notComputed.cause, /Illusion/, slot);
		assert.match(ill.priority[slot].notComputed.cause, /Illusion/, slot);
	}
	for (const slot of ['p1a', 'p1b']) assert.deepEqual(ill.speeds[slot], refB.speeds[slot], slot);
	// the same battle from p2's own view: everything computed
	const own = calc.speeds(b.game.factInput('p2', {trueSpreads: true}));
	assert.deepEqual(own, refB);
});
