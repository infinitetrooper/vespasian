'use strict';
// Checks 3.15a, 3.15b, 3.15d and 3.6a (for the reader) at small counts (written before the code).
//
// The state reader (engine/src/calc/state.js):
//   readState(battle, side, {trueSpreads = false} = {}) -> input   a plain, JSON-serialisable object:
//     {side, turn, field: {weather, terrain, ...}, sides: {p1: {...}, p2: {...}}}
//     sides[s].mons[k] for each Pokémon the player may know of (own team in battle; the opponent's open
//     sheet), each with at least {speciesId, hp, maxhp, hpPercent, stats, spread, boosts, item, ability,
//     status, types}; sides[s].active = [index | null, index | null] into mons.
//     The opponent's stats and spread are null unless trueSpreads is set (test-only option, used by the
//     exact checks "with the true spreads known"); the opponent's exact hp and maxhp likewise.
//   INPUT_FIELDS: string[]   every field path the calculator receives (3.15c reads it)
// It reads raw fields only and never runs a Showdown event; the battle is unchanged afterwards.
// game.js: Game.factInput(side, opts) calls readState with its own battle (only game.js touches it).
// engine/src/calc/pack.js: packState(input) -> {ints: Int32Array, ...}; unpackState(packed) -> input.
// engine/src/harness/calc_state.js: compareInputToBattle(input, battle, side, {trueSpreads}) -> {mismatches: []}
// engine/src/reference/rebuild.js (test only): rebuildBattle(input) -> a fresh Showdown Battle built from the
//   input alone (true spreads supplied in it).

const test = require('node:test');
const assert = require('node:assert/strict');
const {P1, P2, withSpread, turnOne, preview, snapshot} = require('./helpers/calc_fixtures');

const state = () => require('../src/calc/state');
const pack = () => require('../src/calc/pack');
const stateHarness = () => require('../src/harness/calc_state');
const rebuild = () => require('../src/reference/rebuild');
const reference = () => require('../src/reference/damage');

test('3.6a / 3.15a reading the state changes nothing and equals the battle object field by field', () => {
	const b = turnOne();
	const before = snapshot(b.battle);
	for (const side of ['p1', 'p2']) {
		const input = state().readState(b.battle, side);
		assert.equal(snapshot(b.battle), before, 'battle unchanged by the reader');
		assert.equal(input.side, side);
		assert.deepEqual(stateHarness().compareInputToBattle(input, b.battle, side).mismatches, []);
		const own = input.sides[side];
		const ownActive = b.battle[side].active;
		for (let slot = 0; slot < 2; slot++) {
			const m = own.mons[own.active[slot]];
			assert.equal(m.speciesId, ownActive[slot].species.id);
			assert.equal(m.hp, ownActive[slot].hp);
			assert.equal(m.maxhp, ownActive[slot].maxhp);
			assert.deepEqual(m.stats, {...ownActive[slot].storedStats});
		}
	}
});

test('3.15d the opponent\'s spread is absent unless trueSpreads is asked for (test-only option)', () => {
	const b = turnOne();
	const input = state().readState(b.battle, 'p1');
	for (const m of input.sides.p2.mons) {
		assert.equal(m.stats, null);
		assert.equal(m.spread, null);
	}
	const t = state().readState(b.battle, 'p1', {trueSpreads: true});
	const opp = t.sides.p2;
	for (let slot = 0; slot < 2; slot++) {
		assert.deepEqual(opp.mons[opp.active[slot]].stats, {...b.battle.p2.active[slot].storedStats});
	}
	assert.deepEqual(stateHarness().compareInputToBattle(t, b.battle, 'p1', {trueSpreads: true}).mismatches, []);
});

test('3.15d pairs that differ only in the opponent\'s hidden spread give identical input', () => {
	const a = preview({p2: withSpread(P2, {evs: {hp: 32, atk: 0, def: 32, spa: 0, spd: 2, spe: 0}, nature: 'Bold'})});
	const c = preview({p2: withSpread(P2, {evs: {hp: 0, atk: 32, def: 0, spa: 2, spd: 0, spe: 32}, nature: 'Jolly'})});
	assert.deepEqual(state().readState(a.battle, 'p1'), state().readState(c.battle, 'p1'), 'at team preview');
	a.turn('team 1234', 'team 1234');
	c.turn('team 1234', 'team 1234');
	// Start of turn 1: no lead has a switch-in effect, so nothing the spread decides has been shown yet
	// (a turn of moves would show the move order, which the spread can change; the formal 3.15d pairs
	// come from Phase 1's pair builder, which checks the player's request and view are byte-identical).
	assert.deepEqual(state().readState(a.battle, 'p1'), state().readState(c.battle, 'p1'), 'at the start of turn 1');
});

