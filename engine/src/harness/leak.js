'use strict';
// Check 1.2d (no leak through the legal-action list) and its planted control for 1.2e.
//
// run({pairs, seed, plant?: 'peek'}) ->
//   {pairs, identicalLists, differingLists, byKind: {spread, seed, pending}, skipped, candidates, examples,
//    plant, seed, seconds}
//
// A pair is two games brought to a turn decision of p1's whose player data, the request and the player's
// own view, is byte-identical while hidden state differs (decisions.md, "Check 1.2d pairs"). Three kinds,
// used in turn, built the same way as the bot's hidden-information pairs (harness/botpairs.js):
//   spread   p2's team differs only in its Stat Points and natures (turn 1)
//   seed     the battle's random seed differs (turn 1)
//   pending  the same game some turns in, where p2 has already sent two different choices for the turn
// Candidates whose player data is not byte-identical are skipped (counted). Only the request and the view
// are compared when a pair is formed, never the lists themselves, so a leaking list can't be filtered out.
// The two lists (game.legal('p1'), the whole objects in order) must be identical.
// plant 'peek' (the 1.2e control): the list builder also reads hidden state (the opponent's real stats,
// natures and Stat Points, the battle's random-number state and the opponent's sent choice) and drops one
// option chosen from it; the harness must then see differing lists.
// CLI: node engine/src/harness/leak.js --pairs 200 --seed 1 [--plant peek]

const crypto = require('crypto');
const {TeamSource} = require('../teams');
const {Rng} = require('../rng');
const {candidate, KINDS} = require('./botpairs');
const {main} = require('./cli');

const MAX_TRIES_PER_PAIR = 60;

/** Everything hidden from p1 that differs between the games of a pair (read from the battle object). */
function hiddenState(game, side) {
	const opp = game.battle[side === 'p1' ? 'p2' : 'p1'];
	const prng = game.battle.prng;
	return JSON.stringify({
		mons: opp.pokemon.map(p => ({stats: p.storedStats, nature: p.set.nature, evs: p.set.evs})),
		prng: typeof prng.getSeed === 'function' ? prng.getSeed() : prng.seed,
		pending: opp.choice.actions.map(a => ({choice: a.choice, moveid: a.moveid, targetLoc: a.targetLoc,
			target: a.target && a.target.position})),
	});
}

/** The planted list builder: our list, minus one option picked by a hash of hidden state. */
function peekList(game, side) {
	const legal = game.legal(side);
	const n = legal.actions.length;
	if (n < 2) return legal;
	const h = crypto.createHash('sha256').update(hiddenState(game, side)).digest().readUInt32BE(0);
	const actions = legal.actions.slice();
	actions.splice(h % n, 1);
	return {kind: legal.kind, actions};
}

function playerData(game, side) {
	const {request, view} = game.playerInput(side);
	return JSON.stringify(request) + '\n' + view;
}

function run({pairs, seed, plant} = {}) {
	if (!(Number.isInteger(pairs) && pairs >= 1)) throw new Error(`leak: bad pairs ${pairs}`);
	if (!Number.isFinite(seed)) throw new Error('leak: a numeric seed is required');
	if (plant && plant !== 'peek') throw new Error(`leak: unknown plant ${plant}`);
	const t0 = Date.now();
	const rng = new Rng(seed);
	const src = new TeamSource({seed: rng.u32()});
	const list = plant === 'peek' ? peekList : (game, side) => game.legal(side);
	const out = {pairs: 0, identicalLists: 0, differingLists: 0, byKind: {spread: 0, seed: 0, pending: 0},
		identicalByKind: {spread: 0, seed: 0, pending: 0}, skipped: 0, candidates: 0, examples: [],
		plant: plant || null, seed};
	for (let k = 0; out.pairs < pairs; k++) {
		const kind = KINDS[out.pairs % KINDS.length];
		let pair = null;
		for (let tries = 0; tries < MAX_TRIES_PER_PAIR && !pair; tries++) {
			out.candidates++;
			const c = candidate(kind, src, rng, `L${k}.${tries}`);
			if (!c || playerData(c.a, 'p1') !== playerData(c.b, 'p1')) {
				out.skipped++;
				continue;
			}
			pair = c;
		}
		if (!pair) throw new Error(`leak: no ${kind} pair with identical player data in ${MAX_TRIES_PER_PAIR} tries`);
		const la = JSON.stringify(list(pair.a, 'p1'));
		const lb = JSON.stringify(list(pair.b, 'p1'));
		out.pairs++;
		out.byKind[kind]++;
		if (la === lb) {
			out.identicalLists++;
			out.identicalByKind[kind]++;
		} else {
			out.differingLists++;
			if (out.examples.length < 5) {
				out.examples.push({kind, sizeA: JSON.parse(la).actions.length, sizeB: JSON.parse(lb).actions.length});
			}
		}
	}
	out.seconds = (Date.now() - t0) / 1000;
	return out;
}

module.exports = {run, hiddenState};

if (require.main === module) {
	main(a => run({pairs: a.pairs || 200, seed: a.seed === undefined ? 1 : a.seed, plant: a.plant}));
}
