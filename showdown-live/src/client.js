'use strict';
// The Showdown bot client (checks 8.1, 8.2, 8.5, 8.8, 8.10, 8.11; docs/verification/phase-8.md, Part B).
//
// It logs into a Showdown server over Showdown's normal client protocol (Node's built-in WebSocket), accepts
// challenges in the two Reg M-D formats, plays each battle with a pipeline (the player's inputs, rebuilt from the
// messages) and a brain (the model), and saves every game.
//
//   new BotClient({url, name, password = null, loginServer = null, brain, pipelineFactory, teams, chat = true,
//                  warn = true, gamesDir = null, formats = [...two ids...], sheetWaitMs = 60000, log = null,
//                  ladder = null, model = null, modelSha = null})
//     brain: async ({head, block}) -> {i, value, chat}          (see tcpBrain below for the real one)
//         brain.profile, if any, is the model's input profile: every pipeline then plays with that model's odds (withProfile)
//         brain.lookAhead, if any, are the settings of a look-ahead (look_ahead.js, loaded only then)
//     pipelineFactory({team, rules}) -> object with feed(lines), setRules(r), decide(request, {refused}) -> {kind,
//         legal: [{choice}], n, block, facts, obs4, opts4, ...}, stats        (engine/src/bot/pipeline.js BotPlayer)
//     teams: a packed team, or a function ({format, opponent}) -> packed team | {team, meta}
//     ladder: {format, maxGames, rated, ...}: rated games and challenges, one game at a time (ladder.js); .ladder is
//         then the Ladder, and .onEvent, .onUnit, .onLadderGame and .onLadderEnd are called. Without it every challenge
//         in the two formats is accepted at once
//     model, modelSha: the model's label and weights hash, written with every game
//     vgc: {maxGames, ...}: the server is vgc.bot (vgc.js), which starts the battles itself; .ladder is then its Vgc. The
//         password is the bot's token, and there is no loginServer
//   .connect() -> Promise (logged in)      .close()     .handle(text) one server message (tests call it directly)
//   .send(text)      overridable; the real one writes to the websocket
//   .stats -> {games, errors, invalid, refusedUnavailable, timeouts, chatLines, sheetsDenied, sheetsNoAnswer,
//              decisions, defaults}
//   .onLost()        called once when the connection is lost after the login: closed, or silent for quietMs (60000) and
//       still silent probeWaitMs (30000) after a question; in a game a third of both. The ladder is told first (its .dropped)
//   .idle() -> Promise that settles when no decision is in flight and no game is open
//   parseMessage(text) -> {room, lines}
//   tcpBrain({host, port}) -> Promise<brain function with .close(), .profile and .lookAhead>   VESB frames out, VESP replies
//       in; .ask(frame, block) -> its answer, .tell(frame), .forget(g, q): for look_ahead.js
//   withProfile(factory, profile, loadSetOdds?) -> factory   the same BotPlayers with the model's spread odds and, for a
//       model that plays closed sheets by its guesses ('believed'), the set odds as BotPlayer's `beliefs` (it uses them
//       in closed games only). The files are loaded at once, so a missing one stops the bot before its first game.
//
// Message order on a real server (observed): for every position the room's log lines arrive first and the request
// right after them. The client accepts either order: a request is answered once log lines that belong to the
// position (anything but room set-up, chat and html lines) have arrived since the last answer.
// Game folder (reading 8): <gamesDir>/<room>/ battle.log, start.json (which model began it), decisions.jsonl,
// sent.jsonl, result.json, team.txt (the brain adds odds.jsonl); a game taken up again after a new login gets <room>-r2, -r3, ...; <gamesDir>/results.jsonl
// gets one line per counted game; <gamesDir>/messages.jsonl every message the bot sent.

const fs = require('node:fs');
const net = require('node:net');
const path = require('node:path');
const crypto = require('node:crypto');
const {Ladder} = require('./ladder');
const {Vgc} = require('./vgc');
const {warningLine} = require('./warning');
const {BotPlayer, decisionRecord} = require('../../engine/src/bot/pipeline');

