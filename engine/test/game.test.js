'use strict';
// Check 1.1a/1.1c at a small count, and the Game contract the harnesses rely on.
//
// Game contract (engine/src/game.js):
//   new Game({gameId, seed, teams: {p1, p2}, formatid?, turnCap?})  formatid must be the run's (1.1c)
//   g.formatid           read back from battle.format.id
//   g.waiting()          sides that owe a choice now
//   g.request(side)      copy of Showdown's request for that side
//   g.legal(side)        legal list (engine/src/actions.js) minus options refused at this decision
//   g.playerInput(side)  {request, view}: everything a player or bot may use
//   g.choose(side, c)    {ok: true} | {ok: false, kind: 'unavailable' | 'invalid', message}
//   g.refusals           {unavailable, invalid}
//   g.ended, g.result    result: {winner: 'p1'|'p2'|null, draw, reason: 'win'|'tie'|'turncap', score: {p1, p2}, turns}
//   g.record()           replay record {gameId, formatid, seed, teams (packed), choices: [{side, choice, outcome}], result}
// engine/src/decide.js: decide(game, side, decider) asks decider.decide({request, view, legal, exclude})
//   for {choice}; on an [Unavailable choice] refusal it adds the choice to `exclude` and asks again (C1).

const test = require('node:test');
const assert = require('node:assert/strict');
const {FORMAT} = require('./helpers/showdown');

function playRandom(gameId, seed, teamSeed) {
	const {Game} = require('../src/game');
	const {TeamSource} = require('../src/teams');
	const {RandomBot} = require('../src/bots/random');
	const {decide} = require('../src/decide');
	const src = new TeamSource({seed: teamSeed});
	const g = new Game({gameId, seed, teams: {p1: src.next(), p2: src.next()}});
	const bots = {p1: new RandomBot({seed: seed * 2}), p2: new RandomBot({seed: seed * 2 + 1})};
	let decisions = 0;
	while (!g.ended) {
		const w = g.waiting();
		assert.ok(w.length > 0, 'a running game always waits for someone');
		for (const side of w) { decide(g, side, bots[side]); decisions++; }
		assert.ok(decisions < 20000, 'runaway game');
	}
	return {g, decisions};
}

test('1.1a (small): 30 random-vs-random games finish with a result, 0 invalid choices, format read back', () => {
	for (let i = 0; i < 30; i++) {
		const {g} = playRandom(`t${i}`, 500 + i, 900 + i);
		assert.equal(g.formatid, FORMAT);
		assert.ok(g.ended);
		assert.equal(g.refusals.invalid, 0);
		const r = g.result;
		assert.ok(['win', 'tie', 'turncap'].includes(r.reason));
		if (r.reason === 'win') {
			assert.ok(['p1', 'p2'].includes(r.winner));
			assert.equal(r.score[r.winner], 1);
			assert.equal(r.score[r.winner === 'p1' ? 'p2' : 'p1'], 0);
		} else {
			assert.equal(r.winner, null);
			assert.deepEqual(r.score, {p1: 0.5, p2: 0.5});
		}
		assert.ok(r.turns >= 1 && r.turns <= 150);
	}
});

test('game record carries seed, packed validated teams and every choice with its outcome', () => {
	const {g} = playRandom('rec', 77, 78);
	const rec = g.record();
	assert.equal(rec.gameId, 'rec');
	assert.equal(rec.formatid, FORMAT);
	assert.ok(rec.seed);
	assert.equal(typeof rec.teams.p1, 'string');
	assert.equal(typeof rec.teams.p2, 'string');
	assert.ok(rec.choices.length > 0);
	for (const c of rec.choices) {
		assert.ok(['p1', 'p2'].includes(c.side));
		assert.equal(typeof c.choice, 'string');
		assert.ok(['accepted', 'unavailable', 'invalid'].includes(c.outcome));
	}
	assert.deepEqual(rec.result, g.result);
});

test('playerInput contains only the request and the player view (no battle object)', () => {
	const {Game} = require('../src/game');
	const {TeamSource} = require('../src/teams');
	const src = new TeamSource({seed: 1});
	const g = new Game({gameId: 'pi', seed: 1, teams: {p1: src.next(), p2: src.next()}});
	const input = g.playerInput('p1');
	assert.deepEqual(Object.keys(input).sort(), ['request', 'view']);
	assert.ok(input.request.teamPreview, 'first decision is team preview');
	assert.equal(typeof input.view, 'string');
	// it must survive a JSON round trip unchanged: plain data only
	assert.deepEqual(JSON.parse(JSON.stringify(input)), input);
});

test('an invalid choice is reported as invalid and counted; the game is not advanced', () => {
	const {Game} = require('../src/game');
	const {TeamSource} = require('../src/teams');
	const src = new TeamSource({seed: 2});
	const g = new Game({gameId: 'inv', seed: 2, teams: {p1: src.next(), p2: src.next()}});
	const r = g.choose('p1', 'move 9');
	assert.equal(r.ok, false);
	assert.equal(r.kind, 'invalid');
	assert.equal(g.refusals.invalid, 1);
	assert.ok(g.waiting().includes('p1'));
});
