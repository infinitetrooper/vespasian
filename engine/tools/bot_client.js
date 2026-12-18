'use strict';
// The bot, as a process.
//
//   node engine/tools/bot_client.js --url ws://127.0.0.1:P/showdown/websocket --name Vespasian --games-dir DIR
//        [--brain-port N | --random-brain] [--standin-pipeline] [--calc-mode production|verify]
//        [--team FILE | --team-seed N] [--no-chat] [--no-warn] [--sheet-wait-ms N] [--login-server URL]
//        [--use-password-env] [--max-games N] [--parent PID] [--login-only] [--record-inputs]
//
//   --brain-port       the model, a TCP server on 127.0.0.1 answering VESB frames with VESP frames
//   --random-brain, --standin-pipeline   the uniform stand-ins, for tests only
//   --team FILE        a packed team (one line) or a fixture .json (first team); default: a generator team for every
//                      game, from --team-seed and the game number (full pool, 70/30)
//   --use-password-env the password is read from VESPASIAN_BOT_PASSWORD (it is never printed, logged or stored);
//                      needs --login-server
//   --login-only       log in, print {"event": "online"} and exit
//   --record-inputs    development and verify runs: each decision's full model inputs (observation, options, facts)
//                      also go to <game>/inputs.jsonl, so 8.4a can name a differing field (the bot's own private view:
//                      local files only, never sent)
//
// Prints one JSON line per event: {"event": "online", "name"}, {"event": "game", ...result.json}, {"event": "stats",
// ...}. It connects only to the addresses it is given (127.0.0.1 for every local session).

const fs = require('node:fs');
const {Teams} = require('pokemon-showdown');
const {BotClient, tcpBrain} = require('../src/bot/client');
const standin = require('../src/bot/standin');

function arg(name, def = null) {
	const i = process.argv.indexOf(`--${name}`);
	return i >= 0 ? process.argv[i + 1] : def;
}
const flag = name => process.argv.includes(`--${name}`);
const emit = o => process.stdout.write(JSON.stringify(o) + '\n');

function teamProvider() {
	const file = arg('team');
	if (file) {
		const text = fs.readFileSync(file, 'utf8').trim();
		const team = file.endsWith('.json') ? [].concat(JSON.parse(text))[0].team : text.split('\n')[0];
		return () => ({team, meta: {fixed: file}});
	}
	const tg = require('../src/teamgen');
	const seed = +arg('team-seed', 1);
	let n = 0;
	return () => {
		const t = tg.teamFromSeed(tg.derive(seed, n++));
		return {team: Teams.pack(t.team), meta: {team_seed: tg.derive(seed, n - 1), n: n - 1, source: t.source, archetype: t.archetype}};
	};
}

async function pipelineFactory() {
	if (flag('standin-pipeline')) return standin.standinPipelineFactory();   // tests of the client alone
	// the real path: part A's BotPlayer, one per game, with the fact calculator (production mode needs Phase 3's
	// calc/manifest.json; development runs and tests use 'verify'), the Rust encoder and the fact path's modules
	const {productionFactory} = require('../src/bot/factpath');
	return productionFactory({calcMode: arg('calc-mode', 'production')});
}

const parent = arg('parent');
if (parent) setInterval(() => { try { process.kill(+parent, 0); } catch { process.exit(0); } }, 2000);

async function main() {
	const url = arg('url') || `ws://127.0.0.1:${arg('port')}/showdown/websocket`;
	const name = arg('name', 'Vespasian');
	const loginOnly = flag('login-only');
	let brain = null;
	if (!loginOnly) {
		if (flag('random-brain')) brain = standin.randomBrain(+arg('seed', 1));
		else if (arg('brain-port')) brain = await tcpBrain({port: +arg('brain-port')});
		else throw new Error('--brain-port (or --random-brain for tests) is required');
	}
	const password = flag('use-password-env') ? process.env.VESPASIAN_BOT_PASSWORD || null : null;
	if (flag('use-password-env') && !password) throw new Error('--use-password-env needs VESPASIAN_BOT_PASSWORD');
	delete process.env.VESPASIAN_BOT_PASSWORD;
	const client = new BotClient({url, name, password, loginServer: arg('login-server'), brain,
		pipelineFactory: loginOnly ? null : await pipelineFactory(), teams: teamProvider(), chat: !flag('no-chat'),
		warn: !flag('no-warn'), gamesDir: arg('games-dir'), sheetWaitMs: +arg('sheet-wait-ms', 60000),
		recordInputs: flag('record-inputs'),
		log: m => process.stderr.write(m + '\n')});
	const maxGames = arg('max-games') ? +arg('max-games') : null;
	let finished = 0;
	client.onGameEnd = result => {
		emit({event: 'game', ...result});
		if (maxGames && ++finished >= maxGames) shutdown(0);
	};
	const shutdown = code => {
		emit({event: 'stats', ...client.stats});
		client.close();
		if (brain && brain.close) brain.close();
		setTimeout(() => process.exit(code), 50);
	};
	for (const sig of ['SIGTERM', 'SIGINT']) process.on(sig, () => shutdown(0));
	await client.connect();
	emit({event: 'online', name});
	if (loginOnly) return shutdown(0);
	client.ws.onclose = () => shutdown(1);
}

main().catch(e => { console.error(e && e.message || e); process.exit(1); });
