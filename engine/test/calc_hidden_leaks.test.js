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

// Hunt round 1 (orchestrator decision 2026-12-20, following the user's rule for Illusion: the input follows what the
// player was shown): after an Illusion user fainted disguised, the Pokémon it imitated coming back in alive ('|switch|',
// '|drag|' or '|replace|' naming it after the '|faint|' line) shows that the one that fainted was the Illusion user.
// From then on the imitated Pokémon's entry is read from itself, the Illusion user counts as shown and fainted (its
// entry read from it), and the side's Illusion marker is off. Written before the fix: the reader kept showing the
// imitated Pokémon fainted at 0% in the slot it had just come into (in true-spread mode with the Illusion user's max
// HP beside its own stats, so the 3.15b rebuild refused it), and the 3.15a checker encoded the same rule.

/** Zoroark (disguised as Incineroar) faints from poison at the turn's end, still in its slot (p2 owes a switch). */
function faintedDisguised() {
	const b = disguisedAfterTurnOne();
	const z = b.battle.p2.active[0];
	z.sethp(1);
	z.setStatus('psn');
	b.turn('move protect, move protect', 'move shadowball 1, move protect');
	assert.ok(z.fainted && b.battle.log.includes('|faint|p2a: Incineroar'), 'Zoroark fainted shown as Incineroar');
	return {b, z};
}

/** As faintedDisguised; p2 then sends the real Incineroar in. */
function faintedDisguisedThenBack() {
	const {b, z} = faintedDisguised();
	const inc = b.battle.p2.pokemon.find(p => p.set === b.battle.p2.team[INCINEROAR]);
	assert.ok(!inc.fainted && !inc.isActive, 'the real Incineroar is alive on the bench');
	b.turn(null, `switch ${b.battle.p2.pokemon.indexOf(inc) + 1}`);
	assert.ok(inc.isActive && b.battle.p2.active[0] === inc, 'the real Incineroar came into the fainted one\'s slot');
	const at = b.battle.log.lastIndexOf('|faint|p2a: Incineroar');
	assert.ok(b.battle.log.slice(at).some(l => l.startsWith('|switch|p2a: Incineroar|')), 'shown switching in after the faint');
	assert.ok(!b.battle.log.some(l => /^\|(switch|drag|replace|faint)\|p2[ab]: Zoroark/.test(l)), 'never named as itself');
	return {b, z, inc};
}

// the turns played after the return: Fake Out on Incineroar's first turn back (into Rough Skin), then Darkest Lariat
const NEXT_TURNS = [['move protect, move protect', 'move fakeout 1, move protect'],
	['move dragonclaw 1, move thunderbolt 1', 'move darkestlariat 1, move scald 1']];

/** What p1 must read after the imitated Pokémon came back (checked field by field, not through the checker). */
function assertReadAfterReturn(b, z, inc) {
	const {readState, shownHealth} = state();
	for (const trueSpreads of [false, true]) {
		const input = readState(b.battle, 'p1', {trueSpreads});
		const p2 = input.sides.p2;
		assert.equal(p2.active[0], INCINEROAR, 'the slot shows Incineroar');
		const d = p2.mons[INCINEROAR];
		assert.equal(d.fainted, false, 'Incineroar is read alive (from itself)');
		assert.equal(d.hpPercent, shownHealth(inc.hp, inc.maxhp).pct);
		assert.equal(d.status, inc.status);
		assert.equal(d.activeTurns, inc.activeTurns);
		assert.deepEqual(d.volatiles.map(v => v.id), Object.keys(inc.volatiles).sort());
		assert.equal(d.hp, trueSpreads ? inc.hp : null);
		assert.equal(d.maxhp, trueSpreads ? inc.maxhp : null, 'Incineroar\'s own max HP, not Zoroark\'s');
		const e = p2.mons[ZOROARK];
		assert.equal(e.inPlay, true, 'the Illusion user counts as shown');
		assert.equal(e.fainted, true, 'and fainted');
		assert.equal(e.hpPercent, 0);
		assert.equal(e.speciesId, 'zoroarkhisui');
		assert.equal(e.maxhp, trueSpreads ? z.maxhp : null);
		assert.equal(p2.illusion, false, 'the player now knows the Illusion user fainted: the marker is off');
		assert.deepEqual(stateHarness().compareInputToBattle(input, b.battle, 'p1', {trueSpreads}).mismatches, []);
	}
}

