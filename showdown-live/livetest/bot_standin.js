'use strict';
// node showdown-live/livetest/bot_standin.js --port P --bot Vespasian --games N --seed S --teams FILE
//        [--format gen9championsvgc2026regmd|gen9championsvgc2026regmdbo3] [--deny-sheets] [--forfeit-at TURN]
//        [--leave-at TURN] [--timer] [--name NAME] [--ladder] [--think-ms N] [--type JSON]
//   --type     a JSON list of texts it types into every room of its games (standin.js)
//   --ladder   finds the bot through the local server's rated search instead of challenging it
// node showdown-live/livetest/bot_standin.js validate --port P --teams FILE [--format ID]
// One JSON line per game, then {"done": true, ...}; for `validate` one JSON line per team {name, accepted, message}.
// Connects to 127.0.0.1 only.

const standin = require('./standin');

function arg(name, def = null) {
	const i = process.argv.indexOf(`--${name}`);
	return i >= 0 ? process.argv[i + 1] : def;
}
const flag = name => process.argv.includes(`--${name}`);
const num = (name, def = null) => (arg(name) === null ? def : +arg(name));

async function main() {
	const port = num('port');
	if (!port) throw new Error('--port is required');
	const teams = standin.loadTeams(arg('teams'));
	if (process.argv[2] === 'validate') {
		const rows = await standin.validateTeams({port, teams, format: arg('format', standin.DEFAULT_FORMAT), name: arg('name', 'Validator')});
		for (const r of rows) process.stdout.write(JSON.stringify(r) + '\n');
		return;
	}
	const run = flag('ladder') ? standin.runLadderStandin : standin.runStandin;
	const games = await run({port, bot: arg('bot', 'Vespasian'), games: num('games', 1), seed: num('seed', 1), teams,
		format: arg('format', standin.DEFAULT_FORMAT), denySheets: flag('deny-sheets'), forfeitAt: num('forfeit-at'),
		leaveAt: num('leave-at'), timer: flag('timer'), name: arg('name', 'StandIn'), thinkMs: num('think-ms', 0),
		typed: JSON.parse(arg('type', '[]')),
		onGame: g => process.stdout.write(JSON.stringify(g) + '\n')});
	const sum = k => games.reduce((a, g) => a + g[k], 0);
	process.stdout.write(JSON.stringify({done: true, games: games.length, errors: sum('errors'), invalid: sum('invalid'),
		refused: sum('refused'), timeouts: sum('timeouts')}) + '\n');
}

main().then(() => process.exit(0), e => { console.error(e && e.stack || e); process.exit(1); });
