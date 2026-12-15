'use strict';
// Check 2.0f: the observation builder (engine/src/obs.js) gives identical observations in pairs of decision
// points that differ only in something the player hasn't been shown.
//
// run({pairs, seed, plant?: 'peek'}) -> {pairs, identical, differing, byKind, identicalByKind, skipped,
//                                        candidates, examples, plant, seed, seconds}
//   Pairs come from check 1.2d's pair builder (harness/botpairs.js candidate(); kinds spread, seed and
//   pending, used in turn). A candidate whose player data (p1's request and view) is not byte-identical is
//   skipped and counted, as in 1.2d. For each pair a fresh Observer('p1') reads p1's whole view and
//   observes p1's request in each game; the two observations (JSON) must be equal.
//   plant 'peek' (self-test): the observation also carries the opponent's true stats, read from the battle
//   (hidden); the harness must then see differing observations.
// CLI: node engine/src/harness/obspairs.js --pairs 200 --seed 1 [--plant peek]

const {TeamSource} = require('../teams');
const {Rng} = require('../rng');
const {Observer} = require('../obs');
const {candidate, KINDS} = require('./botpairs');
const {main} = require('./cli');

const MAX_TRIES_PER_PAIR = 60;

function playerData(game, side) {
	const {request, view} = game.playerInput(side);
	return JSON.stringify(request) + '\n' + view;
}

function observation(game, side, plant) {
	const ob = new Observer(side);
	ob.update(game.viewLines(side, 0));
	const o = ob.observe(game.request(side));
	if (plant === 'peek') {
		// hidden information: the opponent's real stats (from its Stat Points and nature)
		const foe = game.battle[side === 'p1' ? 'p2' : 'p1'];
		o.peek = foe.pokemon.map(p => p.storedStats);
	}
	return JSON.stringify(o);
}

function run({pairs, seed, plant} = {}) {
	if (!(Number.isInteger(pairs) && pairs >= 1)) throw new Error(`obspairs: bad pairs ${pairs}`);
	if (!Number.isFinite(seed)) throw new Error('obspairs: a numeric seed is required');
	if (plant && plant !== 'peek') throw new Error(`obspairs: unknown plant ${plant}`);
	const t0 = Date.now();
	const rng = new Rng(seed);
	const src = new TeamSource({seed: rng.u32()});
	const out = {pairs: 0, identical: 0, differing: 0, byKind: {spread: 0, seed: 0, pending: 0},
		identicalByKind: {spread: 0, seed: 0, pending: 0}, skipped: 0, candidates: 0, examples: [],
		plant: plant || null, seed};
	for (let k = 0; out.pairs < pairs; k++) {
		const kind = KINDS[out.pairs % KINDS.length];
		let pair = null;
		for (let tries = 0; tries < MAX_TRIES_PER_PAIR && !pair; tries++) {
			out.candidates++;
			const c = candidate(kind, src, rng, `O${k}.${tries}`);
			if (!c || playerData(c.a, 'p1') !== playerData(c.b, 'p1')) {
				out.skipped++;
				continue;
			}
			pair = c;
		}
		if (!pair) throw new Error(`obspairs: no ${kind} pair with identical player data in ${MAX_TRIES_PER_PAIR} tries`);
		const oa = observation(pair.a, 'p1', plant);
		const ob = observation(pair.b, 'p1', plant);
		out.pairs++;
		out.byKind[kind]++;
		if (oa === ob) {
			out.identical++;
			out.identicalByKind[kind]++;
		} else {
			out.differing++;
			if (out.examples.length < 5) out.examples.push({kind, turn: JSON.parse(oa).turn});
		}
	}
	out.seconds = (Date.now() - t0) / 1000;
	return out;
}

module.exports = {run};

if (require.main === module) {
	main(a => run({pairs: a.pairs || 200, seed: a.seed === undefined ? 1 : a.seed, plant: a.plant}));
}
