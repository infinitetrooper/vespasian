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

// ---- added by track E2 before the code (same contract; extra fields: A.actor, M.active, M.locks, F.*.known)

function sheetLine(side, text) {
	const {Teams} = require('pokemon-showdown');
	return `|showteam|${side}|${Teams.pack(Teams.import(text))}`;
}
const P1_SHEET = 'Garchomp @ Dragon Fang\nAbility: Rough Skin\nLevel: 50\n- Dragon Claw\n- Protect\n\n' +
	'Incineroar @ Charcoal\nAbility: Intimidate\nLevel: 50\n- Fake Out\n- Seismic Toss\n';
const P2_SHEET = 'Rotom-Wash @ Light Clay\nAbility: Levitate\nLevel: 50\n- Light Screen\n- Protect\n\n' +
	'Dragonite @ Choice Band\nAbility: Inner Focus\nLevel: 50\n- Extreme Speed\n- Iron Head\n';
const START = [
	'|switch|p1a: Garchomp|Garchomp, L50, F|185/185', '|switch|p1b: Incineroar|Incineroar, L50, M|202/202',
	'|switch|p2a: Rotom|Rotom-Wash, L50|100/100', '|switch|p2b: Dragonite|Dragonite, L50, F|100/100', '|turn|1',
];

test('damage is HP lost as % of the target\'s HP, from the shown HP lines (Champions suffixes too)', () => {
	const {History} = require('../src/obs4/history');
	const h = new History('p1');
	h.update([...START,
		'|move|p2a: Rotom|Night Shade|p1a: Garchomp', '|-damage|p1a: Garchomp|135/185',
		'|-damage|p2a: Rotom|88/100|[from] ability: Rough Skin|[of] p1a: Garchomp',
		'|move|p1b: Incineroar|Seismic Toss|p2b: Dragonite', '|-damage|p2b: Dragonite|50/100y',
		'|move|p1a: Garchomp|Earthquake|p2b: Dragonite|[spread] p1b,p2b',
		'|-damage|p1b: Incineroar|150/202', '|-damage|p2b: Dragonite|10/100',
		'|', '|-damage|p1b: Incineroar|140/202|[from] Sandstorm', '|upkeep', '|turn|2']);
	const T = h.snapshot().last[0];
	const pct = (A, target) => (A.damage.find(d => d.target === target) || {pct: 0}).pct;
	assert.ok(Math.abs(pct(T.actions.opp.a, 'own:a') - 100 * 50 / 185) < 1e-9);
	assert.equal(pct(T.actions.own.b, 'opp:b'), 50);
	assert.ok(Math.abs(pct(T.actions.own.a, 'own:b') - 100 * 52 / 202) < 1e-9, 'damage to an ally counts');
	assert.equal(pct(T.actions.own.a, 'opp:b'), 40);
	assert.equal(T.actions.own.a.target, null, 'a spread move has no chosen target');
	assert.equal(T.actions.opp.a.target, 'own:a');
	assert.equal(T.actions.opp.b.kind, 'none');
	assert.equal(T.first, 'opp:a');
	assert.equal(T.actions.opp.a.actor, 'opp:rotom');
});

test('closed sheets: an item-dependent timer is unknown until the item is revealed; open sheets know it', () => {
	const {History} = require('../src/obs4/history');
	const lines = [sheetLine('p1', P1_SHEET), sheetLine('p2', P2_SHEET), ...START,
		'|move|p2a: Rotom|Light Screen|p2a: Rotom', '|-sidestart|p2: P2|move: Light Screen', '|upkeep', '|turn|2'];
	const open = new History('p1', {rules: 'open'});
	open.update(lines);
	assert.deepEqual(open.snapshot().field.screens.opp.lightscreen, {active: true, turnsLeft: 7, known: true});
	const closed = new History('p1', {rules: 'closed'});
	closed.update(lines);
	const ls = closed.snapshot().field.screens.opp.lightscreen;
	assert.equal(ls.active, true);
	assert.equal(ls.known, false);
	assert.equal(ls.turnsLeft, null);
	// Knock Off reveals the Light Clay it held all along: the timer becomes known (8 - 2 ends of turn = 6 at turn 3)
	closed.update(['|move|p1b: Incineroar|Knock Off|p2a: Rotom', '|-damage|p2a: Rotom|60/100',
		'|-enditem|p2a: Rotom|Light Clay|[from] move: Knock Off|[of] p1b: Incineroar', '|upkeep', '|turn|3']);
	assert.deepEqual(closed.snapshot().field.screens.opp.lightscreen, {active: true, turnsLeft: 6, known: true});
	// own items are always known
	const own = new History('p2', {rules: 'closed'});
	own.update(lines);
	assert.deepEqual(own.snapshot().field.screens.own.lightscreen, {active: true, turnsLeft: 7, known: true});
});

