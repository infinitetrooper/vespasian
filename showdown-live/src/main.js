'use strict';
// The bot, as a process.
//
//   node showdown-live/src/main.js --url ws://127.0.0.1:P/showdown/websocket --name Vespasian --games-dir DIR
//        [--brain-port N | --random-brain] [--standin-pipeline] [--calc-mode production|verify]
//        [--team FILE | --team-seed N] [--no-chat] [--no-warn] [--sheet-wait-ms N] [--login-server URL]
//        [--password-stdin] [--max-games N] [--parent PID] [--login-only] [--record-inputs] [--quiet-ms N]
//        [--ladder FORMAT --team FILE [--sheets open|closed] [--challenges-only] [--max-games N] [--stop-grace-s S] [--search-delay-ms N]]
//        [--vgc --team FILE [--max-games N] [--stop-grace-s S]]
//        [--model-label L --model-sha S]
//   node showdown-live/src/main.js --host --parent PID       several of these in one process (see below)
//
//   --brain-port       the model, a TCP server on 127.0.0.1 answering VESB frames with VESP frames
//   --random-brain, --standin-pipeline   the uniform stand-ins, for tests only
//   --team FILE        a team (Showdown's export text or one packed line) or a fixture .json (first team); default: a
//                      generator team for every game, from --team-seed and the game number (full pool, 70/30)
//   --password-stdin   the password is the first line of standard input, read to its end before anything connects (it
//                      is never printed, logged or stored); needs --login-server
//   --login-only       log in, print {"event": "online"} and exit
//   --record-inputs    development and verify runs: each decision's full model inputs (observation, options, facts)
//                      also go to <game>/inputs.jsonl, so 8.4a can name a differing field (the bot's own private view:
//                      local files only, never sent)
//   --model-label, --model-sha   which model plays; written with every game
//
//   --quiet-ms         after so long without a word from the server it is asked for one (default 60000); without an answer
//                      half of that later the connection counts as lost. In a game both are a third as long
//
//   --ladder FORMAT    rated games in FORMAT and challenges in both formats, one game at a time, until --max-games games
//                      or sets are over (default: no limit) (ladder.js). The first SIGINT or SIGTERM, or a SIGHUP, cancels
//                      the search and finishes the open game within --stop-grace-s (default 1200, a Bo3 set 3600); a
//                      second SIGINT or SIGTERM ends at once. --challenges-only: never searches. --sheets: only
//                      games with open, or with closed, team sheets (default: both)
//
//   --vgc              the server is vgc.bot, which starts the battles itself (vgc.js); the password is the bot's token. It
//                      stops as with --ladder
//
//   --host             clients for several sites share this process, which saves the memory of a second one. Orders are JSON
//                      lines on standard input: {"id", "start": [arguments as above], "password"}, {"id", "signal": "SIGTERM"},
//                      {"id", "drop": true} (end at once, say nothing). Each of its lines carries the id: an event as below,
//                      {"id", "log": text}, or at the end {"id", "exit": code}. --parent is this process's own
//
// Prints one JSON line per event: {"event": "online", "name"}, {"event": "game", ...result.json}, {"event": "stats",
// ...}; with --ladder also mode, searching, challenge, battle, unit (ladder.js), {"event": "ladder", ...a line of
// ladder.jsonl} and {"event": "end", "code", "error", "games"}. It connects only to the addresses it is given.
//
// Exit codes: 0 done or stopped; 1 an error; 2 the login was refused; 75 no connection, or the connection was lost (the
// caller may try again; this process never connects twice).

const {Teams} = require('pokemon-showdown');
const {BotClient, tcpBrain} = require('./client');
const {readTeamFile} = require('./team');

/** The options of one client. */
function options(argv) {
	return {arg: (name, def = null) => { const i = argv.indexOf(`--${name}`); return i >= 0 ? argv[i + 1] : def; },
		flag: name => argv.includes(`--${name}`)};
}
const {arg: ownArg, flag: ownFlag} = options(process.argv);
const testTools = () => require('../livetest/standin');      // loaded only for the two stand-in flags
const NO_CONNECTION = 75;
const LOGIN_REFUSED = 2;
const print = o => process.stdout.write(JSON.stringify(o) + '\n');
// whoever read the output may be gone (a closed terminal): the open game is still finished and written down
for (const out of [process.stdout, process.stderr]) out.on('error', () => {});

