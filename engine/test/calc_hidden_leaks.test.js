'use strict';
// The two hidden-information leaks check 8.4c found in the training path (user decision 2026-12-18, decisions.md row
// "Phase 8 check 8.4c: training's hidden-information leaks (Illusion, unshown queued moves) fixed later, before
// training"), written before the fix:
//   (1) the state reader (engine/src/calc/state.js) reads an opponent's Illusion user as what the player is shown:
//       until the player has been shown it as itself (a switch-in, drag or Illusion's end naming it), its entry is
//       its sheet entry, whether it is on the field disguised or has left it; and the side's Illusion marker stays
//       on until the player has seen it faint as itself;
//   (2) the in-game narrowing (engine/src/calc/ingame.js) and the narrowing harness's Watcher
//       (engine/src/harness/calc_narrow.js) make no order observation from a queued move the viewer is never
//       shown: the opponent's first mover could not move (sleep, flinch: '|cant|'), or the opponent's second mover
//       was encored before it moved (Champions' Encore re-queues its action, so the move it had queued is never
//       shown).
// Battles are put into their states by Showdown itself (its own choices, setStatus and addVolatile).

const test = require('node:test');
const assert = require('node:assert/strict');
const {P1, P2, P2_ILLUSION, mon, turnOne, preview, RawBattle} = require('./helpers/calc_fixtures');

const state = () => require('../src/calc/state');
const stateHarness = () => require('../src/harness/calc_state');

// ------------------------------------------------------------------------------------------------ (1) Illusion
const ZOROARK = 0; // P2_ILLUSION's sheet index of Zoroark-Hisui
const INCINEROAR = 3; // the Pokémon it imitates when p2 brings its first four

/** p1's read of p2's Zoroark entry at team preview: its sheet entry. */
function sheetEntry() {
	return state().readState(preview({p2: P2_ILLUSION}).battle, 'p1').sides.p2.mons[ZOROARK];
}

/** Turn 1: p2 leads Zoroark-Hisui (disguised as Incineroar) and Milotic; Zoroark's Shadow Ball is blocked. */
function disguisedAfterTurnOne() {
	const b = turnOne({p2: P2_ILLUSION});
	b.turn('move protect, move protect', 'move shadowball 1, move protect');
	const z = b.battle.p2.active[0];
	assert.ok(z.illusion && z.illusion.set === b.battle.p2.team[INCINEROAR], 'Zoroark is still disguised as Incineroar');
	assert.ok(z.activeTurns > 0 && z.volatiles.choicelock, 'Zoroark has been on the field (turns, a choice lock)');
	return b;
}

test('8.4c leak (1): a disguised Illusion user\'s own entry is its sheet entry, never its real state', () => {
	const b = disguisedAfterTurnOne();
	const input = state().readState(b.battle, 'p1');
	assert.equal(input.sides.p2.active[0], INCINEROAR, 'the slot shows the imitated Pokémon');
	assert.deepEqual(input.sides.p2.mons[ZOROARK], sheetEntry(), 'nothing of the real Zoroark is read (in play, turns, ...)');
	assert.equal(input.sides.p2.mons[ZOROARK].inPlay, false);
	assert.equal(input.sides.p2.mons[ZOROARK].activeTurns, 0);
	assert.deepEqual(input.sides.p2.mons[ZOROARK].volatiles, []);
	assert.equal(input.sides.p2.illusion, true);
	assert.deepEqual(stateHarness().compareInputToBattle(input, b.battle, 'p1').mismatches, []);
	// p2 reads its own Zoroark as it is
	const own = state().readState(b.battle, 'p2');
	assert.equal(own.sides.p2.mons[ZOROARK].inPlay, true);
	assert.ok(own.sides.p2.mons[ZOROARK].activeTurns > 0);
	assert.deepEqual(stateHarness().compareInputToBattle(own, b.battle, 'p2').mismatches, []);
});

test('8.4c leak (1): an Illusion user that left the field still disguised stays its sheet entry', () => {
	const b = disguisedAfterTurnOne();
	b.turn('move dragonclaw 2, move thunderbolt 2', 'switch 3, move protect'); // Zoroark out, Garchomp in
	assert.equal(b.battle.p2.active[0].species.id, 'garchomp');
	const input = state().readState(b.battle, 'p1');
	assert.deepEqual(input.sides.p2.mons[ZOROARK], sheetEntry());
	assert.deepEqual(stateHarness().compareInputToBattle(input, b.battle, 'p1').mismatches, []);
});

