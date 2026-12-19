'use strict';
// U12 (check 3.7r, dev and fast test): the Rust fact assembly (engine/src/calc/index.js -> calc/core/src/facts.rs,
// whatif.rs) against the U10/U11 JavaScript form it replaced (engine/src/reference/factsjs.js, test only), on every
// decision with more than one legal option of real games (Phase 1's team source, random play), from the deciding
// player's view with its in-game narrowing and with the true spreads. Exact: every fact equal field for field, the
// frame text byte for byte equal to JSON.stringify(encodeFacts(the JavaScript facts)), and every what-if of the
// decision giving the same input (or the same 'not computed' cause; the input compared field by field, as the
// packer reads it, key order aside). Any difference is a mismatch.
//
//   compareDecision(calc, game, side, {narrowing, trueSpreads}, tally)   one decision into tally
//   run({games, seed, calculator, progress}) -> {decisions, facts, odds, whatIfs, mismatches, examples, seconds}

const {performance} = require('node:perf_hooks');
const {Teams} = require('pokemon-showdown');
const {Game} = require('../game');
const {TeamSource} = require('../teams');
const {Rng} = require('../rng');
const {encodeFacts, decodeFacts} = require('../calc/wire');
const {InGameNarrowing} = require('../calc/ingame');
const odds = require('../calc/odds');
const index = require('../calc/index');
const ref = require('../reference/factsjs');

/** The first difference of a and b (null: none). ordered: key order counts too (the facts, as they are sent). */
function firstDiff(a, b, p = '', ordered = true) {
	if (JSON.stringify(a) === JSON.stringify(b)) return null;
	if (typeof a !== 'object' || typeof b !== 'object' || a === null || b === null) {
		return `${p}: ${JSON.stringify(a)} vs ${JSON.stringify(b)}`.slice(0, 600);
	}
	for (const k of new Set([...Object.keys(a), ...Object.keys(b)])) {
		const d = firstDiff(a[k], b[k], `${p}.${k}`, ordered);
		if (d) return d;
	}
	if (!ordered) return null;
	return `${p}: key order ${JSON.stringify(a).slice(0, 300)} vs ${JSON.stringify(b).slice(0, 300)}`;
}

function mismatch(tally, what, ctx) {
	tally.mismatches++;
	if (tally.examples.length < 10) tally.examples.push({what, ...ctx});
}

function compareDecision(calc, game, side, {narrowing = null, trueSpreads = false} = {}, tally) {
	const input = game.factInput(side, {trueSpreads});
	const opts = {narrowing, trueSpreads};
	const ctx = {gameId: game.gameId, turn: input.turn, side, trueSpreads};
	const want = JSON.parse(JSON.stringify(ref.factsFromInput(calc, input, opts)));
	const out = index.factsText(calc, input, opts);
	const got = decodeFacts(JSON.parse(out.text));
	tally.decisions++;
	const d = firstDiff(got, want);
	if (d) mismatch(tally, 'facts', {...ctx, diff: d});
	const wantText = JSON.stringify(encodeFacts(want));
	if (wantText !== out.text) {
		let i = 0;
		while (wantText[i] === out.text[i]) i++;
		mismatch(tally, 'frame text', {...ctx, at: i, want: wantText.slice(Math.max(0, i - 80), i + 80),
			got: out.text.slice(Math.max(0, i - 80), i + 80)});
	}
	let rows = 0, nc = 0, ill = 0;
	for (const g of Object.values(want.groups)) {
		if (!g) continue;
		for (const f of g) {
			rows++;
			if (f.notComputed) {
				nc++;
				if (f.notComputed.cause === 'illusion') ill++;
			} else if (f.kind === 'damage' && f.rolls === null && f.prob && !f.prob.notComputed) {
				tally.odds++; // a fact against a hidden spread with its bucket odds
			}
			// every what-if of the decision: the same input, or the same cause
			if (f.whatIf && !tally.seenWhatIf.has(JSON.stringify(f.whatIf))) {
				tally.seenWhatIf.add(JSON.stringify(f.whatIf));
				const a = JSON.parse(JSON.stringify(ref.applyWhatIf(calc, input, f.whatIf)));
				const b = index.applyWhatIf(calc, input, f.whatIf);
				tally.whatIfs++;
				// a what-if's input is read by field name (the packer): key order does not count
				const dw = firstDiff(b, a, '', false);
				if (dw) mismatch(tally, 'whatIf', {...ctx, whatIf: f.whatIf, diff: dw});
			}
		}
	}
	tally.seenWhatIf.clear();
	tally.facts += rows;
	if (out.rows !== rows || out.notComputed !== nc || out.illusion !== ill) {
		mismatch(tally, 'counts', {...ctx, want: [rows, nc, ill], got: [out.rows, out.notComputed, out.illusion]});
	}
}

function newTally() {
	return {decisions: 0, facts: 0, odds: 0, whatIfs: 0, mismatches: 0, examples: [], seenWhatIf: new Set()};
}

function run({games, seed, calculator = null, progress = null} = {}) {
	if (!(games > 0) || !Number.isFinite(seed)) throw new Error('calc_rustfacts: games and a seed are required');
	const calc = calculator || index.openCalculator({mode: 'verify'});
	const table = odds.loadTable();
	const rng = new Rng(seed >>> 0);
	const src = new TeamSource({seed: (seed ^ 0x2545f491) >>> 0});
	const pool = [];
	for (let i = 0; i < 40; i++) pool.push(Teams.pack(src.next()));
	const tally = newTally();
	const t0 = performance.now();
	let last = t0;
	let played = games; // games played (fewer when stopped early)
	for (let gi = 0; gi < games; gi++) {
		const a = rng.int(pool.length);
		let b = rng.int(pool.length - 1);
		if (b >= a) b++;
		const g = new Game({gameId: `rf${seed}-${gi}`, seed: rng.u32(), teams: {p1: pool[a], p2: pool[b]}});
		const ing = new InGameNarrowing(g, {calc, table});
		while (!g.ended) {
			const side = g.waiting()[0];
			const {legal} = g.requestAndLegal(side);
			if (legal.actions.length > 1) {
				compareDecision(calc, g, side, {narrowing: ing.narrowing(side)}, tally);
				compareDecision(calc, g, side, {trueSpreads: true}, tally);
			}
			g.choose(side, legal.actions[rng.int(legal.actions.length)].choice);
		}
		if (ing.errors) mismatch(tally, 'narrowing error', {gameId: g.gameId, error: String(ing.lastError)});
		// checkpoint stop (formal calls and hunt slices): a mismatch is reported at once, and progress returning true ends the run here
		if (progress && (tally.mismatches > 0 || performance.now() - last > 60000)) {
			last = performance.now();
			if (progress({games: gi + 1, decisions: tally.decisions, mismatches: tally.mismatches}) === true) {
				played = gi + 1;
				break;
			}
		}
	}
	const {seenWhatIf, ...rest} = tally;
	return {...rest, games: played, seed, seconds: (performance.now() - t0) / 1000};
}

module.exports = {compareDecision, run, newTally};