test('8.4c leak (1) hunt r1: the imitated Pokémon coming back after a disguised faint is read from itself; the Illusion user is shown fainted', () => {
	const {b, z, inc} = faintedDisguisedThenBack();
	assertReadAfterReturn(b, z, inc);
	// turns later the same holds (Fake Out on Incineroar's first turn back, then Darkest Lariat)
	for (const next of NEXT_TURNS) {
		b.turn(...next);
		assertReadAfterReturn(b, z, inc);
	}
	// p2 reads its own side as it is, as before
	const own = state().readState(b.battle, 'p2');
	assert.deepEqual(stateHarness().compareInputToBattle(own, b.battle, 'p2').mismatches, []);
});

test('8.4c leak (1) hunt r1: 3.15b rebuilds the position after the imitated Pokémon came back (no UnsupportedInput)', () => {
	const {b} = faintedDisguisedThenBack();
	for (const next of NEXT_TURNS) {
		assert.ok(['p1', 'p2'].every(s => b.battle[s].active.every(p => p && !p.illusion)), 'a position 3.15b rebuilds');
		const inputT = state().readState(b.battle, 'p1', {trueSpreads: true});
		const r = stateHarness().roundTrip(b.battle, inputT, 'p1');
		assert.equal(r.reread, 0, JSON.stringify(r.examples));
		assert.equal(r.mismatches, 0, JSON.stringify(r.examples));
		assert.ok(r.pairs > 0);
		b.turn(...next);
	}
});

test('8.4c leak (1) hunt r1: the 3.15a checker refuses the old reading after the imitated Pokémon came back', () => {
	const {b} = faintedDisguisedThenBack();
	const good = state().readState(b.battle, 'p1');
	const check = input => stateHarness().compareInputToBattle(input, b.battle, 'p1').mismatches.map(m => m.path);
	const markerOn = JSON.parse(JSON.stringify(good));
	markerOn.sides.p2.illusion = true;
	assert.deepEqual(check(markerOn), ['input.sides.p2.illusion']);
	const zUnseen = JSON.parse(JSON.stringify(good));
	zUnseen.sides.p2.mons[ZOROARK] = sheetEntry();
	assert.ok(check(zUnseen).some(p => p.startsWith(`input.sides.p2.mons[${ZOROARK}].`)));
	const dFainted = JSON.parse(JSON.stringify(good));
	Object.assign(dFainted.sides.p2.mons[INCINEROAR], {fainted: true, hpPercent: 0, hpMark: ''});
	assert.ok(check(dFainted).includes(`input.sides.p2.mons[${INCINEROAR}].fainted`));
});

/** p1's input as the bot's reader (protocol_state.js) builds it from p1's lines (and its requests) so far. */
function botReader(b) {
	const {Channel} = require('../src/harness/bot_inputs');
	const {BotPlayer} = require('../src/bot/pipeline');
	const {Teams} = require('./helpers/showdown');
	const bot = new BotPlayer({side: 'p1', team: Teams.pack(b.teams.p1), rules: 'open'});
	const chan = new Channel({battle: b.battle}, 'p1');
	let fed = 0;
	return () => {
		const lines = chan.sync();
		bot.feed(lines.slice(fed));
		fed = lines.length;
		const req = b.request('p1');
		if (req && req.side) bot.state.request(req);
		return bot.state.input();
	};
}

test('8.4c leak (1) hunt r1: the bot\'s reader (protocol_state.js, from p1\'s lines) gives the same input after the return', () => {
	const {b} = faintedDisguisedThenBack();
	const botInput = botReader(b);
	for (const next of NEXT_TURNS) {
		assert.deepEqual(botInput(), state().readState(b.battle, 'p1'));
		b.turn(...next);
	}
	assert.deepEqual(botInput(), state().readState(b.battle, 'p1'));
});

