'use strict';
// Check 1.2f at its formal count: the list builder reads only the player's request.
//   (1) its module loads no simulator code: loaded on its own in a fresh Node process, no module under
//       pokemon-showdown (nor @smogon/calc) is in that process's module cache, and its source requires
//       neither and touches no battle object;
//   (2) given a deep-frozen copy of a request it returns the same list as for the original, and it leaves
//       the request unchanged, at `requests` requests taken from random-vs-random games (every kind:
//       team preview, turns, forced switches).
//
// run({requests = 500, seed}) -> {requests, identical, unchanged, byKind, loadedSimulatorModules,
//                                 sourceClean, examples, seed, seconds}
// CLI: node engine/src/harness/purity.js --requests 500 --seed 1

const fs = require('fs');
const path = require('path');
const {execFileSync} = require('child_process');
const {Game} = require('../game');
const {TeamSource} = require('../teams');
const {RandomBot} = require('../bots/random');
const {decide} = require('../decide');
const {legalActions} = require('../actions');
const {Rng} = require('../rng');
const {main} = require('./cli');

const ACTIONS = path.resolve(__dirname, '../actions.js');

function deepFreeze(o) {
	Object.freeze(o);
	for (const v of Object.values(o)) if (v && typeof v === 'object' && !Object.isFrozen(v)) deepFreeze(v);
	return o;
}

function kindOf(request) {
	if (request.teamPreview) return 'preview';
	if (request.forceSwitch) return 'forced';
	if (request.wait) return 'wait';
	return 'turn';
}

/** Modules loaded when actions.js is required on its own, in a fresh Node process that loads nothing else. */
function modulesLoadedByActions() {
	const code = `require(${JSON.stringify(ACTIONS)}); process.stdout.write(JSON.stringify(Object.keys(require.cache)))`;
	return JSON.parse(execFileSync(process.execPath, ['-e', code], {encoding: 'utf8'}));
}

function run({requests = 500, seed} = {}) {
	if (!(Number.isInteger(requests) && requests >= 1)) throw new Error(`purity: bad requests ${requests}`);
	if (!Number.isFinite(seed)) throw new Error('purity: a numeric seed is required');
	const t0 = Date.now();
	const loaded = modulesLoadedByActions();
	const simulator = loaded.filter(m => /node_modules[\\/](pokemon-showdown|@smogon)/.test(m));
	const src = fs.readFileSync(ACTIONS, 'utf8');
	const sourceClean = !/require\(['"](pokemon-showdown|@smogon)/.test(src) && !/\.battle\b|activeRequest/.test(src);
	const out = {requests: 0, identical: 0, unchanged: 0, byKind: {}, loadedModules: loaded.length,
		loadedSimulatorModules: simulator, sourceClean, examples: [], seed, seconds: 0};
	const rng = new Rng(seed);
	const teams = new TeamSource({seed: rng.u32()});
	let gameNo = 0;
	while (out.requests < requests) {
		const g = new Game({gameId: `purity-${gameNo++}`, seed: rng.u32(), teams: {p1: teams.next(), p2: teams.next()}});
		const bots = {p1: new RandomBot({seed: rng.u32()}), p2: new RandomBot({seed: rng.u32()})};
		while (!g.ended) {
			for (const side of g.waiting()) {
				// sample about one request in four, so requests come from many games and every stage
				if (out.requests < requests && rng.int(4) === 0) {
					const req = g.request(side);
					const before = JSON.stringify(req);
					const a = legalActions(req);
					const unchanged = JSON.stringify(req) === before;
					const b = legalActions(deepFreeze(JSON.parse(before)));
					const same = JSON.stringify(a) === JSON.stringify(b);
					const kind = kindOf(req);
					out.requests++;
					out.byKind[kind] = (out.byKind[kind] || 0) + 1;
					if (same) out.identical++;
					if (unchanged) out.unchanged++;
					if ((!same || !unchanged) && out.examples.length < 5) {
						out.examples.push({game: g.gameId, side, kind, same, unchanged});
					}
				}
				decide(g, side, bots[side]);
				if (g.ended) break;
			}
		}
	}
	out.games = gameNo;
	out.seconds = (Date.now() - t0) / 1000;
	return out;
}

module.exports = {run, deepFreeze, modulesLoadedByActions};

if (require.main === module) {
	main(a => run({requests: a.requests || 500, seed: a.seed === undefined ? 1 : a.seed}));
}
