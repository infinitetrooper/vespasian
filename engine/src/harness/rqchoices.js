'use strict';
// Check 2.9a's independent source: every choice of a recorded game with its side, decision round and
// outcome, found by replaying the record with Showdown (not by reading the worker's trace).
//
//   fromRecord(record) -> [{side, rq, choice, outcome, n}]   record = Game.record() (seed, teams, choices)
//
// Each recorded choice is sent again, in order, to a fresh Game; rq is that Game's roundOf(side) just before
// the choice is sent (engine/src/game.js), and n is the size of the side's legal list at that moment (U5:
// lets 2.9a check that a decision left unlabelled had a single option). A replay whose outcome differs from
// the recorded one throws: the record does not replay, so it can't vouch for anything.
//
//   node engine/src/harness/rqchoices.js    stdin: one Game record (JSON) per line -> stdout: one JSON line
//                                           per record, {gameId, choices: fromRecord(record)} or {gameId, error}

const {Game} = require('../game');

function fromRecord(record) {
	if (!record || !Array.isArray(record.choices)) throw new Error('rqchoices: a Game record is required');
	const g = new Game({gameId: `rq-${record.gameId}`, seed: record.seed, teams: record.teams,
		turnCap: record.turnCap || undefined});
	const out = [];
	for (const [i, c] of record.choices.entries()) {
		if (g.ended) throw new Error(`rqchoices: game ${record.gameId} ended before choice ${i}`);
		const rq = g.roundOf(c.side);
		const n = g.requestAndLegal(c.side).legal.actions.length;
		const r = g.choose(c.side, c.choice);
		const outcome = r.ok ? 'accepted' : r.kind;
		if (c.outcome && c.outcome !== outcome) {
			throw new Error(`rqchoices: game ${record.gameId} choice ${i} (${c.side} ${c.choice}) replayed as ` +
				`${outcome}, recorded as ${c.outcome}`);
		}
		out.push({side: c.side, rq, choice: c.choice, outcome, n});
	}
	return out;
}

module.exports = {fromRecord};

if (require.main === module) {
	let buf = '';
	process.stdin.setEncoding('utf8');
	process.stdin.on('data', d => { buf += d; });
	process.stdin.on('end', () => {
		const out = [];
		for (const line of buf.split('\n')) {
			if (!line.trim()) continue;
			const rec = JSON.parse(line);
			try {
				out.push(JSON.stringify({gameId: rec.gameId, choices: fromRecord(rec)}));
			} catch (e) {
				out.push(JSON.stringify({gameId: rec.gameId, error: e.message}));
			}
		}
		process.stdout.write(out.length ? `${out.join('\n')}\n` : '');
	});
}
