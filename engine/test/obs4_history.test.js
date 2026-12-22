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

// Illusion (merge step: track E2's flag). The view lines name the disguise; History books what it sees and moves
// it to the real Pokémon when the disguise breaks (|replace|, both players) or, for the viewer's own side, as soon
// as the request shows the truth (ownActive, called by Observer4 at each decision).
const ILLUSION_LINES = [
	'|switch|p1a: Sinistcha|Sinistcha, L50|130/130', '|switch|p1b: Garchomp|Garchomp, L50, M|183/183',
	'|switch|p2a: Whimsicott|Whimsicott, L50, M|100/100', '|switch|p2b: Dragonite|Dragonite, L50, M|100/100',
	'|turn|1', '|', '|move|p1a: Sinistcha|Protect|p1a: Sinistcha', '|-singleturn|p1a: Sinistcha|Protect',
	'|move|p2a: Whimsicott|Tailwind|p2a: Whimsicott', '|-sidestart|p2: P2|move: Tailwind', '|', '|upkeep',
	'|turn|2', '|', '|move|p2a: Whimsicott|Moonblast|p1a: Sinistcha', '|-damage|p1a: Sinistcha|100/130',
	'|replace|p1a: Zoroark|Zoroark-Hisui, L50, F', '|-end|p1a: Zoroark|Illusion',
	'|move|p1a: Zoroark|Shadow Ball|p2a: Whimsicott', '|-damage|p2a: Whimsicott|60/100', '|', '|upkeep', '|turn|3',
];

test('Illusion, own side: the request\'s truth moves the disguise\'s counters and actions to the real Pokémon', () => {
	const {History} = require('../src/obs4/history');
	const h = new History('p1');
	h.update(ILLUSION_LINES.slice(0, ILLUSION_LINES.indexOf('|turn|2') + 1));
	let s = h.snapshot();
	assert.equal(s.mons['own:sinistcha'].lastMove, 'protect', 'before the request is seen, the view names the disguise');
	h.ownActive([{pos: 0, species: 'Zoroark-Hisui'}, {pos: 1, species: 'Garchomp'}]);
	s = h.snapshot();
	assert.equal(s.mons['own:zoroark'].lastMove, 'protect');
	assert.equal(s.mons['own:zoroark'].protectStreak, 1);
	assert.equal(s.mons['own:zoroark'].active, true);
	assert.equal(s.mons['own:sinistcha'].lastMove, '');
	assert.equal(s.mons['own:sinistcha'].protectStreak, 0);
	assert.equal(s.mons['own:sinistcha'].active, false);
	assert.equal(s.last[0].actions.own.a.actor, 'own:zoroark');
	h.update(ILLUSION_LINES.slice(ILLUSION_LINES.indexOf('|turn|2') + 1));
	s = h.snapshot();
	assert.equal(s.mons['own:zoroark'].lastMove, 'shadowball');
	assert.equal(s.last[0].actions.own.a.actor, 'own:zoroark');
	assert.equal(s.last[1].actions.own.a.actor, 'own:zoroark');
});

test('Illusion, opponent: the disguise is what the player sees until |replace|, then the real Pokémon', () => {
	const {History} = require('../src/obs4/history');
	const h = new History('p2');
	h.update(ILLUSION_LINES.slice(0, ILLUSION_LINES.indexOf('|turn|2') + 1));
	let s = h.snapshot();
	assert.equal(s.mons['opp:sinistcha'].lastMove, 'protect');
	assert.equal(s.last[0].actions.opp.a.actor, 'opp:sinistcha');
	h.update(ILLUSION_LINES.slice(ILLUSION_LINES.indexOf('|turn|2') + 1));
	s = h.snapshot();
	assert.equal(s.mons['opp:zoroark'].lastMove, 'shadowball');
	assert.equal(s.mons['opp:zoroark'].active, true);
	assert.equal(s.mons['opp:sinistcha'].lastMove, '');
	assert.equal(s.mons['opp:sinistcha'].active, false);
	assert.equal(s.last[0].actions.opp.a.actor, 'opp:zoroark');
	assert.equal(s.last[1].actions.opp.a.actor, 'opp:zoroark', 'the turn-1 Protect is rebooked once the truth is shown');
});

