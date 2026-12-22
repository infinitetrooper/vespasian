'use strict';
// TEST ONLY. Check 3.13c at its formal count: "The reference forces only the damage roll and the critical hit
// and nothing else, and leaves the live battle and its random-number state unchanged (10,000 checks)."
//
// run({checks = 10000, seed, perPosition = 6, progressPath?, progressEveryS = 60, check = '3.13c', runSeed?, buildHash?,
//      calculator = 'verify'}) ->
//   {checks, liveUnchanged, otherRandomZero, otherRandomCases, forcingCompared, forcingAgree, forcingSkipped,
//    errors, positions, games, examples, seed, seconds, passed,
//    tieCases, tieOrdersMax, tiesDisagree,
//    walkedCases, passedByProof, passedNotComputed, randomComputed, otherOutcomesMax, notComputedCauses,
//    randomEffects}
// Positions come from random-vs-random games (Phase 1's team source and random bot; every seed from `seed`).
// At the start of every turn, the damaging moves of the active Pokémon against every other standing Pokémon
// (the partner included) are the candidate checks; a seeded sample of at most `perPosition` of them is made,
// until `checks` checks are made. Per check:
//   - liveUnchanged: Showdown's serialization of the live battle (its random-number state included) is
//     byte-identical before and after the reference ran;
//   - otherRandomZero: the reference left no random draw to the copy's generator (every draw besides the roll and
//     the crit it forces is walked: below);
//   - forcing: the reference's 32 values equal an independent forcing on a fresh copy (Showdown's own random(16)
//     made to answer 15 - i once the move is prepared, the crit set on the move, every other draw answered with its
//     first value: the lowest integer, true for a chance that can be true; the reference's lists are its first
//     outcome, the same answers), the move prepared the same way. Only a draw of a fraction cannot be answered: the
//     check is then counted in forcingSkipped (and is already an otherRandom case).
//   - tie orders (U13 finish): Showdown's tie shuffles inside speedSort are walked by the reference (every order
//     on its own copy); tieCases counts checks with more than one order, tiesDisagree those whose orders gave
//     different outputs (each fails the run).
//   - every other random draw (user decision, decisions.md row "Phase 3 3.13c: random draws other than the damage
//     roll, critical hit and tie order", Option A): the reference answers each with every value it can take, each on
//     its own copy. walkedCases counts the checks with such a draw. If every outcome gave the same output the check
//     passes by proof (passedByProof; e.g. a hit into a Substitute, whose own roll and crit are drawn while the hit
//     is prepared). If the outcomes differ (randomDisagree; e.g. Fickle Beam's 30% double power) the value is itself
//     random: the check passes only when the calculator answers 'not computed' for it with a cause
//     (passedNotComputed, causes in notComputedCauses; counted under 3.12's 1% cap by 3.12), and a computed answer,
//     or one with no cause, fails the run (randomComputed). A cause of a possibly disguised Pokémon (Illusion) is
//     looked behind: the same input with the Illusion flag cleared must also be 'not computed' (its cause counts).
//     Nothing is left out of the count.
// passed = checks reached, every check unchanged, every otherRandom 0, every compared forcing equal, no error, no
//   tie orders that disagree, no computed answer where the outcomes of another draw disagree.
// CLI: node engine/src/harness/calc_reference.js --checks 10000 --seed 1 [--progressPath runs/phase-3/progress.jsonl]

const {Battle} = require('pokemon-showdown/dist/sim/battle');
const {Game} = require('../game');
const {TeamSource} = require('../teams');
const {RandomBot} = require('../bots/random');
const {decide} = require('../decide');
const {Rng} = require('../rng');
const {Reference, slotMon, slotOf, snapshotString, prepareMove, hitsNow} = require('../reference/damage');
const {ProgressWriter} = require('../calc/progress');
const {main} = require('./cli');

class OtherDraw extends Error {}

/**
 * The independent forcing (as engine/test/calc_reference.test.js's): Showdown's own random draw forced. Every draw
 * besides the roll is answered with its first value (the reference's lists are its first outcome, made with the
 * same answers): random(n) / random(m, n) its lowest integer (so a shuffle keeps its order), randomChance true when
 * it can be true. Once the move is prepared, random(16) answers 15 - i (the roll; getDamage draws nothing else
 * through random(16)). A draw of a fraction throws OtherDraw. `tryMove`: whether the move's own TryMove runs, as the
 * reference decides it (a move that hits in this action: Electro Shot in rain, a two-turn move's second turn).
 */