test('closed sheets: a choice lock is known only once the item is known', () => {
	const {History} = require('../src/obs4/history');
	const lines = [sheetLine('p1', P1_SHEET), sheetLine('p2', P2_SHEET), ...START,
		'|move|p2b: Dragonite|Extreme Speed|p1a: Garchomp', '|-damage|p1a: Garchomp|100/185', '|upkeep', '|turn|2'];
	const open = new History('p1', {rules: 'open'});
	open.update(lines);
	assert.deepEqual(open.snapshot().mons['opp:dragonite'].locks.choice, {move: 'extremespeed'});
	const closed = new History('p1', {rules: 'closed'});
	closed.update(lines);
	const m = closed.snapshot().mons['opp:dragonite'];
	assert.equal(m.locks.choiceKnown, false);
	assert.equal(m.locks.choice, null);
	assert.equal(closed.snapshot().mons['opp:rotom'].locks.choiceKnown, true, 'has not moved: nothing unknown');
	closed.update(['|-item|p2b: Dragonite|Choice Band|[from] ability: Frisk|[of] p1a: Garchomp|[identify]']);
	assert.deepEqual(closed.snapshot().mons['opp:dragonite'].locks.choice, {move: 'extremespeed'});
	assert.equal(closed.snapshot().mons['opp:dragonite'].locks.choiceKnown, true);
});

test('a turn\'s actions: called moves and replacements after the end of turn are not actions', () => {
	const {History} = require('../src/obs4/history');
	const h = new History('p1');
	h.update([...START,
		'|move|p1a: Garchomp|Dragon Claw|p2b: Dragonite', '|-damage|p2b: Dragonite|0 fnt', '|faint|p2b: Dragonite',
		'|move|p2a: Rotom|Metronome|p2a: Rotom', '|move|p2a: Rotom|Night Shade|p1b: Incineroar|[from] move: Metronome',
		'|-damage|p1b: Incineroar|152/202', '|upkeep',
		'|switch|p2b: Whimsicott|Whimsicott, L50, F|100/100', '|turn|2']);
	const s = h.snapshot();
	const T = s.last[0];
	assert.equal(T.turn, 1);
	assert.equal(T.actions.opp.a.move, 'metronome');
	assert.equal(T.actions.opp.b.kind, 'none', 'fainted before acting; the replacement is not an action');
	assert.equal(T.actions.own.a.damage[0].pct, 100);
	assert.equal(s.mons['opp:whimsicott'].firstTurn, true);
	assert.equal(s.mons['opp:dragonite'].active, false);
	assert.equal(s.mons['own:garchomp'].firstTurn, false);
});

test('Trick Room and screens count down once per end of turn; reusing Trick Room ends it', () => {
	const {History} = require('../src/obs4/history');
	const h = new History('p1');
	h.update([...START, '|move|p1b: Incineroar|Trick Room|p1b: Incineroar',
		'|-fieldstart|move: Trick Room|[of] p1b: Incineroar', '|upkeep', '|turn|2']);
	assert.deepEqual(h.snapshot().field.trickRoom, {active: true, turnsLeft: 4});
	h.update(['|upkeep', '|turn|3']);
	assert.deepEqual(h.snapshot().field.trickRoom, {active: true, turnsLeft: 3});
	h.update(['|move|p2a: Rotom|Trick Room|p2a: Rotom', '|-fieldend|move: Trick Room', '|upkeep', '|turn|4']);
	assert.deepEqual(h.snapshot().field.trickRoom, {active: false, turnsLeft: 0});
});

// Oracle: at every p1 decision of random games, History's open-sheet counters equal Showdown's own state
// (engine/tools/history4.js oracle; the tool reads the battle object, History never does).
test('oracle: at every p1 decision of random games, History equals Showdown\'s own counters and timers', () => {
	const {oracle} = require('../tools/history4');
	const {decisions, mismatches, seen} = oracle({games: 12, seed: 4255});
	assert.ok(decisions >= 100, `${decisions} decisions`);
	assert.ok(seen.weather > 0 && seen.streak > 0 && seen.choice > 0, JSON.stringify(seen));
	assert.deepEqual(mismatches.filter(m => !m.illusion).slice(0, 10), []);
});
