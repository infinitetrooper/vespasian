'use strict';
// U12 (check 3.7): the whole fact assembly moved into the calculator (calc/core/src/facts.rs, whatif.rs) gives the
// same facts as the U10/U11 JavaScript form it replaces (kept, test only, as engine/src/reference/factsjs.js):
//   - every decision of real games (Phase 1's team source, random play), the player's own view with its in-game
//     narrowing (the bucket odds) and with the true spreads (the exact values): the same facts, field for field, and
//     the frame text the calculator writes is the very text JSON.stringify(encodeFacts(...)) wrote before
//   - every what-if of those decisions: the same input (or the same 'not computed' cause)
//   - one pair at a time (pairFact, the harnesses' 3.5a/b form), koOnly included
//   - the KO rule on exact values (koFlags), and the U12 fix of the KO flags of a hidden target hit by a move whose
//     damage depends on the target's HP (decisions.md, "Made during build", row "Phase 3 U12 KO flags of a hidden
//     target with an HP-dependent move")
// The larger comparison runs in `verify phase-3 --dev` (check id 3.7r). Fixed seeds 1211-1214 (fast-test seeds).

const test = require('node:test');
const assert = require('node:assert/strict');
const {Teams} = require('pokemon-showdown');
const {Game} = require('../src/game');
const {TeamSource} = require('../src/teams');
const {Rng} = require('../src/rng');
const {encodeFacts} = require('../src/calc/wire');
const {InGameNarrowing} = require('../src/calc/ingame');
const odds = require('../src/calc/odds');
const index = require('../src/calc/index');
const ref = require('../src/reference/factsjs');
const {compareDecision, newTally} = require('../src/harness/calc_rustfacts');

let CALC = null;
function calc() {
	if (!CALC) CALC = require('../src/calc/binding').load({mode: 'verify'});
	return CALC;
}

function play(seed, games, visit) {
	const rng = new Rng(seed);
	const src = new TeamSource({seed: seed + 17});
	const pool = [];
	for (let i = 0; i < 12; i++) pool.push(Teams.pack(src.next()));
	const table = odds.loadTable();
	for (let gi = 0; gi < games; gi++) {
		const a = rng.int(pool.length);
		let b = rng.int(pool.length - 1);
		if (b >= a) b++;
		const g = new Game({gameId: `rf${seed}-${gi}`, seed: rng.u32(), teams: {p1: pool[a], p2: pool[b]}});
		const ing = new InGameNarrowing(g, {calc: calc(), table});
		while (!g.ended) {
			const side = g.waiting()[0];
			const {legal} = g.requestAndLegal(side);
			if (legal.actions.length > 1) visit(g, side, ing);
			g.choose(side, legal.actions[rng.int(legal.actions.length)].choice);
		}
	}
}

test('U12 the Rust fact assembly gives the same facts and the same frame text as the JavaScript form', () => {
	const c = calc();
	const t = newTally();
	play(1211, 3, (g, side, ing) => {
		for (const trueSpreads of [false, true]) {
			compareDecision(c, g, side, {narrowing: trueSpreads ? null : ing.narrowing(side), trueSpreads}, t);
		}
	});
	assert.equal(t.mismatches, 0, JSON.stringify(t.examples));
	assert.ok(t.decisions > 60 && t.facts > 3000 && t.odds > 300 && t.whatIfs > 300, JSON.stringify({...t, seenWhatIf: null}));
});

test('U12 one pair at a time (pairFact, koOnly too) equals the JavaScript form', () => {
	const c = calc();
	let n = 0;
	play(1212, 2, (g, side, ing) => {
		const input = g.factInput(side);
		const slots = [];
		for (const s of ['p1', 'p2']) {
			input.sides[s].active.forEach((k, i) => {
				if (k !== null && !input.sides[s].mons[k].fainted) slots.push(s + 'abcdef'[i]);
			});
		}
		for (const a of slots) {
			const am = input.sides[a.slice(0, 2)].mons[input.sides[a.slice(0, 2)].active['abcdef'.indexOf(a[2])]];
			for (const move of am.moves.filter(m => index.moveInfo(m).damaging).slice(0, 2)) {
				for (const tg of slots) {
					if (tg === a) continue;
					for (const koOnly of [false, true]) {
						const pair = {attacker: a, target: tg, move, identity: {attacker: a, target: tg, move}};
						const opts = {koOnly, narrowing: ing.narrowing(side)};
						const want = JSON.parse(JSON.stringify(ref.pairFact(c, input, pair, side, opts)));
						assert.deepEqual(index.pairFact(c, input, pair, side, opts), want, JSON.stringify(pair));
						n++;
					}
				}
			}
		}
	});
	assert.ok(n > 200, `${n} pairs`);
});

