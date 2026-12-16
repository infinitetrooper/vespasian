'use strict';
// Progress lines for long Phase 3 runs (check 3.0c; standing rule "Long runs are watched, not just waited on").
// The same lines as vespasian/calc/progress.py writes, appended to runs/phase-3/progress.jsonl so an outside
// watcher can see a run moving: one JSON object per line with
//   {time, check, run_seed, done, target, mismatches, errors, rate_per_s, build_hash}
// time is seconds since the epoch; rate_per_s is `done` per second since the writer was made.
//
// const w = new ProgressWriter(path, {check, runSeed, target, buildHash, everyS = 60, clock})
// w.update(done, {mismatches, errors})   appends a line if none was written yet or everyS seconds have passed
// w.close(done, {mismatches, errors})    always appends a final line
// read(path, check?) -> lines

const fs = require('node:fs');
const path = require('node:path');

const FIELDS = ['time', 'check', 'run_seed', 'done', 'target', 'mismatches', 'errors', 'rate_per_s', 'build_hash'];

class ProgressWriter {
	constructor(file, {check, runSeed = null, target, buildHash = null, everyS = 60, clock = () => Date.now() / 1000} = {}) {
		if (!file) throw new Error('ProgressWriter: a path is required');
		if (!check) throw new Error('ProgressWriter: a check id is required');
		this.file = file;
		this.check = check;
		this.runSeed = runSeed;
		this.target = target;
		this.buildHash = buildHash;
		this.everyS = everyS;
		this.clock = clock;
		this.started = clock();
		this.last = null;
		fs.mkdirSync(path.dirname(file), {recursive: true});
	}
	_write(done, {mismatches = 0, errors = 0} = {}) {
		const now = this.clock();
		const elapsed = now - this.started;
		const line = {
			time: now, check: this.check, run_seed: this.runSeed, done, target: this.target, mismatches, errors,
			rate_per_s: elapsed > 0 ? done / elapsed : 0, build_hash: this.buildHash,
		};
		fs.appendFileSync(this.file, JSON.stringify(line) + '\n');
		this.last = now;
		return line;
	}
	update(done, counts = {}) {
		if (this.last === null || this.clock() - this.last >= this.everyS) return this._write(done, counts);
		return null;
	}
	close(done, counts = {}) {
		return this._write(done, counts);
	}
}

function read(file, check = null) {
	if (!fs.existsSync(file)) return [];
	const out = [];
	for (const raw of fs.readFileSync(file, 'utf8').split('\n')) {
		if (!raw.trim()) continue;
		const x = JSON.parse(raw);
		if (check === null || x.check === check) out.push(x);
	}
	return out;
}

module.exports = {ProgressWriter, read, FIELDS};
