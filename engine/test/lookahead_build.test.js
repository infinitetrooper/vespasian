'use strict';
// Look-ahead LA1.1 and LA1.3 (docs/think-ahead-plan.md) at a small count, and the builder's own rules. The formal counts
// are run by engine/tools/lookahead_fidelity.js (docs/verification/look-ahead/LA1.md).

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const {State} = require('pokemon-showdown/dist/sim/state');
const {Game} = require('../src/game');
const {Rng} = require('../src/rng');
const {teamFromSeed} = require('../src/teamgen');
const {FactSession} = require('../src/calc/session');
const {readTimers} = require('../src/lookahead/timers');
const {sampleHidden} = require('../src/lookahead/world');
const {buildWorld} = require('../src/lookahead/build');
const {run, makeRoot, truthHidden, playOn} = require('../src/harness/lookahead_fidelity');

const calc = require('../src/calc/binding').load({mode: 'verify'});
const plain = b => JSON.stringify(State.serializeBattle(b));

const set = (species, item, ability, moves, nature = 'Hardy', evs = {}) => ({name: species, species, item, ability, moves, nature,
	gender: 'M', level: 50, evs: {hp: 0, atk: 0, def: 0, spa: 0, spd: 0, spe: 0, ...evs},
	ivs: {hp: 31, atk: 31, def: 31, spa: 31, spd: 31, spe: 31}});

/** A game on two seeded teams (or given ones), its narrowing, and a player of the choices. */
function table({seed = 1, teams = null} = {}) {
	const rng = new Rng(seed);
	const t = teams || {p1: teamFromSeed(1000 + seed).team, p2: teamFromSeed(2000 + seed).team};
	const game = new Game({gameId: `b${seed}`, seed, teams: t});
	const narrow = new FactSession({calc, costCounters: false}).startGame(game);
	const root = side => JSON.parse(JSON.stringify(makeRoot(game, side, narrow.narrowing(side))));
	const any = () => {
		for (const s of game.waiting()) {
			const exclude = [];
			while (!game.ended) {
				const {choice} = rng.pick(game.legal(s, exclude).actions);
				if (game.choose(s, choice).ok) break;
				exclude.push(choice);
			}
		}
	};
	const toTurn = n => {
		while (!game.ended && !(game.battle.requestState === 'move' && game.battle.turn >= n)) any();
		return !game.ended;
	};
	return {game, root, toTurn, any};
}

test('a shiny Pokémon, shown at team preview, is shiny in the world', () => {
	const t = table({seed: 9, teams: {p1: teamFromSeed(31).team, p2: teamFromSeed(32).team.map((m, k) => ({...m, shiny: k % 2 === 1}))}});
	assert.ok(t.toTurn(1));
	const w = buildWorld(t.root('p1'), truthHidden(t.game.battle, 'p1'), 1).battle;
	assert.deepEqual(w.p2.pokemon.map(p => p.details), t.game.battle.p2.pokemon.map(p => p.details));
	assert.ok(w.p2.pokemon.some(p => / shiny$/.test(p.details)));
});

test('LA1.1, LA1.3 small count: 30 games, no difference, nothing unsupported, worlds true for three turns', () => {
	const r = run({games: 30, seed: 41, turns: 3, forward: 2, calc});
	assert.ok(r.view.checked > 200, `${r.view.checked} decisions`);
	assert.deepEqual(r.crashes, []);
	assert.deepEqual(r.forward.crashes, []);
	assert.deepEqual(r.view.fields, {});
	assert.equal(r.legal.different, 0);
	assert.equal(r.support.outside, 0, JSON.stringify(r.support.examples));
	assert.ok(r.unsupported.share <= 0.05, JSON.stringify(r.unsupported.byName));
	assert.ok(r.faithful.share >= 0.97, JSON.stringify(r.faithful.byClass));
	assert.ok(r.faithful.later[2].exact / r.faithful.later[2].checked >= 0.97);
	assert.ok(r.faithful.later[3].exact / r.faithful.later[3].checked >= 0.97);
});

test('rules ordinary teams hardly reach (rampages, Uproar, Spite, two field effects at once ...): worlds stay true', () => {
	const r = run({games: 24, seed: 7, turns: 3, rare: true, calc});
	assert.deepEqual(r.view.fields, {});
	assert.equal(r.support.outside, 0, JSON.stringify(r.support.examples));
	assert.ok(r.covered['volatile:lockedmove'], JSON.stringify(r.covered));
	assert.equal(r.faithful.different, 0, JSON.stringify(r.faithful.byClass));
	assert.equal(r.faithful.later[3].exact, r.faithful.later[3].checked);
});

