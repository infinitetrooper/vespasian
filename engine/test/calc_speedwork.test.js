'use strict';
// U12 (check 3.7): the speed work on the fact path gives the same answers as before, and the production pieces 3.7
// measures do what the harnesses do. Real game states from random play (Phase 1's team source, as the workers use).
//   - the fast packer equals the checked packer; a guess patched into a packed input equals packing the guessed input
//   - speedsMany (one calculator call for every guess) equals one speeds call per guess
//   - findHidden (odds.js) is the calculator's own rule for the hidden Pokémon of a pair
//   - member stats read once per calculator handle are the calculator's own
//   - the facts travel losslessly in the decide frame (wire.js)
//   - the in-game narrowing (ingame.js) keeps exactly the buckets the narrowing harness's Watcher keeps
// Fixed seeds 1201-1204 (fast-test seeds; never formal).

const test = require('node:test');
const assert = require('node:assert/strict');
const {Teams} = require('pokemon-showdown');
const {Game} = require('../src/game');
const {TeamSource} = require('../src/teams');
const {Rng} = require('../src/rng');
const pack = require('../src/calc/pack');
const odds = require('../src/calc/odds');
const {withGuess, CalcSpeedSource} = require('../src/calc/speedsource');
const {factsFromInput} = require('../src/calc/index');
const {encodeFacts, decodeFacts} = require('../src/calc/wire');
const {InGameNarrowing} = require('../src/calc/ingame');

let CALC = null;
function calc() {
	if (!CALC) CALC = require('../src/calc/binding').load({mode: 'verify'});
	return CALC;
}

const ints = p => Array.from(p.ints);

/** Plays `games` random games; calls visit(game, side, legal) at every decision with more than one option. */
function play(seed, games, visit, {onGame = null} = {}) {
	const rng = new Rng(seed);
	const src = new TeamSource({seed: seed + 17});
	const pool = [];
	for (let i = 0; i < 12; i++) pool.push(Teams.pack(src.next()));
	for (let gi = 0; gi < games; gi++) {
		const a = rng.int(pool.length);
		let b = rng.int(pool.length - 1);
		if (b >= a) b++;
		const g = new Game({gameId: `sw${seed}-${gi}`, seed: rng.u32(), teams: {p1: pool[a], p2: pool[b]}});
		const extra = onGame ? onGame(g) : null;
		while (!g.ended) {
			const side = g.waiting()[0];
			const {legal} = g.requestAndLegal(side);
			if (legal.actions.length > 1) visit(g, side, legal, extra);
			g.choose(side, legal.actions[rng.int(legal.actions.length)].choice);
		}
	}
}

test('U12 packing: the fast packer equals the checked packer, and a patched guess equals packing the guessed input', () => {
	const rng = new Rng(77);
	let inputs = 0, guesses = 0;
	play(1201, 4, (g, side) => {
		for (const trueSpreads of [false, true]) {
			const input = g.factInput(side, {trueSpreads});
			const A = pack.packStateChecked(input), B = pack.packState(input);
			assert.deepEqual(ints(B), ints(A));
			assert.deepEqual(B.strings, A.strings);
			inputs++;
			for (const s of ['p1', 'p2']) {
				for (let k = 0; k < input.sides[s].mons.length; k++) {
					const st = [1, 1 + rng.int(300), 1 + rng.int(300), 1 + rng.int(300), 1 + rng.int(300), 1 + rng.int(300)];
					const one = {side: s, index: k, stats: st};
					const C = pack.packStateChecked(withGuess(input, one)), D = pack.withGuessPacked(B, one);
					assert.deepEqual(ints(D), ints(C));
					assert.deepEqual(D.strings, C.strings);
					const two = {side: s === 'p1' ? 'p2' : 'p1', index: 0, stats: st};
					assert.deepEqual(ints(pack.withGuessPacked(D, two)), ints(pack.packStateChecked(withGuess(withGuess(input, one), two))));
					guesses++;
				}
			}
		}
	});
	assert.ok(inputs > 50 && guesses > 500, `${inputs} inputs, ${guesses} guesses`);
});

