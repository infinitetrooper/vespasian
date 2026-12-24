'use strict';
// The Showdown bot client (checks 8.1, 8.2, 8.5, 8.8, 8.10, 8.11; docs/verification/phase-8.md, Part B).
//
// It logs into a Showdown server over Showdown's normal client protocol (Node's built-in WebSocket), accepts
// challenges in the two Reg M-D formats, plays each battle with a pipeline (the player's inputs, rebuilt from the
// messages) and a brain (the model), and saves every game.
//
//   new BotClient({url, name, password = null, loginServer = null, brain, pipelineFactory, teams, chat = true,
//                  warn = true, gamesDir = null, formats = [...two ids...], sheetWaitMs = 60000, log = null,
//                  ladder = null})
//     brain: async ({head, block}) -> {i, value, chat}          (see tcpBrain below for the real one)
//         brain.profile, if any, is the model's input profile: every pipeline then plays with that model's odds (withProfile)
//     pipelineFactory({team, rules}) -> object with feed(lines), setRules(r), decide(request, {refused}) -> {kind,
//         legal: [{choice}], n, block, facts, obs4, opts4, ...}, stats        (engine/src/bot/pipeline.js BotPlayer)
//     teams: a packed team, or a function ({format, opponent}) -> packed team | {team, meta}
//     ladder: {format, maxGames, searchDelayMs}: rated ladder games instead of challenges (ladder.js); .ladder is
//         then the Ladder, and .onLadderGame(line) / .onLadderEnd({code, error, games}) are called
//   .connect() -> Promise (logged in)      .close()     .handle(text) one server message (tests call it directly)
//   .send(text)      overridable; the real one writes to the websocket
//   .stats -> {games, errors, invalid, refusedUnavailable, timeouts, chatLines, sheetsDenied, sheetsNoAnswer,
//              decisions, defaults}
//   .idle() -> Promise that settles when no decision is in flight and no game is open
//   parseMessage(text) -> {room, lines}
//   tcpBrain({host, port}) -> Promise<brain function with .close() and .profile>   VESB frames out, VESP replies in
//   withProfile(factory, profile, loadSetOdds?) -> factory   the same BotPlayers with the model's spread odds and, for a
//       model that plays closed sheets by its guesses ('believed'), the set odds as BotPlayer's `beliefs` (it uses them
//       in closed games only). The files are loaded at once, so a missing one stops the bot before its first game.
//
// Message order on a real server (observed): for every position the room's log lines arrive first and the request
// right after them. The client accepts either order: a request is answered once log lines that belong to the
// position (anything but room set-up, chat and html lines) have arrived since the last answer.
// Game folder (reading 8): <gamesDir>/<room>/ battle.log, decisions.jsonl, sent.jsonl, result.json, team.txt (the
// brain adds odds.jsonl); <gamesDir>/results.jsonl gets one line per counted game; <gamesDir>/messages.jsonl every
// message the bot sent.

const fs = require('node:fs');
const net = require('node:net');
const path = require('node:path');
const crypto = require('node:crypto');
const {Ladder} = require('./ladder');
const {warningLine} = require('./warning');
const {BotPlayer, decisionRecord} = require('./pipeline');

const FORMATS = ['gen9championsvgc2026regmd', 'gen9championsvgc2026regmdbo3'];
const CHAT = new Set(['c', 'c:', 'chat']);
const NON_POSITION = new Set(['', 't:', 'j', 'J', 'l', 'L', 'n', 'N', 'c', 'c:', 'raw', 'html', 'uhtml', 'uhtmlchange',
	'init', 'title', 'player', 'gametype', 'gen', 'tier', 'rule', 'request', 'error', 'sentchoice', 'inactive',
	'inactiveoff', 'tempnotify', 'tempnotifyoff', 'cantleave', 'allowleave', 'fieldhtml', 'controlshtml', 'bigerror',
	'askreg', 'badge', 'notify', 'popup', 'pm', 'showteam', 'timestamp', 'deinit', 'expire', 'raw']);
const MAX_REDO = 8;
const REDO_DELAY_MS = 300;

