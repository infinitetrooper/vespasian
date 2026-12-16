'use strict';
// Checks 3.9a, 3.12a-c and 3.5e at small counts (written before the code). Formal 3.9a: ≥ 40 scripted
// positions (engine/src/harness/calc_facts.js); here a handful.
//
// engine/src/calc/facts.js:
//   FACT_GROUPS = ['active', 'theirToMyBench', 'myToTheirNonActive', 'preview', 'ownMega', 'theirMega']  [C10]
//   NEUTRAL: the value every field of a fact takes when the fact is 'not computed' (identity fields aside)
//   IDENTITY_FIELDS: the fields that say which fact it is (attacker, target, move, group, targetStatus)
// engine/src/calc/index.js: computeFacts(calc, battle, side) -> {groups: {<group>: fact[] | null}}
//   a fact: {attacker, target, move, group, targetStatus?, notComputed: false | {cause}, range, rolls,
//            critRolls, certainKO, possibleKO, prob, accuracy, typeMod, faster}
//   targetStatus for their not-currently-active Pokémon: 'seen' | 'brought' | 'unseen'
//   preview: the 6-against-6 table, only at team preview; ownMega / theirMega: only while that side's Mega
//   is unused and its stone holder is alive.

const test = require('node:test');
const assert = require('node:assert/strict');
const {P2_ILLUSION, turnOne, preview} = require('./helpers/calc_fixtures');

const facts = () => require('../src/calc/facts');
const index = () => require('../src/calc/index');
const calc = () => index().openCalculator({mode: 'verify'});

const allFacts = f => Object.values(f.groups).filter(Boolean).flat();

test('3.9a the schema lists each C10 group', () => {
	assert.deepEqual(facts().FACT_GROUPS, ['active', 'theirToMyBench', 'myToTheirNonActive', 'preview', 'ownMega', 'theirMega']);
});

test('3.9a the preview table appears at team preview only; turn groups appear in turns', () => {
	const c = calc();
	const p = preview();
	const atPreview = index().computeFacts(c, p.battle, 'p1');
	assert.ok(atPreview.groups.preview && atPreview.groups.preview.length > 0, 'preview table at preview');
	p.turn('team 1234', 'team 1234');
	const atTurn = index().computeFacts(c, p.battle, 'p1');
	assert.equal(atTurn.groups.preview, null, 'no preview table after preview');
	assert.ok(atTurn.groups.active.length > 0);
	assert.ok(atTurn.groups.myToTheirNonActive.every(x => ['seen', 'brought', 'unseen'].includes(x.targetStatus)));
});

test('3.9a Mega what-if facts only while the Mega is unused and the holder is alive', () => {
	const c = calc();
	// p1 brings Charizard (Charizardite Y) and leads it.
	const b = turnOne({bring: 'team 4123'});
	const before = index().computeFacts(c, b.battle, 'p1');
	assert.ok(before.groups.ownMega && before.groups.ownMega.length > 0, 'own Mega what-if while unused');
	b.turn('move protect mega, move protect', 'move protect, move protect');
	const after = index().computeFacts(c, b.battle, 'p1');
	assert.equal(after.groups.ownMega, null, 'no own Mega what-if once used');
});

test('3.12a every fact carries the \'not computed\' marker', () => {
	const f = index().computeFacts(calc(), turnOne().battle, 'p1');
	const list = allFacts(f);
	assert.ok(list.length > 0);
	for (const x of list) assert.ok(Object.hasOwn(x, 'notComputed'), JSON.stringify(x).slice(0, 120));
});

test('3.12b / 3.12c a disguised (Illusion) target is not computed and carries only the neutral value', () => {
	// p2 leads Zoroark-Hisui (Illusion) and Milotic: while Zoroark-Hisui may be in disguise, facts against
	// p2's actives are 'not computed'.
	const b = turnOne({p2: P2_ILLUSION});
	const f = index().computeFacts(calc(), b.battle, 'p1');
	const {NEUTRAL, IDENTITY_FIELDS} = facts();
	const againstActive = f.groups.active.filter(x => x.target.startsWith('p2'));
	assert.ok(againstActive.length > 0);
	for (const x of againstActive) {
		assert.ok(x.notComputed, 'not computed');
		assert.equal(x.notComputed.cause, 'illusion');
		for (const [k, v] of Object.entries(x)) {
			if (IDENTITY_FIELDS.includes(k) || k === 'notComputed') continue;
			assert.deepEqual(v, NEUTRAL[k], `field ${k} is neutral`);
		}
	}
});