function teamProvider({arg}) {
	const file = arg('team');
	if (file) {
		const team = readTeamFile(file);
		return () => ({team, meta: {fixed: file}});
	}
	const tg = require('../../engine/src/teamgen');
	const seed = +arg('team-seed', 1);
	let n = 0;
	return () => {
		const t = tg.teamFromSeed(tg.derive(seed, n++));
		return {team: Teams.pack(t.team), meta: {team_seed: tg.derive(seed, n - 1), n: n - 1, source: t.source, archetype: t.archetype}};
	};
}

async function pipelineFactory({arg, flag}) {
	if (flag('standin-pipeline')) return testTools().standinPipelineFactory();   // tests of the client alone
	// the real path: part A's BotPlayer, one per game, with the fact calculator (production mode needs Phase 3's
	// calc/manifest.json; development runs and tests use 'verify'), the Rust encoder and the fact path's modules
	const {productionFactory} = require('../../engine/src/bot/factpath');
	return productionFactory({calcMode: arg('calc-mode', 'production')});
}

/** The first line of standard input. */
function passwordFromStdin() {
	return new Promise((resolve, reject) => {
		let text = '';
		process.stdin.setEncoding('utf8');
		process.stdin.on('data', x => { text += x; });
		process.stdin.on('error', reject);
		process.stdin.on('end', () => {
			const line = text.split(/\r?\n/)[0];
			if (line) resolve(line);
			else reject(new Error('--password-stdin: no password came on standard input'));
		});
	});
}

/**
 * One client, from its login to its end. io: {password() -> Promise, emit(event), log(text), exit(code)}. Resolves once it is
 * online, or over, with what may be told to it: {signal(name), parentGone(), drop()}.
 */