test('the hidden details handed in are the ones the world has: the truth gives the same world twice, a wrong spread another', () => {
	const t = table({seed: 3});
	assert.ok(t.toTurn(2));
	const root = t.root('p1');
	const truth = truthHidden(t.game.battle, 'p1');
	const seed = t.game.battle.prng.getSeed();
	const world = h => buildWorld(root, h, seed).battle;
	const same = plain(world(truth));
	assert.equal(plain(world(truth)), same);
	const wrong = JSON.parse(JSON.stringify(truth));
	wrong.spreads[wrong.order[0]] = {nature: 'Timid', evs: {hp: 1, atk: 2, def: 3, spa: 4, spd: 5, spe: 32}};
	assert.notEqual(plain(world(wrong)), same);
});

test('the same root, sample and seed give the same world byte for byte, whatever the clock and Math.random say', () => {
	const t = table({seed: 5});
	assert.ok(t.toTurn(3));
	const root = t.root('p2');
	const make = seed => plain(buildWorld(JSON.parse(JSON.stringify(root)), sampleHidden(root, new Rng(9)), seed).battle);
	const a = make(123);
	const [now, random] = [Date.now, Math.random];
	try {
		Date.now = () => 86400000;
		Math.random = () => { throw new Error('Math.random used'); };
		assert.equal(make(123), a);
	} finally {
		Date.now = now;
		Math.random = random;
	}
	assert.notEqual(make(124), a);
});

test('building touches neither the real battle nor the root', () => {
	const t = table({seed: 6});
	assert.ok(t.toTurn(3));
	const before = plain(t.game.battle);
	const root = t.root('p1');
	const text = JSON.stringify(root);
	const {battle} = buildWorld(root, sampleHidden(root, new Rng(1)), 7);
	playOn(battle, 3, new Rng(2));
	assert.equal(plain(t.game.battle), before);
	assert.equal(JSON.stringify(root), text);
});