test('8.4c leak (1): once Illusion ends the entry is read from the Pokémon, as before', () => {
	const b = disguisedAfterTurnOne();
	b.turn('move earthquake, move thunderbolt 2', 'move shadowball 1, move protect'); // Earthquake breaks the Illusion
	const z = b.battle.p2.pokemon.find(p => p.set === b.battle.p2.team[ZOROARK]);
	assert.ok(!z.illusion && b.battle.log.some(l => l.startsWith('|replace|p2a: Zoroark|')), 'Showdown ended the Illusion');
	const input = state().readState(b.battle, 'p1');
	assert.equal(input.sides.p2.mons[ZOROARK].inPlay, true);
	assert.equal(input.sides.p2.mons[ZOROARK].speciesId, 'zoroarkhisui');
	assert.equal(input.sides.p2.mons[ZOROARK].hpPercent, state().shownHealth(z.hp, z.maxhp).pct);
	if (!z.fainted) assert.equal(input.sides.p2.active[0], ZOROARK);
	assert.deepEqual(stateHarness().compareInputToBattle(input, b.battle, 'p1').mismatches, []);
});

test('8.4c leak (1): an Illusion user that fainted disguised shows the imitated Pokémon fainting; the marker stays on', () => {
	const b = disguisedAfterTurnOne();
	const z = b.battle.p2.active[0];
	z.sethp(1);
	z.setStatus('psn'); // poison at the turn's end, no hit: Showdown shows Incineroar fainting
	b.turn('move protect, move protect', 'move shadowball 1, move protect');
	assert.ok(z.fainted, 'Zoroark fainted');
	assert.ok(b.battle.log.some(l => l === '|faint|p2a: Incineroar'), 'shown as Incineroar fainting');
	assert.ok(!b.battle.log.some(l => /^\|(replace|faint)\|p2a: Zoroark/.test(l)), 'never shown as itself');
	const input = state().readState(b.battle, 'p1');
	assert.equal(input.sides.p2.illusion, true, 'the player has not seen the Illusion user faint');
	assert.deepEqual(input.sides.p2.mons[ZOROARK], sheetEntry());
	// what the player saw: Incineroar fainted in that slot (Showdown's onFaint dropped the disguise)
	assert.equal(b.battle.p2.active[0], z, 'the fainted Zoroark is still in its slot (p2 owes a switch)');
	assert.equal(input.sides.p2.active[0], INCINEROAR);
	assert.equal(input.sides.p2.mons[INCINEROAR].fainted, true);
	assert.equal(input.sides.p2.mons[INCINEROAR].hpPercent, 0);
	assert.ok(!b.battle.p2.pokemon.find(p => p.set === b.battle.p2.team[INCINEROAR]).fainted, 'the real Incineroar has not');
	assert.deepEqual(stateHarness().compareInputToBattle(input, b.battle, 'p1').mismatches, []);
	// after p2 sends in its replacement, Incineroar's entry still shows it fainted
	b.turn(null, 'switch 3');
	const after = state().readState(b.battle, 'p1');
	assert.equal(after.sides.p2.mons[INCINEROAR].fainted, true);
	assert.deepEqual(after.sides.p2.mons[ZOROARK], sheetEntry());
	assert.deepEqual(stateHarness().compareInputToBattle(after, b.battle, 'p1').mismatches, []);
});

test('8.4c leak (1): sides without an Illusion user read exactly as before (no log scan changes them)', () => {
	const b = turnOne();
	b.turn('move protect, move protect', 'move protect, move scald 1');
	for (const v of ['p1', 'p2']) {
		assert.deepEqual(stateHarness().compareInputToBattle(state().readState(b.battle, v), b.battle, v).mismatches, []);
	}
});

// ------------------------------------------------------------------------------------------------ (2) order pairs
const SLOW = [P1[4], P1[2], P1[0], P1[1], P1[3], P1[5]]; // p1 leads Farigiraf and Kingambit, both slower than Milotic

let CALC = null;
function calc() {
	if (!CALC) CALC = require('../src/calc/binding').load({mode: 'verify'});
	return CALC;
}