const toID = s => String(s || '').toLowerCase().replace(/[^a-z0-9]+/g, '');
// a legal option: BotPlayer gives the choice strings themselves; the test stand-ins give {choice}
const choiceText = x => {
	const c = typeof x === 'string' ? x : x && x.choice;
	if (typeof c !== 'string' || !c) throw new Error(`a legal option without a choice: ${JSON.stringify(x)}`);
	return c;
};
const lineType = line => (line.startsWith('|') ? line.split('|', 2)[1] : null);

function parseMessage(text) {
	if (text.startsWith('>')) {
		const nl = text.indexOf('\n');
		if (nl < 0) return {room: text.slice(1), lines: []};
		return {room: text.slice(1, nl), lines: text.slice(nl + 1).split('\n')};
	}
	return {room: '', lines: text.split('\n')};
}

function sha256(buf) {
	return crypto.createHash('sha256').update(buf).digest('hex');
}

/** What kind of choice this is, from the request and the choice text (for the saved decisions and 8.2b). */
function describeChoice(request, choice) {
	const out = {preview: !!request.teamPreview, both: false, targeted: false, switch: false, mega: false,
		forced: !!request.forceSwitch};
	if (out.preview) return out;
	const parts = String(choice).split(',').map(s => s.trim());
	const acting = parts.filter(p => p && !p.startsWith('pass'));
	out.both = acting.length === 2;
	for (const p of acting) {
		const m = p.split(/\s+/);
		if (m[0] === 'switch') out.switch = true;
		if (m[0] === 'move') {
			if (m.includes('mega') || m.includes('megax') || m.includes('megay')) out.mega = true;
			if (m[2] !== undefined && /^-?\d+$/.test(m[2])) out.targeted = true;
		}
	}
	return out;
}

function withProfile(factory, profile, loadSetOdds = file => require('../belief').loadSetOdds(file)) {
	if (!profile || !factory) return factory;
	const {loadTable} = require('../calc/odds');
	const table = loadTable(profile.buckets);
	const beliefs = profile.closed === 'believed' ? {odds: loadSetOdds(profile.sets)} : null;
	return options => {
		const p = factory(options);
		if (!p.factPath) return p;               // a stand-in without the calculator has no odds
		return new BotPlayer({...options, calc: p.calc, encoder: p.encoder, factPath: p.factPath, table, ...(beliefs && {beliefs})});
	};
}

class Game {
	constructor(room, format, team) {
		this.room = room;
		this.id = room;               // its name for the brain and the saved files, kept if the server renames the room
		this.format = format;
		this.team = team;
		this.side = null;
		this.pipeline = null;
		this.turn = 0;
		this.q = 0;
		this.request = null;          // the latest request that still needs an answer
		this.answered = null;         // rqid of the last answer sent
		this.lastChoice = null;
		this.pendingChose = null;     // the last choice sent, told to the pipeline once it was not refused
		this.positionSeen = false;    // position lines arrived since the last answer
		this.deciding = false;
		this.queued = false;
		this.refused = new Map();     // rqid -> Set of refused choices
		this.redo = new Map();        // rqid -> attempts
		this.redoTimer = null;
		this.sheets = 'unknown';      // unknown | waiting | open | closed
		this.sheetsReason = null;
		this.sheetTimer = null;
		this.accepted = false;
		this.warned = false;
		this.ended = null;            // 'win' | 'tie' | 'forfeit' | 'left'
		this.winner = null;
		this.opponentName = null;
		this.oppSide = null;
		this.opponentLeft = false;
		this.forfeitBy = null;
		this.myName = null;
		this.oppTeam = null;
		this.oppSpecies = [];
		this.dir = null;
		this.turnsSeen = 0;
		this.stats = {decisions: 0, forced: 0};
		this.timeouts = 0;
		this.readyAt = null;
		this.startedAt = Date.now();
		this.finished = false;
	}
}

