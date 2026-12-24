'use strict';
// Rated ladder games for the bot client (phase 10, part D). One search, or one rated game (Bo1) or set (Bo3), at a
// time; the client (client.js) plays the battles exactly as it plays a challenge.
//
//   new Ladder(client, {format, maxGames, searchDelayMs = 15000, replyMs = 60000, ratingWaitMs = 15000, settleMs = 1000})
//     searchDelayMs   between two searches (Showdown allows 12 battles and team checks per 3 minutes)
//     replyMs         how long the server may leave a search unanswered before the session stops
//     ratingWaitMs    how long the rating line may take after a game
//     settleMs        after the login and after a cancelled search: time for an open game to show itself
//   .stop()           no more searches; an open game or set is finished
//   .trouble(reason)  the bot itself failed: like stop(), but it ends with code 1
//   .force(reason)    ends now; an open game is written down as "stopped"
//   .dropped()        the connection is gone; no reconnect; an open game is written down as "dropped"
//   parseRating(line) -> {name, before, after} | null
// It never searches from an account Showdown does not know as a bot: such an account would meet people who did not
// choose to play one.
// When it is over: client.onLadderEnd({code, error, games}), code 0 only for N games played or a clean stop.
//
// <gamesDir>/ladder.jsonl: one line per rated game or set, however it ended:
//   {t, format, set, room, rooms, opponent, sheets: "open"|"closed"|"unknown", off_training, won: true|false|null,
//    ended: "win"|"tie"|"forfeit"|"timeout"|"stopped"|"dropped"|"unknown", rating_before, rating_after, resumed}
//   A set is a "forfeit" or a "timeout" when the set itself was given up; its games' own results are in their folders.
//   "resumed": a game of an earlier session that was still open at the login (it counts towards maxGames).
//
// What the server says around a search (pinned server/ladders.ts): |updatesearch|{"searching": [formats], "games":
// {room: title} | null} at every change; a refused search is only a |popup|; a match first empties "searching" and
// then lists the game. The rating line comes in the battle room, after the end (Bo3: the room of the last game).

const fs = require('node:fs');
const path = require('node:path');

