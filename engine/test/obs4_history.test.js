'use strict';
// Phase 4 history and counters (track E2): engine/src/obs4/history.js [C7]. Written before the code (the file is
// committed as an interface stub). Contract (the stub's header):
//   const {History} = require('../src/obs4/history');
//   const h = new History(side); h.update(viewLines);   // the player's own view lines, in order
//   h.snapshot() -> {last: [T0, T1], mons: {'own:<key>' | 'opp:<key>': M}, field: F}
//     T0 = the last completed turn, T1 = the one before; each null when there is none yet, else
//       {turn, actions: {own: {a: A, b: A}, opp: {a: A, b: A}}, first: 'own:a' | 'own:b' | 'opp:a' | 'opp:b' | null}
//       A = {kind: 'move' | 'switch' | 'cant' | 'none', move, target: 'own:a' | ... | null, mega: bool,
//            damage: [{target, pct}]}   (pct: HP lost as % of the target's HP, from the shown HP lines)
//     M = {protectStreak, firstTurn: bool, lastMove, lock: {move, kind, turnsLeft} | null}   (key: base species id)
//     F = {weather: {id, turnsLeft}, terrain: {id, turnsLeft}, trickRoom: {active, turnsLeft},
//          tailwind: {own: {active, turnsLeft}, opp: {...}}, screens: {own: {reflect, lightscreen, auroraveil},
//          opp: {...}} (each {active, turnsLeft})}
//   Built from the player's view only.

const test = require('node:test');
const assert = require('node:assert/strict');

function playLines(seed = 4253, maxTurns = 8) {
	const {Game} = require('../src/game');
	const {TeamSource} = require('../src/teams');
	const {RandomBot} = require('../src/bots/random');
	const {decide} = require('../src/decide');
	const src = new TeamSource({seed});
	const g = new Game({gameId: 'hist', seed, teams: {p1: src.next(), p2: src.next()}});
	const bots = {p1: new RandomBot({seed: 3}), p2: new RandomBot({seed: 4})};
	let guard = 0;
	while (!g.ended && guard++ < 5000) {
		for (const side of g.waiting()) decide(g, side, bots[side]);
		if (g.battle.turn > maxTurns) break;
	}
	return g.viewLines('p1', 0);
}

test('snapshot shape: two turns, per-Pokémon counters, field timers', () => {
	const {History} = require('../src/obs4/history');
	const h = new History('p1');
	const s0 = h.snapshot();
	assert.equal(s0.last.length, 2);
	assert.equal(s0.last[0], null);
	assert.equal(s0.last[1], null);
	h.update(playLines());
	const s = h.snapshot();
	assert.ok(s.last[0] && s.last[1], 'after several turns both remembered turns exist');
	assert.equal(s.last[0].turn, s.last[1].turn + 1);
	for (const T of s.last) {
		for (const side of ['own', 'opp']) for (const slot of ['a', 'b']) {
			const A = T.actions[side][slot];
			assert.ok(['move', 'switch', 'cant', 'none'].includes(A.kind), A.kind);
			for (const d of A.damage || []) assert.ok(d.pct >= 0 && d.pct <= 100, d.pct);
		}
	}
	for (const k of ['weather', 'terrain', 'trickRoom', 'tailwind', 'screens']) assert.ok(k in s.field, k);
	assert.ok(Object.keys(s.mons).length > 0);
});

test('every action in the last turn matches a |move| or |switch| line of that turn', () => {
	const {History} = require('../src/obs4/history');
	const lines = playLines(4254);
	const h = new History('p1');
	h.update(lines);
	const T = h.snapshot().last[0];
	const start = lines.lastIndexOf(`|turn|${T.turn}`);
	const end = lines.indexOf(`|turn|${T.turn + 1}`);
	assert.ok(start >= 0 && end > start);
	const turnLines = lines.slice(start, end);
	for (const side of ['own', 'opp']) for (const slot of ['a', 'b']) {
		const A = T.actions[side][slot];
		if (A.kind !== 'move') continue;
		const p = side === 'own' ? 'p1' : 'p2';
		const id = s => s.toLowerCase().replace(/[^a-z0-9]/g, '');
		assert.ok(turnLines.some(l => l.startsWith(`|move|${p}${slot}: `) && id(l.split('|')[3]) === A.move),
			`${side}.${slot} ${A.move} not in turn ${T.turn}'s log`);
	}
});

test('Protect streak counts protect-type moves in a row and resets on another move', () => {
	const {History} = require('../src/obs4/history');
	const h = new History('p1');
	const mon = 'p1a: Incineroar';
	const turn = (n, move) => [
		`|turn|${n}`,
		`|move|${mon}|${move}|${mon}`,
		...(move === 'Protect' ? [`|-singleturn|${mon}|Protect`] : []),
		'|upkeep',
	];
	h.update(['|switch|p1a: Incineroar|Incineroar, L50, M|100/100', ...turn(1, 'Protect'), ...turn(2, 'Protect')]);
	assert.equal(h.snapshot().mons['own:incineroar'].protectStreak, 2);
	h.update([...turn(3, 'Fake Out'), '|turn|4']);
	assert.equal(h.snapshot().mons['own:incineroar'].protectStreak, 0);
});

test('Tailwind is active with turns left after it starts and inactive after it ends', () => {
	const {History} = require('../src/obs4/history');
	const h = new History('p1');
	h.update(['|turn|1', '|move|p2a: Whimsicott|Tailwind|p2a: Whimsicott', '|-sidestart|p2: P2|move: Tailwind', '|upkeep',
		'|turn|2']);
	const tw = h.snapshot().field.tailwind.opp;
	assert.equal(tw.active, true);
	assert.ok(tw.turnsLeft >= 1 && tw.turnsLeft <= 4, tw.turnsLeft);
	assert.equal(h.snapshot().field.tailwind.own.active, false);
	h.update(['|-sideend|p2: P2|move: Tailwind', '|upkeep', '|turn|3']);
	assert.equal(h.snapshot().field.tailwind.opp.active, false);
});