class BotClient {
	constructor({url, name, password = null, loginServer = null, brain, pipelineFactory, teams, chat = true,
		warn = true, gamesDir = null, formats = FORMATS, sheetWaitMs = 60000, log = null, recordInputs = false,
		ladder = null}) {
		this.url = url;
		this.name = name;
		this.password = password;
		this.loginServer = loginServer;
		this.brain = brain;
		this.pipelineFactory = withProfile(pipelineFactory, brain && brain.profile);
		this.trainedClosed = !!(brain && brain.profile && brain.profile.closed === 'believed');
		this.teams = teams;
		this.chat = chat;
		this.warn = warn;
		this.gamesDir = gamesDir;
		this.formats = formats.map(toID);
		this.sheetWaitMs = sheetWaitMs;
		this.log = log;
		this.recordInputs = !!recordInputs;   // development: the full model inputs of each decision, for 8.4a's report
		this.ws = null;
		this.games = new Map();
		this.lastTeam = null;
		this.lastTeamMeta = null;
		this.loggedIn = false;
		this.inflight = 0;
		this.waiters = [];
		this.confirmed = new Set();
		this.loginError = null;
		this.stats = {games: 0, errors: 0, invalid: 0, refusedUnavailable: 0, timeouts: 0, chatLines: 0,
			sheetsDenied: 0, sheetsNoAnswer: 0, decisions: 0, defaults: 0, rejectedChallenges: 0};
		this._ready = null;
		this._readyResolve = null;
		this._readyReject = null;
		this.ladder = ladder ? new Ladder(this, ladder) : null;
		if (this.gamesDir) fs.mkdirSync(this.gamesDir, {recursive: true});
	}

	// ---- connection -------------------------------------------------------------------------------------------

	connect() {
		this._ready = new Promise((resolve, reject) => { this._readyResolve = resolve; this._readyReject = reject; });
		this.ws = new WebSocket(this.url);
		this.ws.onmessage = e => {
			try { this.handle(String(e.data)); } catch (err) { this._error('handle', err); }
		};
		this.ws.onerror = () => { if (!this.loggedIn) this._readyReject(new Error(`cannot connect to ${this.url}`)); };
		this.ws.onclose = () => { if (!this.loggedIn) this._readyReject(new Error('connection closed before login')); };
		return this._ready;
	}

	close() {
		if (this.ladder) this.ladder.close();
		for (const g of this.games.values()) { clearTimeout(g.redoTimer); clearTimeout(g.sheetTimer); }
		try { if (this.ws) this.ws.close(); } catch {}
	}

	send(text) {
		this._record(null, text);
		if (this.ws && this.ws.readyState === 1) this.ws.send(text);
	}

	sendRoom(room, text) {
		this.send(`${room}|${text}`);
	}

	_record(room, raw) {
		if (!this.gamesDir) return;
		// a login's signed assertion (live mode) is a short-lived credential: it is sent, never written down
		const text = raw.replace(/^\|\/trn ([^,]*),(\d+),.+$/s, (m, nm, n) => `|/trn ${nm},${n},<assertion not recorded>`);
		const r = text.startsWith('|') ? '' : text.split('|', 1)[0];
		try { fs.appendFileSync(path.join(this.gamesDir, 'messages.jsonl'), JSON.stringify({t: Date.now(), room: r, text}) + '\n'); } catch {}
		const g = r && this.games.get(r);
		if (g && g.dir) {
			try { fs.appendFileSync(path.join(g.dir, 'sent.jsonl'), JSON.stringify({t: Date.now(), msg: `${r}|${text.slice(r.length + 1)}`}) + '\n'); } catch {}
		}
	}

	_error(where, err) {
		this.stats.errors++;
		if (this.log) this.log(`error in ${where}: ${err && err.stack || err}`);
		if (this.ladder && where !== 'warning') {      // a warning is only a chat line
			this.ladder.trouble(where === 'decide' ? 'the bot could not choose a move by itself (see the log)'
				: `an error in the bot (${where}): ${err && err.message || err}`);
		}
	}

	// ---- messages ---------------------------------------------------------------------------------------------

	handle(text) {
		const {room, lines} = parseMessage(text);
		if (!room) return this._global(lines);
		if (room.startsWith('battle-')) return this._battle(room, lines);
		return this._otherRoom(room, lines);
	}

