'use strict';
// The look-ahead's leak checks (engine/src/harness/lookahead_leak.js; docs/think-ahead-plan.md, LA2). One JSON line.
//   node engine/tools/lookahead_leak.js --check producers|twins|shadow|restores|plants|run-twins|run-inplace|run-plants|leaves
//        |closed-twins|closed-plants|closed-worlds|closed-leaves|worker-twins  [--decisions N] [--games N] [--seed S] [--plant NAME] [--rules open|closed]
//        [--holds ability id] (producers and the twins: one team of every game holds it)
//        [--teams pack|legal] (closed-worlds; default both)  [--kinds item,sheet,...] (closed-twins)
// worker-twins: twin games in a real worker, `--decisions` is then the number of pairs (harness/lookahead_worker.js).
// The run- checks compare the complete result of the look-ahead engine (LA3) with a fake model, depths 1 to 3.
// closed-plants (all of them, or --plant NAME,NAME; about two minutes each): the closed twins and the change in place must each report every plant. run-inplace takes --rules too.
// `plants` runs producers and twins with every planted leak (each must be reported). Needs VESPASIAN_CALC_VERIFY=1 only
// where the calculator build is not the approved one. Exit code 1 when a check does not hold.

const {main} = require('../src/harness/cli');
const leak = require('../src/harness/lookahead_leak');

async function run(a) {
	const o = {seed: a.seed === undefined ? 1 : a.seed, ...(a.decisions ? {decisions: a.decisions} : {}), ...(a.holds ? {holds: a.holds} : {})};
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
		const rules = a.rules || 'open', run = leak.runCompare({rules});
		r = {...await leak.inPlace({...o, rules, compare: [{name: 'root', of: x => x}, run]}), runs: run.stats};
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
	} else if (a.check === 'closed-twins') { // LA2.6: the root text and the complete result, sheets hidden and guessed
		const run = leak.runCompare({rules: 'closed'});
		r = {...await leak.twins({...o, rules: 'closed', plant: a.plant || null, kinds: a.kinds ? a.kinds.split(',') : null, compare: [{name: 'root', of: x => x}, run]}), runs: run.stats};
		ok = !r.different && !r.revealedLeaks;
	} else if (a.check === 'closed-plants') {
		r = {};
		ok = true;
		for (const plant of a.plant ? a.plant.split(',') : Object.keys(leak.CLOSED_PLANTS)) {
			const run = leak.runCompare({rules: 'closed', plantSeed: plant === 'prng'});
			const t = await leak.twins({decisions: 150, ...o, rules: 'closed', plant, compare: [{name: 'root', of: x => x}, run]});
			const p = await leak.inPlace({decisions: 60, ...o, rules: 'closed', plant, compare: [{name: 'root', of: x => x}, run]});
			r[plant] = {twins: t.different, by: t.differentBy, of: t.decisions, kinds: t.differentKind, hiddenCheck: t.revealedLeaks,
				inPlace: p.differentBy, inPlaceOf: p.decisions};
			for (const x of [t, p]) if (!x.differentBy.root || !x.differentBy.run) ok = false; // (each of the two checks, in the text and in the run)
		}
	} else if (a.check === 'worker-twins') {
		r = await require('../src/harness/lookahead_worker').twins({seed: o.seed, pairs: a.decisions || 40, rules: a.rules || 'closed', plant: a.plant || null});
		ok = !r.different && !r.crashed && r.looked > 0;
	} else if (a.check === 'closed-worlds') {
		r = await require('../src/harness/lookahead_closed').worlds({...o, teams: a.teams || null});
		ok = !r.different && !r.crashes.length && !r.illegalSets;
	} else if (a.check === 'closed-leaves') {
		r = await require('../src/harness/lookahead_closed').leaves(o);
		ok = !r.different;
	} else if (a.check === 'leaves') {
		r = leak.leaves(o);
		ok = !r.different;
	} else throw new Error('--check producers|twins|shadow|restores|plants|run-twins|run-inplace|run-plants|leaves|closed-twins|closed-plants|closed-worlds|closed-leaves|worker-twins');
	if (!ok) process.exitCode = 1;
	return {check: a.check, ok, ...r};
}

if (require.main === module) main(run);
module.exports = {run};
