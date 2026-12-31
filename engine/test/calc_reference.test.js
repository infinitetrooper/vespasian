'use strict';
// Checks 3.13a, 3.13c and 3.13d: the exact-comparison harness can be trusted (written before the code).
//
// The reference (engine/src/reference/damage.js) is Phase 0's candidate A moved into product test code:
// Showdown's own damage function run on a copy of the battle, with only the damage roll and the critical
// hit forced. Contract:
//   const {Reference} = require('../src/reference/damage');
//   const ref = new Reference(battle);            // reads the live battle once (toJSON); never changes it
//   ref.damage({attacker: 'p1a', target: 'p2a', move: 'dragonclaw', hit = 1}) ->
//     {kind: 'damage' | 'immune' | 'nodamage',
//      rolls: int[16] | null, critRolls: int[16] | null,     // getDamage's value; index i = roll 85 + i %
//      dealt: int[16] | null, critDealt: int[16] | null,     // after Showdown's Damage event and the HP cap
//      typeMod: int, accuracy: int | true, otherRandom: int, handlers: string[]}
//   ref.copies                                    // battle copies made so far
// The comparison (engine/src/calc/compare.js):
//   compareDamage(refResult, calcResult) -> {counted, equal, diffs: [{field, index, ref, calc}], reason?}
//   new Tally(); tally.add(cmp); tally.error(err); tally.notComputed(cause); tally.summary ->
//     {compared, mismatches, uncounted, errors, notComputed, passed}
//   passed = compared > 0 && mismatches === 0 && uncounted === 0 && errors === 0
// The harness (engine/src/harness/calc_compare.js):
//   compareCases({cases: [{battle, attacker, target, move, hit?}], calculator, readInput?}) -> tally.summary
//   (readInput(battle, side) gives the calculator's input; default: the state reader with true spreads)

const test = require('node:test');
const assert = require('node:assert/strict');
require('./helpers/tmp'); // os.tmpdir() is in the repo's tmp/
const {turnOne, snapshot, Battle} = require('./helpers/calc_fixtures');
const stubs = require('./helpers/calc_stub');

const reference = () => require('../src/reference/damage');
const compare = () => require('../src/calc/compare');
const harness = () => require('../src/harness/calc_compare');

/**
 * An independent forcing of the same quantity: a fresh copy of the battle, Showdown's own random draw
 * replaced (random(16) answers 15 - i, which is the roll 85 + i %; any other draw throws), the crit set
 * on the move, then Showdown's getDamage. Different mechanism from the reference's (which replaces the
 * randomizer), same intended result.
 */
function direct(snap, attSlot, moveId, tgtSlot, i, crit) {
	const copy = Battle.fromJSON(snap);
	copy.send = () => {};
	const at = s => copy[s.slice(0, 2)].active['ab'.indexOf(s[2])];
	const att = at(attSlot), tgt = at(tgtSlot);
	const move = copy.dex.getActiveMove(moveId);
	move.willCrit = crit;
	copy.setActiveMove(move, att, tgt);
	copy.random = (m, n) => {
		if (m === 16 && n === undefined) return 15 - i;
		throw new Error(`unexpected random draw (${m}, ${n})`);
	};
	return copy.actions.getDamage(att, tgt, move, true);
}

test('3.13c reference: 16 rolls and 16 crit rolls equal an independent forcing of Showdown\'s own draw', () => {
	const b = turnOne();
	const snap = snapshot(b.battle);
	const {Reference} = reference();
	const r = new Reference(b.battle).damage({attacker: 'p1a', target: 'p2a', move: 'dragonclaw'});
	assert.equal(r.kind, 'damage');
	assert.equal(r.rolls.length, 16);
	assert.equal(r.critRolls.length, 16);
	for (let i = 0; i < 16; i++) {
		assert.equal(r.rolls[i], direct(snap, 'p1a', 'dragonclaw', 'p2a', i, false), `roll ${i}`);
		assert.equal(r.critRolls[i], direct(snap, 'p1a', 'dragonclaw', 'p2a', i, true), `crit roll ${i}`);
	}
	for (let i = 1; i < 16; i++) assert.ok(r.rolls[i] >= r.rolls[i - 1], 'rolls run from lowest to highest');
	assert.equal(r.otherRandom, 0, 'nothing but the roll and the crit is drawn');
	assert.ok(Number.isInteger(r.typeMod));
	assert.equal(r.dealt.length, 16);
	assert.equal(r.critDealt.length, 16);
});

test('3.13c reference: an immunity is reported as a value, not skipped', () => {
	const b = turnOne();
	const {Reference} = reference();
	// Rotom-Wash's Thunderbolt into its own partner Garchomp (Ground): Showdown's getDamage returns false.
	assert.equal(direct(snapshot(b.battle), 'p1b', 'thunderbolt', 'p1a', 0, false), false);
	const r = new Reference(b.battle).damage({attacker: 'p1b', target: 'p1a', move: 'thunderbolt'});
	assert.equal(r.kind, 'immune');
	assert.equal(r.rolls, null);
	assert.equal(r.critRolls, null);
});

