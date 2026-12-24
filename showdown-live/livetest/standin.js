'use strict';
// The scripted stand-in player (checks 8.2, 8.3a, 8.7c, 8.8c, 8.10; docs/verification/phase-8.md, Part B).
// A second Showdown user: it uploads a fixture team, challenges the bot, chooses uniformly among the legal choices
// of its own request (seeded), and records every game's outcome, errors and refusals. It can turn the timer on,
// deny open team sheets, forfeit or leave at a turn, and play Bo3 sets. It only ever talks to 127.0.0.1.
//
//   chooseFor(request, rng, {refused = []}) -> one choice string from the request's own legal list (engine/src/actions.js
//       legalActions minus refused); uniform over that list; null when nothing is owed (a wait request)
//   loadTeams(file) -> [{name, team (packed)}]       a .json array, or a .txt of one packed team per line (a missing
//       .txt falls back to the .json of the same name)
//   runStandin({port, bot, games, seed, teams, format, denySheets, forfeitAt, leaveAt, timer, name, onGame,
//               thinkMs, typed}) -> [game]      thinkMs: a pause before each choice, for tests that need a game to last;
//       typed: texts it types into the chat of every battle and set room; {room} in one is that room's id
//   runLadderStandin({port, games, seed, teams, format, denySheets, forfeitAt, name, onGame}) -> [game]
//       the same player, found through the local server's rated search instead of a challenge (phase 10)
//   validateTeams({port, teams, format, name}) -> [{name, accepted, message}]   through the server's own /vtm
//   game = {room, format, winner, ended: 'win'|'tie'|'forfeit'|'left', errors, invalid, refused, timeouts, turns,
//           kinds: {preview, both_slots, target, switch, mega, forced_switch}, chat: [lines the bot said]}

const fs = require('node:fs');
const path = require('node:path');
const {legalActions} = require('../../engine/src/actions');
const {Rng} = require('../../engine/src/rng');

const DEFAULT_FORMAT = 'gen9championsvgc2026regmd';
const toID = s => String(s || '').toLowerCase().replace(/[^a-z0-9]+/g, '');

function chooseFor(request, rng, {refused = []} = {}) {
	if (!request || request.wait) return null;
	const {actions} = legalActions(request, {exclude: refused});
	if (!actions.length) return null;
	return actions[rng.int(actions.length)].choice;
}

function loadTeams(file) {
	let f = file;
	if (!fs.existsSync(f) && f.endsWith('.txt')) f = f.replace(/\.txt$/, '.json');
	const text = fs.readFileSync(f, 'utf8');
	if (f.endsWith('.json')) {
		const j = JSON.parse(text);
		return (Array.isArray(j) ? j : [j]).map((t, i) => ({name: t.name || `team-${i + 1}`, team: t.team}));
	}
	return text.split('\n').map(s => s.trim()).filter(Boolean).map((team, i) => ({name: `team-${i + 1}`, team}));
}

class Wire {
	constructor(port, name) {
		this.name = name;
		this.queue = [];
		// Battle rooms seen so far. A returning name is put back into its open battles right after the login, before a
		// game's own handler listens: without this list their later messages would look like a new battle
		this.battles = new Set();
		this.handlers = [t => { const m = /^>(battle-[^\n]+)/.exec(t); if (m) this.battles.add(m[1]); }];
		this.ws = new WebSocket(`ws://127.0.0.1:${port}/showdown/websocket`);
		this.ws.onmessage = e => { for (const h of this.handlers) h(String(e.data)); };
		this.opened = new Promise((resolve, reject) => { this.ws.onopen = resolve; this.ws.onerror = () => reject(new Error('cannot connect')); });
		this.closed = false;
		this.ws.onclose = () => { this.closed = true; };
	}

	send(t) { if (!this.closed) this.ws.send(t); }

	on(h) { this.handlers.push(h); return () => { this.handlers = this.handlers.filter(x => x !== h); }; }

	waitFor(test, ms, what) {
		return new Promise((resolve, reject) => {
			const timer = setTimeout(() => { off(); reject(new Error(`timed out waiting for ${what}`)); }, ms);
			const off = this.on(t => { const r = test(t); if (r) { clearTimeout(timer); off(); resolve(r); } });
		});
	}