test('3.15a the Game reads the input through factInput (only game.js touches the battle)', () => {
	const {Game} = require('../src/game');
	const {Teams} = require('pokemon-showdown');
	const {validated} = require('./helpers/calc_fixtures');
	const g = new Game({gameId: 't', seed: 11, teams: {p1: Teams.pack(validated(P1)), p2: Teams.pack(validated(P2))}});
	g.choose('p1', 'team 1234');
	g.choose('p2', 'team 1234');
	const input = g.factInput('p1');
	assert.deepEqual(input, state().readState(g.battle, 'p1'));
});

test('pack / unpack round trip is lossless and INPUT_FIELDS is a non-empty list of paths', () => {
	const b = turnOne();
	const input = state().readState(b.battle, 'p1', {trueSpreads: true});
	const packed = pack().packState(input);
	assert.ok(packed.ints instanceof Int32Array);
	assert.deepEqual(pack().unpackState(packed), input);
	const fields = state().INPUT_FIELDS;
	assert.ok(Array.isArray(fields) && fields.length > 0);
	for (const f of fields) assert.equal(typeof f, 'string');
});

test('3.15b round trip: a battle rebuilt from the input alone gives the same reference damage', () => {
	const b = turnOne();
	const input = state().readState(b.battle, 'p1', {trueSpreads: true});
	const rebuilt = rebuild().rebuildBattle(input);
	const {Reference} = reference();
	const r0 = new Reference(b.battle), r1 = new Reference(rebuilt);
	for (const [attacker, target, move] of [['p1a', 'p2a', 'dragonclaw'], ['p1b', 'p2b', 'hydropump'],
		['p1a', 'p2b', 'rockslide'], ['p1b', 'p1a', 'thunderbolt']]) {
		const x = r0.damage({attacker, target, move}), y = r1.damage({attacker, target, move});
		assert.deepEqual([y.kind, y.rolls, y.critRolls, y.typeMod], [x.kind, x.rolls, x.critRolls, x.typeMod],
			`${attacker} ${move} -> ${target}`);
	}
});

// ---------------------------------------------------------------------------------------------------------
// Added in U2 (never removed): the harnesses can fail, the named cases found while building, the provisional
// teams, the 3.15c framework.

test('3.15a the field-by-field harness catches a wrong, leaked or missing field', () => {
	const b = turnOne();
	const good = state().readState(b.battle, 'p1');
	const h = stateHarness();
	const tamper = [
		x => { x.sides.p2.mons[x.sides.p2.active[0]].hpPercent = 99; },
		x => { x.sides.p1.mons[x.sides.p1.active[1]].boosts.spe = 1; },
		x => { x.sides.p2.mons[0].stats = {atk: 1, def: 1, spa: 1, spd: 1, spe: 1}; }, // a leaked spread
		x => { delete x.sides.p1.mons[0].item; },
		x => { x.sides.p1.mons[0].extra = 1; },
		x => { x.field.weather = 'raindance'; },
		x => { x.sides.p2.active = [x.sides.p2.active[1], x.sides.p2.active[0]]; },
	];
	for (const [i, t] of tamper.entries()) {
		const x = JSON.parse(JSON.stringify(good));
		t(x);
		assert.ok(h.compareInputToBattle(x, b.battle, 'p1').mismatches.length > 0, `tamper ${i} caught`);
	}
});

test('3.15b the round trip catches an input that does not describe the battle', () => {
	const b = turnOne();
	const h = stateHarness();
	const input = state().readState(b.battle, 'p1', {trueSpreads: true});
	assert.equal(h.roundTrip(b.battle, input, 'p1').mismatches, 0);
	const x = JSON.parse(JSON.stringify(input));
	x.sides.p1.mons[x.sides.p1.active[0]].boosts.atk = 2;
	assert.ok(h.roundTrip(b.battle, x, 'p1').mismatches > 0, 'a wrong boost changes the reference values');
	const y = JSON.parse(JSON.stringify(input));
	y.sides.p2.mons[y.sides.p2.active[0]].spread = null;
	assert.throws(() => rebuild().rebuildBattle(y), rebuild().UnsupportedInput, 'no spread: refused, never guessed');
});

