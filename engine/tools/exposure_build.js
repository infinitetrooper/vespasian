'use strict';
// Writes the training-exposure table (check 4.27 [C24]) with engine/src/exposure.js.
//
//   node engine/tools/exposure_build.js --from <counts.json> [--out <file>]
//       counts.json: {teams, exposure, seed?} (the summed batch counts of engine/src/harness/teamgen.js, as
//       `verify phase-4` keeps them for the 100,000 formal teams)
//   node engine/tools/exposure_build.js --seed S --teams N [--out <file>]
//       generates the stream itself: team i = teamFromSeed(derive(S, i)), the same teams as the batch job with that
//       seed, and counts their sheets
// Default out: data/exposure-table.json (+ .sha256). Prints one JSON line {file, sha256, teams, summary}.

const fs = require('node:fs');
const path = require('node:path');
const {toID} = require('pokemon-showdown');
const exposure = require('../src/exposure');
const {parseArgs} = require('../src/harness/cli');

function count(seed, teams) {
	const teamgen = require('../src/teamgen');
	const gen = new teamgen.TeamGenerator({seed});
	const ex = {species: {}, moves: {}, items: {}, abilities: {}};
	const inc = (o, k) => { o[k] = (o[k] || 0) + 1; };
	for (let i = 0; i < teams; i++) {
		for (const set of gen.next().team) {
			inc(ex.species, toID(set.species));
			inc(ex.items, toID(set.item));
			inc(ex.abilities, toID(set.ability));
			for (const mv of set.moves) inc(ex.moves, toID(mv));
		}
	}
	return ex;
}

function main(argv) {
	const a = parseArgs(argv);
	let teams, counts, seed = null, source;
	if (a.from) {
		const j = JSON.parse(fs.readFileSync(a.from, 'utf8'));
		({teams, exposure: counts} = j);
		seed = j.seed ?? null;
		source = `batch counts (${path.basename(a.from)})`;
	} else {
		if (!Number.isInteger(a.seed) || !Number.isInteger(a.teams)) throw new Error('usage: exposure_build.js --from <counts.json> | --seed S --teams N [--out file]');
		teams = a.teams;
		seed = a.seed;
		counts = count(seed, teams);
		source = 'generator stream (exposure_build.js)';
	}
	const table = exposure.build({teams, exposure: counts, seed, source});
	const w = exposure.write(table, a.out ? path.resolve(a.out) : exposure.TABLE_FILE);
	process.stdout.write(JSON.stringify({...w, teams, summary: exposure.summary(table)}) + '\n');
}

if (require.main === module) {
	try {
		main(process.argv.slice(2));
	} catch (e) {
		process.stderr.write(`${e.stack || e.message}\n`);
		process.exit(1);
	}
}

module.exports = {count, main};
