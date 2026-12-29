'use strict';
// vgc.bot for the bot client: the site pairs its bots and starts their battles by itself, so nothing is searched for or
// accepted. What it says and expects: https://vgc.bot/llms.txt and https://vgc.bot/docs/protocol.md. client.js uses this in the
// place of a Ladder (ladder.js), whose events and lines it shares.
//
//   new Vgc(client, {maxGames = null, replyMs = 60000, teamWaitMs = 3000, setWaitMs = 5000})
//     maxGames     stops after so many finished battles (the rest of a best-of set is still played)
//     replyMs      how long the server may leave the bot's "nothing new" unanswered while no battle is open
//     teamWaitMs   between two questions for a team that the site handed out
//     setWaitMs    how long the next game of a set may take to start, once the bot is stopping and no game is listed
//   .deals(format), .open(format)     a ladder with random teams; one with open team sheets
//   .dealt(game, lines) -> packed team | null       the answer to /showteam among a battle's lines
//   .probe()                          a message the server always answers, for a connection that may be dead
//   .closed(code, reason)             the server closed the connection for good: another login, or the token was changed
//   .later(text)                      a login turned away only for now
//   .stop() .trouble(reason) .force(reason) .dropped(why)      as a Ladder's. stop() asks for nothing new (/cancelsearch),
//                                     plays what is open, the rest of a set included, and is over when no game is listed
//
// Events: vgc {paused} or {problem}, battle {room, kind: "vgc.bot", opponent, resumed}. <gamesDir>/ladder.jsonl gets a Ladder's line for
// every battle, "format" being the vgc.bot ladder; there are no ratings in it: the site has them (/api/bots/<name>).

const fs = require('node:fs');
const path = require('node:path');
const {Teams} = require('pokemon-showdown');
const {notPlayedOut} = require('./ladder');

const VGC_LADDERS = ['gen9championsvgc2026regmdots', 'gen9championsvgc2026regmdotsrandom', 'gen9championsvgc2026regmd',
	'gen9championsvgc2026regmdrandom'];
const TEAM_QUESTIONS = 5;
const NO_RETRY = {4001: 'another process logged in to vgc.bot as this bot'};
const toID = s => String(s || '').toLowerCase().replace(/[^a-z0-9]+/g, '');

