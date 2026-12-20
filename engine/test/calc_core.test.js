'use strict';
// Added in U4 (adds checks; none of the tests written before the code is changed): the situation setup refuses
// what does not take effect, the reference records constant handlers and owner rows, the Illusion rule touches
// only facts on the opponent's side, and the real-game harness compares plain attacks exactly.

const test = require('node:test');
const assert = require('node:assert/strict');
const {buildSituation, SetupError} = require('../src/calc/gen/situation');
const {set, teams} = require('../tools/calc_scenarios');
const {Reference} = require('../src/reference/damage');
const {rowKeyOf} = require('../src/harness/calc_coverage');
const {compareDamage} = require('../src/calc/compare');

const plain = (steps = []) => teams(set('Garchomp', ['Dragon Claw', 'Rock Slide']), set('Gengar', ['Shadow Ball']),
	set('Snorlax', ['Body Slam']), set('Clefable', ['Moonblast']), steps);

test('situation setup: a step that does not take effect is refused, never ignored', () => {
	assert.throws(() => buildSituation(plain([{op: 'mega', slot: 'p1a'}])), SetupError); // no stone
	assert.throws(() => buildSituation(plain([{op: 'item', slot: 'p1a', item: 'Not An Item'}])), SetupError);
	assert.throws(() => buildSituation(plain([{op: 'nonsense'}])), SetupError);
	const {battle} = buildSituation(plain([{op: 'boosts', slot: 'p1a', boosts: {atk: 2}}, {op: 'hp', slot: 'p2a', hp: 50}]));
	assert.equal(battle.p1.active[0].boosts.atk, 2);
	assert.equal(battle.p2.active[0].hp, 50);
});

test('reference: a constant handler (Battle Armor) is recorded; embedded conditions map to their owner rows', () => {
	const st = teams(set('Garchomp', ['Dragon Claw']), set('Gengar', ['Shadow Ball']),
		set('Snorlax', ['Body Slam'], {ability: 'Battle Armor'}), set('Clefable', ['Moonblast']),
		[{op: 'side', side: 'p2', id: 'reflect'}]);
	const {battle} = buildSituation(st);
	const r = new Reference(battle).damage({attacker: 'p1a', target: 'p2a', move: 'dragonclaw'});
	assert.ok(r.handlers.includes('ability:battlearmor'), r.handlers.join(','));
	assert.deepEqual(r.critRolls, r.rolls, 'Battle Armor: no critical hit');
	assert.ok(r.handlers.includes('condition:reflect'));
	assert.equal(rowKeyOf('condition:reflect'), 'move:reflect');
	assert.equal(rowKeyOf('condition:sunnyday'), 'condition:sunnyday');
	assert.equal(rowKeyOf('ability:battlearmor'), 'ability:battlearmor');
});

// Changed after formal run 2 (3.2 seed 2952512504, game cg36): a hit between the viewer's own Pokémon is no longer
// computed while the opponent may hold a disguised Pokémon (the disguise can change the number of foes standing and
// the foes' abilities and items such a hit reads; the production fact path never asks for it and marks every fact
// under the flag). The exactness check of the old test is kept: with the flag cleared the answer equals Showdown's.
test('Illusion [C12]: every fact is not computed while the opponent may hold a disguise; with the flag cleared a hit on the own partner is exact', () => {
	const st = {seed: 1, p1: [set('Garchomp', ['Earthquake', 'Dragon Claw']), set('Snorlax', ['Body Slam']), set('Pikachu', ['Thunderbolt']),
		set('Raichu', ['Thunderbolt'])], p2: [set('Snorlax', ['Body Slam']), set('Clefable', ['Moonblast']),
		set('Zoroark-Hisui', ['Shadow Ball'], {ability: 'Illusion'}), set('Pikachu', ['Thunderbolt'])], steps: []};
	const {game, battle} = buildSituation(st);
	const calc = require('../src/calc/binding').load({mode: 'verify'});
	const input = game.factInput('p1', {trueSpreads: true});
	const marked = calc.damage(input, {attacker: 'p1a', target: 'p1b', move: 'earthquake'});
	assert.match(marked.notComputed.cause, /Illusion/);
	const cleared = JSON.parse(JSON.stringify(input));
	cleared.sides.p2.illusion = false;
	const own = calc.damage(cleared, {attacker: 'p1a', target: 'p1b', move: 'earthquake'});
	assert.equal(own.notComputed, false);
	const ref = new Reference(battle).damage({attacker: 'p1a', target: 'p1b', move: 'earthquake'});
	assert.equal(compareDamage(ref, own).equal, true);
	const foe = calc.damage(input, {attacker: 'p1a', target: 'p2a', move: 'dragonclaw'});
	assert.match(foe.notComputed.cause, /Illusion/);
});

test('3.2a real games, plain development option: attacks compared, 0 mismatches', async () => {
	const r = await require('../src/harness/calc_games').run({games: 2, seed: 9, plain: true});
	assert.ok(r.attacks.compared > 0, 'attacks were compared');
	assert.equal(r.attacks.mismatches, 0);
	assert.equal(r.attacks.errors, 0);
	assert.equal(r.attacks.uncounted, 0);
	assert.ok(r.notBuilt.length > 0 ? r.passed === false : true, 'a part not built yet fails the run');
});