async function session(argv, {password: askPassword, emit, log, exit}) {
	const given = options(argv);
	const {arg, flag} = given;
	const url = arg('url') || `ws://127.0.0.1:${arg('port')}/showdown/websocket`;
	const name = arg('name', 'Vespasian');
	const loginOnly = flag('login-only');
	let brain = null;
	if (!loginOnly) {
		if (flag('random-brain')) brain = testTools().randomBrain(+arg('seed', 1));
		else if (arg('brain-port')) brain = await tcpBrain({port: +arg('brain-port')});
		else throw new Error('--brain-port (or --random-brain for tests) is required');
	}
	const password = flag('password-stdin') ? await askPassword() : null;
	const maxGames = arg('max-games') === null ? null : +arg('max-games');
	const vgc = flag('vgc') && {maxGames};
	const ladder = arg('ladder') && {format: arg('ladder'), sheets: arg('sheets', 'both'), maxGames, rated: !flag('challenges-only'),
		searchDelayMs: +arg('search-delay-ms', 15000)};
	const steady = !!(ladder || vgc);          // it plays on until it is told to stop
	if (steady && !arg('team')) throw new Error(`--${vgc ? 'vgc' : 'ladder'} needs --team FILE`);
	const client = new BotClient({url, name, password, loginServer: arg('login-server'), brain,
		pipelineFactory: loginOnly ? null : await pipelineFactory(given), teams: teamProvider(given), chat: !flag('no-chat'),
		warn: !flag('no-warn'), gamesDir: arg('games-dir'), sheetWaitMs: +arg('sheet-wait-ms', 60000),
		recordInputs: flag('record-inputs'), ladder, vgc, model: arg('model-label'), modelSha: arg('model-sha'),
		quietMs: +arg('quiet-ms', 60000), probeWaitMs: +arg('quiet-ms', 60000) / 2, log});
	let finished = 0;
	client.onGameEnd = result => {
		emit({event: 'game', ...result});
		if (!steady && maxGames && ++finished >= maxGames) shutdown(0);
	};
	let ending = false;
	const shutdown = code => {
		if (ending) return;
		ending = true;
		emit({event: 'stats', ...client.stats});
		client.close();
		if (brain && brain.close) brain.close();
		setTimeout(() => exit(code), 50);
	};
	if (steady) {
		client.onEvent = (event, data) => emit({event, ...data});
		client.onLadderGame = line => emit({event: 'ladder', ...line});
		client.onUnit = unit => emit({event: 'unit', ...unit});
		client.onLadderEnd = end => {
			const code = end.lost ? NO_CONNECTION : end.code;
			emit({event: 'end', ...end, code});
			if (end.error) log(end.error);
			shutdown(code);
		};
	}
	client.onLost = () => { if (!steady) shutdown(NO_CONNECTION); };      // with one, the ladder's end leads there
	let signals = 0;
	const told = {
		signal(sig) {
			if (sig === 'SIGUSR2') return steady && client.ladder.stop();       // end between games, however long the open one takes
			if (!steady) return shutdown(0);
			if (sig === 'SIGHUP' && signals) return;          // a closing terminal may say it more than once
			if (++signals > 1) return client.ladder.force('stopped at once by a second signal');
			const grace = +arg('stop-grace-s', client.ladder.openSet() ? 3600 : 1200);
			client.ladder.stop();
			setTimeout(() => client.ladder.force('the open game did not end within the time given'),
				1000 * grace).unref();
		},
		parentGone() {
			if (steady) client.ladder.force('the process that started the bot is gone');
			else exit(0);
		},
		drop() {
			ending = true;
			client.close();
			if (brain && brain.close) brain.close();
		},
	};
	client.connect().then(() => {
		emit({event: 'online', name});
		if (loginOnly) shutdown(0);
	}, e => {
		const code = e.refused ? LOGIN_REFUSED : NO_CONNECTION;
		emit({event: 'end', code, error: e.message, games: 0});
		log(e.message);
		shutdown(code);
	});
	return told;
}

const toStderr = text => process.stderr.write(text + '\n');

/** Calls gone() once, when the process that started this one has ended. */
function watchParent(gone) {
	const parent = ownArg('parent');
	if (parent) setInterval(() => { try { process.kill(+parent, 0); } catch { gone(); } }, 2000);
}

async function single() {
	let told = null;
	watchParent(() => (told ? told.parentGone() : process.exit(0)));
	const early = [];
	const signals = ['SIGTERM', 'SIGINT', 'SIGHUP', ...(ownFlag('ladder') || ownFlag('vgc') ? ['SIGUSR2'] : [])];
	for (const sig of signals) process.on(sig, () => (told ? told.signal(sig) : early.push(sig)));
	told = await session(process.argv, {password: passwordFromStdin, emit: print, log: toStderr, exit: code => process.exit(code)});
	for (const sig of early) told.signal(sig);
}

function host() {
	const all = new Map();          // id -> Promise<what session() resolves to>
	const forAll = what => { for (const p of all.values()) p.then(told => told && told[what]()); };
	watchParent(() => {
		forAll('parentGone');
		setTimeout(() => process.exit(0), 1000);
	});
	for (const sig of ['SIGINT', 'SIGHUP']) process.on(sig, () => {});      // the caller passes them on, client by client
	require('node:readline').createInterface({input: process.stdin}).on('line', text => {
		const {id, start, password, signal, drop} = JSON.parse(text);
		if (start) {
			const log = x => print({id, log: x});
			const exit = code => { if (all.delete(id)) print({id, exit: code}); };
			all.set(id, session(start, {password: async () => password, emit: e => print({id, ...e}), log, exit})
				.catch(e => { log(String(e && e.message || e)); exit(1); }));
		} else if (all.has(id)) {
			all.get(id).then(told => { if (told) (signal ? told.signal(signal) : drop && told.drop()); });
			if (drop) all.delete(id);
		}
	});
}

if (ownFlag('host')) host();
else single().catch(e => { console.error(e && e.message || e); process.exit(1); });
