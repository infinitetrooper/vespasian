'use strict';
// Progress lines for long Phase 3 runs (check 3.0c; standing rule "Long runs are watched, not just waited on").
// The same lines as vespasian/calc/progress.py writes, appended to runs/phase-3/progress.jsonl so an outside
// watcher can see a run moving: one JSON object per line with
//   {time, check, run_seed, done, target, mismatches, errors, rate_per_s, build_hash}
// time is seconds since the epoch; rate_per_s is `done` per second since the writer was made.
//
// const w = new ProgressWriter(path, {check, runSeed, target, buildHash, everyS = 60, clock})
// w.update(done, {mismatches, errors})   appends a line if none was written yet or everyS seconds have passed
// w.beat(done, {mismatches, errors})     the same line on the same timer, for a harness inside one long unit of work
//                                        (a game): it never looks for the stop file (the caller stops between units)
// w.close(done, {mismatches, errors})    always appends a final line
// read(path, check?) -> lines
//
// Checkpoint stop (user decision 2026-12-16, decisions.md "Phase 3 clean formal run: stop at the next 100,000
// checkpoint"; it replaces the earlier "stop at the first mismatch" rule, which is gone): a writer made with a
// stopFile (by default the environment's VESPASIAN_STOP_FILE, which `verify phase-3` sets for every job of a formal
// call and the hunt for every job of a hunt slice) looks for that file at its updates (at most once a second). Once
// the file exists the writer appends a line at once (with stopped_at_checkpoint: true) and sets
// w.stopped = {check, done, mismatches, errors, reason}. Every harness that writes progress lines checks w.stopped
// after each update and leaves its loop, so it prints its normal summary (with its examples) for the part it ran.
// A mismatch or error never stops a writer by itself: the caller decides where to stop (vespasian/verify/
// checkpoint.py). stopInfo() gives the first writer's stop of this process (or null); calc_verify.js adds it to the
// job's output as `stoppedEarly`.
// An optional `situations` count (update(done, {situations})) is written as its own field: the number of compared
// situations so far, for a run whose `done` counts games (the formal call's 100,000-situation checkpoints).

const fs = require('node:fs');
const path = require('node:path');

const FIELDS = ['time', 'check', 'run_seed', 'done', 'target', 'mismatches', 'errors', 'rate_per_s', 'build_hash'];

let STOP_INFO = null;

class ProgressWriter {
	constructor(file, {check, runSeed = null, target, buildHash = null, everyS = 60, clock = () => Date.now() / 1000,
		stopFile = process.env.VESPASIAN_STOP_FILE || null} = {}) {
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
		this.stopFile = stopFile || null;
		this.stopCheckedAt = null;
		this.stopped = null;
		fs.mkdirSync(path.dirname(file), {recursive: true});
	}
	_write(done, {mismatches = 0, errors = 0, situations} = {}, extra = null) {
		const now = this.clock();
		const elapsed = now - this.started;
		const line = {
			time: now, check: this.check, run_seed: this.runSeed, done, target: this.target, mismatches, errors,
			rate_per_s: elapsed > 0 ? done / elapsed : 0, build_hash: this.buildHash,
			...(situations === undefined ? {} : {situations}), ...(extra || {}),
		};
		fs.appendFileSync(this.file, JSON.stringify(line) + '\n');
		this.last = now;
		return line;
	}
	/** True once the stop file exists (looked for at most once a second). */
	_stopAsked() {
		if (!this.stopFile) return false;
		const now = this.clock();
		if (this.stopCheckedAt !== null && now - this.stopCheckedAt < 1) return false;
		this.stopCheckedAt = now;
		return fs.existsSync(this.stopFile);
	}
	update(done, counts = {}) {
		if (!this.stopped && this._stopAsked()) {
			this.stopped = {check: this.check, done, mismatches: counts.mismatches || 0, errors: counts.errors || 0,
				reason: `stop file ${this.stopFile}`};
			if (!STOP_INFO) STOP_INFO = {...this.stopped};
			return this._write(done, counts, {stopped_at_checkpoint: true});
		}
		if (this.last === null || this.clock() - this.last >= this.everyS) return this._write(done, counts);
		return null;
	}
	beat(done, counts = {}) {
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

function stopInfo() {
	return STOP_INFO;
}

module.exports = {ProgressWriter, read, FIELDS, stopInfo};