	async login() {
		await this.opened;
		const cs = this.waitFor(t => t.includes('|challstr|'), 60000, 'challstr');
		await cs;
		const named = this.waitFor(t => new RegExp(`\\|updateuser\\|.${this.name}\\|1\\|`).test(t), 30000, 'login');
		this.send(`|/trn ${this.name},0,`);
		await named;
	}

	close() { try { this.ws.close(); } catch {} }
}

function blankGame(room, format) {
	return {room, format, winner: null, ended: null, errors: 0, invalid: 0, refused: 0, timeouts: 0, turns: 0,
		kinds: {preview: 0, both_slots: 0, target: 0, switch: 0, mega: 0, forced_switch: 0}, chat: []};
}

/** Counts of the bot's decision kinds, read from the public log (the bot's own folder has the exact ones). */
function kindsFromLog(game, botSide, line, state) {
	const p = line.split('|');
	if (p[1] === 'teampreview' && !state.preview) { state.preview = true; game.kinds.preview = 1; }
	if (p[1] === 'turn') { state.turnActions.clear(); state.afterFaint = false; state.inTurn = true; }
	if (!botSide) return;
	if (p[1] === 'faint' && p[2].startsWith(botSide)) state.afterFaint = true;
	if (p[1] === 'switch' && p[2].startsWith(botSide) && state.inTurn) {
		if (state.afterFaint) game.kinds.forced_switch++;
		else { game.kinds.switch++; state.turnActions.add(p[2][2]); }
	}
	if (p[1] === 'move' && p[2].startsWith(botSide)) {
		state.turnActions.add(p[2][2]);
		const target = p[4] || '';
		if (/^p[1-4][a-d]: /.test(target) && target.slice(0, 3) !== p[2].slice(0, 3)) game.kinds.target++;
	}
	if (p[1] === '-mega' && p[2].startsWith(botSide)) game.kinds.mega++;
	if (state.turnActions.size === 2 && !state.counted) { game.kinds.both_slots++; state.counted = true; }
	if (p[1] === 'turn') state.counted = false;
}

async function runStandin({port, bot = 'Vespasian', games = 1, seed = 1, teams, format = DEFAULT_FORMAT, denySheets = false,
	forfeitAt = null, leaveAt = null, timer = false, name = 'StandIn', onGame = null, gameTimeoutMs = 300000,
	thinkMs = 0, typed = []}) {
	const rng = new Rng(seed);
	const wire = new Wire(port, name);
	wire.thinkMs = thinkMs;
	await wire.login();
	const out = [];
	const talked = new Set();
	if (typed.length) {
		wire.on(t => {
			const m = /^>((?:battle|game)-[^\n]+)\n\|init\|/.exec(t);
			if (!m || talked.has(m[1])) return;
			talked.add(m[1]);
			for (const x of typed) wire.send(`${m[1]}|${x.replaceAll('{room}', m[1])}`);
		});
	}
	try {
		for (let g = 0; g < games; g++) {
			const t = teams[rng.int(teams.length)];
			const res = await playOne({wire, rng, bot, team: t.team, format, denySheets, forfeitAt, leaveAt, timer, name,
				gameTimeoutMs});
			for (const r of res) { out.push(r); if (onGame) onGame(r); }
		}
	} finally {
		wire.close();
	}
	return out;
}

async function runLadderStandin({port, bot = 'Vespasian', games = 1, seed = 1, teams, format = DEFAULT_FORMAT, denySheets = false,
	forfeitAt = null, name = 'LadderStandIn', onGame = null, gameTimeoutMs = 300000, thinkMs = 0}) {
	const rng = new Rng(seed);
	const wire = new Wire(port, name);
	wire.thinkMs = thinkMs;
	await wire.login();
	const out = [];
	try {
		for (let g = 0; g < games; g++) {
			const t = teams[rng.int(teams.length)];
			const res = await playOne({wire, rng, bot, team: t.team, format, denySheets, forfeitAt, name, gameTimeoutMs,
				opening: `|/search ${format}`});
			for (const r of res) { out.push(r); if (onGame) onGame(r); }
		}
	} finally {
		wire.close();
	}
	return out;
}