test('3.5e a single hit into an intact Focus Sash at full HP is never a certain or possible KO', () => {
	// p2 leads Farigiraf + Milotic (Focus Sash, full HP).
	const f = index().computeFacts(calc(), turnOne().battle, 'p1');
	const intoSash = f.groups.active.filter(x => x.target === 'p2b' && !x.notComputed && !x.multiHit);
	assert.ok(intoSash.length > 0);
	for (const x of intoSash) {
		assert.equal(x.certainKO, false, x.move);
		assert.equal(x.possibleKO, false, x.move);
	}
});

// ---- Added in U10: one scripted test per listed survive-at-1-HP effect of the damage step (the handler table's
// Damage rows that can keep a Pokémon standing: Focus Sash, Sturdy, Endure, Disguise; Focus Band is 'not computed'
// there, a random draw). Each checks that the hit would faint the target without the effect (the exact rolls reach
// its HP), that neither the exact facts nor either player's own view calls the KO certain, that the exact facts
// and the views that know the target's HP call it impossible, and that Showdown's own turn leaves the target
// standing.

const {P1, P2, mon} = require('./helpers/calc_fixtures');

function factOf(c, battle, side, opts, attacker, target, move) {
	const f = index().computeFacts(c, battle, side, opts);
	const x = f.groups.active.find(y => y.attacker === attacker && y.target === target && y.move === move);
	assert.ok(x, `${side} has the fact ${attacker} ${move} -> ${target}`);
	return x;
}

function slotHp(battle, slot) {
	const p = battle[slot.slice(0, 2)].active['ab'.indexOf(slot[2])];
	return {hp: p.hp, maxhp: p.maxhp};
}

/** The common assertions; `targetSide` sees the target's exact HP; `viewImpossible`: the other view too. */
function surviveCase(b, {attacker, target, move, viewImpossible = true}) {
	const c = calc();
	const targetSide = target.slice(0, 2);
	const exact = factOf(c, b.battle, targetSide, {trueSpreads: true}, attacker, target, move);
	assert.equal(exact.notComputed, false);
	assert.ok(Math.max(...exact.rolls) >= slotHp(b.battle, target).hp, 'without the effect the hit could faint the target');
	assert.equal(exact.certainKO, false, 'exact: not certain');
	assert.equal(exact.possibleKO, false, 'exact: impossible');
	for (const side of ['p1', 'p2']) {
		const v = factOf(c, b.battle, side, {}, attacker, target, move);
		assert.equal(v.notComputed, false);
		assert.equal(v.certainKO, false, `${side}'s view: not certain`);
		if (side === targetSide || viewImpossible) assert.equal(v.possibleKO, false, `${side}'s view: impossible`);
	}
}

test('3.5e Focus Sash: a hit that would faint a full-HP holder is never a certain or possible KO, and it survives', () => {
	// p1 leads Whimsicott (Focus Sash) + Garchomp; p2 leads Incineroar + Farigiraf
	const b = turnOne({bring: 'team 6123', bring2: 'team 4123'});
	surviveCase(b, {attacker: 'p2a', target: 'p1a', move: 'flareblitz'});
	b.turn('move tailwind, move protect', 'move flareblitz 1, move protect');
	assert.equal(slotHp(b.battle, 'p1a').hp, 1, 'Showdown: the holder survives at 1 HP');
});

test('3.5e Sturdy: a hit that would faint a full-HP Sturdy Pokémon is never a certain or possible KO, and it survives', () => {
	const p2 = P2.slice();
	p2[5] = mon('Forretress', {item: 'Leftovers', ability: 'Sturdy', moves: ['Protect', 'Spikes', 'Gyro Ball', 'Volt Switch']});
	// p1 leads Charizard + Garchomp; p2 leads Forretress + Milotic
	const b = turnOne({p2, bring: 'team 4123', bring2: 'team 6234'});
	surviveCase(b, {attacker: 'p1a', target: 'p2a', move: 'flamethrower'});
	b.turn('move flamethrower 1, move protect', 'move spikes, move protect');
	assert.equal(slotHp(b.battle, 'p2a').hp, 1, 'Showdown: Sturdy leaves it at 1 HP');
});