	_global(lines) {
		for (const line of lines) {
			if (!line.startsWith('|')) continue;
			const parts = line.split('|');
			switch (parts[1]) {
			case 'challstr':
				this._login(parts.slice(2).join('|'));
				break;
			case 'updateuser': {
				const nm = parts[2].replace(/^[^A-Za-z0-9]+/, '');
				if (parts[3] === '1' && toID(nm) === toID(this.name)) {
					this.loggedIn = true;
					if (this._readyResolve) this._readyResolve();
					if (this.ladder) this.ladder.loggedIn(parts.slice(5).join('|'));
				}
				break;
			}
			case 'nametaken':
				this.loginError = parts.slice(3).join('|');
				if (this._readyReject) this._readyReject(new Error(`login refused: ${this.loginError}`));
				break;
			case 'pm':
				this._pm(parts[2], parts[3], parts.slice(4).join('|'));
				break;
			case 'popup':
				if (this.log) this.log(`popup: ${parts.slice(2).join('|')}`);
				if (this.ladder) this.ladder.popup(parts.slice(2).join('|'));
				break;
			case 'updatesearch':
				if (this.ladder) this.ladder.updateSearch(parts.slice(2).join('|'));
				break;
			default:
			}
		}
	}

	async _login(challstr) {
		try {
			if (this.password && this.loginServer) {
				const assertion = await this._assertion(challstr);
				this.send(`|/trn ${this.name},0,${assertion}`);
			} else {
				this.send(`|/trn ${this.name},0,`);
			}
		} catch (e) {
			this._error('login', e);
			if (this._readyReject) this._readyReject(e);
		}
	}

	/** The login server's signed assertion for the challenge string. The password goes only into this one request. */
	async _assertion(challstr) {
		const body = new URLSearchParams({act: 'login', name: this.name, pass: this.password, challstr});
		const res = await fetch(this.loginServer, {method: 'POST', body});
		const text = await res.text();
		const json = JSON.parse(text.startsWith(']') ? text.slice(1) : text);
		const a = json.assertion;
		if (!a || a.startsWith(';')) throw new Error('the login server refused the login');
		return a;
	}

	_pm(from, to, body) {
		const sender = from.replace(/^[^A-Za-z0-9]+/, '');
		const receiver = to.replace(/^[^A-Za-z0-9]+/, '');
		if (toID(receiver) !== toID(this.name) || toID(sender) === toID(this.name)) return;
		if (!body.startsWith('/challenge ')) return;
		const format = toID(body.slice('/challenge '.length).split('|')[0]);
		if (this.ladder || !this.formats.includes(format) || body.includes('@@@')) {
			this.stats.rejectedChallenges++;
			this.send(`|/reject ${sender}`);
			return;
		}
		this.uploadTeam(format, sender);
		this.send(`|/accept ${sender}`);
	}

	/** Chooses the team of the next battle and gives it to the server. */
	uploadTeam(format, opponent) {
		let team = typeof this.teams === 'function' ? this.teams({format, opponent}) : this.teams;
		let meta = null;
		if (team && typeof team === 'object') { meta = team.meta || null; team = team.team; }
		this.lastTeam = team;
		this.lastTeamMeta = meta;
		this.send(`|/utm ${team}`);
	}