function playOne({wire, rng, bot, team, format, denySheets, forfeitAt, leaveAt = null, timer = false, name, gameTimeoutMs,
	opening = `|/challenge ${bot}, ${format}`}) {
	return new Promise((resolve, reject) => {
		const rooms = new Map();    // battle room -> state
		const foreign = new Set(wire.battles);    // battle rooms that are over or were already under way (not this game's)
		const results = [];
		let setRoom = null;          // the best-of room (Bo3)
		const bo3 = /bo3$/.test(format);
		let finished = false;
		const done = err => {
			if (finished) return;
			finished = true;
			clearTimeout(guard);
			off();
			for (const st of rooms.values()) if (!st.done) { st.game.ended = st.game.ended || 'error'; st.done = true; results.push(st.game); }
			err ? reject(err) : resolve(results);
		};
		const guard = setTimeout(() => done(new Error(`game did not finish within ${gameTimeoutMs} ms`)), gameTimeoutMs);
		const finishRoom = (st) => {
			if (st.done) return;
			st.done = true;
			results.push(st.game);
			if (!bo3) done();
		};
		const handle = text => {
			let room = '';
			let lines;
			if (text.startsWith('>')) { const nl = text.indexOf('\n'); room = text.slice(1, nl < 0 ? undefined : nl); lines = nl < 0 ? [] : text.slice(nl + 1).split('\n'); }
			else lines = text.split('\n');
			if (!room) {
				for (const l of lines) {
					if (l.startsWith('|popup|') && /rejected|not online|cancel|reject/i.test(l)) {
						const st = [...rooms.values()][0];
						if (st) st.game.errors++;
						else done(new Error(l.slice(7)));
					}
					if (l.startsWith('|pm|') && /\/error|rejected|declined/i.test(l)) { /* challenge refused */ }
				}
				return;
			}
			if (room.startsWith('game-bestof')) {
				setRoom = room;
				for (const l of lines) {
					if (l.startsWith('|c|~|/uhtml controls,') && l.includes(`value="/msgroom ${room},/confirmready"`)) {
						const key = `${room}|${(l.match(/ready for game (\d+)/) || [])[1]}`;
						if (!handle.sent) handle.sent = new Set();
						if (!handle.sent.has(key)) { handle.sent.add(key); wire.send(`|/msgroom ${room},/confirmready`); }
					}
					if (l.startsWith('|win|') || l === '|tie') {
						// the set is over
						setTimeout(() => done(), 50);
					}
				}
				return;
			}
			if (!room.startsWith('battle-')) return;
			if (foreign.has(room)) return;
			let st = rooms.get(room);
			if (!st && lines.some(l => l.startsWith('|turn|') || l.startsWith('|win|') || l === '|tie')) {
				// a battle already under way when this game began: the server puts a returning name back into the
				// battles it still has a seat in (an earlier run that left with /leave). Not this game's; ignored.
				foreign.add(room);
				return;
			}
			if (!st) {
				st = {game: blankGame(room, format), done: false, refused: new Set(), answered: null, last: null, side: null,
					botSide: null, kindState: {turnActions: new Set(), preview: false, afterFaint: false, inTurn: false, counted: false},
					forfeited: false, left: false};
				rooms.set(room, st);
				if (timer) wire.send(`${room}|/timer on`);
			}
			if (st.done) return;
			const game = st.game;
			for (const l of lines) {
				const p = l.split('|');
				const type = l.startsWith('|') ? p[1] : null;
				if (type === 'player') {
					const nm = p[3] || '';
					if (toID(nm) === toID(name)) st.side = p[2];
					else if (toID(nm) === toID(bot)) st.botSide = p[2];
				}
				if (type === 'uhtml' && p[2] === 'otsrequest') {
					wire.send(`${room}|/${denySheets ? 'rejectopenteamsheets' : 'acceptopenteamsheets'}`);
				}
				if (type === 'turn') {
					game.turns = +p[2];
					if (forfeitAt !== null && game.turns >= forfeitAt && !st.forfeited) {
						st.forfeited = true;
						wire.send(`${room}|/forfeit`);
					}
					if (leaveAt !== null && game.turns >= leaveAt && !st.left) {
						st.left = true;
						wire.send(`${room}|/leave`);
						game.ended = 'left';
						finishRoom(st);
						return;
					}
				}
				if (type === 'c' && toID(p[2]) === toID(bot)) game.chat.push(p.slice(3).join('|'));
				if (type !== null) kindsFromLog(game, st.botSide, l, st.kindState);
				if (/ lost due to inactivity/.test(l) && toID(l).includes(toID(bot))) game.timeouts++;
				if (/ forfeited\.$/.test(l)) game.forfeitedLine = true;
				if (type === 'win') {
					game.winner = p[2];
					game.ended = st.forfeited || game.forfeitedLine ? 'forfeit' : 'win';
					finishRoom(st);
					return;
				}
				if (type === 'tie') { game.ended = 'tie'; finishRoom(st); return; }
				if (type === 'error') {
					const msg = l.slice('|error|'.length);
					if (/nothing to choose/i.test(msg)) continue;
					if (msg.startsWith('[Unavailable choice]')) {
						game.refused++;
						if (st.last) st.refused.add(st.last);
						st.redo = true;
					} else if (msg.startsWith('[Invalid choice]')) {
						game.invalid++;
						game.errors++;
					} else game.errors++;
				}
				if (type === 'request') {
					let req;
					try { req = JSON.parse(l.slice('|request|'.length)); } catch { continue; }
					if (!req || req.wait || st.forfeited) continue;
					if (req.rqid === st.answered && !st.redo) continue;
					if (req.rqid !== st.answered) st.refused = new Set();
					st.redo = false;
					const c = chooseFor(req, rng, {refused: [...st.refused]});
					if (c === null) continue;
					st.answered = req.rqid;
					st.last = c;
					const say = () => wire.send(`${room}|/choose ${c}|${req.rqid}`);
					if (wire.thinkMs) setTimeout(say, wire.thinkMs);
					else say();
				}
			}
		};
		const off = wire.on(handle);
		wire.send(`|/utm ${team}`);
		wire.send(opening);
	});
}

