'use strict';
// Team-swapped pairs [A7, A14] for checks 1.6d, 1.6e and 1.6f (decisions.md, "Team-swapped pairs" and
// "Check 1.6f reading").
//
// pairSchedule(nPairs) -> 2 * nPairs games, in order:
//   {pair, half: 0|1, teamOf: {A: 0|1, B: 0|1}, seatOf: {A: 'p1'|'p2', B: 'p1'|'p2'}}
//   Each pair draws two teams (0 and 1). In half 0, A plays team 0 and B team 1; in half 1 they swap.
//   Within a pair A keeps its seat; seats alternate between pairs (A is p1 in even pairs, p2 in odd ones).
// summarize(results), results = [{pair, half, scoreA}] with scoreA 1, 0 or 0.5 (a draw [C2])
//   -> {games, pairs, completePairs, rateA, firstHalf, secondHalf, halfDiff, draws, firstHalfGames, secondHalfGames}
//   Rates are in [0, 1]. firstHalf = A's rate over the half-0 games, secondHalf over the half-1 games,
//   halfDiff = |firstHalf - secondHalf|; check 1.6f passes when halfDiff <= 0.04 (applied by `verify`).

function pairSchedule(nPairs) {
	if (!(Number.isInteger(nPairs) && nPairs >= 0)) throw new Error(`pairSchedule: bad nPairs ${nPairs}`);
	const out = [];
	for (let pair = 0; pair < nPairs; pair++) {
		const seatOf = pair % 2 === 0 ? {A: 'p1', B: 'p2'} : {A: 'p2', B: 'p1'};
		out.push({pair, half: 0, teamOf: {A: 0, B: 1}, seatOf: {...seatOf}});
		out.push({pair, half: 1, teamOf: {A: 1, B: 0}, seatOf: {...seatOf}});
	}
	return out;
}

function rate(xs) {
	return xs.length ? xs.reduce((a, r) => a + r.scoreA, 0) / xs.length : null;
}

function summarize(results) {
	for (const r of results) {
		if (![0, 0.5, 1].includes(r.scoreA)) throw new Error(`summarize: bad scoreA ${r.scoreA}`);
		if (r.half !== 0 && r.half !== 1) throw new Error(`summarize: bad half ${r.half}`);
	}
	const h0 = results.filter(r => r.half === 0);
	const h1 = results.filter(r => r.half === 1);
	const firstHalf = rate(h0);
	const secondHalf = rate(h1);
	const halves = new Map();
	for (const r of results) halves.set(r.pair, (halves.get(r.pair) || 0) + 1);
	return {
		games: results.length,
		pairs: halves.size,
		completePairs: [...halves.values()].filter(n => n === 2).length,
		rateA: rate(results),
		firstHalf,
		secondHalf,
		halfDiff: firstHalf === null || secondHalf === null ? null : Math.abs(firstHalf - secondHalf),
		draws: results.filter(r => r.scoreA === 0.5).length,
		firstHalfGames: h0.length,
		secondHalfGames: h1.length,
	};
}

module.exports = {pairSchedule, summarize};
