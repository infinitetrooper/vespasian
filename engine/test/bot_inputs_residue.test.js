'use strict';
// Checks 8.4a / 8.4c: the Illusion residue the user accepted (decisions.md row "The leak fix: leftover Illusion cases
// accepted ...", user decision 2026-12-20, "Accept the rest"), written before the code. After the leak fix the
// training path reads a disguised Illusion user as what the player is shown, except where Showdown's battle object no
// longer holds what the player was shown. Those positions are left out of 8.4c's and 8.4a's count, recognised by a
// precise rule (engine/src/harness/bot_inputs.js):
//
//   trackResidue(battle) -> {events: {p1: [...], p2: [...]}, check()}
//       watches the battle (Showdown's own switch-ins: battle.actions.switchIn, and check() at each decision) and
//       records, for the viewer facing an Illusion user (the user's opponent), each residue event as
//       {event, mon, turn}:
//         'left-disguised'        the Illusion user left the field (switched or dragged out, not fainted) while
//                                 still disguised;
//         'shown-then-disguised'  the Illusion user is on the field disguised after the battle log has shown it as
//                                 itself (a |switch|, |drag| or |replace| line naming it);
//         'imitates-partner'      the Illusion user is on the field disguised as a Pokémon that is on the field on
//                                 its own side at the same time.
//   residueDifference({events, viewer, modelFields, inputPaths = null, narrowingPaths = []}) -> boolean
//       a differing position is accepted residue only when its viewer has a residue event earlier in the game, the
//       model's inputs differ only through the facts (modelFields within facts / block, or their hashes in a server
//       game: facts_sha256 / block_sha256; the observation, options, legal list, kind and n identical), and every
//       differing calculator-input path is about what the player knows of the opponent's Pokémon (the opponent's
//       mons, active slots and Illusion marker) or who hit the viewer's Pokémon (its mons' attackedBy). The
//       narrowing (the opponent's buckets) may differ. Anything else still fails.
//   compareEngineGames / compareServerGame report residue (positions left out), residueByEvent and, for the rest,
//       byCause as before; positions - residue is the count 8.4c and 8.4a judge.

const test = require('node:test');
const assert = require('node:assert/strict');
const {P2_ILLUSION, turnOne} = require('./helpers/calc_fixtures');

const H = () => require('../src/harness/bot_inputs');
const zoroark = b => b.battle.p2.pokemon.find(p => p.species.id === 'zoroarkhisui');

/** Turn 1: p2 leads Zoroark-Hisui disguised as Incineroar (and Milotic); the residue tracker watches from here. */
function disguised() {
	const b = turnOne({p2: P2_ILLUSION});
	const tr = H().trackResidue(b.battle);
	b.turn('move protect, move protect', 'move shadowball 1, move protect');
	assert.ok(zoroark(b).isActive && zoroark(b).illusion, 'Zoroark is on the field disguised');
	return {b, tr};
}

test('residue: no event while the Illusion user stays disguised or has been shown as itself', () => {
	const {b, tr} = disguised();
	tr.check();
	assert.deepEqual(tr.events, {p1: [], p2: []});
	b.turn('move protect, move thunderbolt 1', 'move shadowball 1, move protect'); // the hit ends the Illusion
	assert.ok(!zoroark(b).illusion && !zoroark(b).fainted);
	b.turn('move protect, move protect', 'switch 3, move protect'); // it leaves as itself: nothing hidden
	tr.check();
	assert.deepEqual(tr.events, {p1: [], p2: []});
});

test('residue: an Illusion user that leaves the field still disguised (the viewer facing it)', () => {
	const {b, tr} = disguised();
	b.turn('move protect, move protect', 'switch 3, move protect'); // Zoroark out, still disguised
	tr.check();
	assert.deepEqual(tr.events.p1.map(e => e.event), ['left-disguised']);
	assert.equal(tr.events.p1[0].mon, 'Zoroark');
	assert.equal(tr.events.p2.length, 0, 'its own side knows it');
});