async function validateTeams({port, teams, format = DEFAULT_FORMAT, name = 'Validator'}) {
	const wire = new Wire(port, name);
	await wire.login();
	const rows = [];
	try {
		for (const t of teams) {
			const reply = wire.waitFor(m => (m.includes('|popup|') && /Your team (is valid|was rejected)/.test(m) ? m : null), 30000, `validation of ${t.name}`);
			wire.send(`|/utm ${t.team}`);
			wire.send(`|/vtm ${format}`);
			const m = await reply;
			const text = m.slice(m.indexOf('|popup|') + 7).replace(/\|\|/g, '\n').trim();
			rows.push({name: t.name, accepted: /^Your team is valid/.test(text), message: text});
		}
	} finally {
		wire.close();
	}
	return rows;
}

// ---- test helpers for the bot client: a uniform stand-in pipeline and brain (not part of the product path) -------

/** pipelineFactory for BotClient: legal list straight from the request, no inputs built. */
function standinPipelineFactory() {
	return ({team, rules}) => {
		let r = rules;
		return {
			fed: 0,
			feed(lines) { this.fed += lines.length; },
			setRules(x) { r = x; },
			get rules() { return r; },
			decide(request, {refused = []} = {}) {
				const {kind, actions} = legalActions(request, {exclude: refused});
				return {kind: kind === 'preview' ? 'preview' : 'turn', legal: actions, n: actions.length,
					block: actions.length > 1 ? Buffer.from([0]) : null, facts: null, obs4: {}, opts4: [], natureFiltered: null};
			},
			stats: {decisions: 0, natureFiltered: 0, notComputedFacts: 0, narrowingErrors: 0},
		};
	};
}

/** A brain that draws uniformly and posts a fixed win-chance line at previews and the first decision of a turn. */
function randomBrain(seed = 1) {
	const rng = new Rng(seed);
	const lastTurn = new Map();
	return async ({head}) => {
		const key = head.g;
		const first = head.kind === 'preview' || lastTurn.get(key) !== head.turn;
		lastTurn.set(key, head.turn);
		return {i: rng.int(head.n), value: 0.5, chat: first ? 'I think I win 50%' : null};
	};
}

module.exports = {chooseFor, loadTeams, runStandin, runLadderStandin, validateTeams, standinPipelineFactory, randomBrain, DEFAULT_FORMAT};