test('3.13c reference: the live battle and its random-number state are unchanged (small count)', () => {
	const b = turnOne();
	const before = snapshot(b.battle);
	const {Reference} = reference();
	const ref = new Reference(b.battle);
	const calls = [
		['p1a', 'p2a', 'dragonclaw'], ['p1a', 'p2b', 'earthquake'], ['p1a', 'p2a', 'rockslide'],
		['p1b', 'p2b', 'thunderbolt'], ['p1b', 'p2a', 'hydropump'], ['p1b', 'p1a', 'thunderbolt'],
	];
	for (let k = 0; k < 20; k++) {
		const [attacker, target, move] = calls[k % calls.length];
		ref.damage({attacker, target, move});
	}
	assert.equal(snapshot(b.battle), before, 'live battle (random-number state included) unchanged');
	assert.ok(ref.copies >= 1, 'the reference works on copies');
});

test('3.13d compareDamage: equal lists are counted and equal; a difference is named', () => {
	const {compareDamage} = compare();
	const ref = {kind: 'damage', rolls: [...Array(16).keys()], critRolls: [...Array(16).keys()].map(x => x + 50),
		typeMod: 0, accuracy: 100};
	const same = compareDamage(ref, {...ref, notComputed: false});
	assert.equal(same.counted, true);
	assert.equal(same.equal, true);
	const off = {...ref, rolls: ref.rolls.map((x, i) => (i === 3 ? x + 1 : x)), notComputed: false};
	const d = compareDamage(ref, off);
	assert.equal(d.counted, true);
	assert.equal(d.equal, false);
	assert.ok(d.diffs.some(x => x.field === 'rolls' && x.index === 3));
});

test('3.13d tally: only complete comparisons count; a skipped or errored comparison fails the run', () => {
	const {compareDamage, Tally} = compare();
	const ref = {kind: 'damage', rolls: new Array(16).fill(7), critRolls: new Array(16).fill(9), typeMod: 0, accuracy: 100};
	const good = new Tally();
	good.add(compareDamage(ref, {...ref, notComputed: false}));
	assert.equal(good.summary.passed, true);

	assert.equal(new Tally().summary.passed, false, 'nothing compared is not a pass');

	const skipped = new Tally();
	skipped.add(compareDamage(ref, {...ref, notComputed: false}));
	const shortCmp = compareDamage(ref, {...ref, rolls: new Array(15).fill(7), notComputed: false});
	assert.equal(shortCmp.counted, false, '15 values: not counted');
	skipped.add(shortCmp);
	assert.equal(skipped.summary.uncounted, 1);
	assert.equal(skipped.summary.passed, false);

	const errored = new Tally();
	errored.add(compareDamage(ref, {...ref, notComputed: false}));
	errored.error(new Error('planted'));
	assert.equal(errored.summary.errors, 1);
	assert.equal(errored.summary.passed, false);
});

test('3.13a the harness fails against a stub calculator', () => {
	const b = turnOne();
	const cases = [
		{battle: b.battle, attacker: 'p1a', target: 'p2a', move: 'dragonclaw'},
		{battle: b.battle, attacker: 'p1b', target: 'p2b', move: 'thunderbolt'},
	];
	const readInput = () => ({});
	const s = harness().compareCases({cases, calculator: stubs.zeros, readInput});
	assert.equal(s.passed, false);
	assert.ok(s.mismatches >= 2, 'every stubbed attack is a mismatch');
	const s2 = harness().compareCases({cases, calculator: stubs.short, readInput});
	assert.equal(s2.passed, false);
	assert.ok(s2.uncounted >= 1);
	const s3 = harness().compareCases({cases, calculator: stubs.throwing, readInput});
	assert.equal(s3.passed, false);
	assert.ok(s3.errors >= 1);
});

