'use strict';
// Check 2.2f (report only): how long the joint legal lists are in Phase 1's games. Phase 1's games were
// deleted with runs/phase-1/, so new random-vs-random games are played by Phase 1's code (team source,
// Game, legal-action list, random bot) at a fresh seed.
//
//   run({games, seed}) -> {games, decisions, multiDecisions, max, median, maxMulti, medianMulti,
//                          byKind: {preview|move|switch: {decisions, max, median}}, seed, seconds}
//   A decision is one choice a side owed (refused tries are not new decisions); its size is the length of
//   the legal list it was first offered. "Multi" = decisions with more than one option. Median of an even
//   count = the mean of the two middle values.
// CLI: node engine/src/harness/listsizes.js --games 1000 --seed 1

const {Game} = require('../game');
const {TeamSource} = require('../teams');
const {RandomBot} = require('../bots/random');
const {decide} = require('../decide');
const {Rng} = require('../rng');
const {main} = require('./cli');

function median(xs) {
	if (!xs.length) return null;
	const s = xs.slice().sort((a, b) => a - b);
	const m = s.length >> 1;
	return s.length % 2 ? s[m] : (s[m - 1] + s[m]) / 2;
}

function run({games, seed} = {}) {
	if (!(Number.isInteger(games) && games >= 1)) throw new Error(`listsizes: bad games ${games}`);
	if (!Number.isFinite(seed)) throw new Error('listsizes: a numeric seed is required');
	const t0 = Date.now();
	const rng = new Rng(seed);
	const src = new TeamSource({seed: rng.u32()});
	const sizes = [];
	const byKind = {};
	for (let k = 0; k < games; k++) {
		const g = new Game({gameId: `ls${k}`, seed: rng.u32(), teams: {p1: src.next(), p2: src.next()}});
		const bots = {p1: new RandomBot({seed: rng.u32()}), p2: new RandomBot({seed: rng.u32()})};
		while (!g.ended) {
			for (const side of g.waiting()) {
				const legal = g.legal(side);
				sizes.push(legal.actions.length);
				(byKind[legal.kind] = byKind[legal.kind] || []).push(legal.actions.length);
				decide(g, side, bots[side]);
			}
		}
	}
	const multi = sizes.filter(n => n > 1);
	const kinds = {};
	for (const [kind, xs] of Object.entries(byKind)) kinds[kind] = {decisions: xs.length, max: Math.max(...xs), median: median(xs)};
	return {
		games, decisions: sizes.length, multiDecisions: multi.length,
		max: sizes.length ? Math.max(...sizes) : null, median: median(sizes),
		maxMulti: multi.length ? Math.max(...multi) : null, medianMulti: median(multi),
		byKind: kinds, seed, seconds: (Date.now() - t0) / 1000,
	};
}

module.exports = {run, median};

if (require.main === module) {
	main(a => run({games: a.games || 1000, seed: a.seed === undefined ? 1 : a.seed}));
}
