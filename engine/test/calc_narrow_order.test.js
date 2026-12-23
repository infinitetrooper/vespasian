'use strict';
// The order observation's walk inside the calculator (calc.narrowOrderPacked, calc/core/src/hidden.rs narrow_order)
// against the walk it stands for (Narrowing.observeOrder over CalcSpeedSource.orderKeys, one speeds answer per member
// asked), written before the code. States of random games, with every kind of question, usual or not: any pair of slots
// across the two sides (empty and fainted ones too), either one first, queued moves in the move slots or not, the
// remaining buckets as they are or some of them in another order. The whole event, the counters and the buckets left
// must be equal, or the refusal word for word. Fixed seeds.

const test = require('node:test');
const assert = require('node:assert/strict');
const {Teams} = require('pokemon-showdown');
const {Game} = require('../src/game');
const {Teams3} = require('../src/calc/teams3');
const {TeamGenerator} = require('../src/teamgen');
const {IllusionPairs} = require('../src/harness/illusion_teams');
const {Rng} = require('../src/rng');
const pack = require('../src/calc/pack');
const odds = require('../src/calc/odds');
const {CalcSpeedSource} = require('../src/calc/speedsource');
const {Narrowing} = require('../src/calc/narrow');

const table = odds.loadTable();
const calc = odds.attach(require('../src/calc/binding').load({mode: 'verify'}), table);
const source = new CalcSpeedSource(calc);
const SPEED_MOVES = ['Trick Room', 'Tailwind', 'Icy Wind', 'Thunder Wave', 'Transform', 'Speed Swap', 'Agility', 'Scary Face', 'Sticky Web'];

/** One question asked with `keys` (the walk in narrow.js) or with `order` (the calculator's): what came of it. */
function ask(input, viewer, q, inCalculator) {
	const n = new Narrowing({calc, viewer, input, table});
	n.sets.get(q.hiddenIndex).remaining = q.remaining.slice();
	const packed = pack.packState(input);
	const {hiddenSlot, hiddenMove, mySlot, myMove} = q;
	const keys = stats => {
		const guess = {side: hiddenSlot.slice(0, 2), index: q.hiddenIndex, stats};
		const k = source.orderKeys(input, guess, [hiddenSlot, mySlot], null, {[hiddenSlot]: hiddenMove, [mySlot]: myMove}, packed);
		return k.notComputed ? k : {hidden: k[hiddenSlot].speed, mine: k[mySlot].speed};
	};
	try {
		const ev = n.observeOrder({input, hiddenIndex: q.hiddenIndex, hiddenFirst: q.hiddenFirst,
			...(inCalculator ? {order: {packed, hiddenSlot, hiddenMove, mySlot, myMove}} : {keys})});
		return {ev, stats: n.stats, left: n.snapshot()};
	} catch (e) {
		return {refused: e.message};
	}
}

/** A question about the viewer's view, or null when the hidden Pokémon drawn has no usage row. */
function draw(input, viewer, rng, count) {
	const opp = viewer === 'p1' ? 'p2' : 'p1';
	const hiddenSlot = opp + 'ab'[rng.int(2)], mySlot = viewer + 'ab'[rng.int(2)];
	const at = slot => input.sides[slot.slice(0, 2)].active['ab'.indexOf(slot[2])];
	const mon = slot => (at(slot) === null ? null : input.sides[slot.slice(0, 2)].mons[at(slot)]);
	// the slot's own entry, or now and then another one (as a disguised Pokémon's)
	const hiddenIndex = at(hiddenSlot) === null || rng.int(8) === 0 ? rng.int(input.sides[opp].mons.length) : at(hiddenSlot);
	const row = odds.rowOf(input.sides[opp].mons[hiddenIndex].sheetSpecies, table);
	if (!row) return null;
	let remaining = odds.prior(table, row);
	if (rng.int(2)) remaining = remaining.filter(() => rng.int(3) > 0);
	if (!remaining.length) remaining = [0];
	if (rng.int(4) === 0) remaining.reverse();
	const queued = slot => {
		const m = mon(slot);
		if (m && m.moves.length && rng.int(10)) return m.moves[rng.int(m.moves.length)];
		count.bogusMove++;
		return ['struggle', 'recharge', 'notamove'][rng.int(3)];
	};
	if (mon(hiddenSlot) === null || mon(mySlot) === null) count.emptySlot++;
	if ([hiddenSlot, mySlot].some(s => mon(s) && mon(s).fainted)) count.faintedSlot++;
	if (input.field.pseudoWeather.some(x => x.id === 'trickroom')) count.trickRoom++;
	if (input.sides[opp].illusion) count.illusion++;
	return {hiddenSlot, mySlot, hiddenIndex, hiddenFirst: rng.int(2) === 0, remaining, hiddenMove: queued(hiddenSlot), myMove: queued(mySlot)};
}

