'use strict';
// Real positions for the encoder's tests (Phase 2): random-vs-random games with Phase 1's team source and
// random bot; one JSON line per decision of either side (forced ones included):
//   {g, side, rq, kind, obs, opts, actions, chosen, forced, opp}
//   obs = engine/src/obs.js's observation of that side; opts = engine/src/opts.js's structured options;
//   actions = the legal list the accepted choice was made from (after any refusal [C1]); chosen = the
//   accepted choice; forced = one option only; opp = the opponent's decision in the same round
//   {obs, opts, actions, request, chosen} or null (the opponent owed no choice that round).
//
//   node engine/tools/sample_positions.js --seed S --games N

const {Game} = require('../src/game');
const {TeamSource} = require('../src/teams');
const {RandomBot} = require('../src/bots/random');
const {Observer} = require('../src/obs');
const {structuredOptions} = require('../src/opts');
const {Rng} = require('../src/rng');
const {parseArgs} = require('../src/harness/cli');

const MAX_TRIES = 64;

function* positions({seed, games}) {
	const rng = new Rng(seed);
	const src = new TeamSource({seed: rng.u32()});
	for (let k = 0; k < games; k++) {
		const gid = `sp${seed}.${k}`;
		const g = new Game({gameId: gid, seed: rng.u32(), teams: {p1: src.next(), p2: src.next()}});
		const bots = {p1: new RandomBot({seed: rng.u32()}), p2: new RandomBot({seed: rng.u32()})};
		const obs = {p1: new Observer('p1'), p2: new Observer('p2')};
		const from = {p1: 0, p2: 0};
		const rows = [];
		while (!g.ended) {
			for (const side of g.waiting()) {
				const rq = g.roundOf(side);
				const lines = g.viewLines(side, from[side]);
				from[side] += lines.length;
				obs[side].update(lines);
				let row = null;
				for (let tries = 0; tries < MAX_TRIES; tries++) {
					const {request, legal} = g.requestAndLegal(side);
					if (!legal.actions.length) throw new Error(`${gid} ${side}: empty legal list`);
					const choice = bots[side].decide({request, view: null, legal, exclude: []}).choice;
					const accepted = g.choose(side, choice).ok;
					if (accepted) {
						row = {g: gid, side, rq, kind: legal.kind, obs: obs[side].observe(request),
							opts: structuredOptions(legal, request), actions: legal.actions.map(a => a.choice),
							chosen: choice, forced: legal.actions.length === 1, request};
						break;
					}
					// a refusal: the request may carry new information; the observer has nothing new to read
				}
				if (!row) throw new Error(`${gid} ${side}: no accepted choice in ${MAX_TRIES} tries`);
				rows.push(row);
			}
		}
		const byRound = new Map();
		for (const r of rows) byRound.set(`${r.rq}:${r.side}`, r);
		for (const r of rows) {
			const o = byRound.get(`${r.rq}:${r.side === 'p1' ? 'p2' : 'p1'}`);
			const out = {g: r.g, side: r.side, rq: r.rq, kind: r.kind, obs: r.obs, opts: r.opts, actions: r.actions,
				chosen: r.chosen, forced: r.forced,
				opp: o ? {obs: o.obs, opts: o.opts, actions: o.actions, request: o.request, chosen: o.chosen} : null};
			yield out;
		}
	}
}

module.exports = {positions};

if (require.main === module) {
	const a = parseArgs(process.argv.slice(2));
	const seed = a.seed === undefined ? 1 : Number(a.seed);
	const games = a.games === undefined ? 1 : Number(a.games);
	const out = [];
	for (const row of positions({seed, games})) out.push(JSON.stringify(row));
	process.stdout.write(out.length ? `${out.join('\n')}\n` : '');
}
