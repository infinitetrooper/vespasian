'use strict';
// Check 1.8a: 5 scripted cases. A game that reaches the cap stops after 150 completed turns and is a draw
// worth 0.5 to each side [C2]; an engine tie is recorded the same way; a tie on the cap turn is counted
// once; a decisive game is the control.
//
// Contract additions (engine/src/game.js):
//   new Game({..., turnCap = 150, onEnd(result)})  onEnd is called exactly once per game.
//   g.battle  the underlying Showdown Battle. Tests only (to script engine ties and refill PP);
//             product code outside game.js never touches it.
// Preconditions checked while writing this test (Showdown alone, no product code): the Reg M-D format
// has no Endless Battle Clause, and both endless scripts below run past turn 160 without Showdown ending
// the battle — so the cap, not the engine, is what stops cases 1 and 2.

const test = require('node:test');
const assert = require('node:assert/strict');
const {Dex, mon, validated, FORMAT} = require('./helpers/showdown');

const TEAM = [
	mon('Milotic', {item: 'Leftovers', ability: 'Competitive', moves: ['Protect', 'Recover', 'Scald', 'Ice Beam']}),
	mon('Farigiraf', {item: 'Sitrus Berry', ability: 'Armor Tail', moves: ['Protect', 'Trick Room', 'Psychic', 'Hyper Voice']}),
	mon('Sylveon', {item: 'Lum Berry', ability: 'Pixilate', moves: ['Protect', 'Wish', 'Moonblast', 'Quick Attack']}),
	mon('Whimsicott', {item: 'Mental Herb', ability: 'Infiltrator', moves: ['Protect', 'Tailwind', 'Moonblast', 'Helping Hand']}),
	mon('Toxtricity', {item: 'Focus Sash', ability: 'Punk Rock', moves: ['Protect', 'Overdrive', 'Sludge Bomb', 'Boomburst']}),
	mon('Kingambit', {item: 'Chople Berry', ability: 'Defiant', moves: ['Protect', 'Kowtow Cleave', 'Sucker Punch', 'Iron Head']}),
];

test('precondition: Reg M-D has no Endless Battle Clause', () => {
	const rt = Dex.formats.getRuleTable(Dex.formats.get(FORMAT));
	assert.equal(rt.has('endlessbattleclause'), false);
});

function scriptedGame({seed, preview, turnChoice, beforeTurn, patch}) {
	const {Game} = require('../src/game');
	const {decide} = require('../src/decide');
	const ends = [];
	const g = new Game({
		gameId: `cap-${seed}`, seed, teams: {p1: validated(TEAM, FORMAT), p2: validated(TEAM, FORMAT)},
		onEnd: r => ends.push(r),
	});
	if (patch) patch(g);
	const bot = {
		decide({legal}) {
			if (legal.kind === 'preview') return {choice: preview};
			const want = legal.actions.find(a => a.choice === turnChoice);
			assert.ok(want, `${turnChoice} not on the list at turn ${g.battle.turn}`);
			return {choice: want.choice};
		},
	};
	let guard = 0;
	while (!g.ended) {
		if (beforeTurn) beforeTurn(g);
		for (const side of g.waiting()) decide(g, side, bot);
		assert.ok(guard++ < 1000);
	}
	return {g, ends};
}

const refill = g => {
	for (const s of ['p1', 'p2']) for (const p of g.battle[s].pokemon) for (const m of p.moveSlots) m.pp = m.maxpp;
};
const assertDraw = (r, reason, turns) => {
	assert.equal(r.reason, reason);
	assert.equal(r.winner, null);
	assert.equal(r.draw, true);
	assert.deepEqual(r.score, {p1: 0.5, p2: 0.5});
	if (turns !== undefined) assert.equal(r.turns, turns);
};

test('1.8a case 1: endless switching stops after turn 150 as a draw worth 0.5 each', () => {
	const {g, ends} = scriptedGame({seed: 1, preview: 'team 1234', turnChoice: 'switch 3, switch 4'});
	assert.equal(ends.length, 1);
	assertDraw(g.result, 'turncap', 150);
	assert.equal(g.battle.turn, 151, 'stopped right after the 150th turn resolved');
});

test('1.8a case 2: endless status moves with PP refilled stop after turn 150 as a draw', () => {
	const {g, ends} = scriptedGame({seed: 2, preview: 'team 1234', turnChoice: 'move 2, move 2', beforeTurn: refill});
	assert.equal(ends.length, 1);
	assertDraw(g.result, 'turncap', 150);
});

// Fix of 2026-12-14, U1: the pinned Showdown's Battle has no nextTurn(); the method that ends a turn and
// starts the next one is endTurn(). Same patch point: Showdown's own tie() replaces the step to turn+1.
const tieAt = turn => g => {
	const orig = g.battle.endTurn.bind(g.battle);
	g.battle.endTurn = () => (g.battle.turn === turn ? g.battle.tie() : orig());
};

test('1.8a case 3: an engine tie (Showdown\'s own tie, turn 5) is recorded as a draw worth 0.5 each', () => {
	const {g, ends} = scriptedGame({seed: 3, preview: 'team 1234', turnChoice: 'move 2, move 2', beforeTurn: refill, patch: tieAt(5)});
	assert.equal(ends.length, 1);
	assertDraw(g.result, 'tie', 5);
});

test('1.8a case 4: an engine tie on the 150th turn is counted once', () => {
	const {g, ends} = scriptedGame({seed: 4, preview: 'team 1234', turnChoice: 'move 2, move 2', beforeTurn: refill, patch: tieAt(150)});
	assert.equal(ends.length, 1, 'one result, not a tie plus a cap');
	assert.ok(['tie', 'turncap'].includes(g.result.reason));
	// Added 2026-12-15 (Phase 1 close review): decisions.md row "Turn cap by Showdown's own tie (U1)" says
	// an engine tie on turn 150 is recorded once, as a tie; this pins that wording.
	assert.equal(g.result.reason, 'tie', 'an engine tie on the cap turn is recorded as a tie');
	assertDraw(g.result, g.result.reason, 150);
	assert.equal(g.result.score.p1 + g.result.score.p2, 1);
});

test('1.8a case 5 (control): a decisive game is a win worth 1 / 0', () => {
	const {Game} = require('../src/game');
	const {TeamSource} = require('../src/teams');
	const {RandomBot} = require('../src/bots/random');
	const {decide} = require('../src/decide');
	let found = null;
	for (let s = 0; s < 10 && !found; s++) {
		const src = new TeamSource({seed: 700 + s});
		const ends = [];
		const g = new Game({gameId: `win-${s}`, seed: 700 + s, teams: {p1: src.next(), p2: src.next()}, onEnd: r => ends.push(r)});
		const bots = {p1: new RandomBot({seed: s}), p2: new RandomBot({seed: s + 100})};
		while (!g.ended) for (const side of g.waiting()) decide(g, side, bots[side]);
		if (g.result.reason === 'win') found = {g, ends};
	}
	assert.ok(found, 'a decisive game within 10 random games');
	const {g, ends} = found;
	assert.equal(ends.length, 1);
	assert.equal(g.result.draw, false);
	const loser = g.result.winner === 'p1' ? 'p2' : 'p1';
	assert.equal(g.result.score[g.result.winner], 1);
	assert.equal(g.result.score[loser], 0);
	assert.ok(g.result.turns < 150);
});