// Hunt round 1, orchestrator decisions 2026-12-21 (clear-cut calls following the user's Illusion rule: the input is
// what the battle showed; once the Illusion user is revealed the calculation changes), written before the code:
//   (1) 3.15b leaves out a position where the input shows a disguise's faint (an Illusion user fainted disguised and
//       the Pokémon it imitated has not been shown back): a rebuild cannot give that history back; counted as
//       excludedIllusionFaint beside excludedIllusion;
//   (2) who hit whom names what the player saw: an attacker that fainted disguised (Showdown's onFaint dropped its
//       disguise) is the Pokémon it was shown as until the player is shown otherwise;
//   (3) no Choice lock the player cannot infer: an entry shown as the Pokémon an Illusion user imitates carries a
//       Choice lock only when that Pokémon's own item is a Choice item and the locked move is one of its moves (the bot
//       infers it so: protocol_state.js), and an Illusion user revealed in the middle of a stay is shown locked only
//       after a move it is shown using as itself.

test('hunt r1 decision (1): 3.15b leaves out the position showing a disguise\'s faint, rebuilds it once the imitated Pokémon is back', () => {
	const H = stateHarness();
	const {UnsupportedInput} = require('../src/reference/rebuild');
	const b = disguisedAfterTurnOne();
	assert.equal(H.rebuildExclusion(b.battle, state().readState(b.battle, 'p1', {trueSpreads: true}), 'p1'), 'illusion',
		'a disguised active: left out as before');
	const z = b.battle.p2.active[0];
	z.sethp(1);
	z.setStatus('psn');
	b.turn('move protect, move protect', 'move shadowball 1, move protect');
	const idx = name => b.battle.p2.pokemon.findIndex(p => p.species.name === name) + 1;
	b.turn(null, `switch ${idx('Garchomp')}`); // Garchomp replaces: Incineroar's entry still shows the disguise's faint
	assert.ok(['p1', 'p2'].every(s => b.battle[s].active.every(p => p && !p.illusion)), 'no disguised active');
	const inputT = state().readState(b.battle, 'p1', {trueSpreads: true});
	assert.equal(inputT.sides.p2.mons[INCINEROAR].fainted, true);
	assert.throws(() => H.roundTrip(b.battle, inputT, 'p1'), UnsupportedInput, 'a rebuild cannot give that history back');
	assert.equal(H.rebuildExclusion(b.battle, inputT, 'p1'), 'illusionFaint');
	// p2's own read shows nothing disguised: rebuilt
	assert.equal(H.rebuildExclusion(b.battle, state().readState(b.battle, 'p2', {trueSpreads: true}), 'p2'), null);
	b.turn('move protect, move protect', `switch ${idx('Incineroar')}, move protect`); // the real one comes back
	const back = state().readState(b.battle, 'p1', {trueSpreads: true});
	assert.equal(H.rebuildExclusion(b.battle, back, 'p1'), null);
	const r = H.roundTrip(b.battle, back, 'p1');
	assert.equal(r.reread + r.mismatches, 0, JSON.stringify(r.examples));
});

test('hunt r1 decision (1): run() reports the positions left out for a disguise\'s faint (excludedIllusionFaint)', () => {
	const out = stateHarness().run({points: 1, seed: 5, sources: ['random']});
	assert.equal(out.roundTrip.excludedIllusionFaint, 0);
	assert.ok('excludedIllusion' in out.roundTrip);
});

test('hunt r1 decision (2): a hit by an Illusion user that then fainted disguised names the Pokémon it was shown as', () => {
	const {b} = faintedDisguised();
	const botInput = botReader(b);
	for (const trueSpreads of [false, true]) {
		const input = state().readState(b.battle, 'p1', {trueSpreads});
		const hits = input.sides.p1.mons.flatMap(m => m.attackedBy).filter(a => a.side === 'p2' && a.slot === 'p2a');
		assert.ok(hits.length > 0, 'p1 has a record of the hit from p2a');
		for (const a of hits) assert.equal(a.index, INCINEROAR, 'the attacker as shown: Incineroar, not Zoroark');
		assert.deepEqual(stateHarness().compareInputToBattle(input, b.battle, 'p1', {trueSpreads}).mismatches, []);
	}
	assert.deepEqual(botInput(), state().readState(b.battle, 'p1'));
	// the checker refuses the old record (Zoroark's index)
	const bad = state().readState(b.battle, 'p1');
	const rec = bad.sides.p1.mons.flatMap(m => m.attackedBy).find(a => a.side === 'p2' && a.slot === 'p2a');
	rec.index = ZOROARK;
	assert.ok(stateHarness().compareInputToBattle(bad, b.battle, 'p1').mismatches.some(m => /attackedBy\[\d+\]\.index$/.test(m.path)));
});