test('3.15a / 3.15b Mega Evolution: Mega state, form and weather read and rebuilt exactly', () => {
	const b = turnOne({bring: 'team 4123'}); // p1 leads Charizard (Charizardite Y) and Garchomp
	b.turn('move 1 mega, move 1 1', 'move 1, move 1');
	const h = stateHarness();
	for (const side of ['p1', 'p2']) {
		const input = state().readState(b.battle, side);
		assert.deepEqual(h.compareInputToBattle(input, b.battle, side).mismatches, []);
		assert.equal(input.sides.p1.megaUsed, true);
		assert.equal(input.sides.p2.megaUsed, false);
		assert.ok(input.sides.p1.mons.every(m => m.canMega === ''), 'no Mega left for p1');
		assert.equal(input.sides.p1.mons[3].speciesId, 'charizardmegay');
		assert.equal(input.field.weather, 'sunnyday');
	}
	const t = state().readState(b.battle, 'p2', {trueSpreads: true});
	assert.deepEqual(h.compareInputToBattle(t, b.battle, 'p2', {trueSpreads: true}).mismatches, []);
	const r = h.roundTrip(b.battle, t, 'p2');
	assert.ok(r.pairs > 0);
	assert.equal(r.reread, 0, JSON.stringify(r.examples));
	assert.equal(r.mismatches, 0, JSON.stringify(r.examples));
});

test('3.15a / 3.15d Illusion: the opponent sees the disguise, the reader shows only that [C12]', () => {
	const {P2_ILLUSION} = require('./helpers/calc_fixtures');
	const b = turnOne({p2: P2_ILLUSION}); // p2 leads Zoroark-Hisui (disguised) and Milotic
	const z = b.battle.p2.active[0];
	assert.ok(z.illusion, 'Showdown put Zoroark under Illusion');
	const input = state().readState(b.battle, 'p1');
	const shownAs = b.battle.p2.team.indexOf(z.illusion.set);
	assert.equal(input.sides.p2.active[0], shownAs, 'the slot shows the imitated Pokémon');
	assert.equal(input.sides.p2.mons[shownAs].speciesId, z.illusion.species.id);
	assert.equal(input.sides.p2.illusion, true);
	assert.equal(input.sides.p1.illusion, false);
	assert.deepEqual(stateHarness().compareInputToBattle(input, b.battle, 'p1').mismatches, []);
	// p2 reads its own side as it is
	const own = state().readState(b.battle, 'p2');
	assert.equal(own.sides.p2.active[0], 0);
	assert.deepEqual(stateHarness().compareInputToBattle(own, b.battle, 'p2').mismatches, []);
});

test('3.15a the input reads the same as the battle at team preview, both seats', () => {
	const b = preview();
	for (const side of ['p1', 'p2']) {
		const input = state().readState(b.battle, side);
		assert.equal(input.preview, true);
		assert.deepEqual(input.sides.p1.active, [null, null]);
		assert.deepEqual(stateHarness().compareInputToBattle(input, b.battle, side).mismatches, []);
		const t = state().readState(b.battle, side, {trueSpreads: true});
		assert.deepEqual(pack().unpackState(pack().packState(t)), t);
	}
});

test('3.15a / 3.15b / 3.6a small real-game run: every point exact, every pair equal after the round trip', () => {
	const r = stateHarness().run({points: 14, seed: 7});
	assert.equal(r.points, 14);
	assert.equal(r.readerChanged, 0, '3.6a');
	assert.equal(r.fieldMismatches, 0, JSON.stringify(r.examples));
	assert.equal(r.packMismatches, 0);
	assert.ok(r.roundTrip.pairs > 0);
	assert.equal(r.roundTrip.mismatches, 0, JSON.stringify(r.examples));
	assert.equal(r.roundTrip.rereadMismatches, 0, JSON.stringify(r.examples));
	assert.equal(r.roundTrip.unsupported, 0, JSON.stringify(r.examples));
	assert.equal(r.errors, 0, JSON.stringify(r.examples));
	assert.equal(r.passed, true);
});

