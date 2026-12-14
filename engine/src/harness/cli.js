'use strict';
// Shared command-line handling for the harnesses: `--name value` pairs (numbers converted), a bare
// `--flag` reads as true. Each harness prints exactly one JSON summary line on stdout.

function parseArgs(argv) {
	const out = {};
	for (let i = 0; i < argv.length; i++) {
		const a = argv[i];
		if (!a.startsWith('--')) throw new Error(`unexpected argument ${a}`);
		const key = a.slice(2);
		const next = argv[i + 1];
		if (next === undefined || next.startsWith('--')) {
			out[key] = true;
		} else {
			out[key] = /^-?\d+(\.\d+)?$/.test(next) ? Number(next) : next;
			i++;
		}
	}
	return out;
}

/** Runs `fn(args)` (sync or async) and prints its result as one JSON line; exit code 1 on an error. */
function main(fn) {
	let args;
	try {
		args = parseArgs(process.argv.slice(2));
	} catch (e) {
		process.stderr.write(`${e.message}\n`);
		process.exitCode = 2;
		return;
	}
	Promise.resolve()
		.then(() => fn(args))
		.then(r => process.stdout.write(`${JSON.stringify(r)}\n`))
		.catch(e => {
			process.stderr.write(`${e && e.stack || e}\n`);
			process.exitCode = 1;
		});
}

module.exports = {parseArgs, main};
