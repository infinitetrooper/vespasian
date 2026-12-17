'use strict';
// Phase 6 (league games; docs/verification/phase-6.md reading 7): the team generator's team for each explicit team
// seed, packed for a match-mode game spec. A league schedule names its teams by team seeds (teamFromSeed, Phase 4;
// check 4.6 proves a seed always gives the same team), and vespasian/league/play.py asks this helper for them.
//
//   node engine/src/harness/teamseeds.js --seeds 2147483653,2147483725 [--pool full | top25 | a,b,c]
//     -> one JSON line {teams: {"<seed>": packed team}, sources: {"<seed>": 'random' | 'archetype'}, pool, frozen}
//
// Each distinct seed is built once; the order of the seeds does not matter (each team is a pure function of its seed).

const {Teams} = require('pokemon-showdown');
const {FORMAT_ID, SHOWDOWN_COMMIT} = require('../config');
const {main} = require('./cli');
const {loadTable} = require('../spreads');
const teamgen = require('../teamgen');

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

main(args => {
	const pool = poolList(args.pool);
	const teams = {};
	const sources = {};
	for (const seed of seedsOf(args.seeds)) {
		const t = teamgen.teamFromSeed(seed, {pool});
		teams[String(seed)] = Teams.pack(t.team);
		sources[String(seed)] = t.source;
	}
	return {teams, sources, pool: pool || 'full', frozen: {format_id: FORMAT_ID, showdown_commit: SHOWDOWN_COMMIT}};
});
