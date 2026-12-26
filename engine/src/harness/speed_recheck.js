'use strict';
// TEST ONLY. One part of the speed re-check's old-against-new checks (vespasian/verify/phase3_focused.py runs the parts,
// vespasian/calc/focused.py judges them). Every call the part makes goes to the new add-on and to the old one
// (speed_shadow.js) and must give the same answer.
//
//   node engine/src/harness/speed_recheck.js --old <old add-on> --part legal
//       the legal set (speed_legal.js)
//   ... --part situations --topic T --n N --seed S [--plant ID]      speed_situations.js; --plant: the control
//   ... --part damage|speed --n N --seed S --guesses G               Phase 3's own random generator (differential.js, checks
//       3.14a, 3.4c); it also compares the new calculator with Showdown, and that result comes along as `showdown`
//   ... --same-build 1   the two add-ons must be one build (a Showdown update), not two
// Prints one JSON line. Exit 0 also when answers differ: the caller judges the numbers.

const {main} = require('./cli');

main(args => {
	for (const k of ['old', 'part']) if (typeof args[k] !== 'string') throw new Error(`--${k} is needed`);
	const out = {part: args.part, seed: args.seed === undefined ? null : args.seed, platform: `${process.platform}-${process.arch}`};
	if (args.part === 'legal') return {...out, legal: require('./speed_legal').canonicalSet()};
	if (!Number.isInteger(args.seed) || !Number.isInteger(args.n) || args.n < 1) throw new Error('--seed and --n are needed');
	const plant = args.plant === undefined ? null : args.plant;
	const shadow = require('./speed_shadow');
	const st = shadow.install({oldAddon: args.old, plant, sameBuild: !!args['same-build']});
	const t0 = process.hrtime.bigint();
	if (args.part === 'situations') {
		out.topic = args.topic;
		out.counts = require('./speed_situations').run({topic: args.topic, seed: args.seed, n: args.n, planted: plant !== null});
	} else if (args.part === 'damage' || args.part === 'speed') {
		const calculator = require('../calc/binding').load({mode: 'verify'});
		const r = require('../calc/gen/differential').run({n: args.n, seed: args.seed, mode: args.part, calculator, allGuesses: args.guesses || 0});
		out.showdown = Object.fromEntries(Object.entries(r).filter(([, v]) => v === null || typeof v !== 'object'));
	} else throw new Error(`unknown part ${args.part}`);
	return {...out, n: args.n, seconds: Number((process.hrtime.bigint() - t0) / 1000000000n), ...shadow.report(st)};
});
