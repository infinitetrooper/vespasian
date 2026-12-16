'use strict';
// The differential run of check 3.14 from the command line, split over worker processes (engine/src/calc/gen/
// differential.js run(); the same situations whatever the number of workers: situation i is always built from
// (seed, i)).
//
// usage: node engine/tools/calc_differential.js --n N --seed S [--plain | --ported] [--workers 8] [--check 3.14a]
//          [--progress runs/phase-3/progress.jsonl] [--every 60] [--out runs/phase-3/dev/x.json]
//   Each worker runs a contiguous share of the indices 0..N-1 and appends progress lines (time, check, done,
//   target, mismatches, errors) to the progress file at least every --every seconds. The merged summary (every
//   count summed, perHandler summed, examples kept up to 50) is printed and written to --out.
//   A worker that fails is reported as errors (the run fails); its share is never dropped silently.
//   --ported (development runs of the handler units, U5 on): differential.js's `ported` draw (only rows the
//   calculator already handles, plus weather, terrain, rooms and side conditions as usual).

const fs = require('node:fs');
const path = require('node:path');
const {fork} = require('node:child_process');

function args(argv) {
	const o = {workers: 8, plain: false, ported: false, every: 60, check: '3.14a', progress: null, out: null};
	for (let i = 0; i < argv.length; i++) {
		const a = argv[i];
		if (a === '--plain') o.plain = true;
		else if (a === '--ported') o.ported = true;
		else if (a === '--n') o.n = Number(argv[++i]);
		else if (a === '--seed') o.seed = Number(argv[++i]);
		else if (a === '--workers') o.workers = Number(argv[++i]);
		else if (a === '--every') o.every = Number(argv[++i]);
		else if (a === '--check') o.check = argv[++i];
		else if (a === '--progress') o.progress = argv[++i];
		else if (a === '--out') o.out = argv[++i];
		else if (a === '--worker') o.worker = JSON.parse(argv[++i]);
		else throw new Error(`unknown argument ${a}`);
	}
	return o;
}

function merge(parts, o) {
	const out = {compared: 0, mismatches: 0, uncounted: 0, errors: 0, notComputed: 0, notComputedCauses: {}, perHandler: {},
		perHandlerComputed: {}, dimensions: {}, redrawReasons: {}, otherRandom: 0, redraws: 0, examples: [], situations: 0, threePlus: 0};
	for (const p of parts) {
		for (const k of ['compared', 'mismatches', 'uncounted', 'errors', 'notComputed', 'otherRandom', 'redraws']) out[k] += p[k] || 0;
		for (const f of ['notComputedCauses', 'perHandler', 'perHandlerComputed', 'dimensions', 'redrawReasons']) {
			for (const [k, v] of Object.entries(p[f] || {})) out[f][k] = (out[f][k] || 0) + v;
		}
		out.threePlus += Math.round(p.threePlusShare * p.n);
		out.situations += p.n;
		for (const e of p.examples) if (out.examples.length < 50 && e.type !== 'notComputed') out.examples.push(e);
	}
	out.threePlusShare = out.situations ? out.threePlus / out.situations : 0;
	out.passed = out.compared > 0 && out.mismatches === 0 && out.uncounted === 0 && out.errors === 0;
	out.path = 'production';
	out.n = o.n;
	out.seed = o.seed;
	out.plain = o.plain;
	out.ported = o.ported;
	return out;
}

function main() {
	const o = args(process.argv.slice(2));
	if (o.worker) {
		const {run} = require('../src/calc/gen/differential');
		const w = o.worker;
		const r = run({n: w.n, seed: w.seed, start: w.start, plain: w.plain, ported: w.ported, progressPath: w.progress, progressEveryS: w.every,
			check: w.check});
		fs.writeFileSync(w.out, JSON.stringify(r));
		return;
	}
	if (!(o.n > 0) || !Number.isInteger(o.seed)) throw new Error('--n and --seed are required');
	if (o.plain && o.ported) throw new Error('--plain and --ported are exclusive');
	const out = o.out || path.resolve(__dirname, '..', '..', 'runs/phase-3/dev', `differential-${o.seed}.json`);
	fs.mkdirSync(path.dirname(out), {recursive: true});
	const per = Math.ceil(o.n / o.workers);
	const jobs = [];
	for (let w = 0, start = 0; start < o.n; w++, start += per) {
		const n = Math.min(per, o.n - start);
		const partOut = `${out}.part${w}`;
		jobs.push(new Promise(resolve => {
			const child = fork(__filename, ['--worker', JSON.stringify({n, seed: o.seed, start, plain: o.plain, ported: o.ported,
				progress: o.progress, every: o.every, check: o.check, out: partOut})], {stdio: 'inherit'});
			child.on('exit', code => {
				if (code === 0 && fs.existsSync(partOut)) {
					const r = JSON.parse(fs.readFileSync(partOut, 'utf8'));
					fs.unlinkSync(partOut);
					resolve(r);
				} else {
					resolve({n, compared: 0, mismatches: 0, uncounted: 0, errors: n, notComputed: 0, otherRandom: 0,
						notComputedCauses: {}, perHandler: {}, perHandlerComputed: {}, dimensions: {}, threePlusShare: 0,
						examples: [{type: 'error', message: `worker ${w} (indices ${start}..${start + n - 1}) exited with ${code}`}]});
				}
			});
		}));
	}
	Promise.all(jobs).then(parts => {
		const m = merge(parts, o);
		fs.writeFileSync(out, JSON.stringify(m, null, 1));
		const {examples, perHandler, perHandlerComputed, dimensions, notComputedCauses, redrawReasons, ...head} = m;
		process.stdout.write(`${JSON.stringify(head)}\n`);
		process.exitCode = m.passed ? 0 : 1;
	});
}

main();