test('3.5e Endure: a hit into an enduring Pokémon is never a certain KO, impossible where its HP is known, and it survives', () => {
	const p1 = P1.slice();
	p1[5] = mon('Whimsicott', {item: '', ability: 'Infiltrator', moves: ['Protect', 'Tailwind', 'Moonblast', 'Helping Hand']});
	const b = turnOne({p1, bring: 'team 6123', bring2: 'team 4123'});
	// without Endure the hit is a certain KO
	assert.equal(factOf(calc(), b.battle, 'p1', {trueSpreads: true}, 'p2a', 'p1a', 'flareblitz').certainKO, true);
	b.battle.p1.active[0].addVolatile('endure'); // Showdown's own Endure state for this turn
	surviveCase(b, {attacker: 'p2a', target: 'p1a', move: 'flareblitz', viewImpossible: false});
	b.turn('move tailwind, move protect', 'move flareblitz 1, move protect');
	assert.equal(slotHp(b.battle, 'p1a').hp, 1, 'Showdown: it endures at 1 HP');
});

test('3.5e Disguise: a hit into an intact Disguise is never a certain KO, impossible where its HP is known, and it survives', () => {
	const p1 = P1.slice();
	p1[2] = mon('Kingambit', {item: 'Choice Band', ability: 'Defiant', nature: 'Adamant', moves: ['Protect', 'Kowtow Cleave', 'Sucker Punch', 'Iron Head']});
	const p2 = P2.slice();
	p2[5] = mon('Mimikyu', {item: 'Leftovers', ability: 'Disguise', moves: ['Protect', 'Play Rough', 'Shadow Claw', 'Swords Dance']});
	// p1 leads Kingambit + Garchomp; p2 leads Mimikyu + Milotic
	const b = turnOne({p1, p2, bring: 'team 3124', bring2: 'team 6234'});
	surviveCase(b, {attacker: 'p1a', target: 'p2a', move: 'ironhead', viewImpossible: false});
	b.turn('move ironhead 1, move protect', 'move swordsdance, move protect');
	assert.ok(slotHp(b.battle, 'p2a').hp > 0, 'Showdown: the disguise takes the hit');
});

test('3.5e Focus Band: a hit into a Focus Band holder is \'not computed\' (a random draw) and carries no KO flag', () => {
	const p2 = P2.slice();
	p2[5] = mon('Forretress', {item: 'Focus Band', ability: 'Overcoat', moves: ['Protect', 'Spikes', 'Gyro Ball', 'Volt Switch']});
	const b = turnOne({p2, bring: 'team 4123', bring2: 'team 6234'});
	for (const [side, opts] of [['p1', {trueSpreads: true}], ['p1', {}], ['p2', {}]]) {
		const x = factOf(calc(), b.battle, side, opts, 'p1a', 'p2a', 'flamethrower');
		assert.ok(x.notComputed && /Focus Band/.test(x.notComputed.cause), JSON.stringify(x.notComputed));
		assert.equal(x.certainKO, false);
		assert.equal(x.possibleKO, false);
	}
});

test('3.9a scripted positions from real games (small count): groups, targets, statuses, values, views, marker', () => {
	const r = require('../src/harness/calc_facts').positions({positions: 6, seed: 4, every: 6});
	assert.equal(r.positions, 6);
	assert.ok(r.preview >= 2 && r.turns >= 1, JSON.stringify({preview: r.preview, turns: r.turns}));
	assert.deepEqual(r.problems, {}, JSON.stringify(r.examples.slice(0, 3)));
	assert.ok(r.facts.compared > 0);
	assert.equal(r.passed, true);
});

test('3.9b a bench what-if recomputes the leaving Pokémon\'s stored stats from its spread (Power Split, Power Trick)', () => {
	// Found by the development run (seed 213189456, game cg21): a Pokémon whose stored stats a move had changed
	// (Power Split) kept them in the what-if, while Showdown's switch-out (setSpecies) recomputes them.
	const {WhatIfChecker} = require('../src/harness/calc_whatif');
	const b = turnOne({});
	const p = b.battle.p1.active[0];
	const s = p.storedStats;
	[s.atk, s.def, s.spa, s.spd] = [Math.trunc((s.atk + 300) / 2), s.atk, Math.trunc((s.spa + 250) / 2), s.def];
	const c = calc();
	const f = index().computeFacts(c, b.battle, 'p1', {trueSpreads: true});
	const bench = f.groups.theirToMyBench.filter(x => !x.notComputed && x.whatIf.pos === 0);
	assert.ok(bench.length > 0, 'some bench what-if replaces the Pokémon in position 0');
	const checker = new WhatIfChecker(c);
	checker.position(b.battle, 'p1', require('../src/calc/state').readState(b.battle, 'p1', {trueSpreads: true}));
	for (const x of bench.slice(0, 4)) {
		const r = checker.check(x);
		assert.equal(r.status, 'equal', JSON.stringify(r.diffs).slice(0, 800));
	}
});