test('3.15d view pairs: identical input; the planted peek (true spreads) is caught', () => {
	const h = stateHarness();
	const r = h.viewPairs({pairs: 6, seed: 8});
	assert.equal(r.pairs, 6);
	assert.equal(r.identical, 6, JSON.stringify(r.examples));
	const p = h.viewPairs({pairs: 3, seed: 8, plant: 'peek'});
	assert.ok(p.byKind.spread >= 1);
	assert.equal(p.identicalByKind.spread, 0, 'every spread pair differs when the reader peeks');
});

test('3.15c framework: a field a ported handler reads must be in the input', () => {
	const cov = require('../src/harness/calc_coverage');
	assert.ok(cov.inputProvides('mon.boosts.atk'));
	assert.ok(cov.inputProvides('mon.boosts'));
	assert.ok(cov.inputProvides('pokemon.item'));
	assert.ok(cov.inputProvides('side.conditions:reflect'));
	assert.ok(cov.inputProvides('mon.volatiles:flashfire'));
	assert.ok(!cov.inputProvides('mon.volatiles.stockpile.layerz'));
	assert.ok(!cov.inputProvides('pokemon.lastDamage'));
	assert.ok(cov.inputProvides('pokemon.timesAttacked'));
	const rows = [
		{kind: 'item', id: 'lifeorb', status: 'ported', reads: ['mon.item']},
		{kind: 'move', id: 'ragefist', status: 'ported', reads: ['pokemon.lastDamage']},
		{kind: 'ability', id: 'x', status: 'ported'},
		{kind: 'ability', id: 'y', status: 'not_affecting', reason: 'r'},
	];
	assert.deepEqual(cov.fieldsMissing({rows}), [
		{row: 'move:ragefist', field: 'pokemon.lastDamage'}, {row: 'ability:x', field: '(no reads list)'}]);
	for (const f of state().INPUT_FIELDS) assert.ok(cov.inputProvides(f), f);
});

test('provisional teams: seeded, pool only, validator-checked, unusual spreads as C17 says', () => {
	const {Teams3, poolEntry} = require('../src/calc/teams3');
	const {Dex} = require('pokemon-showdown');
	const {validateTeam} = require('../src/teams');
	const a = new Teams3({seed: 31}), c = new Teams3({seed: 31});
	let unusual = 0;
	for (let i = 0; i < 25; i++) {
		const t = a.next();
		assert.deepEqual(t, c.next(), 'same seed, same teams');
		assert.equal(t.length, 6);
		assert.ok(validateTeam(t).ok, 'passes the Reg M-D validator');
		for (const [k, set] of t.entries()) {
			assert.ok(poolEntry(set.species), `${set.species} is a pool species`);
			const d = a.last[k];
			const total = Object.values(set.evs).reduce((x, y) => x + y, 0);
			assert.ok(total <= 66 && Object.values(set.evs).every(v => v >= 0 && v <= 32));
			if (d.spread === 'unusual') {
				unusual++;
				assert.equal(total, 66);
				const nature = Dex.mod('champions').natures.get(set.nature);
				const used = Object.keys(set.evs).filter(s => set.evs[s] > 0);
				const attack = ['atk', 'spa'].filter(s => set.evs[s] > 0);
				assert.ok(attack.length <= 1, 'one attacking stat');
				for (const s of used) assert.ok(['hp', 'def', 'spd', 'spe', 'atk', 'spa'].includes(s));
				if (attack.length) assert.notEqual(nature.minus, attack[0], 'the nature never lowers it');
			} else {
				assert.ok(d.text && d.text.startsWith(set.nature + ':'), 'a spread from the stats table');
			}
		}
	}
	assert.ok(unusual > 0 && unusual < 40);
});

