'use strict';
// U13 finish (3.13c), user decision 2026-12-16 (decisions.md row "Phase 3 3.13c: random draws other than the damage
// roll, critical hit and tie order", Option A): every random draw on the reference's copy other than the roll, the
// crit and a tie order is answered with every value it can take, each on its own fresh copy
// (engine/src/reference/damage.js). A check passes by proof when every outcome gives the same output (a hit into a
// Substitute: the Substitute's own roll and crit are drawn while the hit is prepared), and otherwise only when the
// calculator answers 'not computed' with its cause (Fickle Beam's 30% double power); a computed answer fails.

const test = require('node:test');
const assert = require('node:assert/strict');
const {buildSituation} = require('../src/calc/gen/situation');
const {Reference, Recorder, instrumentedCopy, snapshotString} = require('../src/reference/damage');
const {compareDamage} = require('../src/calc/compare');
const {otherDrawVerdict, direct} = require('../src/harness/calc_reference');

const mon = (species, moves, extra = {}) => ({name: '', species, item: '', ability: 'Run Away', moves, nature: 'Serious',
	gender: '', evs: {hp: 2, atk: 32, def: 0, spa: 32, spd: 0, spe: 0}, ivs: {hp: 31, atk: 31, def: 31, spa: 31, spd: 31, spe: 31},
	level: 50, ...extra});
const FILL = [mon('Pikachu', ['Thunderbolt']), mon('Raichu', ['Thunderbolt'])];

function situation(p1a, steps = []) {
	return buildSituation({seed: 1, p1: [p1a, mon('Snorlax', ['Body Slam']), ...FILL],
		p2: [mon('Snorlax', ['Body Slam']), mon('Gengar', ['Shadow Ball']), ...FILL], steps});
}

const calculator = () => require('../src/calc/binding').load({mode: 'verify'});

/** The calculator's answer for a check, as the 3.13c harness asks it. */
function asker(game, calc, req) {
	return () => {
		const input = game.factInput(req.attacker.slice(0, 2), {trueSpreads: true});
		return {answer: calc.damage(input, {...req, hit: 1}), plain: () => calc.damage(input, {...req, hit: 1})};
	};
}

/** The 32 values of the independent forcing, as the 3.13c harness makes them. */
function forced(battle, req) {
	const snap = snapshotString(battle);
	const norm = v => (typeof v === 'number' || v === false ? v : null);
	const out = {rolls: [], critRolls: []};
	for (const crit of [false, true]) {
		for (let i = 0; i < 16; i++) out[crit ? 'critRolls' : 'rolls'].push(norm(direct(snap, req.attacker, req.target, req.move, 1, i, crit)));
	}
	return out;
}

test('3.13c other draws: Fickle Beam passes only as \'not computed\' and fails if the calculator gives a number', () => {
	const {game, battle} = situation(mon('Hydrapple', ['Fickle Beam'], {ability: 'Regenerator'}));
	const req = {attacker: 'p1a', target: 'p2a', move: 'ficklebeam'};
	const before = JSON.stringify(battle.toJSON());
	const r = new Reference(battle).damage(req);
	assert.equal(JSON.stringify(battle.toJSON()), before, 'the live battle is unchanged');
	assert.equal(r.kind, 'damage');
	assert.equal(r.otherRandom, 0, 'no draw left to the generator');
	assert.ok(r.otherDraws >= 33, `the chance is walked for every value (${r.otherDraws})`);
	assert.equal(r.otherOutcomes, 2);
	assert.equal(r.randomDisagree, true, 'power 80 and 160 give different values');
	assert.equal(r.tiesDisagree, false);
	assert.deepEqual(r.randomEffects, ['move:ficklebeam']);
	// the lists are the first outcome (the chance answered true: double power); the independent forcing agrees
	assert.deepEqual(forced(battle, req), {rolls: r.rolls, critRolls: r.critRolls});

	// the real calculator: 'not computed' with its cause -> the check passes, listed as 'not computed'
	const calc = calculator();
	const v = otherDrawVerdict(r, asker(game, calc, req));
	assert.equal(v.status, 'notComputed');
	assert.match(v.cause, /Fickle Beam/);

	// a calculator that gives a number fails the check (with the first outcome's values, or the other outcome's)
	const numbers = {...r, notComputed: false};
	for (const answer of [numbers, {...numbers, rolls: r.rolls.map(x => Math.floor(x / 2))}]) {
		assert.equal(otherDrawVerdict(r, () => ({answer})).status, 'computed');
		const cmp = compareDamage(r, answer);
		assert.equal(cmp.counted, true);
		assert.equal(cmp.equal, false, 'a computed answer against outcomes that disagree is a mismatch');
		assert.ok(cmp.diffs.some(d => d.field === 'randomOutcomes'));
	}
	// 'not computed' with no cause is not enough
	assert.equal(otherDrawVerdict(r, () => ({answer: {notComputed: true}})).status, 'computed');
	// an Illusion cause is looked behind: the same input without the Illusion flag must be 'not computed' too
	const ill = {notComputed: {cause: 'Illusion: the Pokémon may be disguised [C12]'}};
	assert.equal(otherDrawVerdict(r, () => ({answer: ill, plain: () => numbers})).status, 'computed');
	assert.equal(otherDrawVerdict(r, () => ({answer: ill, plain: () => ({notComputed: {cause: 'x'}})})).cause, 'x');
});

