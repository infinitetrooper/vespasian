'use strict';
// Checks LA1.1 and LA1.3 of the look-ahead's world builder (engine/src/harness/lookahead_fidelity.js).
//   node engine/tools/lookahead_fidelity.js --games 500 --seed 1 [--workers 2] [--source random|maxdamage|mixed] [--first N]
//        [--state] [--turns 3] [--forward 3] [--rare] [--holds ability id] [--maxExamples 2] [--out file.json] [--noFaithful] [--noView]
//        --turns: LA1.3 worlds are played on this many real turns; --forward: sampled worlds are played on with random choices
// Prints a JSON summary; exit 1 when a mark is missed: 0 differences (LA1.1), unsupported at most 5% of all turn
// decisions, games with an Illusion user included (their share alone can miss it), LA1.3 at least 97%.

const fs = require('node:fs');
const {fork} = require('node:child_process');
const {parseArgs} = require('../src/harness/cli');
const {run, merge} = require('../src/harness/lookahead_fidelity');

function options(a) {
	return {games: a.games || 10, seed: a.seed || 1, first: a.first || 0, source: a.source || null, state: !!a.state, turns: a.turns || 1, forward: a.forward || 0, rare: !!a.rare, holds: a.holds || null,
		maxExamples: a.maxExamples || 2, faithful: !a.noFaithful, view: !a.noView, only: a.only === undefined ? null : a.only};
}

async function main() {
	const args = parseArgs(process.argv.slice(2));
	const o = options(args);
	const workers = args.workers || 1;
	let out;
	if (workers === 1) out = run(o);
	else {
		const share = Math.ceil(o.games / workers);
		out = merge(await Promise.all([...Array(workers).keys()].map(i => new Promise((resolve, reject) => {
			const child = fork(__filename, ['--child'], {env: {...process.env}});
			let got = null;
			child.on('message', m => { got = m; });
			child.on('exit', code => (got ? resolve(got) : reject(new Error(`worker ${i} ended with code ${code}`))));
			child.send({...o, first: o.first + i * share, games: Math.min(share, o.games - i * share)});
		}))));
	}
	out.marks = {view: out.view.different === 0 && out.legal.different === 0 && out.crashes.length === 0 && out.support.outside === 0,
		unsupported: out.unsupported.shareWithIllusion <= 0.05, // of every turn decision, Illusion games among them
		unsupportedLeavingOutIllusion: out.unsupported.share <= 0.05, faithful: out.faithful.share === null || out.faithful.share >= 0.97};
	const text = JSON.stringify(out, null, 1);
	if (args.out) fs.writeFileSync(args.out, text);
	else process.stdout.write(`${text}\n`);
	process.exitCode = Object.values(out.marks).every(Boolean) ? 0 : 1;
}

if (process.argv.includes('--child')) {
	process.on('message', o => {
		const out = run(o);
		process.send(out, () => process.exit(0));
	});
} else {
	main().catch(e => {
		process.stderr.write(`${e.stack}\n`);
		process.exitCode = 1;
	});
}
