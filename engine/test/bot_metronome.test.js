'use strict';
// Hunt round 1 (orchestrator request 2026-12-21): the Metronome item's consecutive-use state in the bot's reader
// (engine/src/bot/protocol_state.js), written before the code. Showdown's item (pinned engine, data/items.js
// metronome; Champions does not change it): on switch-in its volatile starts with lastMove '' and numConsecutive 0; at
// each move's TryMove step (after the '|move|' line; not for a move that calls another, not when the move has no target
// or stops before that step: a charge turn, a foe's Dazzling / Queenly Majesty / Armor Tail, Damp, Powder, Primordial
// Sea / Desolate Land) the count goes up when the move is the last one and the user's last-turn move worked, else it is
// 0 (a two-turn move's second turn: 1 when new); the item lost, the volatile is dropped at that step. All of it follows
// from what the player is shown (the item on the open sheet, the moves and their results), so the bot's input must equal
// the state reader's (readState) at every decision, for both players: its own holder and the opponent's.
// The battle is played by Showdown itself; nothing is typed by hand.

const test = require('node:test');
const assert = require('node:assert/strict');
const {P1, P2, mon, turnOne} = require('./helpers/calc_fixtures');
const {Teams} = require('./helpers/showdown');
const {readState} = require('../src/calc/state');

// p1: Whimsicott holds the Metronome item (no other on the team: Item Clause); p2: Farigiraf does
const WHIMSICOTT = mon('Whimsicott', {item: 'Metronome', ability: 'Infiltrator',
	moves: ['Protect', 'Tailwind', 'Moonblast', 'Helping Hand']});
const FARIGIRAF = mon('Farigiraf', {item: 'Metronome', ability: 'Armor Tail', moves: ['Protect', 'Psychic', 'Trick Room', 'Hyper Voice']});
const T1 = [P1[0], P1[1], P1[2], P1[3], P1[4], WHIMSICOTT];
const T2 = [FARIGIRAF, P2[1], P2[2], P2[3], P2[4], P2[5]];

/** A side's input as the bot's reader builds it from that side's lines and requests so far. */
function botReader(b, side) {
	const {Channel} = require('../src/harness/bot_inputs');
	const {BotPlayer} = require('../src/bot/pipeline');
	const bot = new BotPlayer({side, team: Teams.pack(b.teams[side]), rules: 'open'});
	const chan = new Channel({battle: b.battle}, side);
	let fed = 0;
	return () => {
		const lines = chan.sync();
		bot.feed(lines.slice(fed));
		fed = lines.length;
		const req = b.request(side);
		if (req && req.side) bot.state.request(req);
		return bot.state.input();
	};
}

const metronome = (input, side, k) => input.sides[side].mons[k].volatiles.find(v => v.id === 'metronome') || null;

test('the Metronome item: the bot reads its move and count as Showdown keeps them (repeats, a move change, a failed move, switching out and back)', () => {
	// p1 leads Whimsicott and Garchomp, p2 Farigiraf and Milotic
	const b = turnOne({p1: T1, p2: T2, bring: 'team 6123'});
	const readers = {p1: botReader(b, 'p1'), p2: botReader(b, 'p2')};
	const W = 5, F = 0; // sheet indexes of the holders
	const seen = [];
	const compare = label => {
		for (const side of ['p1', 'p2']) {
			const want = readState(b.battle, side);
			assert.deepEqual(readers[side](), want, `${label}: ${side}'s input`);
		}
		const inp = readState(b.battle, 'p1');
		seen.push({label, w: metronome(inp, 'p1', W), f: metronome(inp, 'p2', F)});
	};
	compare('turn 1');
	// p1: Whimsicott (a) + Garchomp (b); p2: Farigiraf (a) + Milotic (b)
	const turns = [
		['a first move', 'move helpinghand -2, move protect', 'move trickroom, move recover'],
		['repeated', 'move helpinghand -2, move dragonclaw 2', 'move trickroom, move recover'],
		['repeated again', 'move helpinghand -2, move protect', 'move trickroom, move recover'],
		['move change', 'move moonblast 1, move protect', 'move psychic 2, move recover'],
		['repeated (into Protect last turn)', 'move moonblast 1, move dragonclaw 2', 'move psychic 2, move recover'],
		['move change', 'move tailwind, move protect', 'move psychic 2, move protect'],
		['repeated, fails', 'move tailwind, move dragonclaw 2', 'move protect, move recover'],
		['repeated after a failure', 'move tailwind, move protect', 'move protect, move recover'],
		['switched out', 'switch 3, move dragonclaw 2', 'switch 3, move scald 1'],
		['switched back', 'switch 3, move protect', 'switch 3, move protect'],
		['after the switch', 'move helpinghand -2, move dragonclaw 2', 'move trickroom, move scald 1'],
	];
	for (const [label, c1, c2] of turns) {
		b.turn(c1, c2);
		if (b.battle.ended) break;
		compare(label);
	}
	// Showdown's own values went through the cases the test is about
	const log = seen.map(x => `${x.label}: ${JSON.stringify(x.w)} ${JSON.stringify(x.f)}`).join('\n');
	const counts = seen.map(x => [x.w && x.w.count, x.f && x.f.count]);
	assert.equal(seen.length, turns.length + 1, log);
	assert.ok(counts.some(([w, f]) => w >= 2 || f >= 2), `a count of 2 or more: ${log}`);
	assert.ok(counts.some(([w, f]) => w === null && f === null), `both holders off the field: ${log}`);
	assert.ok(seen.some((x, i) => i > 0 && x.w && x.w.move === 'tailwind' && x.w.count === 0 && seen[i - 1].w.move === 'tailwind'),
		`a repeated move after a failed one counts 0: ${log}`);
});

test('the Metronome item: a move stopped before its TryMove step (Armor Tail) leaves the count as it was, in the bot as in Showdown', () => {
	// p1 leads Kingambit (Metronome item) and Garchomp; p2 Farigiraf (Armor Tail: blocks priority moves at TryMove,
	// before the item's step) and Milotic
	const KINGAMBIT = mon('Kingambit', {item: 'Metronome', ability: 'Defiant', moves: ['Protect', 'Kowtow Cleave', 'Sucker Punch', 'Iron Head']});
	const b = turnOne({p1: [P1[0], P1[1], KINGAMBIT, P1[3], P1[4], P1[5]], p2: P2, bring: 'team 3124'});
	const readers = {p1: botReader(b, 'p1'), p2: botReader(b, 'p2')};
	const K = 2;
	const seen = [];
	const turns = [
		['move ironhead 1, move protect', 'move trickroom, move recover'],
		['move suckerpunch 1, move dragonclaw 2', 'move psychic 2, move scald 1'],
		['move ironhead 1, move protect', 'move psychic 2, move recover'],
		['move ironhead 1, move dragonclaw 2', 'move psychic 2, move scald 1'],
	];
	for (const [c1, c2] of turns) {
		b.turn(c1, c2);
		for (const side of ['p1', 'p2']) assert.deepEqual(readers[side](), readState(b.battle, side), `${c1}: ${side}'s input`);
		seen.push(metronome(readState(b.battle, 'p1'), 'p1', K));
	}
	const log = JSON.stringify(seen);
	assert.ok(b.battle.log.some(l => /^\|cant\|p2a: Farigiraf\|ability: Armor Tail\|Sucker Punch/.test(l)), 'Armor Tail blocked Sucker Punch');
	assert.equal(seen[1].move, 'ironhead', `the blocked Sucker Punch is not the item's last move: ${log}`);
	assert.equal(seen[3].count, 1, `Iron Head after Iron Head that worked: ${log}`);
});
