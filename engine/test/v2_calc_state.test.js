'use strict';
// V2, package W6b: check 3.15a (engine/src/harness/calc_state.js) follows what the player can know: its own stats made from
// an opponent's are null, an opponent's Counter is not in the input before it is shown, and a cosmetic form is read as the
// form the calculator lists. Everything else is still compared with the battle, and wrong values are still found.

const test = require('node:test');
const assert = require('node:assert/strict');
const {Dex, Teams} = require('pokemon-showdown');
const {Game} = require('../src/game');
const {readState} = require('../src/calc/state');
const {compareInputToBattle} = require('../src/harness/calc_state');

const mon = (species, ability, moves, evs = {hp: 32}) => ({name: Dex.species.get(species).baseSpecies, species, ability, item: '', moves,
	nature: 'Serious', gender: 'N', level: 50, evs: {hp: 0, atk: 0, def: 0, spa: 0, spd: 0, spe: 0, ...evs},
	ivs: {hp: 31, atk: 31, def: 31, spa: 31, spd: 31, spe: 31}});
const G = 'move growth, move growth';
const WALL = mon('Snorlax', 'Thick Fat', ['Growth', 'Protect', 'U-turn'], {hp: 32, spe: 32});
const WALL2 = mon('Umbreon', 'Inner Focus', ['Growth', 'Protect']);

/** Plays a script; returns the battle after it. Every decision on the way is compared, in both forms of the input. */
function play(p1, p2, turns, at = () => {}) {
	const bench = [mon('Hippowdon', 'Sand Force', ['Growth']), mon('Vaporeon', 'Water Absorb', ['Growth'])];
	const g = new Game({gameId: 'v2-calc-state', seed: 7, teams: {p1: Teams.pack([...p1, ...bench]), p2: Teams.pack([...p2, ...bench])}});
	const see = () => {
		for (const side of g.waiting()) {
			for (const trueSpreads of [false, true]) {
				const input = readState(g.battle, side, {trueSpreads});
				assert.deepEqual(compareInputToBattle(input, g.battle, side, {trueSpreads}).mismatches, [], `${side} turn ${g.battle.turn}`);
			}
			at({g, side, input: readState(g.battle, side)});
		}
	};
	for (const [a, b] of [['team 1234', 'team 1234'], ...turns]) {
		for (const [s, c] of [['p1', a], ['p2', b]]) if (c !== null) assert.ok(g.choose(s, c).ok, `${s} ${c}`);
		see();
	}
	return g;
}
const wrong = (g, side, change, trueSpreads = false) => {
	const input = JSON.parse(JSON.stringify(readState(g.battle, side, {trueSpreads})));
	change(input);
	return compareInputToBattle(input, g.battle, side, {trueSpreads}).mismatches.map(m => m.path);
};

test('own stats made from an opponent\'s are expected to be null, and nothing else is', () => {
	for (const [move, aim] of [['Transform', ' 1'], ['Power Split', ' 1'], ['Guard Split', ' 1'], ['Speed Swap', ' 1']]) {
		const id = move.toLowerCase().replace(' ', '');
		const g = play([mon('Gardevoir', 'Synchronize', [move, 'Growth']), WALL], [WALL2, mon('Kingambit', 'Pressure', ['Growth'])],
			[[`move ${id}${aim}, move growth`, G]]);
		const p1 = g.battle.p1.active[0], real = {...p1.storedStats};
		assert.equal(readState(g.battle, 'p1').sides.p1.mons[0].stats, null, move);
		// the hidden numbers in the input, null for a Pokemon whose stats are known, a wrong number: all found
		assert.deepEqual(wrong(g, 'p1', x => { x.sides.p1.mons[0].stats = real; }), ['input.sides.p1.mons[0].stats'], move);
		assert.deepEqual(wrong(g, 'p1', x => { x.sides.p1.mons[1].stats = null; }), ['input.sides.p1.mons[1].stats'], move);
		assert.deepEqual(wrong(g, 'p1', x => { x.sides.p1.mons[1].stats.spe++; }), ['input.sides.p1.mons[1].stats.spe'], move);
		assert.deepEqual(wrong(g, 'p1', x => { x.sides.p1.mons[0].stats = null; }, true), ['input.sides.p1.mons[0].stats'], `${move}, true spreads`);
	}
});

test('own stats made from the partner\'s are known, and those that are gone come back', () => {
	const g = play([mon('Gardevoir', 'Synchronize', ['Power Split', 'Growth']), WALL], [WALL2, mon('Kingambit', 'Pressure', ['Growth'])],
		[['move powersplit -2, move growth', G], ['move powersplit 1, move growth', G], ['switch 3, move growth', G], ['switch 3, move growth', G]]);
	assert.deepEqual(wrong(g, 'p1', x => { x.sides.p1.mons[0].stats = null; }), ['input.sides.p1.mons[0].stats']);
});

test('an opponent\'s Counter is expected only once its line was shown', () => {
	let seen = 0;
	const first = [mon('Kingambit', 'Pressure', ['Counter', 'Growth'], {hp: 32}), WALL2];
	play([WALL, WALL2], first.map((m, i) => (i ? mon('Milotic', 'Marvel Scale', ['Growth']) : m)),
		[['move uturn 1, move growth', 'move counter, move growth'], ['switch 3, pass', null], [G, G]], ({g, side}) => {
			if (side !== 'p1' || g.battle.turn !== 1 || g.battle.requestState !== 'switch') return;
			const v = g.battle.p2.active[0].volatiles;
			assert.ok(v.counter);
			seen++;
			assert.deepEqual(wrong(g, 'p1', x => { x.sides.p2.mons[0].volatiles.push({id: 'counter', layers: null, stat: '', move: '', count: null,
				multiplier: null}); }), ['input.sides.p2.mons[0].volatiles']);
		});
	assert.equal(seen, 1);
});

test('a cosmetic form the calculator does not list is expected under the form it lists', () => {
	const g = play([mon('Florges-Blue', 'Flower Veil', ['Growth']), WALL], [WALL2, mon('Kingambit', 'Pressure', ['Growth'])], [[G, G]]);
	assert.equal(readState(g.battle, 'p1').sides.p1.mons[0].speciesId, 'florges');
	assert.deepEqual(wrong(g, 'p1', x => { x.sides.p1.mons[0].speciesId = 'florgesblue'; }), ['input.sides.p1.mons[0].speciesId']);
});

test('games of random legal teams: every field as the battle has it, or as the player can know it', () => {
	const H = require('../src/harness/bot_inputs'), {Rng} = require('../src/rng');
	let n = 0;
	for (let gi = 0; gi < 12; gi++) {
		const g = new Game({gameId: `v2-legal-${gi}`, seed: 500 + gi, teams: H.gameTeams(5, gi, 'legal')});
		const rng = new Rng(900 + gi);
		while (!g.ended) {
			const [side] = g.waiting();
			if (!side) break;
			for (const trueSpreads of [false, true]) {
				const input = readState(g.battle, side, {trueSpreads});
				assert.deepEqual(compareInputToBattle(input, g.battle, side, {trueSpreads}).mismatches, [], `game ${gi}, turn ${g.battle.turn}, ${side}`);
			}
			n++;
			const {actions} = g.legal(side);
			assert.ok(g.choose(side, actions[rng.int(actions.length)].choice || actions[0]).ok);
		}
	}
	assert.ok(n > 200, String(n));
});
