'use strict';
// Are the guesses of hidden sets honest? (docs/v2-plan.md 2.5, package W6) Of the guesses given chance p, about p should be
// right.
//
// run({pack, sets, seed, split, section}) -> {split, section, teams, reveals: [{guesses, right, mean, bias, ece, logLoss,
//     buckets: [{from, share, mean, right}]}]}
//
// Every Pokemon of the pack's teams of `split` ('train', or 'heldout': teams the odds never saw) is guessed at the start of
// a game (nothing shown) and after one and two of its details have been shown, drawn at random from its item, its ability
// (when its species has more than one) and its moves. Teams count as the generator draws them (section mix x weight; held-out
// teams 0.9 top and 0.1 legal). Every guess of a hidden item, ability and move counts once; an only ability is no guess.
//   right      share of the guesses that are true            mean     their mean chance;  bias = mean - right
//   ece        the mean distance |mean chance - share right| over ten buckets of the chance, weighted by their guesses
// CLI: node engine/src/harness/closed_calibration.js [--pack FILE --sets FILE] [--seed 7] [--split heldout] [--section top]
//      without --split: both splits, and the held-out top teams alone

const fs = require('node:fs');
const zlib = require('node:zlib');
const {Rng} = require('../rng');
const {believe, loadSetOdds} = require('../belief');
const {FILES} = require('./closed_play');
const {main} = require('./cli');

const DRAWN = {train: {top: 0.7, mutant: 0.2, legal: 0.1}, heldout: {top: 0.9, legal: 0.1}};
const REVEALS = [0, 1, 2];
const BUCKETS = 10;
const id = s => s.toLowerCase().replace(/[^a-z0-9]+/g, '');
const round = x => Math.round(x * 1e4) / 1e4;

function measure(teams, odds, {split, section, seed}) {
	const rng = new Rng(seed);
	const rows = REVEALS.map(() => Array.from({length: BUCKETS}, () => ({w: 0, p: 0, right: 0, loss: 0})));
	let n = 0;
	for (const t of teams) {
		const w = (DRAWN[split][t.section] || 0) * t.weight;
		if (t.split !== split || !w || (section && t.section !== section)) continue;
		n++;
		t.packed.split(']').forEach((text, i) => {
			const f = text.split('|'), form = t.forms[i];
			const is = {item: id(f[2]), ability: id(f[3]), moves: f[4].split(',').map(id)};
			const guessed = odds.species[form].abilities[0][1] < 1;
			const order = ['item', ...(guessed ? ['ability'] : []), ...is.moves.map((_, k) => k)];
			for (let k = order.length - 1; k > 0; k--) {
				const j = rng.int(k + 1);
				[order[k], order[j]] = [order[j], order[k]];
			}
			const shown = {item: null, ability: guessed ? null : is.ability, moves: []};
			for (const r of REVEALS) {
				const b = believe(odds, form, shown);
				const guesses = [];
				if (shown.item === null) guesses.push([b.itemP, b.item === is.item]);
				if (shown.ability === null) guesses.push([b.abilityP, b.ability === is.ability]);
				for (const m of b.moves) if (!shown.moves.includes(m.id)) guesses.push([m.p, is.moves.includes(m.id)]);
				for (const [p, ok] of guesses) {
					const row = rows[r][Math.min(BUCKETS - 1, Math.floor(p * BUCKETS))];
					row.w += w;
					row.p += w * p;
					row.right += ok ? w : 0;
					row.loss -= w * Math.log(Math.max(1e-9, ok ? p : 1 - p));
				}
				const next = order[r];
				if (next === 'item' || next === 'ability') shown[next] = is[next];
				else if (next !== undefined) shown.moves = [...shown.moves, is.moves[next]];
			}
		});
	}
	const sum = (xs, f) => xs.reduce((a, x) => a + f(x), 0);
	return {split, section: section || 'all', teams: n, reveals: rows.map(bs => {
		const w = sum(bs, b => b.w);
		return {right: round(sum(bs, b => b.right) / w), mean: round(sum(bs, b => b.p) / w), bias: round(sum(bs, b => b.p - b.right) / w),
			ece: round(sum(bs, b => Math.abs(b.p - b.right)) / w), logLoss: round(sum(bs, b => b.loss) / w),
			buckets: bs.map((b, i) => ({from: i / BUCKETS, share: round(b.w / w), mean: b.w ? round(b.p / b.w) : null, right: b.w ? round(b.right / b.w) : null}))};
	})};
}

function run({pack = FILES.pack, sets = FILES.sets, seed = 7, split, section} = {}) {
	const {teams} = JSON.parse(zlib.gunzipSync(fs.readFileSync(pack)).toString('utf8'));
	const odds = loadSetOdds(sets);
	const asked = split ? [{split, section}] : [{split: 'train'}, {split: 'heldout'}, {split: 'heldout', section: 'top'}];
	return asked.map(a => measure(teams, odds, {...a, seed}));
}

module.exports = {run};

if (require.main === module) main(run);