function direct(snapStr, attacker, target, moveId, hit, i, crit, tryMove = hitsNow(snapStr, {attacker, target, move: moveId, hit})) {
	const copy = Battle.fromJSON(snapStr);
	copy.send = () => {};
	copy.retargetLastMove = () => {};
	copy.attrLastMove = () => {};
	let prepared = false;
	const first = (m, n) => {
		if (m === undefined) throw new OtherDraw('random() of a fraction');
		if (m) m = Math.floor(m);
		if (n) n = Math.floor(n);
		return n ? m : 0;
	};
	copy.prng.random = first;
	copy.random = (m, n) => {
		if (prepared && m === 16 && n === undefined) return 15 - i;
		return first(m, n);
	};
	copy.randomChance = (n, d) => (n >= d ? true : n > 0);
	copy.prng.randomChance = copy.randomChance;
	const att = slotMon(copy, attacker), tgt = slotMon(copy, target);
	const move = prepareMove(copy, att, tgt, moveId, hit, {tryMove});
	if (!move) return null; // the move cannot be used (the reference's kind 'cannot')
	prepared = true;
	move.willCrit = crit;
	const v = copy.actions.getDamage(att, tgt, move, true);
	return typeof v === 'number' || v === false ? v : null;
}

/**
 * The verdict on one check's other random draws (see the header): 'none' (no such draw), 'proof' (every outcome
 * gave the same output), 'notComputed' (the outcomes differ and the calculator answered 'not computed' with a
 * cause; `cause`), or 'computed' (the outcomes differ and the calculator gave a value, or no cause: a failure).
 * `ask()` -> {answer, plain}: the calculator's answer for the check, and (asked only for an Illusion cause) its
 * answer to the same input with the Illusion flag cleared.
 */
function otherDrawVerdict(r, ask) {
	if (!r.randomDisagree) return {status: r.otherDraws ? 'proof' : 'none'};
	const causeOf = a => (a && a.notComputed && typeof a.notComputed === 'object' && a.notComputed.cause ?
		String(a.notComputed.cause) : null);
	const {answer, plain} = ask();
	let cause = causeOf(answer);
	if (!cause) return {status: 'computed', why: answer && answer.notComputed ? 'not computed with no cause' : 'computed'};
	if (/Illusion/.test(cause)) {
		const p = plain ? plain() : null;
		cause = causeOf(p);
		if (!cause) return {status: 'computed', why: 'not computed only because of Illusion'};
	}
	return {status: 'notComputed', cause};
}

function loadCalculator(calculator) {
	if (calculator && typeof calculator === 'object') return calculator;
	if (calculator === 'verify') return require('../calc/binding').load({mode: 'verify'});
	throw new Error(`calc_reference: unknown calculator ${JSON.stringify(calculator)}`);
}

function standing(battle) {
	const out = [];
	for (const side of battle.sides) for (const p of side.active) if (p && !p.fainted && p.hp) out.push(p);
	return out;
}

