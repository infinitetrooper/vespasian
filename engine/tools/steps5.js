'use strict';
// Check 5.12b/c (no look-ahead): replays game records and counts the engine's steps and any battle copies, the same
// way the worker counts them during play (docs/verification/phase-5.md, check 5.12; tests/phase5/test_onepass5.py).
//
//   node engine/tools/steps5.js < records.jsonl
//     stdin: one game record per line (engine/src/game.js record(), as the worker's end frame `record` carries it).
//     stdout: one line per record: {gameId, steps, copies, outcomesMatch, makeChoices, constructed, fromJSON, toJSON,
//             mismatches}. Each record is replayed alone (engine/src/replay.js: the same seed and packed teams, every
//             logged choice re-sent in order, refused ones included), with the counters reset before it.
//
// What is counted (installCounters, built on engine/src/stepcount.js, the worker's countSteps counter, so both count
// exactly the same way):
//   steps        calls of Battle.prototype.commitChoices: one per time the engine moves the battle forward, on any
//                Battle object (Battle.choose and Battle.makeChoices both step through it, so a copied battle stepped
//                forward is counted too). makeChoices calls are also reported on their own.
//   copies       Battle objects made other than the game's own (constructions beyond the first: a construction is
//                seen through the constructor's first '|t:|' log line, which also catches Battle.fromJSON and
//                State.deserializeBattle, since both construct a Battle) plus Battle.fromJSON and
//                Battle.prototype.toJSON calls (as stepcount.since counts them).
// A replay that steps a different number of times than the live game did means the live game moved the engine for
// something other than the choices it played (a look-ahead); 5.12b compares the two counts game by game.
//
//   node engine/tools/steps5.js --legal < records.jsonl
//     check 5.8a's independent source: stdout {gameId, choices: legalChoices(record)} or {gameId, error} per record.
//     legalChoices(record) -> [{side, rq, choice, outcome, legal}]: every recorded choice re-sent in order to a fresh
//     Game (as engine/src/harness/rqchoices.js does), with the side's legal list (choice strings, in order) just
//     before it was sent. A stored label i is right when legal[i] of the opponent's accepted choice at that round is
//     the choice it made. A replay whose outcome differs from the record throws.

const readline = require('node:readline');
const {Battle} = require('pokemon-showdown/dist/sim/battle');

let installed = null;

/** The live counters, built on engine/src/stepcount.js (the worker's countSteps counter) so the live game and its
 * replay are counted by one and the same code; makeChoices calls are wrapped here as well (reported on their own). */
function installCounters() {
	if (installed) return installed;
	const sc = require('../src/stepcount');
	const k = sc.install();
	let makeChoices = 0;
	const P = Battle.prototype;
	const orig = P.makeChoices;
	if (typeof orig !== 'function') throw new Error('steps5: Battle has no makeChoices');
	P.makeChoices = function (...args) {
		makeChoices++;
		return orig.apply(this, args);
	};
	const get = f => ({get: f, enumerable: true});
	installed = Object.defineProperties({}, {
		commitChoices: get(() => k.steps),
		makeChoices: get(() => makeChoices),
		constructed: get(() => k.constructed),
		toJSON: get(() => k.toJSON),
		fromJSON: get(() => k.fromJSON),
	});
	return installed;
}

function snapshot(c) {
	return {...c};
}

/** The counts between two snapshots of one game played alone (its own battle is the one construction allowed). copies
 * is stepcount.since's: (constructed - 1) + fromJSON + toJSON. */
function countsBetween(before, after) {
	const d = k => after[k] - before[k];
	return {steps: d('commitChoices'), makeChoices: d('makeChoices'), constructed: d('constructed'),
		fromJSON: d('fromJSON'), toJSON: d('toJSON'),
		copies: Math.max(0, d('constructed') - 1) + d('fromJSON') + d('toJSON')};
}

function replayOne(record) {
	const c = installCounters();
	const {replay} = require('../src/replay');
	const before = snapshot(c);
	const r = replay(record);
	const n = countsBetween(before, snapshot(c));
	return {gameId: record.gameId, steps: n.steps, copies: n.copies, outcomesMatch: r.outcomesMatch,
		makeChoices: n.makeChoices, constructed: n.constructed, fromJSON: n.fromJSON, toJSON: n.toJSON,
		mismatches: r.mismatches.slice(0, 5)};
}

function legalChoices(record) {
	const {Game} = require('../src/game');
	if (!record || !Array.isArray(record.choices)) throw new Error('steps5: a Game record is required');
	const g = new Game({gameId: `lc-${record.gameId}`, seed: record.seed, teams: record.teams,
		turnCap: record.turnCap || undefined});
	const out = [];
	for (const [i, c] of record.choices.entries()) {
		if (g.ended) throw new Error(`steps5: game ${record.gameId} ended before choice ${i}`);
		const rq = g.roundOf(c.side);
		const legal = g.requestAndLegal(c.side).legal.actions.map(a => a.choice);
		const r = g.choose(c.side, c.choice);
		const outcome = r.ok ? 'accepted' : r.kind;
		if (c.outcome && c.outcome !== outcome) {
			throw new Error(`steps5: game ${record.gameId} choice ${i} (${c.side} ${c.choice}) replayed as ${outcome}, ` +
				`recorded as ${c.outcome}`);
		}
		out.push({side: c.side, rq, choice: c.choice, outcome, legal});
	}
	return out;
}

function main() {
	const legal = process.argv.includes('--legal');
	if (!legal) installCounters();
	const rl = readline.createInterface({input: process.stdin});
	let bad = 0;
	rl.on('line', line => {
		if (!line.trim()) return;
		let out;
		try {
			const rec = JSON.parse(line);
			out = legal ? {gameId: rec.gameId, choices: legalChoices(rec)} : replayOne(rec);
		} catch (e) {
			bad++;
			let id = null;
			try { id = JSON.parse(line).gameId; } catch { /* not JSON */ }
			out = {gameId: id, error: String(e && e.stack || e).slice(0, 2000)};
		}
		process.stdout.write(JSON.stringify(out) + '\n');
	});
	rl.on('close', () => { if (bad) process.exitCode = 1; });
}

if (require.main === module) main();

module.exports = {installCounters, countsBetween, replayOne, legalChoices};