test('3.15b named case (found in development, seed 202): the opponent\'s Mega whose ability starts (Scrafty-Mega, Intimidate)', () => {
	// Found by the 3.15b development run: the rebuild wrote one side's raw state before the other side's Mega
	// Evolution ran its new ability (Intimidate), so the rebuilt battle had an extra drop (and a White Herb used).
	// Fixed by changing every form on both sides before writing any raw state.
	const {mon, P2: base} = require('./helpers/calc_fixtures');
	const p2 = base.slice();
	p2[4] = mon('Scrafty', {item: 'Scraftinite', ability: 'Intimidate', moves: ['Protect', 'Fake Out', 'Close Combat', 'Knock Off']});
	const b = turnOne({p2, bring2: 'team 5123'});
	b.turn('move 3, move 3', 'move 1 mega, move 1');
	assert.equal(b.battle.p2.active[0].species.id, 'scraftymega');
	const t = state().readState(b.battle, 'p1', {trueSpreads: true});
	assert.deepEqual(stateHarness().compareInputToBattle(t, b.battle, 'p1', {trueSpreads: true}).mismatches, []);
	const r = stateHarness().roundTrip(b.battle, t, 'p1');
	assert.ok(r.pairs > 0);
	assert.equal(r.reread, 0, JSON.stringify(r.examples));
	assert.equal(r.mismatches, 0, JSON.stringify(r.examples));
});

test('3.15b named case (found in development, seed 202): Protean already used this time in (Meowscarada)', () => {
	// Found by the 3.15b development run: Protean works once per switch-in (Showdown keeps the flag in the
	// ability's state). The input did not carry it, so the rebuilt Meowscarada changed type again and its Flower
	// Trick gained same-type power. Fixed by adding proteanUsed (and the other turn state the handlers read).
	const {mon, P2: base} = require('./helpers/calc_fixtures');
	const p2 = base.slice();
	p2[4] = mon('Meowscarada', {item: 'Black Glasses', ability: 'Protean',
		moves: ['Knock Off', 'Flower Trick', 'Protect', 'Triple Axel']});
	const b = turnOne({p2, bring2: 'team 5123'});
	b.turn('move 3, move 3', 'move 1 1, move 1');
	const m = b.battle.p2.active[0];
	assert.equal(m.species.id, 'meowscarada');
	assert.deepEqual(m.types, ['Dark'], 'Protean changed it to Dark');
	const t = state().readState(b.battle, 'p1', {trueSpreads: true});
	assert.equal(t.sides.p2.mons[4].proteanUsed, true);
	assert.deepEqual(stateHarness().compareInputToBattle(t, b.battle, 'p1', {trueSpreads: true}).mismatches, []);
	const r = stateHarness().roundTrip(b.battle, t, 'p1');
	assert.equal(r.reread, 0, JSON.stringify(r.examples));
	assert.equal(r.mismatches, 0, JSON.stringify(r.examples));
	// without the flag the rebuilt battle gives different damage (the check can fail)
	const x = JSON.parse(JSON.stringify(t));
	x.sides.p2.mons[4].proteanUsed = false;
	assert.ok(stateHarness().roundTrip(b.battle, x, 'p1').mismatches > 0);
});

test('3.15b the turn state the handlers read is set raw by the rebuild and read back the same', () => {
	const b = turnOne();
	const t = state().readState(b.battle, 'p1', {trueSpreads: true});
	const k = t.sides.p1.active[0], j = t.sides.p2.active[1];
	Object.assign(t.sides.p1.mons[k], {timesAttacked: 3, moveLastTurnResult: 0, statsLoweredThisTurn: true,
		hurtThisTurn: true, newlySwitched: false});
	Object.assign(t.sides.p2.mons[j], {moveLastTurnResult: 1, statsRaisedThisTurn: true, newlySwitched: true});
	t.sides.p1.mons[k].volatiles = [...t.sides.p1.mons[k].volatiles,
		{id: 'metronome', layers: null, stat: '', move: 'tackle', count: 2, multiplier: null}].sort((a, c) => (a.id < c.id ? -1 : 1));
	const rb = rebuild().rebuildBattle(t);
	const p = rb.p1.active[0];
	assert.equal(p.timesAttacked, 3);
	assert.equal(p.moveLastTurnResult, false);
	assert.equal(p.volatiles.metronome.lastMove, 'tackle');
	assert.equal(p.volatiles.metronome.numConsecutive, 2);
	assert.equal(rb.p2.active[1].moveLastTurnResult, true);
	assert.deepEqual(state().readState(rb, 'p1', {trueSpreads: true}), t);
	assert.deepEqual(pack().unpackState(pack().packState(t)), t);
});

