'use strict';
// TEST ONLY. Check 4.20 [C11]: Phase 3's never-rule-out test (check 3.11, engine/src/harness/calc_narrow.js)
// repeated with teams from the finished Phase 4 generator (engine/src/teamgen, both parts: random and archetype)
// instead of Phase 3's provisional teams (engine/src/calc/teams3.js). Everything else is Phase 3's harness,
// unchanged: the same games loop, bots, watchers, observations and tallies (docs/verification/phase-4.md, reading
// 18). Phase 3's file is not edited (its formal run uses it); this wrapper swaps the team source by giving
// calc_narrow.js a Teams3 that draws from TeamGenerator before calc_narrow.js is first loaded.
//
//   node engine/src/harness/gen_narrow.js --games N --seed S [--refCheck false|true] [--progressPath P --check C
//        --runSeed R --progressEveryS 60] [--out file]
//   run({games, seed, refCheck = false, ...}) -> Phase 3's summary + {teams: the generator's stats, build, refCheck, verdict}
// refCheck (default false, 4.20's setting; user decision 2026-12-20, docs/decisions.md): Phase 3's reference
// cross-check (copies of the battle re-run through Showdown to check every narrowing step: 3.16a/c, 3.10b/3.16b, the
// bucket values) is off. The verdict below never reads those tallies and 3.11 proved them formally; with it off a
// game takes about 0.5 s instead of about 25 s, and every field the verdict reads is the same (gen_narrow.test.js).
// verdict (4.20): observations > 0, the true spread never ruled out (3.11a truthRuledOut = 0), every unusual
// spread's values inside the guaranteed range (3.11b unusual.notContained = 0) and no errors. Phase 3's other
// tallies (3.11c/f, 3.16a/c, probabilities) come with it as information (`phase3_passed`).

const path = require('node:path');

const NARROW = require.resolve('./calc_narrow');
if (require.cache[NARROW]) throw new Error('gen_narrow: calc_narrow.js is already loaded; the team source cannot be swapped');
const teams3 = require('../calc/teams3');
const {TeamGenerator} = require('../teamgen');

class GeneratorTeams {
	/** Phase 3's Teams3 interface ({seed}, next() -> team, stats) over the Phase 4 generator. */
	constructor({seed}) {
		this.gen = new TeamGenerator({seed});
		this.stats = this.gen.stats;
	}

	next() {
		return this.gen.next().team;
	}
}

const Phase3Teams = teams3.Teams3;
teams3.Teams3 = GeneratorTeams;
let narrow;
try {
	narrow = require('./calc_narrow');
} finally {
	teams3.Teams3 = Phase3Teams; // only calc_narrow.js sees the swap
}

function verdict(r) {
	return r.observations > 0 && r.truthRuledOut === 0 && r.unusual.notContained === 0 && r.errors === 0;
}

async function run({games, seed, progressPath = null, progressEveryS = 60, refCheck = false, check = '4.20'} = {}) {
	const r = await narrow.run({games, seed, calculator: 'verify', progressPath, progressEveryS, refCheck, check});
	const {FORMAT_ID, SHOWDOWN_COMMIT} = require('../config');
	// the calculator the run used (the add-on stays loaded in this process, so this is the one that answered)
	const build = require('../calc/binding').load({mode: 'verify'}).buildHash();
	return {...r, build, source: 'teamgen', frozen: {format_id: FORMAT_ID, showdown_commit: SHOWDOWN_COMMIT},
		refCheck: Boolean(refCheck), phase3_passed: r.passed, passed: verdict(r)};
}

module.exports = {run, verdict, GeneratorTeams};

if (require.main === module) {
	const fs = require('node:fs');
	const {parseArgs} = require('./cli');
	const a = parseArgs(process.argv.slice(2));
	if (a.refCheck !== undefined && !['true', 'false'].includes(String(a.refCheck))) {
		process.stderr.write(`gen_narrow: --refCheck must be true or false, not ${a.refCheck}\n`);
		process.exit(2);
	}
	run({games: a.games, seed: a.seed, progressPath: a.progressPath || null, progressEveryS: a.progressEveryS || 60,
		refCheck: String(a.refCheck) === 'true', check: a.check || '4.20'}).then(r => {
		const text = JSON.stringify(r);
		if (a.out) fs.writeFileSync(path.resolve(a.out), text + '\n');
		process.stdout.write(text + '\n');
		process.exit(r.passed ? 0 : 1);
	}, e => { process.stderr.write(`${e.stack || e.message}\n`); process.exit(2); });
}