const FORMATS = ['gen9championsvgc2026regmd', 'gen9championsvgc2026regmdbo3'];
const NON_POSITION = new Set(['', 't:', 'j', 'J', 'l', 'L', 'n', 'N', 'c', 'c:', 'raw', 'html', 'uhtml', 'uhtmlchange',
	'init', 'title', 'player', 'gametype', 'gen', 'tier', 'rule', 'request', 'error', 'sentchoice', 'inactive',
	'inactiveoff', 'tempnotify', 'tempnotifyoff', 'cantleave', 'allowleave', 'fieldhtml', 'controlshtml', 'bigerror',
	'askreg', 'badge', 'notify', 'popup', 'pm', 'showteam', 'timestamp', 'deinit', 'expire', 'noinit', 'hidelines',
	'unlink', ':', 'users', 'usercount', 'modaction']);
const ROOM = /^[a-z0-9-]+$/;             // a room id: some of them go back into what the client sends
const KEEP_GAMES = 20;                   // finished games kept for their late lines; older ones are left and forgotten
const LOGIN_TIMEOUT_MS = 30000;
const MAX_REDO = 8;
const REDO_DELAY_MS = 300;
const FAILED_IN_A_ROW = 3;               // so many games in a row with a failed move choice, and the bot plays no more on Showdown
const SHEETS_WAIT_LEFT_S = 30;           // with this little of its own time left, the bot waits no longer for the opponent's answer