test('Illusion disguised as the teammate in the other slot: two records, joined back on |replace|', () => {
	const {History} = require('../src/obs4/history');
	const h = new History('p1');
	h.update([
		'|switch|p2a: Dedenne|Dedenne, L50, M|100/100', '|switch|p2b: Toxapex|Toxapex, L50, F|100/100',
		'|switch|p1a: Pawmot|Pawmot, L50, M|156/156', '|switch|p1b: Golisopod|Golisopod, L50, F|161/161',
		'|turn|1', '|', '|move|p2b: Toxapex|Bitter Malice|p1a: Pawmot', '|-damage|p1a: Pawmot|120/156',
		'|move|p2a: Dedenne|Nuzzle|p1b: Golisopod', '|faint|p2a: Dedenne', '|', '|upkeep',
		'|switch|p2a: Toxapex|Toxapex, L50, F|100/100', '|turn|2',
	]);
	let s = h.snapshot();
	assert.deepEqual(Object.keys(s.mons).filter(k => k.includes('#')), [], 'no shadow record in the snapshot');
	assert.equal(s.mons['opp:toxapex'].lastMove, 'bittermalice', 'the slot b record is the one the player saw act');
	h.update(['|', '|move|p2a: Toxapex|Infestation|p2b: Toxapex', '|-damage|p2b: Toxapex|65/100',
		'|replace|p2b: Zoroark|Zoroark-Hisui, L50, M', '|-end|p2b: Zoroark|Illusion', '|', '|upkeep', '|turn|3']);
	s = h.snapshot();
	assert.equal(s.mons['opp:zoroark'].lastMove, 'bittermalice');
	assert.equal(s.mons['opp:zoroark'].active, true);
	assert.equal(s.mons['opp:toxapex'].lastMove, 'infestation');
	assert.equal(s.mons['opp:toxapex'].active, true);
	assert.equal(s.last[1].actions.opp.b.actor, 'opp:zoroark', 'turn 1 Bitter Malice rebooked');
	assert.equal(s.last[0].actions.opp.a.actor, 'opp:toxapex');
});

// Formal check 4.15b, 2026-12-22 (shard 6 seed 3454887712, game 75): an Illusion user shown as Politoed in slot a, the
// real Politoed switches into slot b (a shadow record), then the disguise switches out unrevealed. The shadow was only
// joined back on |replace|, so it stayed for good and the Politoed on the field vanished from the snapshot. The switch
// order alone decided it: with the two switches the other way round there is never a shadow.
test('Illusion disguise leaves unrevealed while the teammate it copied is in the other slot: the teammate gets its name back', () => {
	const {History} = require('../src/obs4/history');
	const start = ['|switch|p1a: Mamoswine|Mamoswine, L50, F|217/217', '|switch|p1b: Baxcalibur|Baxcalibur, L50, F|192/192',
		'|switch|p2a: Politoed|Politoed, L50, M|100/100', '|switch|p2b: Pyroar|Pyroar, L50, F|100/100', '|turn|1', '|'];
	const toB = '|switch|p2b: Politoed|Politoed, L50, M|100/100';
	const toA = '|switch|p2a: Pawmot|Pawmot, L50, F|100/100';
	const rest = ['|', '|upkeep', '|turn|2', '|', '|move|p2b: Politoed|Muddy Water|p1a: Mamoswine|[spread] p1a,p1b',
		'|-damage|p1a: Mamoswine|49/217', '|', '|upkeep', '|turn|3'];
	const h = new History('p1');
	h.update([...start, toB, toA, ...rest]);
	const s = h.snapshot();
	assert.equal(s.mons['opp:politoed'].active, true);
	assert.equal(s.mons['opp:politoed'].lastMove, 'muddywater');
	assert.deepEqual([...h.mons.keys()].filter(k => k.includes('#')), [], 'no shadow record left');
	assert.equal(s.last[0].actions.opp.b.actor, 'opp:politoed', 'turn 2 Muddy Water');
	assert.equal(s.last[1].actions.opp.b.actor, 'opp:politoed', 'turn 1 switch into slot b');
	const h2 = new History('p1');
	h2.update([...start, toA, toB, ...rest]);
	const s2 = h2.snapshot();
	assert.deepEqual({mons: s.mons, last: s.last, field: s.field}, {mons: s2.mons, last: s2.last, field: s2.field},
		'the switch order does not change the snapshot');
});