test('U12 speedsMany gives the same answers as one speeds call per guess', () => {
	const c = calc();
	const src = new CalcSpeedSource(c);
	const rng = new Rng(78);
	let n = 0;
	play(1202, 2, (g, side) => {
		const input = g.factInput(side);
		const opp = side === 'p1' ? 'p2' : 'p1';
		for (let k = 0; k < input.sides[opp].mons.length; k++) {
			const list = [];
			for (let i = 0; i < 5; i++) {
				const spe = 1 + rng.int(250);
				list.push([1, 100, 100, 100, 100, i === 4 ? list[0][5] : spe]);
			}
			const many = src.speedsMany(input, opp, k, list);
			list.forEach((st, i) => {
				assert.deepEqual(many[i], src.speeds(input, {side: opp, index: k, stats: st}));
				n++;
			});
		}
	});
	assert.ok(n > 200, `${n} guesses`);
});

test("U12 findHidden is the calculator's own rule for the hidden Pokémon of a pair", () => {
	const c = calc();
	let n = 0, hidden = 0;
	play(1203, 3, (g, side) => {
		const input = g.factInput(side);
		const P = pack.packState(input);
		const slots = [];
		for (const s of ['p1', 'p2']) input.sides[s].active.forEach((k, i) => { if (k !== null) slots.push(s + 'abcdef'[i]); });
		for (const a of slots) {
			const am = odds.slotMonOf(input, a);
			const move = (am.moves && am.moves[0]) || 'tackle';
			for (const t of slots) {
				if (t === a) continue;
				const request = {attacker: a, target: t, move: typeof move === 'string' ? move : move.id};
				const want = c.hiddenPairPacked(P, pack.packRequest(request, P), {row: null, range: false});
				const got = odds.findHidden(input, request);
				assert.deepEqual(got.hidden, want.hidden, JSON.stringify(request));
				if (!want.hidden) assert.deepEqual(got.notComputed || false, want.notComputed || false);
				if (want.hidden) hidden++;
				n++;
			}
		}
	});
	assert.ok(n > 300 && hidden > 100, `${n} pairs, ${hidden} with a hidden Pokémon`);
});

test("U12 member stats read once per calculator handle are the calculator's own", () => {
	const c = calc();
	const table = odds.loadTable();
	odds.attach(c, table);
	let n = 0;
	for (const species of ['garchomp', 'incineroar', 'farigiraf', 'charizard', 'whimsicott']) {
		const row = odds.rowOf(species, table);
		if (!row) continue;
		const first = odds.memberStats(c, row, species);
		assert.deepEqual(first, c.bucketMemberStats(row, species));
		assert.equal(odds.memberStats(c, row, species), first);
		n++;
	}
	assert.ok(n >= 3);
});

test('U12 the facts travel losslessly in the decide frame', () => {
	const c = calc();
	let n = 0, rows = 0;
	play(1204, 2, (g, side) => {
		const facts = factsFromInput(c, g.factInput(side));
		const wire = encodeFacts(facts);
		const back = decodeFacts(JSON.parse(JSON.stringify(wire)));
		assert.deepEqual(back, JSON.parse(JSON.stringify(facts)));
		rows += wire.rows;
		n++;
	});
	assert.ok(n > 20 && rows > 500, `${n} decisions, ${rows} facts`);
});

test("U12 in-game narrowing keeps exactly the buckets the narrowing harness's Watcher keeps", () => {
	const c = calc();
	const table = odds.loadTable();
	const {Watcher, Tally} = require('../src/harness/calc_narrow');
	let compared = 0;
	const tally = new Tally();
	const errors = [];
	const all = [];
	play(1205, 4, (g, side, legal, {watcher, ing}) => {
		for (const v of ['p1', 'p2']) {
			const opp = v === 'p1' ? 'p2' : 'p1';
			const n = g.factInput(v).sides[opp].mons.length;
			for (let k = 0; k < n; k++) {
				assert.deepEqual(ing.narrowing(v).remaining(k), watcher.narrow[v].remaining(k), `${g.gameId} ${v} ${k}`);
				compared++;
			}
		}
		if (ing.errors) errors.push(ing.lastError);
	}, {onGame: g => {
		const watcher = new Watcher(g, {calc: c, table, checks: false, refCheck: false, tally});
		const ing = new InGameNarrowing(g, {calc: c, table});
		all.push(ing);
		return {watcher, ing};
	}});
	assert.deepEqual(errors, []);
	assert.equal(tally.errors, 0, JSON.stringify(tally.errorExamples));
	assert.ok(compared > 500, `${compared} comparisons`);
	assert.ok(tally.observations > 0, 'the harness observed something');
	const ruledOut = all.reduce((x, ing) => x + ing.narrow.p1.stats.ruledOut + ing.narrow.p2.stats.ruledOut, 0);
	assert.ok(ruledOut > 0, 'some bucket was ruled out (the comparison is not empty)');
});
