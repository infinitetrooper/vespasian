'use strict';
// node engine/tools/bot_team.js --team FILE --format ID
// Checks a team file with the pinned Showdown's own validator and prints one JSON line {"ok", "problems"}. No
// connection to anything. Live mode runs it before a rated session connects.

const {readTeamFile, checkTeam} = require('../src/bot/team');

function arg(name) {
	const i = process.argv.indexOf(`--${name}`);
	return i >= 0 ? process.argv[i + 1] : null;
}

let problems;
try {
	problems = checkTeam(readTeamFile(arg('team')), arg('format'));
} catch (e) {
	problems = [String(e && e.message || e)];
}
process.stdout.write(JSON.stringify({ok: !problems.length, problems}) + '\n');