// Added in U1 (adds a check, loosens none): the harness is discriminating, not a harness that always fails.
// An "oracle" calculator that answers with Showdown's own values passes; each stub fails for its own reason.
test('3.13a (added) the harness passes an oracle answering with Showdown\'s own values, and names each stub\'s fault', () => {
	const b = turnOne();
	const before = snapshot(b.battle);
	const cases = [
		{battle: b.battle, attacker: 'p1a', target: 'p2a', move: 'dragonclaw'},
		{battle: b.battle, attacker: 'p1b', target: 'p2b', move: 'thunderbolt'},
		{battle: b.battle, attacker: 'p1b', target: 'p1a', move: 'thunderbolt'}, // immune: compared as a value
	];
	const {Reference} = reference();
	const oracle = {binding: 'oracle', damage: (battle, q) => ({...new Reference(battle).damage(q), notComputed: false})};
	const ok = harness().compareCases({cases, calculator: oracle, readInput: battle => battle, dealt: true});
	assert.equal(ok.passed, true, JSON.stringify(ok.examples));
	assert.equal(ok.compared, 3);
	const z = harness().compareCases({cases, calculator: stubs.zeros, readInput: () => ({})});
	assert.deepEqual([z.compared, z.mismatches, z.uncounted, z.errors], [3, 3, 0, 0]);
	const s = harness().compareCases({cases, calculator: stubs.short, readInput: () => ({})});
	assert.deepEqual([s.compared, s.uncounted, s.errors], [0, 3, 0]);
	const t = harness().compareCases({cases, calculator: stubs.throwing, readInput: () => ({})});
	assert.deepEqual([t.compared, t.errors], [0, 3]);
	const marked = {damage: () => ({kind: 'damage', rolls: null, critRolls: null, typeMod: null, accuracy: true,
		notComputed: {cause: 'planted'}})};
	const n = harness().compareCases({cases, calculator: marked, readInput: () => ({})});
	assert.equal(n.notComputed, 3);
	assert.equal(n.passed, false, 'nothing compared is not a pass');
	assert.equal(snapshot(b.battle), before, 'the harness leaves the live battle unchanged');
});

test('3.13d (added) a calculator that changes the live battle fails the run', () => {
	const b = turnOne();
	const {Reference} = reference();
	const meddling = {damage: (battle, q) => {
		const r = new Reference(battle).damage(q);
		battle.p1.active[0].hp -= 1; // a calculator must only read
		return {...r, notComputed: false};
	}};
	const s = harness().compareCases({cases: [{battle: b.battle, attacker: 'p1a', target: 'p2a', move: 'dragonclaw'}],
		calculator: meddling, readInput: battle => battle});
	assert.equal(s.passed, false);
	assert.ok(s.errors >= 1);
});

test('3.13c (added) the formal-count harness at a small count: live battle unchanged, forcing agrees, progress lines', () => {
	const fs = require('node:fs');
	const os = require('node:os');
	const path = require('node:path');
	const p = path.join(fs.mkdtempSync(path.join(os.tmpdir(), 'vesp-ref-')), 'progress.jsonl');
	const r = require('../src/harness/calc_reference').run({checks: 40, seed: 7, progressPath: p, progressEveryS: 0});
	assert.equal(r.checks, 40);
	assert.equal(r.liveUnchanged, 40, 'live battle and random-number state unchanged');
	assert.equal(r.errors, 0);
	assert.equal(r.forcingAgree, r.forcingCompared, 'the reference equals an independent forcing of Showdown\'s draw');
	assert.ok(r.forcingCompared > 0);
	assert.equal(r.otherRandomCases, 0);
	assert.equal(r.passed, true);
	const lines = fs.readFileSync(p, 'utf8').trim().split('\n').map(l => JSON.parse(l));
	assert.equal(lines[lines.length - 1].done, 40);
	assert.ok(lines.every(l => l.check === '3.13c' && l.target === 40));
});

test('3.13c (added) a damage roll that depends on another random draw is counted, never hidden', () => {
	// Fickle Beam doubles its power on a 30% chance (randomChance(3, 10)) inside the damage calculation. Since the
	// user's decision (decisions.md row "Phase 3 3.13c: random draws other than the damage roll, critical hit and
	// tie order", Option A) the reference walks that draw: both outcomes are run, each on its own copy, the draw is
	// counted (otherDraws) and named (randomEffects), and because the two outcomes differ the result is flagged
	// randomDisagree, so 3.13c can never pass over it unseen (it passes only on a listed 'not computed' answer).
	const {mon} = require('./helpers/calc_fixtures');
	const {P1} = require('./helpers/calc_fixtures');
	const P1F = [mon('Hydrapple', {item: 'Choice Specs', ability: 'Regenerator', moves: ['Fickle Beam', 'Protect', 'Draco Meteor', 'Giga Drain']}),
		...P1.slice(1)];
	const b = turnOne({p1: P1F});
	const {Reference} = reference();
	const r = new Reference(b.battle).damage({attacker: 'p1a', target: 'p2a', move: 'ficklebeam'});
	assert.equal(r.otherRandom, 0, 'no draw left to the generator');
	assert.ok(r.otherDraws > 0, `otherDraws ${r.otherDraws}`);
	assert.equal(r.otherOutcomes, 2, 'double power and not');
	assert.equal(r.randomDisagree, true, 'power 80 and 160 give different values');
	assert.deepEqual(r.randomEffects, ['move:ficklebeam']);
	assert.ok(r.handlers.includes('move:ficklebeam'));
});
