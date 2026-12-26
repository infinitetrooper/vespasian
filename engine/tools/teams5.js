'use strict';
// Phase 5 team stream (checks 5.5's reduced pool, 5.9's hold-out and 5.10's full pool; docs/verification/phase-5.md,
// reading 4 "Teams"). One long-lived process per run; Python (vespasian/teams5.py TeamStream) reads its lines.
//
//   node engine/tools/teams5.js stream --seed S [--pool a,b,c] [--require-any x,y] [--count N]
//   node engine/tools/teams5.js stream --seed S --source pack:<path> [--settings FILE] [--split train | heldout] ...
//
// Writes one JSON line per team: {i, seed, packed, species: [6 pool entries], source}, where team i is exactly the
// i-th team of the Phase 4 generator's stream new TeamGenerator({seed: S, pool}) (engine/src/teamgen): no set is ever
// changed here. --pool is the reduced-pool list (frozen pool entry names, comma-separated); without it the full
// 100-entry pool (the 70/30 generator of 5.10). --require-any keeps only the teams holding at least one listed entry
// (5.9's hold-out evaluation teams); the teams it skips are counted, never changed, and the count is written to stderr
// when the process ends. `seed` in a line is the team's own seed (teamgen derive(S, i)).
//
// --source draws from V2's team pack (engine/src/teamgen/pack.js) in place of the generator; --settings is a model
// settings file with the shares and the odds file. All teams of a stream are from one split of the pack, train unless
// --split says otherwise, so a training stream never holds a held-out team. Such a line has one more key, meta:
// {section, split, tier, packId}. --pool cannot be given with it; --require-any takes names of any legal form.
//
// With --count N it writes N teams and exits. Without it, it writes one team for every line read on stdin (any line,
// for example "more"), so Python asks for teams as it needs them; it exits when stdin closes.

const readline = require('node:readline');
const {Teams} = require('pokemon-showdown');
const {TeamGenerator} = require('../src/teamgen');
const {metaOf, sourceFrom} = require('../src/teamgen/pack');

function parse(argv) {
	const [cmd, ...rest] = argv;
	const o = {cmd, seed: null, pool: null, requireAny: null, count: null, source: null, settings: null, split: null};
	for (let k = 0; k < rest.length; k++) {
		const a = rest[k];
		const v = rest[k + 1];
		if (a === '--seed') { o.seed = Number(v); k++; }
		else if (a === '--pool') { o.pool = v.split(',').map(s => s.trim()).filter(Boolean); k++; }
		else if (a === '--require-any') { o.requireAny = v.split(',').map(s => s.trim()).filter(Boolean); k++; }
		else if (a === '--count') { o.count = Number(v); k++; }
		else if (['--source', '--settings', '--split'].includes(a) && v !== undefined) { o[a.slice(2)] = v; k++; }
		else throw new Error(`unknown argument ${a}`);
	}
	if (o.cmd !== 'stream') throw new Error('usage: node engine/tools/teams5.js stream --seed S [--pool a,b] [--require-any x,y] [--count N] ' +
		'[--source pack:<path> [--settings FILE] [--split train|heldout]]');
	if (!Number.isInteger(o.seed) || o.seed < 0) throw new Error(`--seed must be a non-negative integer, got ${o.seed}`);
	if (o.count !== null && !(Number.isInteger(o.count) && o.count >= 0)) throw new Error(`--count must be a whole number, got ${o.count}`);
	if (!o.source && o.settings) throw new Error('--settings only says how to draw from a --source');
	return o;
}

class Stream {
	constructor({seed, pool, requireAny, source, settings, split}) {
		this.gen = new TeamGenerator({seed, pool: pool || null, source: source ? sourceFrom(source, settings) : null, split});
		this.requireAny = requireAny ? new Set(requireAny) : null;
		if (this.requireAny) {
			const inPool = new Set(this.gen.pool);
			for (const s of this.requireAny) if (!inPool.has(s)) throw new Error(`--require-any ${s} is not in the stream's pool`);
		}
		this.skipped = 0;
		this.written = 0;
	}

	/** The next team of the generator's stream that passes the filter, as the line's object. */
	next() {
		for (let tries = 0; tries < 100000; tries++) {
			const i = this.gen.i;
			const t = this.gen.next();
			const species = t.mons.map(m => m.pool);
			if (this.requireAny && !species.some(s => this.requireAny.has(s))) {
				this.skipped++;
				continue;
			}
			this.written++;
			return {i, seed: t.seed, packed: Teams.pack(t.team), species, source: t.source,
				...(t.packId ? {meta: metaOf(t)} : {})};
		}
		throw new Error('teams5: 100,000 teams in a row without a listed species (--require-any)');
	}
}

function main(argv) {
	const o = parse(argv);
	const s = new Stream(o);
	const out = obj => process.stdout.write(JSON.stringify(obj) + '\n');
	const done = () => process.stderr.write(JSON.stringify({teams5: 'end', written: s.written, skipped: s.skipped,
		pool: o.source || (s.gen.poolOption ? s.gen.pool.length : 'full'), seed: o.seed}) + '\n');
	if (o.count !== null) {
		for (let k = 0; k < o.count; k++) out(s.next());
		done();
		return;
	}
	const rl = readline.createInterface({input: process.stdin});
	rl.on('line', () => out(s.next()));
	rl.on('close', done);
}

if (require.main === module) {
	try {
		main(process.argv.slice(2));
	} catch (e) {
		process.stderr.write(`teams5: ${e.stack || e}\n`);
		process.exitCode = 2;
	}
}

module.exports = {Stream, parse};