test('hunt r1 decision (3): no Choice lock on the entry of the Pokémon a Choice-holding Illusion user imitates', () => {
	const b = disguisedAfterTurnOne(); // Zoroark (Choice Specs) used Shadow Ball disguised as Incineroar (Shuca Berry)
	assert.ok(b.battle.p2.active[0].volatiles.choicelock, 'Showdown locked Zoroark');
	const botInput = botReader(b);
	for (const trueSpreads of [false, true]) {
		const input = state().readState(b.battle, 'p1', {trueSpreads});
		assert.deepEqual(input.sides.p2.mons[INCINEROAR].volatiles.map(v => v.id), [], 'nothing the player could infer');
		assert.deepEqual(stateHarness().compareInputToBattle(input, b.battle, 'p1', {trueSpreads}).mismatches, []);
	}
	assert.deepEqual(botInput(), state().readState(b.battle, 'p1'));
	// the checker refuses the old reading (Showdown's lock on the disguise's entry)
	const bad = state().readState(b.battle, 'p1');
	bad.sides.p2.mons[INCINEROAR].volatiles = [{id: 'choicelock', layers: null, stat: '', move: 'shadowball', count: null,
		multiplier: null}];
	assert.ok(stateHarness().compareInputToBattle(bad, b.battle, 'p1').mismatches.length > 0);
	// p2 reads its own Zoroark's lock, as before
	assert.ok(state().readState(b.battle, 'p2').sides.p2.mons[ZOROARK].volatiles.some(v => v.id === 'choicelock'));
});