test('a pair whose species or bucket is not in the data gets its cause, as in the JavaScript form', () => {
	const c = calc();
	const {turnOne} = require('./helpers/calc_fixtures');
	const {readState} = require('../src/calc/state');
	const pair = {attacker: 'p1a', target: 'p2a', move: 'bodyslam', identity: {}};
	const same = (input, narrowing, cause) => {
		const f = index.pairFact(c, input, pair, 'p1', {koOnly: true, narrowing});
		assert.deepEqual(f, JSON.parse(JSON.stringify(ref.pairFact(c, input, pair, 'p1', {koOnly: true, narrowing}))));
		assert.match(JSON.stringify(f), cause);
	};
	const input = () => readState(turnOne().battle, 'p1');
	const k = input().sides.p2.active[0];
	same(input(), {remaining: i => (i === k ? [0, 999] : null)}, /has no bucket 999/);
	const strange = input();
	strange.sides.p2.mons[k].speciesId = 'nosuchmon';
	same(strange, undefined, /species is not in the pinned data/);
});

test('U12 koFlags on exact values equals the JavaScript rule', () => {
	const c = calc();
	const rng = new Rng(1213);
	for (let i = 0; i < 400; i++) {
		const dealt = Array.from({length: 16}, () => rng.int(200));
		const critDealt = rng.int(4) ? Array.from({length: 16}, () => rng.int(300)) : [];
		const multi = !!rng.int(2);
		const hp = 1 + rng.int(250);
		const kind = ['damage', 'immune', 'nodamage'][rng.int(3)];
		const args = {kind, multi, dealt, critDealt, target: {hp}};
		assert.deepEqual(index.koFlags(c, args), ref.koFlags(args), JSON.stringify(args));
	}
	assert.deepEqual(index.koFlags(c, {kind: 'damage', multi: false, dealt: null, target: {hp: 10}}),
		ref.koFlags({kind: 'damage', multi: false, dealt: null, target: {hp: 10}}));
});

test('U12 fix: a hidden target hit by an HP-dependent move is never a certain KO from a guessed HP', () => {
	// p1's Snorlax uses Hard Press (its power depends on the target's HP) on p2's Farigiraf, whose spread and exact
	// HP p1 cannot see. The guaranteed range carries values after the damage step for the HPs the spread could
	// give, but the target's own HP is not known. Before the fix the KO flags compared those values with the
	// missing HP (as 0) and said "certain KO"; now they use the shown percentage, as for any other hidden target.
	const c = calc();
	const {turnOne, P1, mon} = require('./helpers/calc_fixtures');
	const {readState} = require('../src/calc/state');
	const p1 = [mon('Snorlax', {item: 'Leftovers', ability: 'Thick Fat', moves: ['Hard Press', 'Protect', 'Body Slam', 'Curse']}),
		...P1.slice(1)];
	const b = turnOne({p1});
	const input = readState(b.battle, 'p1');
	const pair = {attacker: 'p1a', target: 'p2a', move: 'hardpress', identity: {}};
	const f = index.pairFact(c, input, pair, 'p1', {koOnly: true});
	assert.equal(f.notComputed, false, JSON.stringify(f));
	assert.ok(f.range && f.range.dealt, 'the range carries values after the damage step (the case of the fix)');
	assert.equal(f.certainKO, false, JSON.stringify(f));
	assert.deepEqual(f, JSON.parse(JSON.stringify(ref.pairFact(c, input, pair, 'p1', {koOnly: true}))));
	// the whole decision's facts say the same
	const all = index.factsFromInput(c, input);
	const row = all.groups.active.find(x => x.attacker === 'p1a' && x.target === 'p2a' && x.move === 'hardpress');
	assert.equal(row.certainKO, false);
});

test('U12 the calculator writes every double as JSON.stringify does', () => {
	const c = calc();
	const rng = new Rng(1214);
	const xs = [0, -0, 1, -1, 0.1, 0.5, 1 / 3, 2 / 3, 1e-7, 1.5e-7, 1e-6, 123456789012345680000, 1e21, 1.7976931348623157e308,
		5e-324, 0.000001, 0.0000012345, 1e20, 123.456, NaN, Infinity, -Infinity];
	const buf = new Float64Array(1);
	const u = new Uint32Array(buf.buffer);
	for (let i = 0; i < 20000; i++) {
		u[0] = rng.u32();
		u[1] = rng.u32();
		xs.push(buf[0]);
		xs.push(rng.u32() / 4294967296);
		xs.push(rng.int(1000) / (1 + rng.int(1000)));
	}
	const want = JSON.stringify(xs);
	const got = c.jsNumbersText(Float64Array.from(xs));
	if (got !== want) {
		const a = JSON.parse(got.replace(/NaN|Infinity/g, 'null'));
		const w = JSON.parse(want);
		const i = w.findIndex((x, j) => JSON.stringify(x) !== JSON.stringify(a[j]));
		assert.fail(`value ${xs[i]}: ${JSON.stringify(w[i])} vs ${JSON.stringify(a[i])}`);
	}
});