// A disguised Pokémon can faint unrevealed: a damaging hit breaks Illusion, but Memento, Curse, burn, recoil and the
// like do not, and end with "|faint|p2a: <copied name>" and no |replace| (Showdown writes the faint line before it drops the
// disguise). The user's rule: treat it as what is shown, so the one still standing is the live Pokémon of that name.
function illusionFaintGame(choices) {
	const fs = require('node:fs');
	const path = require('node:path');
	const {Teams} = require('pokemon-showdown');
	const {Game} = require('../src/game');
	const sc = JSON.parse(fs.readFileSync(path.join(__dirname, '../../tests/phase4/positions/history/illusion-opp-revealed.json'), 'utf8'));
	// p2 leads Zoroark-Hisui (disguised as Sinistcha, its 4th) and Garchomp; Zoroark-Hisui knows Memento
	const zoroark = sc.teams.p1.replace('- Hyper Voice', '- Memento');
	const g = new Game({gameId: 'illusion-faint', seed: sc.seed, teams: {p1: Teams.import(sc.teams.p2), p2: Teams.import(zoroark)}});
	for (const [side, choice] of [['p1', 'team 1234'], ['p2', 'team 1234'], ...choices]) {
		const r = g.choose(side, choice);
		assert.ok(r.ok, `${side} ${choice}: ${r.message || r.kind}`);
	}
	const lines = g.viewLines('p1', 0);
	assert.ok(lines.includes('|faint|p2a: Sinistcha'), 'Zoroark-Hisui faints under the name it was shown as');
	assert.ok(!lines.some(l => l.startsWith('|replace|')), 'and is never revealed');
	return lines;
}

test('Illusion disguise faints unrevealed while the teammate it copied is in the other slot: the one standing is live under the name', () => {
	const {History} = require('../src/obs4/history');
	const lines = illusionFaintGame([['p1', 'move protect, move protect'], ['p2', 'move protect, switch 4'],
		['p1', 'move tailwind, move trickroom'], ['p2', 'move memento 2, move nightshade 1'], ['p2', 'switch 3']]);
	for (const rules of ['open', 'closed']) {
		const h = new History('p1', {rules});
		h.update(lines);
		const s = h.snapshot();
		assert.equal(s.mons['opp:sinistcha'].active, true, rules);
		assert.equal(s.mons['opp:sinistcha'].lastMove, 'nightshade');
		assert.equal(s.mons['opp:sinistcha'].firstTurn, false);
		assert.equal(s.mons['opp:zoroark'].active, false, 'nothing tells the player it was Zoroark-Hisui');
		assert.equal(s.mons['opp:zoroark'].lastMove, '');
		assert.deepEqual([...h.mons.keys()].filter(k => k.includes('#')), [], 'no shadow record left');
		assert.deepEqual([s.last[0].actions.opp.a.actor, s.last[0].actions.opp.a.move], ['opp:sinistcha', 'memento']);
		assert.deepEqual([s.last[0].actions.opp.b.actor, s.last[0].actions.opp.b.move], ['opp:sinistcha', 'nightshade']);
	}
});

