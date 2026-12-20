'use strict';
// Added in U6 (adds checks; none of the tests written before the code is changed): the item handlers' cases that
// are 'not computed' by design, each with its cause, and the facts the item port relies on.
//   - the Metronome item with a count its TryMove step would change (the reference reads the stored count);
//   - Zoom Lens when whether the target still moves is hidden;
//   - a Normal Gem used next to a Symbiosis ally that holds an item;
//   - Light Ball: Pikachu is the only species of base species Pikachu in the Champions data;
//   - every item row is ported or has a reviewed status (Quick Claw, speed only, was ported by the speed unit U9).

const test = require('node:test');
const assert = require('node:assert/strict');
const {makeScenario} = require('../src/calc/scenarios');
const {set, teams} = require('../tools/calc_scenarios');
const {compareDamage} = require('../src/calc/compare');

let CALC = null;
const calc = () => (CALC ||= require('../src/calc/binding').load({mode: 'verify'}));

const CHOMP = (o = {}) => set('Garchomp', ['Dragon Claw', 'Earthquake'], o);
const SNORLAX = (o = {}) => set('Snorlax', ['Body Slam'], {evs: {hp: 32, def: 18, spd: 16}, ...o});
const CLEFABLE = (o = {}) => set('Clefable', ['Moonblast'], o);
const GENGAR = (o = {}) => set('Gengar', ['Shadow Ball'], o);

function scenario(name, setup, move, o = {}) {
	return makeScenario({name, category: 'damage_items', setup, attacker: o.attacker || 'p1a', target: o.target || 'p2a', move});
}

const why = out => (out.notComputed && out.notComputed.cause) || '';

function answer(s, input = s.input) {
	return calc().damage(input, {attacker: s.attacker, target: s.target, move: s.move, hit: s.hit});
}

test('U6 Metronome item: a count the move\'s TryMove step would change is not computed, with its cause', () => {
	// the move used again after it worked: TryMove counts up to 3 before the hit; the reference reads 2
	const again = scenario('metronome_again', teams(CHOMP({item: 'Metronome'}), GENGAR(), SNORLAX(), CLEFABLE(), [
		{op: 'volatile', slot: 'p1a', id: 'metronome', state: {lastMove: 'dragonclaw', numConsecutive: 2}},
		{op: 'moveResult', slot: 'p1a', value: true}]), 'dragonclaw');
	const plain = scenario('metronome_plain', teams(CHOMP({item: 'Metronome'}), GENGAR(), SNORLAX(), CLEFABLE()), 'dragonclaw');
	assert.ok(again.expected.rolls[15] > plain.expected.rolls[15], 'the reference boosts by the stored count');
	const out = answer(again);
	assert.match(why(out), /Metronome/);
	// another move resets the count to 0 before the hit
	const other = scenario('metronome_other', teams(CHOMP({item: 'Metronome'}), GENGAR(), SNORLAX(), CLEFABLE(), [
		{op: 'volatile', slot: 'p1a', id: 'metronome', state: {lastMove: 'earthquake', numConsecutive: 2}},
		{op: 'moveResult', slot: 'p1a', value: true}]), 'dragonclaw');
	assert.match(why(answer(other)), /Metronome/);
	// a stored count of 0 that stays 0 is computed and exact
	const c = compareDamage(plain.expected, answer(plain));
	assert.ok(c.counted && c.equal);
});

test('U6 Zoom Lens: whether the target still moves hidden (null) is not computed; 0 and 1 are exact', () => {
	const s = scenario('zoomlens', teams(set('Tyranitar', ['Rock Slide'], {item: 'Zoom Lens'}), GENGAR(), SNORLAX(), CLEFABLE()),
		'rockslide');
	const c = compareDamage(s.expected, answer(s));
	assert.ok(c.counted && c.equal);
	const hidden = JSON.parse(JSON.stringify(s.input));
	hidden.sides.p2.mons[0].willMove = null;
	const out = answer(s, hidden);
	assert.match(why(out), /Zoom Lens/);
	// the target still moving: no boost (the accuracy is Rock Slide's own 95 in Champions)
	const moving = JSON.parse(JSON.stringify(s.input));
	moving.sides.p2.mons[0].willMove = 1;
	assert.equal(answer(s, moving).accuracy, 95);
});

test('U6 Normal Gem next to a Symbiosis ally holding an item: not computed, with its cause', () => {
	const s = scenario('gem_symbiosis', teams(SNORLAX({item: 'Normal Gem'}), set('Florges', ['Moonblast'], {ability: 'Symbiosis', item: 'Life Orb'}),
		CHOMP(), CLEFABLE()), 'bodyslam');
	const out = answer(s);
	assert.match(why(out), /Symbiosis/);
});

test('U6 Light Ball: Pikachu is the only Champions species of base species Pikachu', () => {
	const {Dex} = require('pokemon-showdown');
	const D = Dex.mod('champions');
	const pika = D.species.all().filter(s => s.exists && !s.isNonstandard && s.baseSpecies === 'Pikachu').map(s => s.id);
	assert.deepEqual(pika, ['pikachu']);
});

// U9 ported Quick Claw (the speed unit's row), so the U6 exception is gone: every item row now has a status, and
// Quick Claw's is 'ported' (its one event, the fractional priority).
test('U6 every item row is ported or has a reviewed status (Quick Claw ported by U9, speed only)', () => {
	const rows = require('../../calc/data/handler-table.json').rows.filter(r => r.kind === 'item');
	const open = rows.filter(r => !r.status).map(r => r.id);
	assert.deepEqual(open, []);
	const qc = rows.find(r => r.id === 'quickclaw');
	assert.deepEqual(qc.events, ['onFractionalPriority']);
	assert.equal(qc.status, 'ported');
});
