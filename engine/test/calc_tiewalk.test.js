'use strict';
// U13 finish (3.13c): the reference's forced-order walk over Showdown's tie shuffles (engine/src/reference/damage.js
// _walk; decisions.md row "Phase 3 3.13c: Showdown's tie shuffles in the reference", Option B). Reflect and Light
// Screen up on one side tie on onAnyModifyDamage, so Battle.speedSort shuffles them: every order is run on its own
// copy and must give identical outputs; no draw is left to the copy's generator (otherRandom 0).

const test = require('node:test');
const assert = require('node:assert/strict');
const {buildSituation} = require('../src/calc/gen/situation');
const {Reference} = require('../src/reference/damage');
const {compareDamage} = require('../src/calc/compare');

const mon = (species, moves, extra = {}) => ({name: '', species, item: '', ability: 'Run Away', moves, nature: 'Serious',
	gender: '', evs: {hp: 2, atk: 32, def: 0, spa: 32, spd: 0, spe: 0}, ivs: {hp: 31, atk: 31, def: 31, spa: 31, spd: 31, spe: 31},
	level: 50, ...extra});

function screens(move) {
	return buildSituation({seed: 1, p1: [mon('Garchomp', [move]), mon('Snorlax', ['Body Slam']), mon('Pikachu', ['Thunderbolt']),
		mon('Raichu', ['Thunderbolt'])], p2: [mon('Gengar', ['Shadow Ball']), mon('Snorlax', ['Body Slam']), mon('Pikachu', ['Thunderbolt']),
		mon('Raichu', ['Thunderbolt'])], steps: [{op: 'side', side: 'p2', id: 'reflect'}, {op: 'side', side: 'p2', id: 'lightscreen'}]});
}

test('3.13c tie walk: Reflect and Light Screen tied: both orders run, identical, no other random draw', () => {
	for (const move of ['Earthquake', 'Dragon Pulse']) {
		const {battle} = screens(move);
		const before = JSON.stringify(battle.toJSON());
		const r = new Reference(battle).damage({attacker: 'p1a', target: 'p2b', move: move.toLowerCase().replace(/ /g, '')});
		assert.equal(JSON.stringify(battle.toJSON()), before, 'the live battle is unchanged');
		assert.equal(r.kind, 'damage');
		assert.equal(r.otherRandom, 0, 'the tie shuffle is walked, not drawn');
		assert.equal(r.tieOrders, 2, 'two orders of the tied pair');
		assert.ok(r.tieDraws > 0);
		assert.equal(r.tiesDisagree, false);
		assert.ok(r.handlers.includes('condition:reflect') && r.handlers.includes('condition:lightscreen'));
	}
});

test('3.13c tie walk: with no tie, one order and no tie draw', () => {
	const fill = [mon('Pikachu', ['Thunderbolt']), mon('Raichu', ['Thunderbolt'])];
	const {battle} = buildSituation({seed: 1, p1: [mon('Garchomp', ['Earthquake']), mon('Snorlax', ['Body Slam']), ...fill],
		p2: [mon('Gengar', ['Shadow Ball']), mon('Snorlax', ['Body Slam']), ...fill], steps: []});
	const r = new Reference(battle).damage({attacker: 'p1a', target: 'p2b', move: 'earthquake'});
	assert.equal(r.tieOrders, 1);
	assert.equal(r.tieDraws, 0);
	assert.equal(r.otherRandom, 0);
});

test('3.13c tie walk: a reference whose orders disagree makes a computed answer a mismatch', () => {
	const {battle} = screens('Earthquake');
	const r = new Reference(battle).damage({attacker: 'p1a', target: 'p2b', move: 'earthquake'});
	const calc = {...r, notComputed: false};
	assert.equal(compareDamage(r, calc).equal, true);
	const cmp = compareDamage({...r, tiesDisagree: true}, calc);
	assert.equal(cmp.counted, true);
	assert.equal(cmp.equal, false);
	assert.equal(cmp.diffs[0].field, 'tieOrders');
	assert.equal(compareDamage({...r, tiesDisagree: true}, {notComputed: {cause: 'tie'}}).counted, false);
});