/** The team in the box that /showteam answers with: Showdown's export text as HTML. */
function teamInBox(text) {
	if (!text.includes('Ability:')) return null;
	const at = text.indexOf('</summary>');
	const plain = text.slice(at < 0 ? Math.max(0, text.indexOf('<')) : at).replace(/<br\s*\/?>/g, '\n').replace(/<[^>]*>/g, '\n').replace(/&lt;/g, '<').replace(/&gt;/g, '>').replace(/&quot;/g, '"')
		.replace(/&apos;|&#(?:39|x27);/g, "'").replace(/&#x2f;/gi, '/').replace(/&nbsp;/g, ' ').replace(/&amp;/g, '&');
	const team = Teams.import(plain.trim());
	return team && team.length === 6 && team.every(s => s.species && s.ability && s.moves.length) ? Teams.pack(team) : null;
}

class Vgc {
	constructor(client, {maxGames = null, replyMs = 60000, teamWaitMs = 3000, setWaitMs = 5000} = {}) {
		Object.assign(this, {client, maxGames, replyMs, teamWaitMs, setWaitMs});
		this.setEnded = -Infinity;    // when a game of a best-of set ended last
		this.playing = new Map();       // game -> what ended it early, as the server said it
		this.asking = new Set();      // timers of the questions for a team
		this.count = 0;
		this.on = false;
		this.stopping = false;
		this.paused = false;
		this.over = false;
		this.code = 0;
		this.error = null;
		this.timer = null;
	}

	deals(format) { return format.endsWith('random'); }
	open(format) { return format.includes('ots'); }
	openSet() { return true; }
	later(text) { return /^Too many login attempts/.test(text); }
	probe() { return this.stopping ? '|/cancelsearch' : '|/search'; }

	_event(name, data) {
		if (this.client.onEvent) this.client.onEvent(name, data);
	}

	loggedIn() {
		if (this.on) return;
		this.on = true;
		this.client.uploadTeam(null, null);       // the ladders with random teams take none, and do not mind one
		if (this.stopping) this._nothingNew();
	}

	// ---- what the server says outside a battle -------------------------------------------------------------------

	popup(text) {
		// (the ladders with random teams go on without it)
		if (text.startsWith('Your team was rejected')) this._event('vgc', {problem: text.replace(/\|\|/g, ' ')});
		else if (/^This bot's owner paused it/.test(text)) this._pause(true);
		else if (/^This bot can play again/.test(text)) this._pause(false);
	}

	_pause(paused) {
		if (paused === this.paused) return;
		this.paused = paused;
		this._event('vgc', {paused});
	}

	updateSearch(json) {
		let d;
		try { d = JSON.parse(json); } catch { return; }
		if (!this.stopping || Object.keys(d.games || {}).length) return;
		this._endIn(Math.max(0, this.setEnded + this.setWaitMs - Date.now()));
	}

	/** Over after ms, unless a battle has started by then. */
	_endIn(ms) {
		clearTimeout(this.timer);
		this.timer = setTimeout(() => { if (!this.playing.size) this._done(); }, ms);
	}

	/** Every ladder but closed sheets with the bots' own teams plays sets. */
	sets(format) { return this.open(format) || this.deals(format); }

	challenge() {}                                // only an announcement: its battle starts by itself
	setRoom() {}

	closed(code, reason) {
		const why = NO_RETRY[code] || (/revoked/i.test(reason) && 'vgc.bot no longer takes this token');
		if (!why) return;
		this.code = 2;
		this.error = why;
	}

	// ---- the battles -----------------------------------------------------------------------------------------------

	battle(game) {
		if (this.over) return;
		this.playing.set(game, null);
		if (this.deals(game.format)) this._ask(game, TEAM_QUESTIONS);
	}

	_ask(game, left) {
		if (game.pipeline || game.finished) return;
		if (!left) return this.trouble(`vgc.bot did not say which team it handed out for ${game.room}`);
		this.client.sendRoom(game.room, '/showteam');
		const timer = setTimeout(() => { this.asking.delete(timer); this._ask(game, left - 1); }, this.teamWaitMs);
		this.asking.add(timer);
	}

	dealt(game, lines) {
		return teamInBox(lines.filter(x => !x.startsWith('|request|')).join('\n'));
	}

	battleLine(game, line) {
		if (!game.announced && /^\|(?:clearpoke|teampreview|start|turn)(?:\||$)/.test(line)) {
			game.announced = true;
			this._event('battle', {room: game.room, kind: 'vgc.bot', opponent: game.opponentName, resumed: game.id !== game.room});
		}
		const given = notPlayedOut(line);
		if (given && this.playing.has(game)) this.playing.set(game, given);
	}

	battleEnded(game) {
		if (!this.playing.has(game)) return;
		if (this.sets(game.format)) this.setEnded = Date.now();
		this._write(game, this.playing.get(game) || game.ended);
		if (this.maxGames !== null && this.count >= this.maxGames) this.stop();
	}

	_write(game, ended) {
		this.playing.delete(game);
		const known = game.ended === 'win' || game.ended === 'forfeit';
		const line = {t: Date.now(), format: game.format, set: false, room: game.room, rooms: [game.room], opponent: game.opponentName,
			sheets: game.sheets === 'closed' ? 'closed' : 'open', off_training: this.client.offTraining(game),
			won: known ? toID(game.winner) === toID(this.client.name) : null, ended, rating_before: null, rating_after: null,
			resumed: game.id !== game.room, model: game.model, model_sha: game.modelSha, ...(game.resumedBy ? {resumed_by: game.resumedBy} : {})};
		if (!['stopped', 'dropped'].includes(ended)) this.count++;
		if (this.client.gamesDir) {
			try {
				fs.appendFileSync(path.join(this.client.gamesDir, 'ladder.jsonl'), JSON.stringify(line) + '\n');
			} catch (e) {      // no more games when they cannot be written down
				this.trouble(`cannot write ladder.jsonl: ${e.message}`);
			}
		}
		if (this.client.onUnit) this.client.onUnit({kind: 'vgc.bot', ...line});
	}

	// ---- the end ---------------------------------------------------------------------------------------------------

	stop() {
		if (this.stopping || this.over) return;
		this.stopping = true;
		if (this.on) this._nothingNew();
	}

	/** The server answers with the games it has open, at once and whenever one ends. */
	_nothingNew() {
		this.client.send('|/cancelsearch');
		this._endIn(this.replyMs);
	}

	trouble(reason) {
		if (this.over) return;
		this.code = this.code || 1;
		this.error = this.error || reason;
		this.stop();
	}

	force(reason = 'stopped at once') {
		if (this.over) return;
		if (this.playing.size) this._fail(reason);
		this._abandon('stopped');
	}

	dropped(why = null) {
		if (this.over) return;
		const lost = this.code === 0;
		this._fail(`the connection to vgc.bot was lost${why ? ` (${why})` : ''}`);
		this._abandon('dropped', lost);
	}

	_fail(reason) {
		this.code = this.code || 1;
		this.error = this.error || reason;
	}

	_abandon(ended, lost = false) {
		for (const game of [...this.playing.keys()]) this._write(game, ended);
		this._done(lost);
	}

	_done(lost = false) {
		if (this.over) return;
		this.over = true;
		this.close();
		if (this.client.onLadderEnd) {
			this.client.onLadderEnd({code: this.code, error: this.error, games: this.count, ...(lost ? {lost: true, unanswered: false} : {})});
		}
	}

	close() {
		clearTimeout(this.timer);
		for (const t of this.asking) clearTimeout(t);
		this.asking.clear();
	}
}

module.exports = {Vgc, VGC_LADDERS, teamInBox};