function compare(seed, games, pairOf) {
	const rng = new Rng(seed);
	const count = {questions: 0, ruledOut: 0, allKept: 0, resets: 0, speeds: 0, bogusMove: 0, emptySlot: 0, faintedSlot: 0, trickRoom: 0, illusion: 0};
	for (let gi = 0; gi < games; gi++) {
		const pair = pairOf(gi, rng);
		const g = new Game({gameId: `no${seed}-${gi}`, seed: rng.u32(), teams: {p1: Teams.pack(pair.p1), p2: Teams.pack(pair.p2)}});
		while (!g.ended) {
			const side = g.waiting()[0];
			const {legal} = g.requestAndLegal(side);
			if (g.battle.turn > 0 && rng.int(2) === 0) {
				for (const viewer of ['p1', 'p2']) {
					const input = g.factInput(viewer);
					if (rng.int(10) === 0) input.sides[rng.int(2) ? 'p1' : 'p2'].active[rng.int(2)] = null; // a slot left empty
					for (let i = 0; i < 6; i++) {
						const q = draw(input, viewer, rng, count);
						if (!q) continue;
						const want = ask(input, viewer, q, false);
						assert.deepEqual(ask(input, viewer, q, true), want, JSON.stringify(q));
						assert.ok(!want.refused, want.refused);
						count.questions++;
						count.speeds += want.ev.speeds;
						if (want.ev.reset) count.resets++;
						if (want.ev.kept.length < q.remaining.length) count.ruledOut++;
						else count.allKept++;
					}
				}
			}
			g.choose(side, legal.actions[rng.int(legal.actions.length)].choice);
		}
	}
	return count;
}

function atLeast(count, least) {
	for (const [k, n] of Object.entries(least)) assert.ok(count[k] >= n, `${k}: ${JSON.stringify(count)}`);
}

test('the order walk in the calculator is the JS walk: generated teams', () => {
	const gen = new TeamGenerator({seed: 4301});
	const count = compare(4301, 30, () => ({p1: gen.next().team, p2: gen.next().team}));
	atLeast(count, {questions: 2000, ruledOut: 200, allKept: 200, resets: 20, speeds: 2000, bogusMove: 200, emptySlot: 100, faintedSlot: 100});
});

test('the order walk in the calculator is the JS walk: teams with moves that change Speed and order', () => {
	const gen = new TeamGenerator({seed: 4302});
	const twist = (team, rng) => team.map(set => {
		const moves = set.moves.slice(), move = SPEED_MOVES[rng.int(SPEED_MOVES.length)];
		if (rng.int(2) && !moves.includes(move)) moves[rng.int(moves.length)] = move;
		return {...set, moves};
	});
	const count = compare(4302, 20, (_, rng) => ({p1: twist(gen.next().team, rng), p2: twist(gen.next().team, rng)}));
	atLeast(count, {questions: 1500, ruledOut: 150, trickRoom: 100, faintedSlot: 50, bogusMove: 100});
});

test('the order walk in the calculator is the JS walk: Illusion users', () => {
	const pairs = new IllusionPairs({seed: 4303, normal: new Teams3({seed: 4304})});
	const count = compare(4303, 20, gi => pairs.pair(gi));
	atLeast(count, {questions: 1500, ruledOut: 150, illusion: 300, faintedSlot: 50, bogusMove: 100});
});

test('the two walks refuse the same questions with the same words', () => {
	const gen = new TeamGenerator({seed: 4305});
	const g = new Game({gameId: 'no-refused', seed: 4305, teams: {p1: Teams.pack(gen.next().team), p2: Teams.pack(gen.next().team)}});
	const input = g.factInput('p1');
	const q = {hiddenSlot: 'p2a', mySlot: 'p1a', hiddenIndex: 0, hiddenFirst: true, remaining: [0], hiddenMove: 'protect', myMove: 'protect'};
	assert.ok(odds.rowOf(input.sides.p2.mons[0].sheetSpecies, table));
	input.side = 'nobody';
	assert.deepEqual(ask(input, 'p1', q, true), ask(input, 'p1', q, false));
	assert.match(ask(input, 'p1', q, true).refused, /input side nobody/);
});
