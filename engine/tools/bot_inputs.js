#!/usr/bin/env node
'use strict';
// The bot's inputs compared with the training path's (Phase 8, Part A; checks 8.4a, 8.4c, 8.9b). Prints one JSON line.
//
//   node engine/tools/bot_inputs.js engine --games N --seed S [--rules open|closed] [--noise] [--teams generator|illusion]
//                                   [--plant hp|boosts|weather] [--max-positions N] [--differences N]
//       8.4c / 8.9b: engine games fed to the bot as Showdown sends them (compareEngineGames)
//   node engine/tools/bot_inputs.js server --log <the server's log.json> --game <the bot's saved game folder> [--side p1|p2]
//       8.4a: a server game replayed in the engine and compared decision by decision (compareServerGame)
// The last line of stdout is the report: {check, positions, identical, differences: [first ones], ...}.

const path = require('node:path');
const H = require('../src/harness/bot_inputs');

function args(argv) {
	const out = {_: []};
	for (let i = 0; i < argv.length; i++) {
		const a = argv[i];
		if (!a.startsWith('--')) { out._.push(a); continue; }
		const key = a.slice(2);
		const next = argv[i + 1];
		if (next === undefined || next.startsWith('--')) out[key] = true;
		else { out[key] = next; i++; }
	}
	return out;
}

function main() {
	const a = args(process.argv.slice(2));
	const mode = a._[0];
	const nDiff = a.differences ? Number(a.differences) : 20;
	let report;
	if (mode === 'engine') {
		const games = Number(a.games), seed = Number(a.seed);
		if (!Number.isInteger(games) || !Number.isInteger(seed)) throw new Error('engine: --games and --seed are required integers');
		const r = H.compareEngineGames({games, seed, rules: a.rules || 'open', noise: !!a.noise, teams: a.teams || 'generator',
			plant: a.plant || null, maxPositions: a['max-positions'] ? Number(a['max-positions']) : Infinity, maxDifferences: nDiff});
		report = {check: '8.4c', ...r, differences: r.differences.slice(0, nDiff)};
	} else if (mode === 'server') {
		if (!a.log || !a.game) throw new Error('server: --log and --game are required');
		const r = H.compareServerGame({log: path.resolve(a.log), record: path.resolve(a.game), side: a.side || null,
			maxDifferences: nDiff});
		report = {check: '8.4a', ...r};
	} else {
		throw new Error('usage: bot_inputs.js engine|server ...');
	}
	process.stdout.write(JSON.stringify(report) + '\n');
}

try {
	main();
} catch (e) {
	process.stdout.write(JSON.stringify({error: String(e && e.message || e)}) + '\n');
	process.exit(2);
}