function run({checks = 10000, seed, perPosition = 6, progressPath = null, progressEveryS = 60, check = '3.13c', runSeed = null,
	buildHash = null, calculator = 'verify'} = {}) {
	let calc = null; // loaded at the first check whose other draws disagree
	const calcOf = () => (calc = calc || loadCalculator(calculator));
	if (!(Number.isInteger(checks) && checks >= 1)) throw new Error(`calc_reference: bad checks ${checks}`);
	if (!Number.isFinite(seed)) throw new Error('calc_reference: a numeric seed is required');
	const t0 = Date.now();
	const rng = new Rng(seed);
	const src = new TeamSource({seed: rng.u32()});
	const out = {checks: 0, liveUnchanged: 0, otherRandomZero: 0, otherRandomCases: 0, forcingCompared: 0,
		forcingAgree: 0, forcingSkipped: 0, errors: 0, positions: 0, games: 0, examples: [], seed,
		tieCases: 0, tieOrdersMax: 1, tiesDisagree: 0,
		walkedCases: 0, passedByProof: 0, passedNotComputed: 0, randomComputed: 0, otherOutcomesMax: 1,
		notComputedCauses: {}, randomEffects: {}};
	const example = e => { if (out.examples.length < 20) out.examples.push(e); };
	const prog = progressPath ? new ProgressWriter(progressPath, {check, runSeed, target: checks, buildHash,
		everyS: progressEveryS}) : null;
	const bad = () => out.checks - out.liveUnchanged + out.otherRandomCases + (out.forcingCompared - out.forcingAgree) +
		out.tiesDisagree + out.randomComputed;
	const norm = v => (typeof v === 'number' || v === false ? v : null);
	function oneCheck(g, ref, snap, q) {
		const b = g.battle;
		const before = JSON.stringify(b.toJSON());
		out.checks++;
		let liveRead = false; // liveUnchanged is decided once per check
		try {
			const r = ref.damage(q);
			liveRead = true;
			if (JSON.stringify(b.toJSON()) === before) out.liveUnchanged++;
			else example({type: 'live battle changed', ...q, turn: b.turn});
			// the forced-order walk (U13 finish): a check whose tie orders give different outputs fails
			if (r.tieOrders > 1) out.tieCases++;
			out.tieOrdersMax = Math.max(out.tieOrdersMax, r.tieOrders || 1);
			if (r.tiesDisagree) {
				out.tiesDisagree++;
				example({type: 'tie orders disagree', ...q, tieOrders: r.tieOrders, turn: b.turn, handlers: r.handlers});
			}
			// every other random draw (user decision, Option A): walked by the reference; see the header
			if (r.otherDraws) {
				out.walkedCases++;
				out.otherOutcomesMax = Math.max(out.otherOutcomesMax, r.otherOutcomes || 1);
				for (const e of r.randomEffects || []) out.randomEffects[e] = (out.randomEffects[e] || 0) + 1;
			}
			const v = otherDrawVerdict(r, () => {
				const side = q.attacker.slice(0, 2);
				const input = g.factInput(side, {trueSpreads: true});
				const req = {attacker: q.attacker, target: q.target, move: q.move, hit: 1};
				const answer = calcOf().damage(input, req);
				const plain = () => {
					const p = JSON.parse(JSON.stringify(input));
					for (const sd of Object.values(p.sides)) sd.illusion = false;
					return calcOf().damage(p, req);
				};
				if (JSON.stringify(b.toJSON()) !== before) throw new Error('reading the battle for the calculator changed it');
				return {answer, plain};
			});
			if (v.status === 'proof') out.passedByProof++;
			else if (v.status === 'notComputed') {
				out.passedNotComputed++;
				out.notComputedCauses[v.cause] = (out.notComputedCauses[v.cause] || 0) + 1;
			} else if (v.status === 'computed') {
				out.randomComputed++;
				example({type: 'other draw outcomes disagree, calculator answer computed', ...q, why: v.why, turn: b.turn,
					randomEffects: r.randomEffects});
			}
			if (r.otherRandom === 0) out.otherRandomZero++;
			else {
				out.otherRandomCases++;
				example({type: 'other random draw', ...q, otherRandom: r.otherRandom, turn: b.turn, handlers: r.handlers});
			}
			let agree = true, skipped = false;
			const tryMove = hitsNow(snap, q);
			for (const crit of [false, true]) {
				const list = r.kind === 'immune' ? new Array(16).fill(false) :
					(r.kind === 'nodamage' || r.kind === 'cannot' ? new Array(16).fill(null) : (crit ? r.critRolls : r.rolls));
				for (let i = 0; i < 16 && !skipped; i++) {
					let d;
					try {
						d = direct(snap, q.attacker, q.target, q.move, 1, i, crit, tryMove);
					} catch (e) {
						if (e instanceof OtherDraw) { skipped = true; break; }
						throw e;
					}
					if (norm(d) !== list[i]) agree = false;
				}
			}
			if (skipped) out.forcingSkipped++;
			else {
				out.forcingCompared++;
				if (agree) out.forcingAgree++;
				else example({type: 'forcing disagrees', ...q, turn: b.turn});
			}
		} catch (e) {
			out.errors++;
			example({type: 'error', ...q, message: String(e && e.message || e)});
			if (!liveRead && JSON.stringify(b.toJSON()) === before) out.liveUnchanged++;
		}
	}
	const halted = () => !!(prog && prog.stopped); // checkpoint stop (formal calls and hunt slices; progress.js)
	while (out.checks < checks && !halted()) {
		const g = new Game({gameId: `ref${out.games}`, seed: rng.u32(), teams: {p1: src.next(), p2: src.next()}});
		const bots = {p1: new RandomBot({seed: rng.u32()}), p2: new RandomBot({seed: rng.u32()})};
		let lastTurn = -1;
		while (!g.ended && out.checks < checks && !halted()) {
			const b = g.battle;
			if (b.turn !== lastTurn && b.turn >= 1 && g.waiting().length === 2) {
				lastTurn = b.turn;
				out.positions++;
				const ref = new Reference(b);
				const snap = snapshotString(b);
				const candidates = [];
				for (const att of standing(b)) {
					for (const slotData of att.moveSlots) {
						const dexMove = b.dex.moves.get(slotData.id);
						if (dexMove.category === 'Status') continue;
						for (const tgt of standing(b)) {
							if (tgt !== att) candidates.push({attacker: slotOf(att), target: slotOf(tgt), move: dexMove.id, hit: 1});
						}
					}
				}
				// a seeded sample of at most perPosition checks per position, so the checks spread over many games
				for (let k = candidates.length - 1; k > 0; k--) {
					const j = rng.int(k + 1);
					[candidates[k], candidates[j]] = [candidates[j], candidates[k]];
				}
				for (const q of candidates.slice(0, perPosition)) {
					if (out.checks >= checks) break;
					oneCheck(g, ref, snap, q);
					if (prog) prog.update(out.checks, {mismatches: bad(), errors: out.errors});
					if (halted()) break;
				}
			}
			for (const side of g.waiting()) {
				decide(g, side, bots[side]);
				if (g.ended) break;
			}
		}
		out.games++;
	}
	if (prog) prog.close(out.checks, {mismatches: bad(), errors: out.errors});
	out.seconds = (Date.now() - t0) / 1000;
	out.passed = out.checks >= checks && out.liveUnchanged === out.checks && out.otherRandomZero === out.checks &&
		out.forcingAgree === out.forcingCompared && out.errors === 0 && out.tiesDisagree === 0 && out.randomComputed === 0;
	return out;
}

module.exports = {run, direct, otherDrawVerdict};
if (require.main === module) main(args => run(args));