const FORFEIT = / (?:forfeited(?: the series)?\.|forfeited by changing their name\.|was made to forfeit\.|lost by (?:having an inappropriate name|being banned|being unavailable at the start of a game)\.)$/;
const TIMEOUT = / lost (?:the series )?due to inactivity\.$|^All players are inactive\.$/;
const OFFLINE = /went offline before your battle could start/;
const SEARCH_OVER = /no longer looking for a battle|server is restarting|will be restarting soon|Couldn't search/;
const toID = s => String(s || '').toLowerCase().replace(/[^a-z0-9]+/g, '');
const unescape = s => s.replace(/&lt;/g, '<').replace(/&gt;/g, '>').replace(/&quot;/g, '"').replace(/&apos;|&#39;/g, "'")
	.replace(/&amp;/g, '&');

function parseRating(line) {
	const m = line.match(/^\|raw\|(.+)(?:'|&apos;|&#39;)s rating: (\d+) &rarr; <strong>(\d+)<\/strong>/);
	return m && {name: unescape(m[1]), before: +m[2], after: +m[3]};
}

/** "forfeit" | "timeout" | null, from the server's own lines only (never the chat). */
function notPlayedOut(line) {
	const m = line.match(/^\|(?:-message)?\|(.*)$/);
	if (!m) return null;
	return TIMEOUT.test(m[1]) ? 'timeout' : FORFEIT.test(m[1]) ? 'forfeit' : null;
}

/** Showdown turns allowLadderBots on by itself for the accounts in its bot registry (pinned server/users.ts, user type
 *  10). For everyone else it is off until they type /allowbots, which this client never does. The server then matches
 *  a registered bot only with other bots and with people who opted in (server/ladders.ts). */
function isBotAccount(settings) {
	try { return JSON.parse(settings).allowLadderBots === true; } catch { return false; }
}

/** A server on this computer has no bot registry, and no strangers. */
function isLocal(url) {
	return ['127.0.0.1', 'localhost', '[::1]'].includes(new URL(url).hostname);
}

class Ladder {
	constructor(client, {format, maxGames, searchDelayMs = 15000, replyMs = 60000, ratingWaitMs = 15000, settleMs = 1000} = {}) {
		this.format = toID(format);
		if (!client.formats.includes(this.format)) throw new Error(`ladder: the bot does not play ${format}`);
		if (!Number.isInteger(maxGames) || maxGames < 1) throw new Error('ladder: maxGames must be a whole number, 1 or more');
		Object.assign(this, {client, maxGames, searchDelayMs, replyMs, ratingWaitMs, settleMs});
		this.bo3 = this.format.endsWith('bo3');
		this.state = 'off';       // off | idle | asked (search sent) | searching (confirmed) | playing | done
		this.unit = null;         // the open game or set
		this.count = 0;
		this.stopping = false;
		this.code = 0;
		this.error = null;
		this.listed = [];         // the games the server says this account has open
		this.over = new Set();    // rooms of finished games and sets (the server may list them a moment longer)
		this.timer = null;
		this.waiting = false;     // an open game that is not this session's holds the next search back
	}

	// ---- between games ----------------------------------------------------------------------------------------

	/** `settings`: the account's settings, from the server's |updateuser| line. */
	loggedIn(settings) {
		if (this.state !== 'off') return;
		if (!isLocal(this.client.url) && !isBotAccount(settings)) {
			this.code = 1;
			this.error = 'this account is not registered as a bot with Showdown, so it could be matched with people who did not ' +
				'choose to play a bot; no game was searched for (docs/play.md says how to register)';
			return this._done();
		}
		this.state = 'idle';
		this._in(this.settleMs, () => this._next());
	}

	_in(ms, fn) {
		clearTimeout(this.timer);
		this.waiting = false;
		this.timer = setTimeout(() => { this.timer = null; fn(); }, ms);
	}

	_next() {
		if (this.state !== 'idle') return;
		if (this.stopping || this.count >= this.maxGames) return this._done();
		const open = this.listed.filter(r => !this.over.has(r));
		if (open.length) {
			this._in(this.replyMs, () => this._halt(`the account already has a game open: ${open.join(', ')}`));
			this.waiting = true;
			return;
		}
		this.state = 'asked';
		this._in(this.replyMs, () => this._halt('the server did not answer the search'));
		this.client.uploadTeam(this.format, null);
		this.client.send(`|/search ${this.format}`);
	}

	updateSearch(json) {
		let d;
		try { d = JSON.parse(json); } catch { return; }
		this.listed = Object.keys(d.games || {});
		if (this.state === 'done' || this.state === 'off') return;
		if (this.unit) return this._watchUnit();
		const on = (d.searching || []).length > 0;
		if (on && this.state === 'asked') {
			this.state = 'searching';
			clearTimeout(this.timer);
		}
		if (on) {
			// a search still running when none should be: the stop came before the server had started it, or it is
			// left over from an earlier connection
			if (this.stopping || this.state === 'idle') this.client.send('|/cancelsearch');
		} else if (this.state === 'searching') {
			// cancelled, or matched: then the game follows
			if (this.stopping) this._in(this.settleMs, () => this._done());
			else this._in(this.replyMs, () => this._halt('the search ended without a game'));
		} else if (this.state === 'idle' && this.waiting) {
			this._in(this.settleMs, () => this._next());
		}
	}

	/** The bot could not decide by itself, or misread the server: finish what is open, then no more rated games. */
	trouble(reason) {
		if (this.state === 'done' || this.state === 'off') return;
		this.code = 1;
		this.error = this.error || reason;
		const first = !this.stopping;
		this.stopping = true;
		if (first && !this.unit) this._cancel();
	}

	popup(text) {
		if (this.state !== 'asked' && this.state !== 'searching') return;
		if (OFFLINE.test(text)) {
			this.state = 'idle';
			this._in(this.stopping ? 0 : this.searchDelayMs, () => this._next());
		} else if (this.state === 'asked' || SEARCH_OVER.test(text)) {
			this._halt(`the server refused the search: ${text.replace(/\|\|/g, ' ').trim()}`, this.settleMs);
		}
	}

	_halt(error, waitMs) {
		this.code = 1;
		if (!this.error) this.error = error;
		this.stopping = true;
		this._cancel(waitMs);
	}

	stop() {
		if (this.stopping || this.state === 'done') return;
		this.stopping = true;
		if (!this.unit) this._cancel();
	}

	_cancel(waitMs = Math.min(this.replyMs, 10000)) {
		if (this.state !== 'asked' && this.state !== 'searching') return this._done();
		this.client.send('|/cancelsearch');
		// The server's answer ends the wait (updateSearch). A search it is still checking cannot be cancelled yet, and
		// a match may have been made just before the cancel arrived: that game is played.
		this._in(waitMs, () => this._done());
	}

	force(reason = 'stopped at once') {
		this._abandon('stopped', reason);
	}

	dropped() {
		this._abandon('dropped', 'the connection to the server was lost');
	}

	_abandon(ended, reason) {
		if (this.state === 'done') return;
		if (this.unit || ended === 'dropped') {
			this.code = 1;
			if (!this.error) this.error = reason;
		}
		if (this.unit) {
			if (!this.unit.ended) this.unit.ended = ended;
			this._write();
		}
		this._done();
	}

	_done() {
		if (this.state === 'done') return;
		this.close();
		this.state = 'done';
		const {onLadderEnd} = this.client;
		if (onLadderEnd) onLadderEnd({code: this.code, error: this.error, games: this.count});
	}

	close() {
		clearTimeout(this.timer);
		if (this.unit) clearTimeout(this.unit.timer);
	}

	// ---- the open game or set ---------------------------------------------------------------------------------

	_begin(room) {
		const resumed = this.state === 'idle' || this.state === 'off';
		clearTimeout(this.timer);
		this.timer = null;
		this.state = 'playing';
		this.unit = {room, games: [], ended: null, winner: null, tie: false, given: null, before: null, after: null,
			timer: null, resumed};
	}

	/** A new battle room. */
	battle(game) {
		if (this.state === 'done') return;
		if (game.format === this.format && (this.bo3 || !this.unit)) {
			if (!this.unit) this._begin(this.bo3 ? null : game.room);
			this.unit.games.push(game);
		}
		// without the timer an opponent who walks away would hold the game open forever
		this.client.sendRoom(game.room, '/timer on');
	}

	/** Every line of a battle room. */
	battleLine(game, line) {
		const u = this.unit;
		if (!u || !u.games.includes(game)) return;
		if (!this.bo3) u.given = notPlayedOut(line) || u.given;
		const r = parseRating(line);
		if (r && toID(r.name) === toID(this.client.name)) {
			u.before = r.before;
			u.after = r.after;
			this._maybeClose();
		}
	}

	battleEnded(game) {
		this.over.add(game.room);
		const u = this.unit;
		if (!u || !u.games.includes(game)) return;
		if (!this.bo3) this._ended(game.ended === 'tie' ? null : game.winner);
		else this._maybeClose();
	}

	/** Lines of the set's own room (Bo3). */
	setRoom(room, lines) {
		if (!this.bo3 || this.state === 'done' || !room.startsWith('game-bestof')) return;
		if (this.over.has(room) || !room.includes(`-${this.format}-`)) return;
		if (!this.unit) {
			if (!lines[0] || !lines[0].startsWith('|init|')) return;
			this._begin(room);
		}
		const u = this.unit;
		u.room = room;
		for (const line of lines) {
			u.given = notPlayedOut(line) || u.given;
			if (line.startsWith('|noinit|rename|')) u.room = line.split('|')[3];
			if (line.startsWith('|win|')) this._ended(line.slice('|win|'.length));
			else if (line === '|tie' || line.startsWith('|tie|')) this._ended(null);
		}
	}

	_ended(winner) {
		const u = this.unit;
		if (!u || u.ended) return;
		u.winner = winner;
		u.ended = u.given || (winner === null ? 'tie' : 'win');
		clearTimeout(u.timer);
		u.timer = setTimeout(() => this._close(), this.ratingWaitMs);
		this._maybeClose();
	}

	_maybeClose() {
		const u = this.unit;
		if (u.ended && u.after !== null && u.games.every(g => g.finished)) this._close();
	}

	/** The server no longer lists the open game: its end follows at once, or something is wrong. */
	_watchUnit() {
		const u = this.unit;
		if (u.ended) return;
		clearTimeout(u.timer);
		if (this.listed.includes(u.room) || u.games.some(g => !g.finished && this.listed.includes(g.room))) return;
		u.timer = setTimeout(() => {
			u.ended = 'unknown';
			this.code = 1;
			this.error = this.error || `the server closed ${u.room} without a result`;
			this.stopping = true;
			this._close();
		}, this.replyMs);
	}

	_close() {
		this._write();
		if (this.state === 'done') return;
		this.state = 'idle';
		this._in(this.stopping || this.count >= this.maxGames ? 0 : this.searchDelayMs, () => this._next());
	}

	_write() {
		const u = this.unit;
		this.unit = null;
		clearTimeout(u.timer);
		this.count++;
		if (u.room) this.over.add(u.room);
		const sheets = u.games.some(g => g.sheets === 'closed') ? 'closed' : u.games.some(g => g.sheets === 'open') ? 'open' : 'unknown';
		const line = {t: Date.now(), format: this.format, set: this.bo3, room: u.room, rooms: u.games.map(g => g.room),
			opponent: (u.games.find(g => g.opponentName) || {}).opponentName || null, sheets,
			off_training: sheets === 'closed', won: u.winner === null ? null : toID(u.winner) === toID(this.client.name),
			ended: u.ended, rating_before: u.before, rating_after: u.after, resumed: u.resumed};
		if (this.client.gamesDir) {
			try {
				fs.appendFileSync(path.join(this.client.gamesDir, 'ladder.jsonl'), JSON.stringify(line) + '\n');
			} catch (e) {      // no more rated games when they cannot be written down
				this.code = 1;
				this.error = this.error || `cannot write ladder.jsonl: ${e.message}`;
				this.stopping = true;
			}
		}
		if (this.client.onLadderGame) this.client.onLadderGame(line);
	}
}

module.exports = {Ladder, parseRating};