test('residue: an Illusion user shown as itself earlier and disguised again', () => {
	const {b, tr} = disguised();
	b.turn('move protect, move thunderbolt 1', 'move shadowball 1, move protect'); // |replace|: shown as itself
	b.turn('move protect, move protect', 'switch 3, move protect');
	b.turn('move protect, move protect', 'switch 3, move protect'); // back in, disguised again
	assert.ok(zoroark(b).isActive && zoroark(b).illusion);
	tr.check();
	assert.deepEqual(tr.events.p1.map(e => e.event), ['shown-then-disguised']);
});

test('residue rule: which differing positions are accepted residue', () => {
	const {residueDifference} = H();
	const ev = [{event: 'left-disguised', mon: 'Zoroark', turn: 2}];
	const oppPaths = ['input.sides.p2.mons[0].activeTurns', 'input.sides.p2.mons[3].hpPercent', 'input.sides.p2.active[0]',
		'input.sides.p2.illusion', 'input.sides.p1.mons[1].attackedBy[0].index'];
	const yes = x => assert.equal(residueDifference({viewer: 'p1', ...x}), true, JSON.stringify(x));
	const no = x => assert.equal(residueDifference({viewer: 'p1', ...x}), false, JSON.stringify(x));
	yes({events: ev, modelFields: ['facts', 'block'], inputPaths: oppPaths, narrowingPaths: ['narrowing.3[1]']});
	yes({events: ev, modelFields: ['facts_sha256', 'block_sha256'], inputPaths: null}); // a server game: hashes only
	no({events: [], modelFields: ['facts', 'block'], inputPaths: oppPaths}); // no residue event
	no({events: ev, modelFields: ['facts', 'block', 'obs4.opp[0].hp'], inputPaths: oppPaths}); // the observation differs
	no({events: ev, modelFields: ['facts_sha256', 'obs4_sha256'], inputPaths: null});
	no({events: ev, modelFields: ['legal'], inputPaths: []});
	no({events: ev, modelFields: ['facts'], inputPaths: [...oppPaths, 'input.sides.p1.mons[0].hp']}); // own HP
	no({events: ev, modelFields: ['facts'], inputPaths: ['input.field.weather']});
	no({events: ev, modelFields: ['facts'], inputPaths: ['input.sides.p1.mons[0].boosts.atk']});
	no({events: ev, modelFields: ['facts'], inputPaths: ['input.sides.p2.conditions[0]']}); // a side condition
});

test('8.4c engine games: the residue is left out (counted apart); every other position is identical', () => {
	// seed 81109, game 0: a Zoroark-Hisui takes the form of its own active partner. (Seed 81105, used here until
	// 2026-12-22, has no difference left: the bot now keeps two Pokémon shown under one name apart; checked below)
	const r = H().compareEngineGames({games: 1, seed: 81109, rules: 'open', noise: true, teams: 'illusion'});
	assert.ok(r.residue > 0, JSON.stringify({residue: r.residue, byCause: r.byCause}));
	assert.ok(r.residueByEvent['imitates-partner'] > 0, JSON.stringify(r.residueByEvent));
	assert.equal(r.identical + r.residue, r.positions, JSON.stringify(r.otherDifferences.slice(0, 2), null, 1));
	assert.equal(Object.values(r.byCause).reduce((a, b) => a + b, 0), 0, 'differences outside the residue');
	const was = H().compareEngineGames({games: 1, seed: 81105, rules: 'open', noise: true, teams: 'illusion'});
	assert.equal(was.identical, was.positions);
});

test('8.4c engine games: a planted difference in a game with residue is still counted (never left out)', () => {
	const r = H().compareEngineGames({games: 1, seed: 81109, rules: 'open', teams: 'illusion', plant: 'hp'});
	assert.ok(r.positions - r.identical - r.residue > 0, JSON.stringify({positions: r.positions, identical: r.identical,
		residue: r.residue}));
});

test('8.4c engine games: --max-positions counts judged positions (left-out residue does not use up the count)', () => {
	const all = H().compareEngineGames({games: 1, seed: 81109, rules: 'open', teams: 'illusion'});
	const want = all.positions - all.residue;
	const r = H().compareEngineGames({games: 5, seed: 81109, rules: 'open', teams: 'illusion', maxPositions: want});
	assert.equal(r.games, 1);
	assert.equal(r.positions - r.residue, want);
});
