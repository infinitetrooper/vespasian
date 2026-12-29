'use strict';
// TEST TOOL ONLY: a stand-in for vgc.bot on 127.0.0.1, written from https://vgc.bot/llms.txt and docs/protocol.md
// (29 December 2026). Real battles on the pinned simulator, against an opponent in this process that chooses at random.
//
//   const a = new Arena({name, token, ladders, paused = false, atOnce = 1, seed = 1, thinkMs = 0, dealing = true}); await a.start() -> its address
//     .pause() .resume() .drop() (closes every connection; battles go on) .kick() (code 4001) .close()
//     .limited     while true, every login is turned away with "Too many login attempts"
//     .battles     [{room, ladder, winner, over, resent, bot: its team, set}]      .got: every message the bot sent
//     .refused     answers to a choice that were an |error|
//   node arena.js --name N --token T --ladders a,b [--paused] [--at-once N]     as a process: {"ready": true, "url"} and one
//       line per battle that ended; "pause", "resume", "drop", "kick" on standard input
//
// As there: battles start unasked, the opening is one message and its request another, a rejoin sends the battle so far,
// sets of three on every ladder but closed sheets with the bots' own teams, a second between two battles (here 50 ms).
// Unlike there: nothing is on the clock.

const http = require('node:http');
const {createRequire} = require('node:module');
const {BattleStream, getPlayerStreams, Teams, TeamValidator} = require('pokemon-showdown');
const {chooseFor} = require('./standin');
const {Rng} = require('../../engine/src/rng');

const showdown = createRequire(require.resolve('pokemon-showdown'));
const WebSocketServer = createRequire(showdown.resolve('sockjs'))('faye-websocket');      // what Showdown's own server uses