/** A battle with both narrowers on it; each records its order observations as 'viewer hidden>mine hiddenFirst'. */
function narrowed(p1, p2) {
	const {readState} = state();
	const {InGameNarrowing} = require('../src/calc/ingame');
	const {Watcher, Tally} = require('../src/harness/calc_narrow');
	const table = require('../src/calc/odds').loadTable();
	const b = new RawBattle({p1, p2, seed: 3});
	const g = {battle: b.battle, factInput: v => readState(b.battle, v)};
	const ing = new InGameNarrowing(g, {calc: calc(), table});
	const tally = new Tally();
	const watcher = new Watcher(g, {calc: calc(), table, checks: false, refCheck: false, tally});
	const seen = {ingame: [], watcher: []};
	for (const [name, x] of [['ingame', ing], ['watcher', watcher]]) {
		const orig = x._orderObservation.bind(x);
		x._orderObservation = (v, o) => {
			seen[name].push(`${v} ${o.hSlot}>${o.mSlot} ${o.hiddenFirst}`);
			return orig(v, o);
		};
	}
	return {b, ing, watcher, tally, seen};
}

function cantMoveCase(make) {
	const {b, ing, tally, seen} = narrowed(SLOW, P2);
	b.turn('team 1234', 'team 1234');
	make(b.battle.p2.active[1]); // Milotic (p2b), faster than both of p1's
	b.turn('move psychic 2, move ironhead 2', 'move protect, move scald 1');
	return {b, ing, tally, seen};
}

for (const [what, make, line] of [
	['asleep', p => p.setStatus('slp'), '|cant|p2b: Milotic|slp'],
	['flinched', p => p.addVolatile('flinch'), '|cant|p2b: Milotic|flinch'],
]) {
	test(`8.4c leak (2): no order observation from an opponent's queued move never shown (first mover ${what})`, () => {
		const {b, ing, tally, seen} = cantMoveCase(make);
		assert.ok(b.battle.log.includes(line), `Showdown shows ${line}`);
		assert.ok(b.battle.log.some(l => l.startsWith('|move|p1b: Kingambit|Iron Head|')), 'the second movers moved');
		assert.equal(ing.errors, 0, ing.lastError);
		assert.equal(tally.errors, 0, JSON.stringify(tally.errorExamples));
		for (const name of ['ingame', 'watcher']) {
			// p1 never saw Milotic's queued Scald: the two pairs Milotic-first are not observed by p1
			assert.deepEqual(seen[name].filter(s => s.startsWith('p1 ')), [], `${name}: ${seen[name]}`);
			// p2 knows its own Milotic's move: its pairs are observed as before
			assert.deepEqual(seen[name].filter(s => s.startsWith('p2 ')).sort(), ['p2 p1a>p2b false', 'p2 p1b>p2b false'],
				`${name}: ${seen[name]}`);
		}
	});
}

test('8.4c leak (2): no order observation from an opponent\'s move re-queued by Encore before it moved', () => {
	const WHIMSICOTT = mon('Whimsicott', {item: 'Focus Sash', ability: 'Infiltrator',
		moves: ['Protect', 'Encore', 'Moonblast', 'Helping Hand']}); // no Prankster: Encore at priority 0
	const {b, ing, tally, seen} = narrowed([WHIMSICOTT, P1[2], P1[0], P1[1], P1[3], P1[4]], P2);
	b.turn('team 1234', 'team 1234');
	b.turn('move protect, move protect', 'move protect, move scald 1');
	for (const s of Object.values(seen)) s.length = 0;
	b.turn('move encore 2, move ironhead 1', 'move psychic 1, move scald 1');
	const log = b.battle.log;
	const enc = log.indexOf('|-start|p2b: Milotic|Encore');
	assert.ok(enc > 0 && log.slice(enc).some(l => l.startsWith('|move|p2b: Milotic|Scald|')),
		'Whimsicott encored Milotic, which then used Scald (its re-queued action)');
	assert.equal(ing.errors, 0, ing.lastError);
	assert.equal(tally.errors, 0, JSON.stringify(tally.errorExamples));
	for (const name of ['ingame', 'watcher']) {
		// p1 never saw the move Milotic queued before the Encore: no p1 pair with Milotic second
		assert.ok(!seen[name].includes('p1 p2b>p1a false'), `${name}: ${seen[name]}`);
		// p2's pair (its own Milotic second, Whimsicott's Encore shown) is observed as before
		assert.ok(seen[name].includes('p2 p1a>p2b true'), `${name}: ${seen[name]}`);
	}
	assert.deepEqual(seen.ingame.slice().sort(), seen.watcher.slice().sort(), 'both narrowers observe the same pairs');
});