test('hunt r1 decision (3): an Illusion user revealed mid-stay is shown Choice-locked only after a move shown as itself', () => {
	const b = disguisedAfterTurnOne();
	const botInput = botReader(b);
	b.turn('move earthquake, move thunderbolt 2', 'move shadowball 1, move protect'); // Shadow Ball, then the reveal
	const log = b.battle.log;
	const rep = log.findIndex(l => l.startsWith('|replace|p2a: Zoroark|'));
	assert.ok(rep > 0 && !log.slice(rep).some(l => l.startsWith('|move|p2a: Zoroark|')), 'revealed after its move');
	const z = b.battle.p2.active[0];
	assert.ok(z.volatiles.choicelock && !z.illusion);
	let input = state().readState(b.battle, 'p1');
	assert.ok(!input.sides.p2.mons[ZOROARK].volatiles.some(v => v.id === 'choicelock'), 'no lock shown yet');
	assert.deepEqual(stateHarness().compareInputToBattle(input, b.battle, 'p1').mismatches, []);
	assert.deepEqual(botInput(), input);
	b.turn('move protect, move protect', 'move shadowball 1, move protect'); // a move shown as Zoroark
	input = state().readState(b.battle, 'p1');
	assert.deepEqual(input.sides.p2.mons[ZOROARK].volatiles.filter(v => v.id === 'choicelock').map(v => v.move), ['shadowball']);
	assert.deepEqual(stateHarness().compareInputToBattle(input, b.battle, 'p1').mismatches, []);
	assert.deepEqual(botInput(), input);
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

// Hunt round 1 (orchestrator request 2026-12-21): Choice items on the Illusion user and on the Pokémon it imitates.
// The player infers a Choice lock from the item it is shown (the imitated Pokémon's) and the first move shown in this
// stay; the Illusion user's own lock (Showdown's) is not what it sees. readState shows the inferred lock on the
// disguise's entry, as the bot's reader does; 3.15a's checker follows. (Both holding a Metronome item cannot happen:
// Item Clause.)
for (const [what, zItem, dItem, p2Turns, lock] of [
	['the imitated Pokémon holds a Choice item, the Illusion user does not', 'Expert Belt', 'Choice Specs',
		['move hypervoice, move recover', 'move shadowball 1, move scald 1', 'move flamethrower 2, move protect'], 'hypervoice'],
	['both hold a Choice item', 'Choice Scarf', 'Choice Specs',
		['move hypervoice, move recover', 'move hypervoice, move scald 1', 'move hypervoice, move protect'], 'hypervoice'],
	['only the Illusion user holds a Choice item', 'Choice Specs', 'Sitrus Berry',
		['move hypervoice, move recover', 'move hypervoice, move scald 1', 'move hypervoice, move protect'], null],
]) {
	test(`hunt r1: a disguise's Choice lock is the one the player infers (${what}): bot = readState, 3.15a agrees`, () => {
		const Z = mon('Zoroark-Hisui', {item: zItem, ability: 'Illusion', moves: ['Shadow Ball', 'Hyper Voice', 'Focus Blast', 'Flamethrower']});
		const D = mon('Farigiraf', {item: dItem, ability: 'Armor Tail', moves: ['Protect', 'Psychic', 'Trick Room', 'Hyper Voice']});
		// p2 brings Zoroark-Hisui, Milotic, Garchomp and Farigiraf: Zoroark-Hisui comes in as Farigiraf
		const b = turnOne({p1: P1, p2: [Z, P2[1], P2[2], P2[3], P2[4], D], bring2: 'team 1236'});
		const botInput = botReader(b);
		const FARIGIRAF = 5;
		const p1Turns = ['move protect, move protect', 'move dragonclaw 2, move protect', 'move protect, move thunderbolt 2'];
		const locks = [];
		for (let t = 0; t < p2Turns.length; t++) {
			b.turn(p1Turns[t], p2Turns[t]);
			assert.ok(b.battle.p2.active[0].illusion, 'still disguised');
			const input = state().readState(b.battle, 'p1');
			assert.deepEqual(botInput(), input, `turn ${t + 1}`);
			assert.deepEqual(stateHarness().compareInputToBattle(input, b.battle, 'p1').mismatches, [], `turn ${t + 1}`);
			const v = input.sides.p2.mons[FARIGIRAF].volatiles.find(x => x.id === 'choicelock');
			locks.push(v ? v.move : null);
		}
		assert.deepEqual(locks, [lock, lock, lock]);
	});
}

for (const [what, zItem, dItem, locks] of [
	['the imitated Pokémon holds a Choice item, the Illusion user does not', 'Expert Belt', 'Choice Specs', ['hypervoice', null, null]],
	['both hold a Choice item', 'Choice Scarf', 'Choice Specs', ['hypervoice', null, 'hypervoice']],
	['only the Illusion user holds a Choice item', 'Choice Specs', 'Sitrus Berry', [null, null, 'hypervoice']],
]) {
	test(`hunt r1: Illusion's end mid-stay drops the inferred lock; its own lock shows after a move as itself (${what}): bot = readState`, () => {
		const Z = mon('Zoroark-Hisui', {item: zItem, ability: 'Illusion', moves: ['Shadow Ball', 'Hyper Voice', 'Focus Blast', 'Flamethrower']});
		const D = mon('Farigiraf', {item: dItem, ability: 'Armor Tail', moves: ['Protect', 'Psychic', 'Trick Room', 'Hyper Voice']});
		const b = turnOne({p1: P1, p2: [Z, P2[1], P2[2], P2[3], P2[4], D], bring2: 'team 1236'});
		const botInput = botReader(b);
		const turns = [['move protect, move protect', 'move hypervoice, move recover'],
			['move dragonclaw 1, move protect', 'move hypervoice, move scald 1'], // Zoroark moves first, then is hit
			['move protect, move thunderbolt 2', 'move hypervoice, move protect']];
		const seen = [];
		for (const [c1, c2] of turns) {
			b.turn(c1, c2);
			const input = state().readState(b.battle, 'p1');
			assert.deepEqual(botInput(), input, c1);
			assert.deepEqual(stateHarness().compareInputToBattle(input, b.battle, 'p1').mismatches, [], c1);
			const k = input.sides.p2.active[0];
			const v = input.sides.p2.mons[k].volatiles.find(x => x.id === 'choicelock');
			seen.push(v ? v.move : null);
		}
		assert.ok(b.battle.log.includes('|-end|p2a: Zoroark|Illusion'), 'the disguise ended on turn 2');
		assert.deepEqual(seen, locks);
	});
}