const toID = s => String(s || '').toLowerCase().replace(/[^a-z0-9]+/g, '');
// a legal option: BotPlayer gives the choice strings themselves; the test stand-ins give {choice}
const choiceText = x => {
	const c = typeof x === 'string' ? x : x && x.choice;
	if (typeof c !== 'string' || !c) throw new Error(`a legal option without a choice: ${JSON.stringify(x)}`);
	return c;
};
const htmlText = s => s.replace(/&lt;/g, '<').replace(/&gt;/g, '>').replace(/&quot;/g, '"').replace(/&apos;|&#(?:39|x27);/g, "'")
	.replace(/&amp;/g, '&');
const lineType = line => (line.startsWith('|') ? line.split('|', 2)[1] : null);

function parseMessage(text) {
	if (text.startsWith('>')) {
		const nl = text.indexOf('\n');
		if (nl < 0) return {room: text.slice(1), lines: []};
		return {room: text.slice(1, nl), lines: text.slice(nl + 1).split('\n')};
	}
	return {room: '', lines: text.split('\n')};
}

/** text -> the same text with every written form of the password replaced (as it is, URL-, HTML- and JSON-encoded). */
function redactor(password) {
	if (!password) return text => text;
	// every encoder leaves other signs as they are, writes a space as %20 or +, and its hex digits large or small
	const all = encodeURIComponent(password).replace(/[!'()*~]/g, c => '%' + c.charCodeAt(0).toString(16).toUpperCase());
	const uri = ['', '*', "!'()*", '/'].flatMap(safe => [safe, safe + '~'])
		.map(safe => all.replace(/%[2-7][0-9A-F]/g, x => (safe.includes(String.fromCharCode(parseInt(x.slice(1), 16))) ? decodeURIComponent(x) : x)))
		.flatMap(u => [u, u.replace(/%20/g, '+')]).flatMap(u => [u, u.replace(/%[0-9A-F]{2}/g, x => x.toLowerCase())]);
	const html = password.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
	const json = JSON.stringify(password).slice(1, -1);
	const forms = [...new Set([password, ...uri, html, ...['&#39;', '&#x27;', '&apos;'].map(q => html.replace(/'/g, q)), json,
		json.replace(/[\u0080-\uffff]/g, c => '\\u' + c.charCodeAt(0).toString(16).padStart(4, '0'))])].sort((a, b) => b.length - a.length);
	return text => forms.reduce((t, f) => t.split(f).join('***'), String(text));
}

/** An error the caller must not try again: the account itself was turned down. */
function refused(message) {
	return Object.assign(new Error(message), {refused: true});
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

function withProfile(factory, profile, loadSetOdds = file => require('../../engine/src/belief').loadSetOdds(file)) {
	if (!profile || !factory) return factory;
	const {loadTable} = require('../../engine/src/calc/odds');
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
		this.rated = false;           // the server said |rated|
		this.format = format;
		this.team = team;
		this.side = null;
		this.pipeline = null;
		this.turn = 0;
		this.q = 0;
		this.model = null;            // who plays it, or who began it (resumedBy: who then finished it)
		this.modelSha = null;
		this.resumedBy = null;
		this.beganOffClosed = false;  // begun in an earlier session, by a model that did not train on closed sheets
		this.request = null;          // the latest request that still needs an answer
		this.answered = null;         // rqid of the last answer sent
		this.lastChoice = null;
		this.pendingChose = null;     // the last choice sent, told to the pipeline once it was not refused
		this.turnShown = false;       // the last line of the battle itself was |turn|
		this.positionSeen = false;    // position lines arrived since the last answer
		this.deciding = false;
		this.queued = false;
		this.refused = new Map();     // rqid -> Set of refused choices
		this.redo = new Map();        // rqid -> attempts
		this.redoTimer = null;
		this.sheets = 'unknown';      // unknown | waiting | open | closed
		this.sheetsReason = null;
		this.sheetTimer = null;
		this.answeredSheets = false;
		this.failedChoice = false;    // the bot could not choose a move by itself in it
		this.begun = false;           // team preview is over
		this.timeShort = false;       // the server warned that the bot's own time runs out
		this.warned = false;
		this.ended = null;            // 'win' | 'tie' | 'forfeit' | 'left'
		this.winner = null;
		this.opponentName = null;
		this.oppSide = null;
		this.opponentLeft = false;
		this.forfeitBy = null;
		this.myName = null;
		this.oppTeam = null;
		this.held = [];               // vgc.bot, a team handed out: the lines until the bot knows its team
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
		ladder = null, vgc = null, model = null, modelSha = null, quietMs = 60000, probeWaitMs = 30000}) {
		this.url = url;
		this.name = name;
		this.password = password;
		this.loginServer = loginServer;
		this.brain = brain;
		this.pipelineFactory = withProfile(pipelineFactory, brain && brain.profile);
		this.trainedClosed = !!(brain && brain.profile && brain.profile.closed === 'believed');
		this.look = brain && brain.lookAhead ? new (require('./look_ahead').LookAhead)({brain, settings: brain.lookAhead}) : null;
		this.teams = teams;
		this.chat = chat;
		this.warn = warn;
		this.gamesDir = gamesDir;
		this.formats = formats.map(toID);
		this.sheetWaitMs = sheetWaitMs;
		this.redact = redactor(password);
		this.log = log && (text => log(this.redact(text)));
		this.quietMs = quietMs;
		this.probeWaitMs = probeWaitMs;
		this.recordInputs = !!recordInputs;   // development: the full model inputs of each decision, for 8.4a's report
		this.model = model;
		this.modelSha = modelSha;
		this.ws = null;
		this.games = new Map();
		this.lastTeam = null;
		this.lastTeamMeta = null;
		this.loggedIn = false;
		this.inflight = 0;
		this.waiters = [];
		this.failedGames = 0;         // the last games in a row with a failed move choice
		this.confirmed = new Set();   // the "ready" buttons already answered
		this.loginError = null;
		this.stats = {games: 0, errors: 0, invalid: 0, refusedUnavailable: 0, timeouts: 0, chatLines: 0,
			sheetsDenied: 0, sheetsNoAnswer: 0, decisions: 0, defaults: 0, rejectedChallenges: 0};
		this._ready = null;
		this._readyResolve = null;
		this._readyReject = null;
		this.vgc = !!vgc;
		this.ladder = vgc ? new Vgc(this, vgc) : ladder ? new Ladder(this, ladder) : null;
		if (this.gamesDir) fs.mkdirSync(this.gamesDir, {recursive: true});
	}

	// ---- connection -------------------------------------------------------------------------------------------

	connect() {
		this._ready = new Promise((resolve, reject) => { this._readyResolve = resolve; this._readyReject = reject; });
		this.ws = new WebSocket(this.url);
		this.ws.onmessage = e => {
			this._heard = Date.now();
			this._probed = null;
			try { this.handle(String(e.data)); } catch (err) { this._error('handle', err); }
		};
		this.ws.onerror = () => { if (!this.loggedIn) this._readyReject(new Error(`cannot connect to ${this.url}`)); };
		this.ws.onclose = e => {
			if (this.vgc) this.ladder.closed(e.code, e.reason);
			if (this.loggedIn) this.lost();
			else this._readyReject(new Error('connection closed before login'));
		};
		return this._ready;
	}

	/**
	 * Notices a connection that died without a word (Wi-Fi gone, laptop asleep): when nothing was heard for quietMs, or
	 * the clock jumped, it asks the server for the bot's own details, which Showdown answers outside its chat limits;
	 * with nothing heard probeWaitMs later, the connection is given up. In a game both waits are a third as long: a turn
	 * lasts at most 55 seconds, and one that passes unnoticed is played by Showdown.
	 */
	_watch() {
		if (this._watching) return;
		const every = Math.max(10, Math.min(5000, this.quietMs / 12, this.probeWaitMs / 12));
		let last = this._heard = Date.now();
		this._probed = null;
		this._watching = setInterval(() => {
			const now = Date.now();
			const slept = now - last > every + 30000;
			last = now;
			const share = [...this.games.values()].some(g => !g.finished) ? 1 / 3 : 1;
			if (this._probed !== null && !slept) {
				if (now - this._probed >= this.probeWaitMs * share) this.lost('it stopped answering');
			} else if (slept || now - this._heard >= this.quietMs * share) {
				this._probed = now;
				if (this.ws && this.ws.readyState === 1) this.ws.send(this.vgc ? this.ladder.probe() : `|/cmd userdetails ${toID(this.name)}`);
			}
		}, every);
	}

	/** Nothing at all came from the server for `ms`. */
	silentFor(ms) {
		return this._heard !== undefined && Date.now() - this._heard >= ms;
	}

	/** The connection is gone, or as good as gone: said once. */
	lost(reason = null, unanswered = false) {
		if (this._lost) return;
		this._lost = true;
		clearInterval(this._watching);
		if (this.ladder) this.ladder.dropped(reason, unanswered);
		if (this.onLost) this.onLost();
	}

	close() {
		this._lost = true;
		clearInterval(this._watching);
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
		if (this.ladder && where !== 'warning' && where !== 'decide') {      // a warning is only a chat line; decide: _failedChoice
			this.ladder.trouble(`an error in the bot (${where}): ${err && err.message || err}`);
		}
	}

	/**
	 * The bot could not choose a move by itself: the game goes on with Showdown's default choice. One such game may be one
	 * rare position; FAILED_IN_A_ROW in a row (on vgc.bot: the first) mean a broken bot, which finishes the game and stops.
	 */
	_failedChoice(game, why) {
		if (game.failedChoice) return;
		game.failedChoice = true;
		this.failedGames++;
		if (!this.ladder) return;
		const most = this.vgc ? 1 : FAILED_IN_A_ROW;
		const said = `the bot could not choose a move by itself${why}`;
		if (this.failedGames >= most) this.ladder.trouble(most > 1 ? `${said}, in ${most} games in a row` : said);
		else if (this.log) this.log(`${said} in ${game.room}: it plays on, and stops after ${most} such games in a row (now ${this.failedGames})`);
	}

	// ---- messages ---------------------------------------------------------------------------------------------

	handle(text) {
		const {room, lines} = parseMessage(text);
		if (room && !ROOM.test(room)) return;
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
					if (this.ws) this._watch();
					if (this._readyResolve) this._readyResolve();
					if (this.ladder) this.ladder.loggedIn(parts.slice(5).join('|'));
				}
				break;
			}
			case 'nametaken':
				this.loginError = parts.slice(3).join('|');
				if (this._readyReject) {
					const e = new Error(`login refused: ${this.loginError}`);
					this._readyReject(this.vgc && this.ladder.later(this.loginError) ? e : refused(e.message));
				}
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
			} else if (this.vgc) {
				this.send(`|/trn ${this.name},0,${this.password}`);
				this.password = null;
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
		this.password = null;                 // one login, one use
		const where = `the login server (${new URL(this.loginServer).host})`;
		let res, text;
		try {
			res = await fetch(this.loginServer, {method: 'POST', body, signal: AbortSignal.timeout(LOGIN_TIMEOUT_MS)});
			text = await res.text();
		} catch (e) {
			const why = (e.cause && (e.cause.code || e.cause.message)) || e.message;
			throw new Error(this.redact(`cannot reach ${where}: ${why}`));
		}
		let json = null;
		try { json = JSON.parse(text.startsWith(']') ? text.slice(1) : text); } catch {}
		// a page instead of data, or nothing: the login server is in trouble, which says nothing about the account
		if (!json || typeof json !== 'object') throw new Error(`${where} gave no proper answer (HTTP ${res.status}); it may be down`);
		const a = json.assertion;
		if (typeof a !== 'string' || !a || a.startsWith(';')) {
			throw refused(this.redact(`the login server refused the login${a && a[1] === ';' ? `: ${a.slice(2)}` : ' (is the password right?)'}`).slice(0, 500));
		}
		return a;
	}

	_pm(from, to, body) {
		const sender = from.replace(/^[^A-Za-z0-9]+/, '');
		const receiver = to.replace(/^[^A-Za-z0-9]+/, '');
		// a challenge taken off the list (withdrawn, or accepted) may be said in either direction
		if (this.ladder && body.trim() === '/challenge') return this.ladder.challenge(toID(sender) === toID(this.name) ? receiver : sender, null);
		if (toID(receiver) !== toID(this.name) || toID(sender) === toID(this.name)) return;
		if (!body.startsWith('/challenge ')) return;
		const format = toID(body.slice('/challenge '.length).split('|')[0]);
		if (!toID(sender)) return;
		if (this.ladder) return this.ladder.challenge(sender, format, body);
		if (!this.formats.includes(format) || body.includes('@@@')) {
			this.stats.rejectedChallenges++;
			this.send(`|/reject ${toID(sender)}`);
			return;
		}
		this.uploadTeam(format, sender);
		this.send(`|/accept ${toID(sender)}`);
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
		if (!room.startsWith('game-bestof')) return;
		for (const line of lines) {
			// The "I'm ready!" button between two games of a set, as Showdown sends it (server/room-battle-bestof.ts), to this
			// player alone. The name field of a person's line is never a bare "~", and the text is never sent back.
			if (!line.startsWith('|c|~|/uhtml controls,') || !line.includes(`value="/msgroom ${room},/confirmready"`)) continue;
			const key = `${room}|${(line.match(/ready for game (\d+)/) || [])[1] || ''}`;
			if (this.confirmed.has(key)) continue;
			this.confirmed.add(key);
			if (this.confirmed.size > 100) this.confirmed.delete(this.confirmed.values().next().value);
			this.send(`|/msgroom ${room},/confirmready`);
		}
	}

	_battle(room, lines) {
		let game = this.games.get(room);
		if (!game) {
			if (!lines.some(l => l.startsWith('|init|'))) return;      // a late line of a room left long ago, or no room at all
			game = this._newGame(room);
		}
		const renamed = this.ladder && lines[0] && lines[0].match(/^\|noinit\|rename\|(battle-[a-z0-9-]+)(?:\||$)/);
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
		if (!game.pipeline && !game.finished) {
			const team = this.ladder.dealt(game, lines);
			if (team) this._dealt(game, team);
		}
		const feedLines = [];
		let requestLine = null;
		for (const line of lines) {
			const type = lineType(line);
			if (type === 'request') { requestLine = line; continue; }
			if (type === 'error') { this._gameError(game, line.slice('|error|'.length)); continue; }
			this._observe(game, line, type);
			if (type === 'showteam' && game.sheets === 'closed' && line.split('|')[2] === game.oppSide) continue;
			if (this._isPlay(game, line, type)) feedLines.push(line);
			if (type !== null && !NON_POSITION.has(type)) game.positionSeen = true;
			if (type === 'turn') game.turn = +line.split('|')[2] || game.turn;
		}
		if (game.positionSeen) this._flushChose(game);
		if (feedLines.length && game.pipeline) game.pipeline.feed(feedLines);
		else if (!game.finished) game.held.push(...feedLines);
		if (requestLine) this._request(game, requestLine.slice('|request|'.length));
		// (only now: after a new login all lines so far come at once, and a later one may show the sheets)
		if (game.timeShort && game.sheets === 'waiting') this._sheetsResolved(game, 'closed', 'no_answer');
		if (game.opponentLeft && !game.ended) this._left(game);
		if (game.ended && !game.finished) this._finish(game);
		else this._maybeDecide(game);
	}

	/**
	 * Is this line the battle's own? Once a turn has begun, the room adds lines the simulator never wrote: |player| when a
	 * player leaves and comes back (this bot too, after a lost connection), "||text", a hint after |turn|. Fed to the
	 * pipeline they would read as if the turn were already under way. The battle's next lines begin with a bare "|".
	 */
	_isPlay(game, line, type) {
		if (line === '|') game.turnShown = false;
		if (game.turnShown || (game.turn > 0 && type === 'player') || (type === '' && line !== '|')) return false;
		if (type === 'turn') game.turnShown = true;
		return true;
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
		const dealt = this.vgc && this.ladder.deals(format);
		const team = dealt ? null : this.lastTeam || (typeof this.teams === 'function' ? (() => {
			const t = this.teams({format, opponent: null});
			return t && typeof t === 'object' ? t.team : t;
		})() : this.teams);
		const game = new Game(room, format, team);
		game.myName = this.name;
		const began = this.startedBy(room);
		Object.assign(game, this.credit(began));
		game.beganOffClosed = !!began && !began.trainedClosed;
		this.games.set(room, game);
		this.stats.games++;
		if (!dealt) game.pipeline = this.pipelineFactory({team, rules: 'open'});
		if (this.gamesDir) {
			for (let n = 2; fs.existsSync(path.join(this.gamesDir, game.id, 'battle.log')); n++) game.id = `${room}-r${n}`;
			game.dir = path.join(this.gamesDir, game.id);
			fs.mkdirSync(game.dir, {recursive: true});
			fs.writeFileSync(path.join(game.dir, 'start.json'), JSON.stringify({t: game.startedAt, model: game.model, model_sha: game.modelSha,
				trained_closed: this.trainedClosed, ...(game.resumedBy ? {resumed_by: game.resumedBy} : {})}) + '\n');
			if (team) fs.writeFileSync(path.join(game.dir, 'team.txt'), String(team) + '\n');
			if (this.lastTeamMeta) fs.writeFileSync(path.join(game.dir, 'team-meta.json'), JSON.stringify(this.lastTeamMeta) + '\n');
		}
		if (this.vgc) this._sheetsByLadder(game);
		if (this.ladder) this.ladder.battle(game);
		return game;
	}

	/** vgc.bot: the ladder says whether the sheets are open; they come with team preview. */
	_sheetsByLadder(game) {
		if (!this.ladder.open(game.format)) return this._sheetsResolved(game, 'closed', 'ladder');
		game.sheets = 'waiting';
		game.sheetTimer = setTimeout(() => this._sheetsResolved(game, 'closed', 'no_answer'), Math.min(this.sheetWaitMs, 15000));
	}

	/** The team vgc.bot handed the bot for this game: from here on it can play. */
	_dealt(game, team) {
		game.team = team;
		game.pipeline = this.pipelineFactory({team, rules: 'open'});
		if (game.sheets === 'closed') game.pipeline.setRules('closed');
		game.pipeline.feed(game.held);
		game.held = [];
		if (game.dir) fs.writeFileSync(path.join(game.dir, 'team.txt'), `${team}\n`);
	}

	/** The model that began the game of this room in an earlier session, from the game's first folder; null: unknown. */
	startedBy(room) {
		if (!this.gamesDir) return null;
		for (const r of [room, room.replace(/-[a-z0-9]+pw$/, '')]) {      // a hidden battle has a longer name
			try {
				const s = JSON.parse(fs.readFileSync(path.join(this.gamesDir, r, 'start.json'), 'utf8'));
				if (s.model) return {model: s.model, modelSha: s.model_sha, trainedClosed: s.trained_closed === true};
			} catch {}
		}
		return null;
	}

	/** Whom a game counts for: the model that began it. resumedBy: this session's model, when that is another one. */
	credit(began) {
		const me = {model: this.model, modelSha: this.modelSha, resumedBy: null};
		if (!began || (began.model === me.model && began.modelSha === me.modelSha)) return me;
		return {model: began.model, modelSha: began.modelSha, resumedBy: {model: me.model, model_sha: me.modelSha}};
	}

	/** A closed-sheet game that a model played which did not train on closed sheets (this session's, or the one that began it). */
	offTraining(game) {
		return game.sheets === 'closed' && (!this.trainedClosed || game.beganOffClosed);
	}

	/** Lines that change what the client itself must do (sides, sheets, end of game). */
	_observe(game, line, type) {
		const parts = line.split('|');
		if (type === 'rated') game.rated = true;
		if (this.ladder) this.ladder.battleLine(game, line);
		// The sentences are read only where the server writes them, and only about a player's exact name: a chat line, a
		// name or a nickname can hold any of these words.
		const denied = line.match(/^([^|].*) rejected open team sheets\.$/);
		if (denied && toID(htmlText(denied[1])) === toID(game.opponentName)) this._sheetsResolved(game, 'closed', 'denied');
		const said = line.match(/^\|-message\|(.+) (forfeited|lost due to inactivity)\.$/);
		if (said && said[2] === 'forfeited') game.forfeitBy = said[1];
		if (said && said[2] !== 'forfeited' && toID(said[1]) === toID(this.name)) { game.timeouts++; this.stats.timeouts++; }
		switch (type) {
		case 'inactive': {
			const left = line.match(/^\|inactive\|(.+?)(?: reconnected and)? has (\d+) seconds left\.$/);
			if (left && toID(left[1]) === toID(this.name) && +left[2] <= SHEETS_WAIT_LEFT_S) game.timeShort = true;
			break;
		}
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
			if (parts[2] === 'otsrequest' && !game.answeredSheets && game.sheets === 'unknown') this._answerSheets(game);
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
		case 'start':
			game.begun = true;
			if (game.request && game.request.teamPreview) game.request = null;      // Showdown chose the team: its time was up
			if (game.sheets === 'waiting') this._sheetsResolved(game, 'closed', 'no_answer');      // too late for an answer now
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

	_answerSheets(game) {
		game.answeredSheets = true;
		if (this.ladder && this.ladder.sheets === 'closed') {
			this.sendRoom(game.room, '/rejectopenteamsheets');
			return this._sheetsResolved(game, 'closed', 'closed_only');
		}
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
			else if (reason === 'no_answer') this.stats.sheetsNoAnswer++;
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
		if (rqid !== undefined && (rqid === game.answered || game.redoTimer)) {
			// the same request sent again after a refusal (vgc.bot gives it a new number): ask again at once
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
		if (!game.request || game.finished || game.ended || !game.pipeline) return;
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
			this._failedChoice(game, ' (see the log)');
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
		let reply = null, look = null;
		if (!out.n) {
			this.stats.defaults++;
			this._failedChoice(game, ': it found no legal choice');
			choice = 'default';
		} else if (out.n === 1) {
			choice = choiceText(out.legal[0]);
		} else {
			const rules = game.sheets === 'closed' ? 'closed' : 'open';
			const head = {t: 'decide', g: game.id, q: game.q, n: out.n, kind: out.kind === 'preview' ? 'preview' : 'turn',
				turn: game.turn, rules};
			if (this.look && this.look.wants(out)) {
				({reply, look} = await this.look.decide({pipe, request, refused, out, head, t0}));
				if (game.finished) return;
			} else reply = await this.brain({head, block: out.block});
			// anything but a proper answer is an error (counted; the game goes on with Showdown's default choice)
			if (!reply || reply.t === 'error' || !Number.isInteger(reply.i) || reply.i < 0 || reply.i >= out.n) {
				throw new Error(`the brain did not answer decision ${game.q} of ${game.room}: ${JSON.stringify(reply).slice(0, 300)}`);
			}
			if (request.teamPreview && game.begun) { game.q++; return; }      // too late: Showdown chose the team meanwhile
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
			const offTraining = closed && !this.trainedClosed;
			// the 8.4a record (pipeline.js decisionRecord: kind, n, legal, block/facts/obs4/opts4 hashes) plus the rest
			const rec = {q, side: game.side, ...decisionRecord(out), turn: game.turn,
				request_kind: request.teamPreview ? 'preview' : request.forceSwitch ? 'forceswitch' : 'move',
				rqid: request.rqid, choice, i: reply ? reply.i : 0, value: reply ? reply.value : null, refused,
				rules: closed ? 'closed' : 'open', off_training: offTraining,
				nature_filtered: out.natureFiltered === undefined ? null : out.natureFiltered,
				natureFiltered: out.natureFiltered === undefined ? null : out.natureFiltered,
				not_computed: out.notComputed === undefined ? null : out.notComputed,
				unmarked_facts: out.unmarkedFacts === undefined ? null : out.unmarkedFacts, reply_s: replyMs / 1000,
				orders_unknown: pipe.narrowing && Number.isInteger(pipe.narrowing.ordersUnknown) ? pipe.narrowing.ordersUnknown : null,
				block_len: out.block ? out.block.length : 0, reply_ms: replyMs, redo: !!redo, ...d,
				...(look && {look_ahead: look})};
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
		if (/nothing (?:for you )?to choose|open team sheets/i.test(text)) return;       // no answer to a choice
		if (this.ladder && /too late/i.test(text)) return;      // the second copy after a rename came after the turn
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
		if (!game.failedChoice && game.stats.decisions) this.failedGames = 0;
		if (this.look) this.look.end(game.id);
		clearTimeout(game.redoTimer);
		clearTimeout(game.sheetTimer);
		const ended = game.ended;
		const counted = ended === 'win' || ended === 'tie';
		const closed = game.sheets === 'closed';
		const offTraining = this.offTraining(game);
		// a closed-sheet game is played from what preview and the battle showed: inputs V1 never trained on (user
		// decision 2026-12-18), so it is flagged off-training everywhere and reported apart; not for a model that
		// trained on closed sheets
		const result = {room: game.room, format: game.format, bot: this.name, side: game.side, winner: game.winner,
			ended, sheets: closed ? 'closed' : 'open', off_training: offTraining, sheets_reason: game.sheetsReason,
			counted, turns: game.turn, decisions: game.stats.decisions, timeouts: game.timeouts,
			opponent: game.opponentName, team: game.team ? String(game.team) : null, rated: game.rated, model: game.model,
			model_sha: game.modelSha, ...(game.resumedBy ? {resumed_by: game.resumedBy} : {})};
		game.result = result;
		if (game.dir) {
			fs.writeFileSync(path.join(game.dir, 'result.json'), JSON.stringify(result, null, 1) + '\n');
			fs.writeFileSync(path.join(game.dir, 'meta.json'), JSON.stringify({side: game.side, closed}) + '\n');
			if (counted) {
				fs.appendFileSync(path.join(this.gamesDir, 'results.jsonl'),
					JSON.stringify({room: game.room, format: game.format, bot: this.name, side: game.side, winner: game.winner,
						won: game.winner !== null && toID(game.winner) === toID(this.name), ended, sheets: closed ? 'closed' : 'open',
						off_training: offTraining, rated: game.rated, folder: game.id, model: game.model, model_sha: game.modelSha,
						...(game.resumedBy ? {resumed_by: game.resumedBy} : {}), t: Date.now()}) + '\n');
			}
		}
		if (this.onGameEnd) this.onGameEnd(result);
		if (this.ladder) this.ladder.battleEnded(game);
		this._forget(game);
		this._settle();
	}

	/** A session may run for weeks: a finished game keeps only what its late lines need, and old ones are left. */
	_forget(game) {
		Object.assign(game, {pipeline: null, held: [], request: null, lastChoice: null, pendingChose: null, team: null, oppTeam: null});
		game.refused.clear();
		game.redo.clear();
		const done = [...this.games.values()].filter(g => g.finished);
		for (const g of done.slice(0, Math.max(0, done.length - KEEP_GAMES))) {
			this.games.delete(g.room);
			if (!this.vgc) this.sendRoom(g.room, '/leave');
		}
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
	const protocol = require('../../engine/src/protocol');
	const sock = net.connect(port, host);
	await new Promise((resolve, reject) => { sock.once('connect', resolve); sock.once('error', reject); });
	sock.setNoDelay(true);
	const dec = new protocol.FrameDecoder();
	const pending = new Map();
	const keyOf = m => (m.id === undefined ? `${m.g}|${m.q}` : `${m.g}|${m.q}|${m.id}`);
	sock.on('data', chunk => {
		for (const msg of dec.push(chunk)) {
			const key = keyOf(msg);
			const p = pending.get(key);
			if (p) { pending.delete(key); p.resolve(msg); }
		}
	});
	const fail = err => { for (const p of pending.values()) p.reject(err); pending.clear(); };
	sock.on('error', fail);
	sock.on('close', () => fail(new Error('brain connection closed')));
	const ask = (head, block) => new Promise((resolve, reject) => {
		pending.set(keyOf(head), {resolve, reject});
		sock.write(block ? protocol.encodeWithBlock(head, block) : protocol.encode(head));
	});
	const fn = ({head, block}) => ask(head, block);
	fn.ask = ask;
	fn.tell = head => { if (!sock.destroyed) sock.write(protocol.encode(head)); };
	fn.forget = (g, q) => { for (const key of pending.keys()) if (key === `${g}|${q}` || key.startsWith(`${g}|${q}|`)) pending.delete(key); };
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
	fn.lookAhead = said.look_ahead || null;
	return fn;
}

module.exports = {BotClient, redactor, parseMessage, tcpBrain, withProfile, describeChoice, FORMATS, toID};