test('3.13c other draws: a hit into a Substitute passes by proof (every outcome of its own roll and crit agrees)', () => {
	const {game, battle} = situation(mon('Garchomp', ['Dragon Claw']), [{op: 'volatile', slot: 'p2a', id: 'substitute'}]);
	const req = {attacker: 'p1a', target: 'p2a', move: 'dragonclaw'};
	const before = JSON.stringify(battle.toJSON());
	const r = new Reference(battle).damage(req);
	assert.equal(JSON.stringify(battle.toJSON()), before, 'the live battle is unchanged');
	assert.equal(r.kind, 'damage');
	assert.equal(r.otherRandom, 0, 'no draw left to the generator');
	assert.equal(r.otherOutcomes, 32, 'the Substitute\'s own 16 rolls times crit or not');
	assert.ok(r.otherDraws >= 32 * 32, `every value walks every outcome (${r.otherDraws})`);
	assert.equal(r.randomDisagree, false);
	assert.deepEqual(r.randomEffects, ['condition:substitute']);
	assert.deepEqual(forced(battle, req), {rolls: r.rolls, critRolls: r.critRolls});
	let asked = false;
	const v = otherDrawVerdict(r, () => { asked = true; return {answer: null}; });
	assert.equal(v.status, 'proof');
	assert.equal(asked, false, 'a proof needs no calculator answer');
	// and the calculator's computed answer equals Showdown's (all outcomes agree, so the value is exact)
	const calc = calculator();
	const out = calc.damage(game.factInput('p1', {trueSpreads: true}), {...req, hit: 1});
	assert.equal(compareDamage(r, out).equal, true);
});

test('3.13c other draws: with no other draw the verdict is \'none\'', () => {
	const {battle} = situation(mon('Garchomp', ['Dragon Claw']));
	const r = new Reference(battle).damage({attacker: 'p1a', target: 'p2a', move: 'dragonclaw'});
	assert.equal(r.otherDraws, 0);
	assert.equal(r.otherOutcomes, 1);
	assert.equal(otherDrawVerdict(r, () => { throw new Error('not asked'); }).status, 'none');
});

test('3.13c other draws: a draw of a fraction is never walked (counted); integer draws and chances are', () => {
	const {battle} = situation(mon('Garchomp', ['Dragon Claw']));
	// a draw of a fraction has no finite set of outcomes: left to the generator and counted (3.13c requires 0)
	const rec = new Recorder();
	const copy = instrumentedCopy(snapshotString(battle), rec);
	rec.tie = {plan: [], pos: 0, ranges: [], kinds: []};
	copy.prng.random();
	assert.equal(rec.otherRandom, 1);
	// an integer draw and a chance are walked, never drawn
	copy.prng.random(5);
	copy.prng.randomChance(1, 2);
	copy.prng.randomChance(3, 3);
	assert.equal(rec.otherRandom, 1);
	assert.deepEqual(rec.tie.ranges, [5, 2, 1], 'random(5): 5 answers; a 1-in-2 chance: 2; a certain one: 1');
	rec.tie = null;
});

test('3.13c other draws: the 3.13c harness fails with a stub calculator that never answers \'not computed\'', () => {
	// development seed 1500 (registered): its first 40 checks hold 2 Fickle Beam checks
	const {run} = require('../src/harness/calc_reference');
	const stub = {damage: () => ({kind: 'damage', notComputed: false})};
	const bad = run({checks: 40, seed: 1500, calculator: stub});
	assert.equal(bad.randomComputed, 2);
	assert.equal(bad.passed, false);
	assert.ok(bad.examples.some(e => e.move === 'ficklebeam' && /calculator answer computed/.test(e.type)));
	const good = run({checks: 40, seed: 1500});
	assert.equal(good.randomComputed, 0);
	assert.equal(good.passedNotComputed, 2);
	assert.equal(good.otherRandomCases, 0);
	assert.equal(good.forcingSkipped, 0, 'every check is cross-checked by the independent forcing');
	assert.equal(good.passed, true);
});