test('Illusion disguise faints unrevealed, then the teammate it copied comes in: it is live under its own name', () => {
	const {History} = require('../src/obs4/history');
	const h = new History('p1');
	h.update(illusionFaintGame([['p1', 'move protect, move trickroom'], ['p2', 'move memento 2, move protect'],
		['p2', 'switch 4'], ['p1', 'move tailwind, move protect'], ['p2', 'move nightshade 1, move protect']]));
	const s = h.snapshot();
	assert.equal(s.mons['opp:sinistcha'].active, true);
	assert.equal(s.mons['opp:sinistcha'].lastMove, 'nightshade');
	assert.equal(s.mons['opp:zoroark'].active, false);
});

// The same shown lines with the roles the other way round (the real Torkoal faints, the disguise stands), then a reveal:
// the counters go to Zoroark, and the sun the fainted Torkoal set stays its own (Heat Rock, 8 turns).
test('one of two same-named Pokémon faints, then the other is revealed: its counters move, the fainted one\'s weather does not', () => {
	const {History} = require('../src/obs4/history');
	const h = new History('p1');
	h.update(['|showteam|p2|Torkoal||heatrock|drought|protect||||||50|]Zoroark-Hisui||focussash|illusion|shadowball||||||50|',
		'|switch|p1a: Mamoswine|Mamoswine, L50, F|217/217', '|switch|p1b: Baxcalibur|Baxcalibur, L50, F|192/192',
		'|switch|p2a: Torkoal|Torkoal, L50, M|100/100', '|switch|p2b: Pyroar|Pyroar, L50, F|100/100',
		'|-weather|SunnyDay|[from] ability: Drought|[of] p2a: Torkoal', '|turn|1', '|',
		'|switch|p2b: Torkoal|Torkoal, L50, M|100/100', '|move|p1a: Mamoswine|Earthquake|p2a: Torkoal',
		'|-damage|p2a: Torkoal|0 fnt', '|faint|p2a: Torkoal', '|', '|upkeep',
		'|switch|p2a: Pyroar|Pyroar, L50, F|100/100', '|turn|2', '|', '|move|p2b: Torkoal|Shadow Ball|p1a: Mamoswine',
		'|-damage|p1a: Mamoswine|100/217']);
	let s = h.snapshot();
	assert.equal(s.mons['opp:torkoal'].active, true, 'as shown');
	assert.equal(s.mons['opp:torkoal'].lastMove, 'shadowball');
	assert.deepEqual([s.field.weather.known, s.field.weather.turnsLeft], [true, 7]);
	h.update(['|move|p1b: Baxcalibur|Icicle Crash|p2b: Torkoal', '|-damage|p2b: Torkoal|40/100',
		'|replace|p2b: Zoroark|Zoroark-Hisui, L50, M', '|-end|p2b: Zoroark|Illusion', '|', '|upkeep', '|turn|3']);
	s = h.snapshot();
	assert.equal(s.mons['opp:zoroark'].active, true);
	assert.equal(s.mons['opp:zoroark'].lastMove, 'shadowball');
	assert.equal(s.mons['opp:torkoal'].active, false);
	assert.equal(s.mons['opp:torkoal'].lastMove, '');
	assert.deepEqual([s.field.weather.known, s.field.weather.turnsLeft], [true, 6]);
});

