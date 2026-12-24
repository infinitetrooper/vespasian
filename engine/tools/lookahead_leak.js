'use strict';
// The look-ahead's leak checks (engine/src/harness/lookahead_leak.js; docs/think-ahead-plan.md, LA2). One JSON line.
//   node engine/tools/lookahead_leak.js --check producers|twins|shadow|restores|plants|run-twins|run-inplace|run-plants|leaves
//        [--decisions N] [--games N] [--seed S] [--plant NAME] [--rules open|closed]
// The run- checks compare the complete result of the look-ahead engine (LA3) with a fake model, depths 1 to 3.
// `plants` runs producers and twins with every planted leak (each must be reported). Needs VESPASIAN_CALC_VERIFY=1 only
// where the calculator build is not the approved one. Exit code 1 when a check does not hold.

const {main} = require('../src/harness/cli');
const leak = require('../src/harness/lookahead_leak');

async function run(a) {
	const o = {seed: a.seed === undefined ? 1 : a.seed, ...(a.decisions ? {decisions: a.decisions} : {})};
	let r, ok;
	if (a.check === 'producers') {
		r = leak.producers({...o, plant: a.plant || null});
		ok = !r.different && !r.scrambledDifferent && !r.touched && !r.battleJson && !r.narrowingErrors;
	} else if (a.check === 'twins') {
		r = await leak.twins({...o, plant: a.plant || null, rules: a.rules || 'open'});
		ok = !r.different && !r.revealedLeaks;
	} else if (a.check === 'shadow') {
		r = leak.shadow(o);
		ok = r.share >= leak.MARKS.shadowEqual;
	} else if (a.check === 'restores') {
		r = leak.restores({seed: o.seed, ...(a.games ? {games: a.games} : {})});
		ok = !r.different && !r.snapshotChanged;
	} else if (a.check === 'plants') {
		r = {};
		ok = true;
		const n = a.decisions || 400;
		for (const plant of Object.keys(leak.PLANTS)) {
			const p = leak.producers({decisions: n, seed: o.seed, plant, scramble: true, untouched: 0});
			const t = await leak.twins({decisions: n, seed: o.seed, plant, compare: [{name: 'root', of: x => x}]});
			r[plant] = {producers: p.different, scrambled: p.scrambledDifferent, scrambledBy: p.scrambledBy, of: p.decisions, twins: t.different,
				twinsOf: t.decisions, twinsKind: t.differentKind};
			if (!p.different || !(t.different || p.scrambledDifferent)) ok = false;
		}
	} else if (a.check === 'run-twins') {
		const run = leak.runCompare();
		r = {...await leak.twins({...o, compare: [run]}), runs: run.stats};
		ok = !r.different;
	} else if (a.check === 'run-inplace') {
		const run = leak.runCompare();
		r = {...await leak.inPlace({...o, compare: [run]}), runs: run.stats};
		ok = !r.different && !r.touched;
	} else if (a.check === 'run-plants') { // what the engine reads: the remaining spreads, the opponent-seat observer, the seed
		r = {};
		ok = true;
		for (const plant of ['trueBucket', 'shadowTruth', 'prng']) {
			const compare = () => [leak.runCompare({plantSeed: plant === 'prng'})];
			const t = await leak.twins({decisions: 120, ...o, plant, compare: compare()});
			const p = plant === 'shadowTruth' ? null : await leak.inPlace({decisions: 60, ...o, plant, compare: compare()}); // (in the lines, not the battle)
			r[plant] = {twins: t.different, twinsOf: t.decisions, twinsKind: t.differentKind, inPlace: p && p.different, inPlaceOf: p && p.decisions};
			if (!t.different || (p && !p.different)) ok = false;
		}
	} else if (a.check === 'leaves') {
		r = leak.leaves(o);
		ok = !r.different;
	} else throw new Error('--check producers|twins|shadow|restores|plants|run-twins|run-inplace|run-plants|leaves');
	if (!ok) process.exitCode = 1;
	return {check: a.check, ok, ...r};
}

if (require.main === module) main(run);
module.exports = {run};
