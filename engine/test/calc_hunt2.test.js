'use strict';
// Bug hunt round 2 (docs/verification/phase-3.md, "Bug hunt"): Beat Up into a Substitute.
//
// Found by the hunt's diff slice 20261216T205312-diff-1 (seed 3312909329, situation 12871): Maushold's Beat Up,
// hit 4 of 4, into a Ceruledge behind a Substitute. The reference threw "Cannot read properties of undefined
// (reading 'set')" inside Showdown's own Beat Up basePowerCallback: no ally was left on move.allies.
//
// Showdown (pinned commit, sim/battle-actions.ts hitStepMoveHitLoop): for hit k the loop sets move.hit = k, and
// hits 1..k-1 have each taken exactly one ally off move.allies, BEFORE spreadMoveHit runs the move's own TryHit
// and the TryPrimaryHit event. A Substitute's onTryPrimaryHit computes the hit with its own getDamage (taking
// ally k-1) and returns HIT_SUBSTITUTE, so no second getDamage is made for that target in that hit. Hit k's
// damage therefore always comes from ally k-1, Substitute or not.
//
// The reference ran TryPrimaryHit before it set move.hit and took the earlier hits' allies off, then made the
// value's own getDamage on the same move: Substitute's getDamage had already taken one ally, so the value read
// ally k (one too far: a power Showdown never uses for hit k) and, on the last hit, none at all.

const test = require('node:test');
const assert = require('node:assert/strict');
const {Reference} = require('../src/reference/damage');
const {compareDamage} = require('../src/calc/compare');
const {buildSituation} = require('../src/calc/gen/situation');
const FOUND = require('./fixtures/found_situations.json');
const {set, teams} = require('../tools/calc_scenarios');

const calc = () => require('../src/calc/binding').load({mode: 'verify'});

// p1: Garchomp (Beat Up), Snorlax, then the fill Pikachu and Raichu: four allies with four different powers
// (5 + base Attack / 10: 18, 16, 10, 14). p2a: a plain Snorlax, with or without a Substitute.
const setup = withSub => teams(set('Garchomp', ['Beat Up']), set('Snorlax', ['Body Slam']),
	set('Snorlax', ['Body Slam']), set('Clefable', ['Moonblast']),
	withSub ? [{op: 'volatile', slot: 'p2a', id: 'substitute'}] : []);

/** The situation found, built from its own setup (fixtures/found_situations.json: a seed's situation changes with the
 * handler table's rows). */
const foundSituation = f => ({...f, ...buildSituation(f.setup)});

test('hunt 2: the reference\'s Beat Up into a Substitute, hit k, takes ally k-1 (as without one), every hit', () => {
	const plain = buildSituation(setup(false)).battle;
	const sub = buildSituation(setup(true)).battle;
	assert.ok(sub.p2.active[0].volatiles.substitute, 'p2a is behind a Substitute');
	const q = hit => ({attacker: 'p1a', target: 'p2a', move: 'beatup', hit});
	for (let hit = 1; hit <= 4; hit++) {
		const a = new Reference(plain).damage(q(hit));
		const b = new Reference(sub).damage(q(hit));
		assert.equal(a.kind, 'damage');
		assert.equal(b.kind, 'damage', `hit ${hit}`);
		assert.deepEqual(b.rolls, a.rolls, `hit ${hit}: rolls`);
		assert.deepEqual(b.critRolls, a.critRolls, `hit ${hit}: crit rolls`);
	}
	// the four hits are four different powers, so a hit read from the wrong ally cannot pass unseen
	const firsts = [1, 2, 3, 4].map(hit => new Reference(plain).damage(q(hit)).rolls[15]);
	assert.equal(new Set(firsts).size, 4, JSON.stringify(firsts));
});

test('hunt 2: the calculator computes Beat Up into a Substitute and equals the reference (front hits); bench hits keep their own cause', () => {
	const c = calc();
	const {game, battle} = buildSituation(setup(true));
	for (let hit = 1; hit <= 4; hit++) {
		const q = {attacker: 'p1a', target: 'p2a', move: 'beatup', hit};
		const ref = new Reference(battle).damage(q);
		const out = c.damage(game.factInput('p1', {trueSpreads: true}), q);
		const cmp = compareDamage(ref, out);
		if (hit <= 2) {
			assert.ok(cmp.counted && cmp.equal, `hit ${hit}: ${JSON.stringify(cmp.diffs || cmp.reason || cmp.notComputed)}`);
		} else {
			// hits 3 and 4 come from the bench (Pikachu, Raichu: different powers, and the bench order is not in the input)
			assert.equal(cmp.notComputed, 'Beat Up: the hit comes from a benched ally, and the bench order is not in the input');
		}
	}
});

test('hunt 2 (the situation found): seed 3312909329 situation 12871, Beat Up hit 4 of 4 into a Substitute, no error', () => {
	const sit = foundSituation(FOUND.hunt2);
	assert.equal(sit.move, 'beatup');
	assert.equal(sit.hit, 4);
	assert.ok(sit.battle.p2.active[0].volatiles.substitute);
	const ref = new Reference(sit.battle).damage({attacker: sit.attacker, target: sit.target, move: sit.move, hit: sit.hit});
	assert.equal(ref.kind, 'damage');
	const out = calc().damage(sit.game.factInput(sit.viewer, {trueSpreads: true}),
		{attacker: sit.attacker, target: sit.target, move: sit.move, hit: sit.hit});
	const cmp = compareDamage(ref, out);
	// hit 4 comes from the bench (Drampa after Basculegion): 'not computed' for the bench order, never an error
	assert.ok((cmp.counted && cmp.equal) || cmp.notComputed === 'Beat Up: the hit comes from a benched ally, and the bench order is not in the input',
		JSON.stringify(cmp));
});
