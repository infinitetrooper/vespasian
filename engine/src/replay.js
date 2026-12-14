'use strict';
// Replays a game from its record [A14, check 1.4]: rebuilds the battle from the record's seed and packed
// validated teams and re-sends every logged choice in order, refused ones included; each must get the
// same outcome again. Uses the players' own choice strings, never Showdown's inputLog (Phase 0 found
// inputLog replays diverge on locked-move continuations).
//
// replay(record) -> {log: string[], result, outcomesMatch: boolean, mismatches: object[]}
// CLI: node engine/src/replay.js <records.jsonl> <game-id> [--json]
//   prints that game's protocol log as text, or {"log", "result", "outcomesMatch", "mismatches"} with --json.

const fs = require('fs');
const {Game} = require('./game');

function replay(record) {
	const g = new Game({
		gameId: record.gameId, seed: record.seed, teams: record.teams,
		formatid: record.formatid, turnCap: record.turnCap,
	});
	const mismatches = [];
	record.choices.forEach((c, i) => {
		const r = g.choose(c.side, c.choice);
		const outcome = r.ok ? 'accepted' : r.kind;
		if (outcome !== c.outcome) mismatches.push({index: i, side: c.side, choice: c.choice, expected: c.outcome, got: outcome});
	});
	if (JSON.stringify(g.result) !== JSON.stringify(record.result)) {
		mismatches.push({index: -1, what: 'result', expected: record.result, got: g.result});
	}
	return {log: g.protocolLog(), result: g.result, outcomesMatch: mismatches.length === 0, mismatches};
}

/** Finds one record by game id in a JSON-lines file. */
function findRecord(file, gameId) {
	const text = fs.readFileSync(file, 'utf8');
	for (const line of text.split('\n')) {
		if (!line.trim()) continue;
		const rec = JSON.parse(line);
		if (rec.gameId === gameId) return rec;
	}
	return null;
}

function main(argv) {
	const args = argv.filter(a => !a.startsWith('--'));
	const json = argv.includes('--json');
	if (args.length !== 2) {
		process.stderr.write('usage: node engine/src/replay.js <records.jsonl> <game-id> [--json]\n');
		return 2;
	}
	const rec = findRecord(args[0], args[1]);
	if (!rec) {
		process.stderr.write(`game ${args[1]} not found in ${args[0]}\n`);
		return 1;
	}
	const r = replay(rec);
	if (json) {
		process.stdout.write(JSON.stringify({log: r.log, result: r.result, outcomesMatch: r.outcomesMatch, mismatches: r.mismatches}) + '\n');
	} else {
		process.stdout.write(r.log.join('\n') + '\n');
		if (!r.outcomesMatch) process.stderr.write(`warning: replay differs from the record: ${JSON.stringify(r.mismatches.slice(0, 3))}\n`);
	}
	return r.outcomesMatch ? 0 : 1;
}

if (require.main === module) process.exitCode = main(process.argv.slice(2));

module.exports = {replay, findRecord};