const REGMD = 'gen9championsvgc2026regmd';
const toID = s => String(s || '').toLowerCase().replace(/[^a-z0-9]+/g, '');
const html = s => s.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;').replace(/'/g, '&apos;')
	.replace(/\//g, '&#x2f;').replace(/\n/g, '<br />');

class Arena {
	constructor({name, token, ladders, paused = false, atOnce = 1, seed = 1, thinkMs = 0, dealing = true, teams = null}) {
		Object.assign(this, {name, token, ladders, paused, atOnce, thinkMs, dealing});
		this.teams = teams || require('../../engine/test/fixtures/bot-teams/legal.json').map(t => t.team);
		this.rng = new Rng(seed);
		this.team = null;
		this.asked = false;           // the bot sent /cancelsearch
		this.limited = false;
		this.battles = [];
		this.got = [];
		this.refused = [];
		this.bot = null;
		this.turn = 0;                // the next battle's ladder
		this.onEnd = null;
	}

	start() {
		this.http = http.createServer();
		this.sockets = new Set();
		this.http.on('upgrade', (req, socket, body) => { this.sockets.add(socket); this._open(new WebSocketServer(req, socket, body)); });
		return new Promise(resolve => this.http.listen(0, '127.0.0.1', () => {
			this.url = `ws://127.0.0.1:${this.http.address().port}/showdown/websocket`;
			resolve(this.url);
		}));
	}

	close() {
		clearTimeout(this.next);
		this.closed = true;
		for (const s of this.sockets) s.destroy();
		return new Promise(r => { this.http.close(r); this.http.closeAllConnections(); });
	}

	_open(ws) {
		ws.send('|updateuser| Guest 1a2b3c|0|1|{}');
		ws.send('|challstr|4|abcdef');
		ws.on('message', e => this._message(ws, String(e.data)));
		ws.on('close', () => { if (this.bot === ws) this.bot = null; });
	}

	say(text) { if (this.bot) this.bot.send(text); }
	drop() { if (this.bot) this.bot.close(4100, 'update'); this.bot = null; }
	kick() { if (this.bot) this.bot.close(4001, 'Logged in from another connection'); this.bot = null; }

	pause() {
		this.paused = true;
		this.say('|popup|This bot\'s owner paused it: the arena starts nothing new for it until they resume it from their account. ' +
			'It plays what it is playing, and the rest of any best-of set it is in.');
	}

	resume() {
		this.paused = false;
		this.say('|popup|This bot can play again.');
		this._pair();
	}

	_list() {
		const open = this.battles.filter(b => !b.over);
		this.say(`|updatesearch|${JSON.stringify({searching: [], games: open.length ? Object.fromEntries(open.map(b => [b.room, 'x'])) : null})}`);
	}

	_message(ws, text) {
		this.got.push(text);
		const at = text.indexOf('|');
		const room = text.slice(0, at), body = text.slice(at + 1);
		if (body.startsWith('/trn ')) return this._login(ws, body.slice(5));
		if (ws !== this.bot) return ws.send('|popup|Log in with /trn before sending other commands.');
		if (body.startsWith('/utm ')) return this._utm(body.slice(5));
		if (body === '/cancelsearch') {
			this.asked = true;
			this.say('|popup|The arena starts nothing new for this bot: it plays what it is playing.');
			return this._list();
		}
		if (body === '/search') {
			this.asked = false;
			this.say('|popup|There is no queue to join: while your bot is online, with a team sent for its ladders, the arena pairs it.');
			return this._pair();
		}
		const b = this.battles.find(x => x.room === room);
		if (body === '/showteam' && b) {
			if (this.dealing) this.say(`>${room}\n|c|~|/raw <div class="infobox"><details><summary>View team</summary>${html(Teams.export(Teams.unpack(b.bot), {useStatPoints: true}))}</details></div>`);
			return;
		}
		const m = /^\/choose (.*)\|(\d+)$/.exec(body);
		if (m && b) return this._choose(b, m[1], +m[2]);
		if (/^\/(leave|join|timer)|^[^/]/.test(body)) return;
		this.say(`|popup|The command ${body.split(' ')[0]} is not supported by the arena.`);
	}

	_login(ws, text) {
		const [name, , token] = text.split(',');
		if (this.limited) return ws.send(`|nametaken|${name}|Too many login attempts. Try again in a minute.`);
		if (toID(name) !== toID(this.name) || token !== this.token) return ws.send(`|nametaken|${name}|Unknown bot name or invalid token.`);
		if (this.bot) this.kick();
		this.bot = ws;
		this.asked = false;
		this.say(`|updateuser| ${this.name}|1|1|{}`);
		this._list();
		if (this.paused) this.pause();
		for (const b of this.battles.filter(x => !x.over)) {
			b.resent++;
			this.say(`>${b.room}\n|init|battle\n${b.log.join('\n')}`);
			if (b.request) this.say(`>${b.room}\n|request|${JSON.stringify(b.request)}`);
		}
		this._pair();
	}

	_utm(text) {
		const team = text.includes('\n') ? Teams.import(text) : Teams.unpack(text);
		const problems = team ? TeamValidator.get(REGMD).validateTeam(team) : ['no team'];
		if (problems) return this.say(`|popup|Your team was rejected for [Gen 9 Champions] VGC 2026 Reg M-D (OTS):||${problems.join('||')}`);
		this.team = Teams.pack(team);
		this._pair();
	}

	/** Every ladder in turn, as long as the bot has room; a set goes on whatever the bot or its owner asked. */
	_pair() {
		clearTimeout(this.next);
		this.next = setTimeout(() => {
			if (this.closed) return;
			while (this.battles.filter(b => !b.over).length < this.atOnce) {
				const set = this.battles.map(b => b.set).find(s => s && !s.over);
				if (set) { this._battle(set.ladder, set); continue; }
				if (!this.bot || this.paused || this.asked) return;
				const ladder = this.ladders[this.turn++ % this.ladders.length];
				if (!ladder.endsWith('random') && !this.team) return;
				this._battle(ladder, ladder === REGMD ? null : {ladder, wins: [0, 0], over: false});
			}
		}, 50);
	}

	_deal() {
		const {TeamSource} = require('../../engine/src/teams');
		this.source = this.source || new TeamSource({seed: this.rng.int(1e9)});
		return Teams.pack(this.source.next());
	}

	_battle(ladder, set) {
		const random = ladder.endsWith('random');
		const b = {room: `battle-${ladder}-${this.battles.length + 1}`, ladder, set, over: false, winner: null, log: [], request: null, rqid: 0,
			resent: 0, bot: random ? this._deal() : this.team};
		this.battles.push(b);
		const foe = random ? this._deal() : this.teams[this.rng.int(this.teams.length)];
		const rules = ladder.includes('ots') ? '!Open Team Sheets,Force Open Team Sheets' : '!Open Team Sheets';
		const stream = new BattleStream();
		const sides = b.sides = getPlayerStreams(stream);
		stream.write(`>start ${JSON.stringify({formatid: `${REGMD}@@@${rules}`, seed: [1, 2, 3, 4].map(() => this.rng.int(65536)).join(',')})}`);
		// the bot is on either side
		const me = b.me = this.rng.int(2) ? 'p1' : 'p2', other = me === 'p1' ? 'p2' : 'p1';
		const names = {[me]: this.name, [other]: 'Random Foe'};
		for (const p of ['p1', 'p2']) stream.write(`>player ${p} ${JSON.stringify({name: names[p], team: p === me ? b.bot : foe})}`);
		this._list();
		this._listen(b, sides[me]);
		this._foe(sides[other]);
	}

	async _listen(b, side) {
		let started = false;
		for await (const chunk of side) {
			const lines = chunk.split('\n');
			if (lines[0].startsWith('|request|')) {
				const r = JSON.parse(lines[0].slice(9));
				b.request = r.wait ? null : {...r, rqid: ++b.rqid};
				if (b.request) this.say(`>${b.room}\n|request|${JSON.stringify(b.request)}`);
				continue;
			}
			if (lines[0].startsWith('|error|')) {
				this.refused.push(lines[0]);
				b.request = b.request || b.asked;
				this.say(`>${b.room}\n${chunk}`);
				continue;
			}
			b.log.push(...lines);
			if (!started && !lines.some(l => l.startsWith('|teampreview') || l === '|start')) continue;
			this.say(`>${b.room}\n${started ? '' : '|init|battle\n'}${started ? chunk : b.log.join('\n')}`);
			started = true;
			const end = lines.find(l => /^\|(win|tie)(\||$)/.test(l));
			if (end) return this._over(b, end.startsWith('|win|') ? end.slice(5) : null);
		}
	}

	async _foe(side) {
		for await (const chunk of side) {
			if (!chunk.startsWith('|request|')) continue;
			const c = chooseFor(JSON.parse(chunk.slice(9)), this.rng);
			if (this.thinkMs) await new Promise(r => setTimeout(r, this.thinkMs));
			if (c) side.write(c);
		}
	}

	_choose(b, choice, rqid) {
		if (!b.request || b.request.rqid !== rqid) {
			const why = `|error|[Invalid choice] ${b.request ? 'Sorry, too late' : 'There is nothing for you to choose right now'}`;
			this.refused.push(why);
			return this.say(`>${b.room}\n${why}`);
		}
		b.asked = b.request;
		b.request = null;
		b.sides[b.me].write(choice);
	}

	_over(b, winner) {
		b.over = true;
		b.winner = winner;
		b.request = null;
		if (b.set) {
			if (winner) b.set.wins[winner === this.name ? 0 : 1]++;
			b.set.over = Math.max(...b.set.wins) === 2 || this.battles.filter(x => x.set === b.set).length === 3;
		}
		this._list();
		if (this.onEnd) this.onEnd(b);
		this._pair();
	}
}

module.exports = {Arena};

if (require.main === module) {
	const arg = (name, def = null) => { const i = process.argv.indexOf(`--${name}`); return i < 0 ? def : process.argv[i + 1]; };
	const out = o => process.stdout.write(JSON.stringify(o) + '\n');
	const a = new Arena({name: arg('name'), token: arg('token'), ladders: arg('ladders').split(','), paused: process.argv.includes('--paused'),
		atOnce: +arg('at-once', 1), thinkMs: +arg('think-ms', 0)});
	a.onEnd = b => out({room: b.room, ladder: b.ladder, winner: b.winner, resent: b.resent, refused: a.refused.length});
	a.start().then(url => out({ready: true, url}));
	require('node:readline').createInterface({input: process.stdin}).on('line', x => { if (['pause', 'resume', 'drop', 'kick'].includes(x)) a[x](); })
		.on('close', () => process.exit(0));
}