test('Illusion: an item change seen on the one still standing stays with it when it gets its name back', () => {
	const {History} = require('../src/obs4/history');
	const start = ['|showteam|p2|Politoed||choicescarf|drizzle|surf||||||50|', '|switch|p1a: Mamoswine|Mamoswine, L50, F|217/217',
		'|switch|p2a: Politoed|Politoed, L50, M|100/100', '|switch|p2b: Pyroar|Pyroar, L50, F|100/100', '|turn|1', '|',
		'|switch|p2b: Politoed|Politoed, L50, M|100/100', '|', '|upkeep', '|turn|2', '|'];
	const surf = '|move|p2b: Politoed|Surf|p1a: Mamoswine';
	const off = s => `|-enditem|p2${s}: Politoed|Choice Scarf|[from] move: Knock Off`;
	const gone = {faint: '|faint|p2a: Politoed', leave: '|switch|p2a: Pawmot|Pawmot, L50, F|100/100'};
	for (const [how, line] of Object.entries(gone)) {
		const choice = lines => {
			const h = new History('p1');
			h.update([...start, ...lines, line]);
			return h.snapshot().mons['opp:politoed'].locks.choice;
		};
		assert.deepEqual(choice([surf]), {move: 'surf'}, `${how}: no item change`);
		assert.equal(choice([surf, off('b')]), null, `${how}: the one standing lost its Choice Scarf`);
		assert.deepEqual(choice([surf, off('a')]), {move: 'surf'}, `${how}: only the other one lost its item`);
	}
});

test('a choice lock on Transform ends once the Pokémon has transformed', () => {
	const {History} = require('../src/obs4/history');
	const h = new History('p1');
	h.update(['|showteam|p1|Ditto||choicescarf|imposter|transform||||||50|', '|switch|p1a: Ditto|Ditto, L50|134/134',
		'|switch|p1b: Reuniclus|Reuniclus, L50, F|196/196', '|switch|p2a: Victreebel|Victreebel, L50, M|100/100',
		'|turn|1', '|', '|move|p1a: Ditto|Transform|p1b: Reuniclus', '|-transform|p1a: Ditto|p1b: Reuniclus',
		'|', '|upkeep', '|turn|2']);
	const L = h.snapshot().mons['own:ditto'].locks;
	assert.equal(L.choice, null);
});

// Hunt 2026-12-20 (4.12, seed 8317034): Zoroark disguised as Torkoal in slot a, the real Torkoal in slot b (a shadow
// record), Drought from slot b. The weather timer named the shadow record as its setter; once the request's truth
// joined the records back, the shadow was gone and the timer read an empty record: Heat Rock unknown under open
// sheets (4.12 needs every marker known) until the weather outlasted 5 turns.
const SHADOW_SETTER = [
	'|showteam|p1|Torkoal||heatrock|drought|eruption||||||50|]Zoroark||lifeorb|illusion|bittermalice||||||50|',
	'|showteam|p2|Whimsicott||focussash|prankster|tailwind||||||50|]Dragonite||lumberry|innerfocus|extremespeed||||||50|',
	'|switch|p1a: Torkoal|Torkoal, L50, M|100/100', '|switch|p1b: Torkoal|Torkoal, L50, M|100/100',
	'|-weather|SunnyDay|[from] ability: Drought|[of] p1b: Torkoal',
	'|switch|p2a: Whimsicott|Whimsicott, L50, M|100/100', '|switch|p2b: Dragonite|Dragonite, L50, M|100/100',
	'|turn|1',
];

test('a weather setter under a shadow record keeps its item once Illusion is resolved (own side)', () => {
	const {History} = require('../src/obs4/history');
	const h = new History('p1');
	h.update(SHADOW_SETTER);
	h.ownActive([{pos: 0, species: 'Zoroark-Hisui'}, {pos: 1, species: 'Torkoal'}]);
	assert.deepEqual(h.snapshot().field.weather, {id: 'sunnyday', turnsLeft: 8, known: true});
	h.update(['|', '|upkeep', '|turn|2']);
	h.ownActive([{pos: 0, species: 'Zoroark-Hisui'}, {pos: 1, species: 'Torkoal'}]);
	assert.deepEqual(h.snapshot().field.weather, {id: 'sunnyday', turnsLeft: 7, known: true});
	assert.deepEqual([...h.mons.keys()].filter(k => k.includes('#')), [], 'no shadow record brought back');
});