	_otherRoom(room, lines) {
		if (this.ladder) this.ladder.setRoom(room, lines);
		for (const line of lines) {
			const m = line.match(/value="(\/msgroom [^"]*\/confirmready)"/);
			if (m && !line.includes('disabled')) {
				const key = `${m[1]}|${(line.match(/ready for game (\d+)/) || [])[1] || ''}`;
				if (this.confirmed.has(key)) continue;
				this.confirmed.add(key);
				this.send(`|${m[1]}`);
			}
		}
	}

	_battle(room, lines) {
		let game = this.games.get(room);
		if (!game) game = this._newGame(room);
		const renamed = this.ladder && lines[0] && lines[0].match(/^\|noinit\|rename\|([^|]+)/);
		if (renamed) {      // a player hid the battle: the server goes on with it under a new name
			this.games.delete(room);
			game.room = renamed[1];
			this.games.set(game.room, game);
			// a choice sent at that moment went to the old name and was lost: send it again (a second copy does nothing)
			const pc = game.pendingChose;
			if (pc) this.sendRoom(game.room, `/choose ${pc.choice}|${pc.rqid}`);
			return;
		}
		if (this.gamesDir && game.dir) {
			try { fs.appendFileSync(path.join(game.dir, 'battle.log'), lines.join('\n') + '\n'); } catch {}
		}
		const feedLines = [];
		let requestLine = null;
		for (const line of lines) {
			const type = lineType(line);
			if (type === 'request') { requestLine = line; continue; }
			if (type === 'error') { this._gameError(game, line.slice('|error|'.length)); continue; }
			this._observe(game, line, type);
			if (type === 'showteam' && game.sheets === 'closed' && line.split('|')[2] === game.oppSide) continue;
			feedLines.push(line);
			if (type !== null && !NON_POSITION.has(type)) game.positionSeen = true;
			if (type === 'turn') game.turn = +line.split('|')[2] || game.turn;
		}
		if (game.positionSeen) this._flushChose(game);
		if (feedLines.length && game.pipeline) game.pipeline.feed(feedLines);
		if (requestLine) this._request(game, requestLine.slice('|request|'.length));
		if (game.opponentLeft && !game.ended) this._left(game);
		if (game.ended && !game.finished) this._finish(game);
		else this._maybeDecide(game);
	}

	/**
	 * Tells the pipeline the bot's own last choice (BotPlayer.chose: which of its Pokémon a switch brings in, its
	 * queued moves) once it is known not to be refused: before the lines of the position it led to are fed. A
	 * refused choice ([Unavailable choice] / [Invalid choice] comes back before any such line) is never told.
	 */
	_flushChose(game) {
		const pc = game.pendingChose;
		game.pendingChose = null;
		if (pc && game.pipeline && typeof game.pipeline.chose === 'function') {
			try { game.pipeline.chose(pc.choice, pc.request); } catch (e) { this._error('chose', e); }
		}
	}

	_newGame(room) {
		const format = room.replace(/^battle-/, '').replace(/-\d+(-[a-z0-9]+pw)?$/, '');
		const team = this.lastTeam || (typeof this.teams === 'function' ? (() => {
			const t = this.teams({format, opponent: null});
			return t && typeof t === 'object' ? t.team : t;
		})() : this.teams);
		const game = new Game(room, format, team);
		game.myName = this.name;
		this.games.set(room, game);
		this.stats.games++;
		game.pipeline = this.pipelineFactory({team, rules: 'open'});
		if (this.gamesDir) {
			game.dir = path.join(this.gamesDir, room);
			fs.mkdirSync(game.dir, {recursive: true});
			if (team) fs.writeFileSync(path.join(game.dir, 'team.txt'), String(team) + '\n');
			if (this.lastTeamMeta) fs.writeFileSync(path.join(game.dir, 'team-meta.json'), JSON.stringify(this.lastTeamMeta) + '\n');
		}
		if (this.ladder) this.ladder.battle(game);
		return game;
	}

	/** Lines that change what the client itself must do (sides, sheets, end of game). */
	_observe(game, line, type) {
		const parts = line.split('|');
		if (this.ladder) this.ladder.battleLine(game, line);
		if (CHAT.has(type)) return;           // a player can type any of the sentences read below
		if (/rejected open team sheets/.test(line)) this._sheetsResolved(game, 'closed', 'denied');
		if (/ forfeited\.$/.test(line)) game.forfeitBy = line.replace(/^\|-message\|/, '').replace(/ forfeited\.$/, '');
		if (/ lost due to inactivity/.test(line) && toID(line).includes(toID(this.name))) { game.timeouts++; this.stats.timeouts++; }
		switch (type) {
		case 'player': {
			const side = parts[2];
			const nm = parts[3] || '';
			if (nm && toID(nm) === toID(this.name)) {
				game.side = side;
				game.oppSide = side === 'p1' ? 'p2' : 'p1';
			} else if (nm) {
				game.opponentName = nm;
				game.oppSide = side;
			} else if (game.opponentName && side === game.oppSide && !game.ended && !this.ladder) {
				game.opponentLeft = true;      // the human gave up the seat (in a rated game: may still come back)
			}
			break;
		}
		case 'uhtml':
			if (parts[2] === 'otsrequest' && !game.accepted && game.sheets === 'unknown') this._acceptSheets(game);
			break;
		case 'showteam':
			if (parts[2] === game.oppSide) {
				game.oppTeam = parts.slice(3).join('|');
				if (game.sheets === 'waiting' || game.sheets === 'unknown') this._sheetsResolved(game, 'open', null);
			}
			break;
		case 'poke':
			if (parts[2] === game.oppSide) game.oppSpecies.push(parts[3].split(',')[0]);
			break;
		case 'turn':
			game.turnsSeen++;
			break;
		case 'win':
			game.winner = parts[2] || null;
			game.ended = game.forfeitBy ? 'forfeit' : 'win';
			break;
		case 'tie':
			game.ended = 'tie';
			break;
		default:
		}
	}

	// ---- open team sheets (Bo1) -------------------------------------------------------------------------------

	_acceptSheets(game) {
		game.accepted = true;
		game.sheets = 'waiting';
		this.sendRoom(game.room, '/acceptopenteamsheets');
		game.sheetTimer = setTimeout(() => {
			if (game.sheets === 'waiting') this._sheetsResolved(game, 'closed', 'no_answer');
		}, this.sheetWaitMs);
		if (game.sheetTimer.unref) game.sheetTimer.unref();
	}

	_sheetsResolved(game, state, reason) {
		if (game.sheets === state || game.sheets === 'closed') return;
		clearTimeout(game.sheetTimer);
		game.sheets = state;
		game.sheetsReason = reason;
		if (state === 'closed') {
			if (reason === 'denied') this.stats.sheetsDenied++;
			else this.stats.sheetsNoAnswer++;
			if (game.pipeline && game.pipeline.setRules) game.pipeline.setRules('closed');
		}
		this._maybeDecide(game);
	}

	// ---- requests and decisions -------------------------------------------------------------------------------

	_request(game, json) {
		if (!json || json === 'null') return;
		let request;
		try { request = JSON.parse(json); } catch (e) { this._error('request', e); return; }
		if (request.wait) return;
		if (request.side && request.side.id && !game.side) game.side = request.side.id;
		const rqid = request.rqid;
		if (rqid !== game.answered) this._flushChose(game);
		if (rqid !== undefined && rqid === game.answered) {
			// the same request sent again after a refusal: ask again at once
			if (game.redoTimer) {
				clearTimeout(game.redoTimer);
				game.redoTimer = null;
				game.request = request;
				game.readyAt = Date.now();
				this._decide(game, true);
			}
			return;
		}
		game.request = request;
		game.readyAt = null;
		if (game.positionSeen) game.readyAt = Date.now();
	}

	_maybeDecide(game) {
		if (!game.request || game.finished || game.ended) return;
		if (!game.positionSeen) return;
		if (game.request.teamPreview && game.sheets === 'waiting') return;
		if (!game.readyAt) game.readyAt = Date.now();
		this._decide(game, false);
	}

	_decide(game, redo) {
		if (game.deciding) { game.queued = true; return; }
		const request = game.request;
		if (!request) return;
		game.request = null;
		game.deciding = true;
		this.inflight++;
		this._decideAsync(game, request, redo).catch(e => {
			this._error('decide', e);
			this._fallback(game, request);
		}).finally(() => {
			game.deciding = false;
			this.inflight--;
			if (game.queued) { game.queued = false; this._maybeDecide(game); }
			this._settle();
		});
	}

	_fallback(game, request) {
		this.stats.defaults++;
		game.answered = request.rqid;
		game.lastChoice = {rqid: request.rqid, choice: 'default', request};
		this.sendRoom(game.room, `/choose default|${request.rqid}`);
	}

	async _decideAsync(game, request, redo) {
		const t0 = game.readyAt || Date.now();
		const refused = [...(game.refused.get(request.rqid) || [])];
		const pipe = game.pipeline;
		if (request.teamPreview && !game.warned) await this._warn(game);
		const out = pipe.decide(request, {refused});
		let choice;
		let reply = null;
		if (!out.n) {
			this.stats.defaults++;
			if (this.ladder) this.ladder.trouble('the bot could not choose a move by itself: it found no legal choice');
			choice = 'default';
		} else if (out.n === 1) {
			choice = choiceText(out.legal[0]);
		} else {
			const rules = game.sheets === 'closed' ? 'closed' : 'open';
			const head = {t: 'decide', g: game.id, q: game.q, n: out.n, kind: out.kind === 'preview' ? 'preview' : 'turn',
				turn: game.turn, rules};
			reply = await this.brain({head, block: out.block});
			// anything but a proper answer is an error (counted; the game goes on with Showdown's default choice)
			if (!reply || reply.t === 'error' || !Number.isInteger(reply.i) || reply.i < 0 || reply.i >= out.n) {
				throw new Error(`the brain did not answer decision ${game.q} of ${game.room}: ${JSON.stringify(reply).slice(0, 300)}`);
			}
			choice = choiceText(out.legal[reply.i]);
			if (this.chat && reply && reply.chat) {
				this.sendRoom(game.room, reply.chat);
				this.stats.chatLines++;
			}
		}
		const q = game.q++;
		game.answered = request.rqid;
		game.lastChoice = {rqid: request.rqid, choice, request};
		game.positionSeen = false;
		game.readyAt = null;
		this.sendRoom(game.room, `/choose ${choice}|${request.rqid}`);
		game.pendingChose = {rqid: request.rqid, choice, request};
		const replyMs = Date.now() - t0;
		game.stats.decisions++;
		this.stats.decisions++;
		if (game.dir) {
			const d = describeChoice(request, choice);
			const closed = game.sheets === 'closed';
			// the 8.4a record (pipeline.js decisionRecord: kind, n, legal, block/facts/obs4/opts4 hashes) plus the rest
			const rec = {q, side: game.side, ...decisionRecord(out), turn: game.turn,
				request_kind: request.teamPreview ? 'preview' : request.forceSwitch ? 'forceswitch' : 'move',
				rqid: request.rqid, choice, i: reply ? reply.i : 0, value: reply ? reply.value : null, refused,
				rules: closed ? 'closed' : 'open', off_training: closed && !this.trainedClosed,
				nature_filtered: out.natureFiltered === undefined ? null : out.natureFiltered,
				natureFiltered: out.natureFiltered === undefined ? null : out.natureFiltered,
				not_computed: out.notComputed === undefined ? null : out.notComputed,
				unmarked_facts: out.unmarkedFacts === undefined ? null : out.unmarkedFacts, reply_s: replyMs / 1000,
				orders_unknown: pipe.narrowing && Number.isInteger(pipe.narrowing.ordersUnknown) ? pipe.narrowing.ordersUnknown : null,
				block_len: out.block ? out.block.length : 0, reply_ms: replyMs, redo: !!redo, ...d};
			try { fs.appendFileSync(path.join(game.dir, 'decisions.jsonl'), JSON.stringify(rec) + '\n'); } catch {}
			if (this.recordInputs) {
				try {
					fs.appendFileSync(path.join(game.dir, 'inputs.jsonl'), JSON.stringify({q, rqid: request.rqid, obs4: out.obs4 || null,
						opts4: out.opts4 || null, facts: out.facts || null}) + '\n');
				} catch {}
			}
		}
	}

	async _warn(game) {
		game.warned = true;
		if (!this.chat || !this.warn) return;
		let line = null;
		try {
			if (game.oppTeam) line = warningLine(game.oppTeam);
			else if (game.oppSpecies.length) line = warningLine(game.oppSpecies.map(species => ({species, moves: []})));
		} catch (e) { this._error('warning', e); }
		if (line) {
			this.sendRoom(game.room, line);
			this.stats.chatLines++;
		}
	}

	_gameError(game, text) {
		if (/nothing to choose/i.test(text)) return;
		if (this.ladder && /too late to/i.test(text)) return;      // the second copy after a rename came after the turn
		const last = game.lastChoice;
		if (last && game.pendingChose && game.pendingChose.rqid === last.rqid) game.pendingChose = null;   // refused
		const unavailable = text.startsWith('[Unavailable choice]');
		if (unavailable) this.stats.refusedUnavailable++;
		else this.stats.invalid++;
		if (this.log) this.log(`server error in ${game.room}: ${text}`);
		if (!last) return;
		const set = game.refused.get(last.rqid) || new Set();
		set.add(last.choice);
		game.refused.set(last.rqid, set);
		const attempts = (game.redo.get(last.rqid) || 0) + 1;
		game.redo.set(last.rqid, attempts);
		if (last.choice === 'default' || attempts > MAX_REDO) return;
		clearTimeout(game.redoTimer);
		game.redoTimer = setTimeout(() => {
			game.redoTimer = null;
			game.request = last.request;
			game.answered = null;
			game.readyAt = Date.now();
			this._decide(game, true);
		}, REDO_DELAY_MS);
	}

	// ---- end of game ------------------------------------------------------------------------------------------

	_finish(game) {
		if (game.finished) return;
		game.finished = true;
		clearTimeout(game.redoTimer);
		clearTimeout(game.sheetTimer);
		const ended = game.ended;
		const counted = ended === 'win' || ended === 'tie';
		const closed = game.sheets === 'closed';
		// a closed-sheet game is played from what preview and the battle showed: inputs V1 never trained on (user
		// decision 2026-12-18), so it is flagged off-training everywhere and reported apart; not for a model that
		// trained on closed sheets
		const result = {room: game.room, format: game.format, bot: this.name, side: game.side, winner: game.winner,
			ended, sheets: closed ? 'closed' : 'open', off_training: closed && !this.trainedClosed, sheets_reason: game.sheetsReason,
			counted, turns: game.turn, decisions: game.stats.decisions, timeouts: game.timeouts,
			opponent: game.opponentName, team: game.team ? String(game.team) : null};
		game.result = result;
		if (game.dir) {
			fs.writeFileSync(path.join(game.dir, 'result.json'), JSON.stringify(result, null, 1) + '\n');
			fs.writeFileSync(path.join(game.dir, 'meta.json'), JSON.stringify({side: game.side, closed}) + '\n');
			if (counted) {
				fs.appendFileSync(path.join(this.gamesDir, 'results.jsonl'),
					JSON.stringify({room: game.room, format: game.format, bot: this.name, side: game.side, winner: game.winner,
						won: game.winner !== null && toID(game.winner) === toID(this.name), ended, sheets: closed ? 'closed' : 'open',
						off_training: closed && !this.trainedClosed, t: Date.now()}) + '\n');
			}
		}
		if (this.onGameEnd) this.onGameEnd(result);
		if (this.ladder) this.ladder.battleEnded(game);
		this._settle();
	}

	/** Called when the opponent's seat is emptied before the game ended (the human left). */
	_left(game) {
		if (game.finished) return;
		game.ended = 'left';
		this._finish(game);
	}

	idle() {
		return new Promise(resolve => {
			const open = [...this.games.values()].some(g => !g.finished);
			if (!this.inflight && !open) return resolve();
			this.waiters.push(resolve);
		});
	}

	_settle() {
		if (this.inflight) return;
		const open = [...this.games.values()].some(g => !g.finished);
		if (open) return;
		const w = this.waiters.splice(0);
		for (const r of w) r();
	}
}