test('3.15b named case (found in development, seed 202): a sound move under Throat Chop cannot be used (reference kind "cannot")', () => {
	// Found by the 3.15b development run: Throat Chop's ModifyMove returns false for a sound move, and the
	// reference crashed on it. The reference now reports kind 'cannot' (no values, accuracy false); the
	// calculator must give the same.
	const {mon, P2: base} = require('./helpers/calc_fixtures');
	const {Reference} = require('../src/reference/damage');
	const p2 = base.slice();
	p2[4] = mon('Pyroar', {item: 'Charcoal', ability: 'Unnerve',
		moves: ['Hyper Voice', 'Flamethrower', 'Protect', 'Will-O-Wisp']});
	const b = turnOne({p2, bring2: 'team 5123'});
	const p = b.battle.p2.active[0];
	assert.equal(p.species.id, 'pyroar');
	p.addVolatile('throatchop');
	const ref = new Reference(b.battle);
	const r = ref.damage({attacker: 'p2a', target: 'p1a', move: 'hypervoice'});
	assert.equal(r.kind, 'cannot');
	assert.equal(r.rolls, null);
	assert.equal(r.accuracy, false);
	assert.equal(ref.damage({attacker: 'p2a', target: 'p1a', move: 'flamethrower'}).kind, 'damage');
	const t = state().readState(b.battle, 'p1', {trueSpreads: true});
	assert.ok(t.sides.p2.mons[4].volatiles.some(v => v.id === 'throatchop'));
	const rt = stateHarness().roundTrip(b.battle, t, 'p1');
	assert.equal(rt.reread, 0, JSON.stringify(rt.examples));
	assert.equal(rt.mismatches, 0, JSON.stringify(rt.examples));
});

test('3.15a / 3.15b named case (found in development, seed 202): Payback in the middle of a turn (Showdown\'s queue)', () => {
	// Found by the 3.15b development run: after Flip Turn the player picks a replacement in the middle of the
	// turn, while Showdown's queue still holds the moves of Pokémon that have not acted. Payback's power depends
	// on that queue; the input did not carry it. Fixed with willMove (and attackedBy, read by Avalanche,
	// Comeuppance and Metal Burst).
	const {mon, P2: base} = require('./helpers/calc_fixtures');
	const p2 = base.slice();
	p2[4] = mon('Grapploct', {item: 'Black Belt', ability: 'Technician',
		moves: ['Payback', 'Close Combat', 'Protect', 'Drain Punch']});
	const b = turnOne({p2, bring2: 'team 5123'});
	b.turn('move 3, move 4 1', 'move 2 1, move 2 2'); // Rotom-Wash's Volt Switch hits Grapploct first
	assert.equal(b.battle.requestState, 'switch', 'p1 picks a replacement in the middle of the turn');
	const view = state().readState(b.battle, 'p1');
	const g = view.sides.p2.mons[4];
	assert.equal(g.willMove, 1, 'the player has seen that Grapploct has not moved yet');
	assert.ok(g.attackedBy.some(a => a.side === 'p1' && a.move === 'voltswitch' && a.thisTurn && a.hit));
	assert.ok(g.attackedBy.every(a => a.damage === null), 'damage to the opponent is not exact in the player\'s view');
	assert.deepEqual(stateHarness().compareInputToBattle(view, b.battle, 'p1').mismatches, []);
	const t = state().readState(b.battle, 'p1', {trueSpreads: true});
	assert.deepEqual(stateHarness().compareInputToBattle(t, b.battle, 'p1', {trueSpreads: true}).mismatches, []);
	const r = stateHarness().roundTrip(b.battle, t, 'p1');
	assert.equal(r.reread, 0, JSON.stringify(r.examples));
	assert.equal(r.mismatches, 0, JSON.stringify(r.examples));
	const x = JSON.parse(JSON.stringify(t));
	for (const m of [...x.sides.p1.mons, ...x.sides.p2.mons]) if (m.willMove) m.willMove = 0;
	assert.ok(stateHarness().roundTrip(b.battle, x, 'p1').mismatches > 0, 'without the queue Payback differs');
	assert.deepEqual(pack().unpackState(pack().packState(view)), view);
});