test('the three modules use no clock, no Math.random, no game and no reference code', () => {
	for (const f of ['build.js', 'world.js', 'timers.js']) {
		const text = fs.readFileSync(path.join(__dirname, '../src/lookahead', f), 'utf8').replace(/\/\/.*$/gm, '').replace(/\/\*[\s\S]*?\*\//g, '');
		assert.doesNotMatch(text, /Date\b|Math\.random|performance|reference\/|\/game'|factInput/, f);
	}
});

test('what has no rule is refused by name', () => {
	const t = table({seed: 7});
	assert.ok(t.toTurn(2));
	const root = t.root('p1');
	const hidden = sampleHidden(root, new Rng(1));
	const names = change => {
		const r = JSON.parse(JSON.stringify(root));
		change(r, r.input);
		return buildWorld(r, hidden, 1).unsupported;
	};
	const k = root.input.sides.p1.active.find(x => x !== null);
	assert.deepEqual(names((r, i) => i.sides.p1.mons[k].volatiles.push({id: 'nosuchthing', layers: null, stat: '', move: '', count: null, multiplier: null})),
		['volatile:nosuchthing']);
	assert.deepEqual(names((r, i) => { i.sides.p1.mons[k].transformed = true; }), ['transformed']);
	assert.deepEqual(names((r, i) => { i.sides.p2.conditions.push({id: 'nosuchthing', turns: null, layers: null}); }), ['side:nosuchthing']);
	assert.deepEqual(names((r, i) => { i.field.weather = 'nosuchthing'; }), ['weather:nosuchthing']);
	assert.deepEqual(names((r, i) => { i.sides.p2.illusion = true; }), ['illusion']);
	assert.deepEqual(names((r, i) => { i.preview = true; }), ['preview']);
	assert.deepEqual(names((r, i) => { i.sides.p1.mons[k].status = 'par'; r.timers.mons.p1[k].status = null; }), ['status:par:start']);
});

test('timers: PP with Pressure, the last move and its aim, screens and stall, read from the lines alone', () => {
	const teams = {
		p1: [set('Garchomp', 'Leftovers', 'Rough Skin', ['Earthquake', 'Protect', 'Dragon Claw', 'Rock Slide'], 'Jolly', {spe: 32}),
			set('Grimmsnarl', 'Light Clay', 'Prankster', ['Reflect', 'Light Screen', 'Spirit Break', 'Taunt']),
			set('Incineroar', 'Sitrus Berry', 'Intimidate', ['Fake Out', 'Flare Blitz', 'Parting Shot', 'Knock Off']),
			set('Milotic', 'Chesto Berry', 'Competitive', ['Scald', 'Recover', 'Protect', 'Icy Wind'])],
		p2: [set('Corviknight', 'Rocky Helmet', 'Pressure', ['Protect', 'Roost', 'Iron Defense', 'Brave Bird'], 'Impish', {hp: 32}),
			set('Snorlax', 'Lum Berry', 'Thick Fat', ['Protect', 'Curse', 'Body Slam', 'Rest'], 'Impish', {hp: 32}),
			set('Hippowdon', 'Smooth Rock', 'Sand Force', ['Yawn', 'Protect', 'Slack Off', 'Earthquake']),
			set('Toxapex', 'Black Sludge', 'Regenerator', ['Toxic', 'Recover', 'Baneful Bunker', 'Infestation'])],
	};
	const t = table({teams});
	const both = (a, b) => {
		assert.ok(t.game.choose('p1', a).ok, a);
		assert.ok(t.game.choose('p2', b).ok, b);
	};
	both('team 1234', 'team 1234');
	both('move 3 1, move 1', 'move 3, move 2'); // Dragon Claw at Corviknight (Pressure); Reflect
	const x = readTimers(t.game.viewLines('p2'), 'p2', t.game.factInput('p2'));
	assert.equal(x.mons.p1[0].pp.dragonclaw, 2);
	assert.equal(x.mons.p1[0].lastMove, 'dragonclaw');
	assert.equal(x.mons.p1[0].lastAim, 1);
	assert.deepEqual(x.sides.p1.conditions.reflect.by, ['p1', 1]);
	both('move 2, move 4 2', 'move 3, move 2'); // Protect; Taunt at Snorlax, which is slower
	const y = readTimers(t.game.viewLines('p2'), 'p2', t.game.factInput('p2'));
	assert.equal(y.mons.p1[0].vol.stall.count, 1);
	assert.ok(y.mons.p2[1].vol.taunt.left > 0);
	assert.equal(JSON.stringify(readTimers(t.game.viewLines('p2'), 'p2', t.game.factInput('p2'))), JSON.stringify(y));
	// and Showdown's own numbers behind them
	const b = t.game.battle;
	assert.equal(b.p1.pokemon[0].moveSlots[2].maxpp - b.p1.pokemon[0].moveSlots[2].pp, 2);
	const w = buildWorld(t.root('p2'), truthHidden(b, 'p2'), b.prng.getSeed()).battle;
	assert.equal(w.p2.pokemon[1].volatiles.taunt.duration, b.p2.pokemon[1].volatiles.taunt.duration);
	assert.equal(w.p1.pokemon[0].volatiles.stall.counter, b.p1.pokemon[0].volatiles.stall.counter);
	assert.equal(w.p1.sideConditions.reflect.duration, b.p1.sideConditions.reflect.duration);
	assert.equal(b.p1.sideConditions.reflect.duration, 6); // Light Clay: 8, two ends of turn gone
});

/** A game of doubles between Pokémon built to try one rule, past team preview. */
function duel(p1, p2) {
	const wall = n => set(['Snorlax', 'Corviknight', 'Milotic'][n], 'Leftovers', ['Thick Fat', 'Pressure', 'Competitive'][n], ['Protect', 'Rest', 'Growth', 'Facade']);
	const t = table({teams: {p1: [...p1, wall(0), wall(1)], p2: [...p2, wall(1), wall(2)]}});
	const both = (a, b) => {
		assert.ok(t.game.choose('p1', a).ok, a);
		assert.ok(t.game.choose('p2', b).ok, b);
	};
	both('team 1234', 'team 1234');
	return {...t, both};
}

test('timers: a Round that a partner\'s Round calls forward is its user\'s own move: PP, last move, aim', () => {
	const singer = n => set(n, '', 'Inner Focus', ['Round', 'Growth']);
	const foes = [set('Corviknight', '', 'Pressure', ['Roost', 'Growth']), set('Snorlax', '', 'Thick Fat', ['Rest', 'Growth'])];
	const t = duel([singer('Kangaskhan'), singer('Alakazam')], foes);
	t.both('move round 1, move round 1', 'move growth, move growth');
	assert.ok(t.game.battle.log.some(l => /\|Round\|.*\[from\] move: Round/.test(l)));
	const x = readTimers(t.game.viewLines('p2'), 'p2', t.game.factInput('p2'));
	for (const k of [0, 1]) {
		const p = t.game.battle.p1.pokemon.find(q => q.name === ['Kangaskhan', 'Alakazam'][k]);
		assert.equal(x.mons.p1[k].pp.round, p.moveSlots[0].maxpp - p.moveSlots[0].pp, p.name);
		assert.equal(x.mons.p1[k].lastMove, 'round');
		assert.equal(x.mons.p1[k].lastAim, p.lastMoveTargetLoc);
		assert.deepEqual(x.mons.p1[k].used, ['round']);
	}
});

test('stats that Power Split, Guard Split or Speed Swap mixed are refused by name, whoever mixed them', () => {
	const mixer = n => set(n, '', 'Inner Focus', ['Power Split', 'Speed Swap', 'Guard Split', 'Growth']);
	const why = (t, side) => {
		const root = t.root(side);
		return buildWorld(root, sampleHidden(root, new Rng(1)), 1).unsupported || null;
	};
	const pair = [mixer('Alakazam'), set('Garchomp', '', 'Rough Skin', ['Growth', 'Roost'])];
	for (const move of ['powersplit', 'speedswap', 'guardsplit']) {
		for (const aim of [1, -2]) { // with an opponent; with the partner
			const t = duel(pair, [set('Kangaskhan', '', 'Scrappy', ['Growth', 'Rest']), set('Hippowdon', '', 'Sand Force', ['Growth', 'Rest'])]);
			assert.deepEqual([why(t, 'p1'), why(t, 'p2')], [null, null]);
			t.both(`move ${move} ${aim}, move growth`, 'move growth, move growth');
			assert.deepEqual([why(t, 'p1'), why(t, 'p2')], [['stats'], ['stats']], `${move} ${aim}`);
			t.both('switch 3, move growth', 'switch 3, move growth'); // one of the two still has them, or both have left
			const left = aim === 1 ? null : ['stats'];
			assert.deepEqual([why(t, 'p1'), why(t, 'p2')], [left, left], `${move} ${aim}, after the switch`);
		}
	}
});

test('the root text of LA2 builds the same world as the harness\'s own root object', () => {
	const leak = require('../src/harness/lookahead_leak');
	const {gameTeams} = require('../src/harness/bot_inputs');
	const {fromGame} = require('../src/lookahead_seam');
	const g = new Game({gameId: 'root', seed: 5, teams: gameTeams(78, 1, 'generator')});
	const seats = new leak.Seats(g, calc);
	let n = 0;
	for (let i = 0; i < 40 && !g.ended && n < 4; i++) {
		const {request, legal} = g.requestAndLegal('p1');
		if (request) seats.observe('p1', request);
		if (request && legal.kind === 'move') {
			const root = JSON.parse(fromGame(g, 'p1', seats.obs.p1, seats.shadow.p1, seats.narrowing('p1')));
			const mine = {...makeRoot(g, 'p1', seats.narrowing('p1')), remaining: root.remaining};
			const hidden = sampleHidden(root, new Rng(4));
			const a = buildWorld(root, hidden, 9), b = buildWorld(JSON.parse(JSON.stringify(mine)), hidden, 9);
			assert.deepEqual(a.unsupported, b.unsupported);
			if (a.battle) assert.equal(plain(a.battle), plain(b.battle));
			n++;
		}
		for (const s of g.waiting()) if (!g.ended) g.choose(s, g.legal(s).actions[0].choice);
	}
	assert.ok(n >= 2);
});

test('closed sheets: believed sets equal to the sheet give the open-sheet world', () => {
	const t = table({seed: 8});
	assert.ok(t.toTurn(3));
	const root = t.root('p1');
	const id = x => String(x).toLowerCase().replace(/[^a-z0-9]+/g, '');
	const sets = t.game.battle.p2.team.map(m => ({item: id(m.item), ability: id(m.ability), moves: m.moves.map(id)}));
	const input = JSON.parse(JSON.stringify(root.input)); // (as a closed player's reader writes it, with all of it shown)
	for (const m of input.sides.p2.mons) m.hidden = {lostItem: false, metronome: null};
	const closed = {...root, input, rules: 'closed', beliefs: {sets, shown: sets}};
	const a = buildWorld(root, sampleHidden(root, new Rng(2)), 5);
	const b = buildWorld(closed, sampleHidden(closed, new Rng(2)), 5);
	assert.ok(a.battle && b.battle, JSON.stringify([a.unsupported, b.unsupported]));
	const legal = w => JSON.stringify([w.battle.p1.activeRequest, w.battle.p2.activeRequest]);
	assert.equal(legal(b), legal(a));
	playOn(b.battle, 3, new Rng(3));
});