// ---- the real brain: the model in another process, over TCP on this Mac ---------------------------------------

async function tcpBrain({host = '127.0.0.1', port}) {
	const protocol = require('../protocol');
	const sock = net.connect(port, host);
	await new Promise((resolve, reject) => { sock.once('connect', resolve); sock.once('error', reject); });
	sock.setNoDelay(true);
	const dec = new protocol.FrameDecoder();
	const pending = new Map();
	sock.on('data', chunk => {
		for (const msg of dec.push(chunk)) {
			const key = `${msg.g}|${msg.q}`;
			const p = pending.get(key);
			if (p) { pending.delete(key); p.resolve(msg); }
		}
	});
	const fail = err => { for (const p of pending.values()) p.reject(err); pending.clear(); };
	sock.on('error', fail);
	sock.on('close', () => fail(new Error('brain connection closed')));
	const fn = ({head, block}) => new Promise((resolve, reject) => {
		pending.set(`${head.g}|${head.q}`, {resolve, reject});
		sock.write(block ? protocol.encodeWithBlock(head, block) : protocol.encode(head));
	});
	fn.close = () => sock.destroy();
	const said = await new Promise((resolve, reject) => {
		pending.set('undefined|undefined', {resolve, reject});      // the one frame that belongs to no game
		sock.write(protocol.encode({t: 'profile'}));
	});
	if (said.t !== 'profile') {
		sock.destroy();
		throw new Error(`the brain did not say what the model reads: ${JSON.stringify(said).slice(0, 300)}`);
	}
	fn.profile = said.profile;
	return fn;
}

module.exports = {BotClient, parseMessage, tcpBrain, withProfile, describeChoice, FORMATS, toID};