test('a weather setter under a shadow record (opponent, open sheets): known before and after |replace|', () => {
	const {History} = require('../src/obs4/history');
	const h = new History('p2');
	h.update(SHADOW_SETTER);
	assert.deepEqual(h.snapshot().field.weather, {id: 'sunnyday', turnsLeft: 8, known: true},
		'the shadow record shows as Torkoal, whose sheet holds Heat Rock');
	h.update(['|', '|move|p1a: Torkoal|Bitter Malice|p2a: Whimsicott', '|-damage|p2a: Whimsicott|80/100',
		'|replace|p1a: Zoroark|Zoroark-Hisui, L50, F', '|-end|p1a: Zoroark|Illusion', '|', '|upkeep', '|turn|2']);
	assert.deepEqual(h.snapshot().field.weather, {id: 'sunnyday', turnsLeft: 7, known: true});
});

test('a timer the real Pokémon set before the disguise came in stays with it when Illusion is resolved', () => {
	const {History} = require('../src/obs4/history');
	const h = new History('p1');
	h.update([
		'|showteam|p1|Sinistcha||lightclay|hospitality|reflect||||||50|]Zoroark||lifeorb|illusion|bittermalice||||||50|]Garchomp||sitrusberry|roughskin|earthquake||||||50|]Torkoal||heatrock|drought|eruption||||||50|',
		'|switch|p1a: Sinistcha|Sinistcha, L50|130/130', '|switch|p1b: Garchomp|Garchomp, L50, M|183/183',
		'|switch|p2a: Whimsicott|Whimsicott, L50, M|100/100', '|switch|p2b: Dragonite|Dragonite, L50, M|100/100',
		'|turn|1', '|', '|move|p1a: Sinistcha|Reflect|p1a: Sinistcha', '|-sidestart|p1: P1|Reflect', '|', '|upkeep',
		'|turn|2', '|', '|switch|p1a: Torkoal|Torkoal, L50, M|100/100', '|', '|upkeep',
		'|turn|3', '|', '|switch|p1a: Sinistcha|Sinistcha, L50|130/130', '|', '|upkeep', '|turn|4',
	]);
	h.ownActive([{pos: 0, species: 'Zoroark-Hisui'}, {pos: 1, species: 'Garchomp'}]);
	assert.deepEqual(h.snapshot().field.screens.own.reflect, {active: true, turnsLeft: 5, known: true},
		'Light Clay: 8 turns, 3 ends of turn passed; Zoroark\'s Life Orb would give 2');
});

// Hunt 2026-12-20 (4.28d, game md437): Wide Guard never fails on the stall counter (its onTry ignores it) but still
// raises it, so a lone Pelipper using it every turn reached a Protect streak of 11, outside the encoder's declared
// range [0, 10], and the game was discarded. Showdown's stall counter stops at 729 = 3^6 (counterMax), so the streak
// the game uses stops at 6; History's does too (and engine/tools/history4.js's oracle reads log3(counter)).
test('the Protect streak stops at 6, where Showdown\'s stall counter stops (counterMax 729)', () => {
	const {History} = require('../src/obs4/history');
	const h = new History('p1');
	h.update(START);
	const seen = [];
	for (let turn = 2; turn <= 14; turn++) {
		h.update(['|', '|move|p1b: Incineroar|Wide Guard|p1b: Incineroar', '|-singleturn|p1b: Incineroar|Wide Guard',
			'|', '|upkeep', `|turn|${turn}`]);
		seen.push(h.snapshot().mons['own:incineroar'].protectStreak);
	}
	assert.deepEqual(seen, [1, 2, 3, 4, 5, 6, 6, 6, 6, 6, 6, 6, 6]);
	h.update(['|', '|move|p1b: Incineroar|Wide Guard|p1b: Incineroar']);
	assert.equal(h.snapshot().mons['own:incineroar'].protectStreak, 6, 'a pending stall move mid-turn stays at 6 too');
});
