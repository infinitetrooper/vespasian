'use strict';
// Check 9.11's readback from a running simulator worker (docs/verification/phase-9-design.md; decisions.md, block
// "Phase 9"): what the worker really runs, read from the live objects, not from its configuration.
//
// Only when the environment names a folder: VESPASIAN_READBACK_DIR (the Phase 9 soak sets it on the supervisor, so
// every worker of the run inherits it through the bridge). Without it the worker never loads this module.
//
//   start({worker, gen, mode, purpose, dir, everyMs}) -> rb
//   rb.setCalc(calc)        the fact calculator handle the worker loaded (engine/src/calc/binding.js), or null
//   rb.watchFacts(facts)    the worker's fact session: while its startGame / decide / endGame run, every call into
//                           Showdown's own damage function (BattleActions.prototype.getDamage, and a battle's own
//                           getDamage) is counted as a fact from a non-Rust damage path (must stay 0)
//   rb.noteGame(game)       one count per game, under the format id read back from the running battle
//                           (game.battle.format.id)
//   rb.snapshot() -> {format: 'vespasian-worker-readback/1', worker, gen, pid, mode, purpose, time,
//                     format_ids: {id: games}, games, calculator_build_hash, calc_mode, manifest_ok,
//                     manifest_build_hash, other_fact_calls, smogon_calc_loaded, lookahead_loaded, caching}
//   rb.write()              DIR/worker-<w>-gen<gen>-pid<pid>.json, atomically (a temporary file renamed); every
//                           everyMs (default 60 s, VESPASIAN_READBACK_EVERY_MS), at the worker's stop and on exit
// Counters only: nothing here runs per decision except a flag set around the fact session's calls.

const fs = require('node:fs');
const path = require('node:path');

const FORMAT = 'vespasian-worker-readback/1';

function smogonLoaded() {
	return Object.keys(require.cache).some(p => /[\\/]@smogon[\\/]calc[\\/]/.test(p));
}

/** Check 5.12e: whether this process has ever loaded a module of the look-ahead. */
function lookaheadLoaded() {
	return Object.keys(require.cache).some(p => /[\\/]engine[\\/]src[\\/]lookahead[\\/_]/.test(p));
}

// One wrapper on the prototype for the whole process, counting for the readback started last (a worker starts one);
// it counts only while that readback's fact session runs (inFacts > 0).
let ACTIVE = null;
let INSTALLED = false;
function install() {
	if (INSTALLED) return;
	const {BattleActions} = require('pokemon-showdown/dist/sim/battle-actions');
	const orig = BattleActions.prototype.getDamage;
	BattleActions.prototype.getDamage = function (...args) {
		if (ACTIVE && ACTIVE.inFacts > 0) ACTIVE.otherFactCalls++;
		return orig.apply(this, args);
	};
	INSTALLED = true;
}

function start({worker, gen, mode, purpose = null, dir, everyMs} = {}) {
	const every = everyMs || Number(process.env.VESPASIAN_READBACK_EVERY_MS) || 60000;
	const state = {formatIds: new Map(), games: 0, calc: null, otherFactCalls: 0, inFacts: 0, manifestBuild: null};
	const file = path.join(dir, `worker-${worker}-gen${gen}-pid${process.pid}.json`);

	ACTIVE = state;
	install();

	const rb = {
		state,
		file,
		setCalc(calc) {
			state.calc = calc || null;
			if (calc && calc.mode === 'production') {
				try {
					const {MANIFEST_PATH} = require('./calc/manifest');
					state.manifestBuild = JSON.parse(fs.readFileSync(MANIFEST_PATH, 'utf8')).build_hash || null;
				} catch (e) {
					state.manifestBuild = null;
				}
			}
		},
		watchFacts(facts) {
			if (!facts) return;
			for (const k of ['startGame', 'decide', 'endGame']) {
				const fn = facts[k];
				if (typeof fn !== 'function') continue;
				facts[k] = function (...args) {
					state.inFacts++;
					try {
						return fn.apply(this, args);
					} finally {
						state.inFacts--;
					}
				};
			}
		},
		noteGame(game) {
			const id = game && game.battle && game.battle.format ? game.battle.format.id : null;
			state.formatIds.set(String(id), (state.formatIds.get(String(id)) || 0) + 1);
			state.games++;
		},
		snapshot() {
			const c = state.calc;
			const hash = c ? c.buildHash() : null;
			return {format: FORMAT, worker, gen, pid: process.pid, mode, purpose, time: Date.now() / 1000,
				format_ids: Object.fromEntries(state.formatIds), games: state.games, calculator_build_hash: hash,
				calc_mode: c ? c.mode : null,
				// production mode: binding.load checked calc/manifest.json against the installed Showdown and this
				// addon's build before the worker played anything (it exits otherwise)
				manifest_ok: !!c && c.mode === 'production' && state.manifestBuild === hash,
				manifest_build_hash: state.manifestBuild, other_fact_calls: state.otherFactCalls,
				smogon_calc_loaded: smogonLoaded(), lookahead_loaded: lookaheadLoaded(), caching: 'off'};
		},
		write() {
			try {
				fs.mkdirSync(dir, {recursive: true});
				const tmp = `${file}.tmp`;
				fs.writeFileSync(tmp, JSON.stringify(rb.snapshot()));
				fs.renameSync(tmp, file);
			} catch (e) {
				process.stderr.write(`worker ${worker}: readback not written: ${e.message}\n`);
			}
		},
	};
	setInterval(() => rb.write(), every).unref();
	process.on('exit', () => rb.write());
	return rb;
}

module.exports = {start, FORMAT};
