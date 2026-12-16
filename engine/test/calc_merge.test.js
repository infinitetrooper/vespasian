'use strict';
// Added at the U6-U8 merge (adds checks; none of the tests written before the code is changed): the cases where
// the item, ability and move units' handlers meet, that are 'not computed' by design (each with its cause) or
// rely on a reviewed fact.
//   - a berry eaten in the hit next to a Symbiosis ally holding Focus Sash (target at full HP) or Focus Band;
//   - Unburden is a speed-only row for damage answers (its onAfterUseItem only adds its speed volatile).

const test = require('node:test');
const assert = require('node:assert/strict');
const {makeScenario} = require('../src/calc/scenarios');
const {set, teams} = require('../tools/calc_scenarios');
const {compareDamage} = require('../src/calc/compare');

let CALC = null;
const calc = () => (CALC ||= require('../src/calc/binding').load({mode: 'verify'}));
const why = out => (out.notComputed && out.notComputed.cause) || '';
const ARCANINE = () => set('Arcanine', ['Flamethrower'], {evs: {hp: 2, spa: 32, spe: 32}, nature: 'Modest'});
const METAGROSS = o => set('Metagross', ['Iron Head'], {evs: {hp: 32, atk: 32, def: 2}, nature: 'Adamant', ...o});
const GENGAR = () => set('Gengar', ['Shadow Ball']);

function scenario(name, setup, move) {
	return makeScenario({name, category: 'damage_items', setup, attacker: 'p1a', target: 'p2a', move});
}
const answer = s => calc().damage(s.input, {attacker: s.attacker, target: s.target, move: s.move, hit: s.hit});

test('merge U6-U8: a berry eaten next to a Symbiosis ally holding Focus Sash (full HP) or Focus Band is not computed', () => {
	const s = scenario('symbiosis_focussash', teams(ARCANINE(), GENGAR(), METAGROSS({item: 'Occa Berry'}),
		set('Florges', ['Moonblast'], {ability: 'Symbiosis', item: 'Focus Sash'})), 'flamethrower');
	assert.match(why(answer(s)), /Symbiosis/);
	// Focus Band (its reference draws a random number, so the battle is the Sash one with the ally's item swapped)
	const band = JSON.parse(JSON.stringify(s.input));
	const ally = band.sides.p2.mons[band.sides.p2.active[1]];
	assert.equal(ally.item, 'focussash');
	ally.item = 'focusband';
	// (Focus Band's own row is 'not computed' [C12] wherever it is present, so that cause may come first)
	assert.match(why(calc().damage(band, {attacker: s.attacker, target: s.target, move: s.move, hit: s.hit})), /Symbiosis|Focus Band/);
	// the same ally holding Focus Sash, target below full HP: computed and exact (a named scenario checks it too)
	const low = scenario('symbiosis_sash_low', teams(ARCANINE(), GENGAR(), METAGROSS({item: 'Occa Berry'}),
		set('Florges', ['Moonblast'], {ability: 'Symbiosis', item: 'Focus Sash'}), [{op: 'hp', slot: 'p2a', hp: 30}]), 'flamethrower');
	const c = compareDamage(low.expected, answer(low), {dealt: true});
	assert.ok(c.counted && c.equal);
	// no berry eaten (not super effective): Symbiosis does nothing, computed
	const none = scenario('symbiosis_no_berry', teams(ARCANINE(), GENGAR(), METAGROSS({item: 'Shuca Berry'}),
		set('Florges', ['Moonblast'], {ability: 'Symbiosis', item: 'Focus Sash'})), 'flamethrower');
	const c2 = compareDamage(none.expected, answer(none), {dealt: true});
	assert.ok(c2.counted && c2.equal);
});

test('merge U6-U8: Unburden\'s only non-speed handler adds its speed volatile, and nothing else reads that volatile', () => {
	const {Dex} = require('pokemon-showdown');
	const ab = Dex.mod('champions').abilities.get('unburden');
	assert.match(ab.onAfterUseItem.toString(), /^onAfterUseItem\(item, pokemon\) \{\s*if \(pokemon !== this\.effectState\.target\) return;\s*pokemon\.addVolatile\("unburden"\);\s*\}$/);
	assert.deepEqual(Object.keys(ab.condition).filter(k => k.startsWith('on')), ['onModifySpe']);
	const row = require('../../calc/data/handler-table.json').rows.find(r => r.kind === 'ability' && r.id === 'unburden');
	assert.deepEqual([...row.events].sort(), ['condition.onModifySpe', 'onAfterUseItem']);
	const s = scenario('unburden', teams(ARCANINE(), GENGAR(), METAGROSS({item: 'Occa Berry', ability: 'Unburden'}),
		set('Florges', ['Moonblast'])), 'flamethrower');
	const c = compareDamage(s.expected, answer(s), {dealt: true});
	assert.ok(c.counted && c.equal);
});

test('merge U6-U8 (found at seed 900): a resist berry or Disguise behind a Substitute is not computed; the Substitute\'s HP is not in the input', () => {
	// the reference cannot run these (Substitute's own getDamage draws a damage roll), so the battle is built without
	// the Substitute and the volatile is added to the calculator's input
	const withSub = (s, slot = 'p2a') => {
		const inp = JSON.parse(JSON.stringify(s.input));
		const side = inp.sides[slot.slice(0, 2)];
		side.mons[side.active[slot[2] === 'a' ? 0 : 1]].volatiles.push({id: 'substitute', layers: null, stat: '', move: '', count: null, multiplier: null});
		return calc().damage(inp, {attacker: s.attacker, target: s.target, move: s.move, hit: s.hit});
	};
	const berry = scenario('sub_berry', teams(ARCANINE(), GENGAR(), METAGROSS({item: 'Occa Berry'}), set('Florges', ['Moonblast'])), 'flamethrower');
	assert.match(why(withSub(berry)), /Substitute/);
	const disguise = makeScenario({name: 'sub_disguise', category: 'damage_abilities', attacker: 'p1a', target: 'p2a', move: 'shadowball',
		setup: teams(set('Gengar', ['Shadow Ball']), ARCANINE(), set('Mimikyu', ['Play Rough'], {ability: 'Disguise'}), set('Florges', ['Moonblast']))});
	assert.match(why(withSub(disguise)), /Substitute/);
	// a berry that would not be eaten anyway (another type) leaves the value computed, with no berry
	const other = scenario('sub_berry_other', teams(ARCANINE(), GENGAR(), METAGROSS({item: 'Shuca Berry'}), set('Florges', ['Moonblast'])), 'flamethrower');
	const out = withSub(other);
	assert.equal(why(out), '');
	assert.deepEqual(out.rolls, other.expected.rolls);
});

test('merge U6-U8: the real-game run reports the share toward the 1% cap with Illusion-only attacks apart (C12 Illusion outside the 1% cap)', async () => {
	const r = await require('../src/harness/calc_games').run({games: 2, seed: 5});
	assert.ok(Number.isInteger(r.notComputedIllusionOnly));
	assert.ok(Number.isInteger(r.notComputedIllusionAlsoOther.count));
	const illusion = Object.entries(r.attacks.notComputedCauses).filter(([c]) => /Illusion/.test(c)).reduce((a, [, n]) => a + n, 0);
	assert.equal(r.notComputedIllusionOnly + r.notComputedIllusionAlsoOther.count, illusion);
	const total = r.attacks.compared + r.attacks.notComputed;
	assert.equal(r.notComputedCapShare, total ? (r.attacks.notComputed - r.notComputedIllusionOnly) / total : 0);
	assert.ok(r.notComputedCapShare <= r.notComputedShare);
});
