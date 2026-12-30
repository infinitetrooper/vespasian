'use strict';
// Phase 6 (league games; docs/verification/phase-6.md reading 7): the team generator's team for each explicit team
// seed, packed for a match-mode game spec. A league schedule names its teams by team seeds (teamFromSeed, Phase 4;
// check 4.6 proves a seed always gives the same team), and vespasian/league/play.py asks this helper for them.
//
//   node engine/src/harness/teamseeds.js --seeds 2147483653,2147483725 [--pool full | top25 | a,b,c]
//     -> one JSON line {teams: {"<seed>": packed team}, sources: {"<seed>": 'random' | 'archetype'}, pool, frozen}
//
// With --source the teams come from V2's team pack (docs/v2-plan.md 2.4; engine/src/teamgen/pack.js), not with --pool:
//
//   node engine/src/harness/teamseeds.js --seeds ... --source pack:data/packs/md-v2/pack.json.gz [--settings FILE]
//     -> {teams, sources: {"<seed>": 'top' | 'mutant' | 'legal'}, meta: {"<seed>": {section, split, tier, packId}},
//         pool: the source as given, source: the files and shares used, draws: the summed redraw counts, frozen}
//     --settings: a model settings file (models/<name>.json), for the shares, the odds file and the sha256 of both
//     files; without it the shares are pack.js's and the odds are buckets.json.gz beside the pack.
//     --added: a JSON list of folders with teams that were added to the run (vespasian/league/teampool.py).
//
//   node engine/src/harness/teamseeds.js --serve [--pool ... | --source ... [--settings FILE]]
//     stays: each line {seeds: [...], added: [folders]} on stdin is answered with the JSON line that --seeds and --added
//     would give; it ends with stdin. The trainer's teams come this way (vespasian/league/play.py, TeamMaker).
//
// Each distinct seed is built once; the order of the seeds does not matter (each team is a pure function of its seed).

const readline = require('node:readline');
const {Teams} = require('pokemon-showdown');
const {FORMAT_ID, SHOWDOWN_COMMIT} = require('../config');
const {main} = require('./cli');
const {loadTable} = require('../spreads');
const teamgen = require('../teamgen');
const packs = require('../teamgen/pack');

function poolList(spec) {
	if (!spec || spec === true || spec === 'full') return null;
	if (spec === 'top25') return loadTable().pool.slice(0, 25);
	return String(spec).split(',').map(s => s.trim()).filter(Boolean);
}

function seedsOf(spec) {
	if (spec === undefined || spec === true) throw new Error('--seeds is required');
	const out = String(spec).split(',').filter(Boolean).map(Number);
	for (const s of out) {
		if (!Number.isInteger(s) || s < 0 || s > 0xffffffff) throw new Error(`team seed must be a 32-bit unsigned integer, got ${s}`);
	}
	return [...new Set(out)];
}

function fromPack(args) {
	if (args.pool !== undefined) throw new Error('--source and --pool cannot be used together');
	if (args.source === true || args.settings === true) throw new Error('--source and --settings each need a value');
	const source = packs.sourceFrom(args.source, args.settings);
	return (seeds, added) => {
		packs.addTeams(source, added);
		const out = {teams: {}, sources: {}, meta: {}, pool: args.source, source: source.info,
			draws: {teams: 0, spreadRedraws: 0, teamRedraws: 0, reasons: {}}, frozen};
		for (const seed of seeds) {
			const t = teamgen.teamFromSeed(seed, {source});
			out.teams[String(seed)] = Teams.pack(t.team);
			out.sources[String(seed)] = t.source;
			out.meta[String(seed)] = packs.metaOf(t);
			for (const k of ['teams', 'spreadRedraws', 'teamRedraws']) out.draws[k] += t.draws[k];
			for (const [k, n] of Object.entries(t.draws.reasons)) out.draws.reasons[k] = (out.draws.reasons[k] || 0) + n;
		}
		return out;
	};
}

function fromPool(args) {
	if (args.settings !== undefined || args.added !== undefined) throw new Error('--settings and --added only say how to draw from a --source');
	const pool = poolList(args.pool);
	return seeds => {
		const teams = {};
		const sources = {};
		for (const seed of seeds) {
			const t = teamgen.teamFromSeed(seed, {pool});
			teams[String(seed)] = Teams.pack(t.team);
			sources[String(seed)] = t.source;
		}
		return {teams, sources, pool: pool || 'full', frozen};
	};
}

const frozen = {format_id: FORMAT_ID, showdown_commit: SHOWDOWN_COMMIT};
const maker = args => (args.source !== undefined ? fromPack : fromPool)(args);

/** Answers each line of stdin until it ends. */
async function serve(args) {
	if (args.seeds !== undefined || args.added !== undefined) throw new Error('--serve is asked for --seeds and --added line by line');
	const make = maker(args);
	try {
		for await (const line of readline.createInterface({input: process.stdin})) {
			const {seeds, added = []} = JSON.parse(line);
			process.stdout.write(`${JSON.stringify(make(seedsOf(seeds.join()), added))}\n`);
		}
	} finally {
		process.stdin.destroy();             // after a failure too: an open stdin would keep the process, and whoever asked waiting
	}
	return {served: true};
}

main(args => (args.serve ? serve(args) : maker(args)(seedsOf(args.seeds), args.added === undefined ? [] : JSON.parse(args.added))));
