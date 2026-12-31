'use strict';
// One game at a time for the bot client: rated games from Showdown's search, and the challenges people send. One
// search, or one game (Bo1) or set (Bo3), at a time; the client (client.js) plays every battle the same way.
//
//   new Ladder(client, {format, sheets = 'both', maxGames = null, rated = true, searchDelayMs = 15000, replyMs = 60000,
//                       ratingWaitMs = 15000, settleMs = 1000, acceptWaitMs = 15000, restartWaitMs = 300000})
//     format          the rated search's format; challenges are taken in both formats the bot plays
//     sheets          'open' or 'closed': only games with such team sheets (default 'both'). In best of one the players decide
//                     after the match is made and one no closes the sheets; best of three always shows them. So 'open' plays
//                     best of three only, and 'closed' best of one only, where the client says no to open sheets
//     maxGames        ends after so many games or sets of either kind; null: no limit
//     rated           false: challenges only
//     searchDelayMs   between two games (Showdown allows 12 battles and team checks per 3 minutes)
//     replyMs         how long the server may leave a search unanswered before the connection counts as lost
//     ratingWaitMs    how long the rating line may take after a rated game
//     settleMs        after the login and after a cancelled search: time for an open game to show itself
//     acceptWaitMs    how long the game of an accepted challenge may take to start
//     strangers       people who did not choose to play a bot may be on this server (default: true, but not on this computer)
//     restartWaitMs   the pause when the server says it takes no games for now
//   .challenge(from, format, body)   a challenge; format null: it was taken back, or it was just accepted
//   .stop()           no more searches and challenges; an open game or set is finished
//   .trouble(reason)  the bot itself failed: like stop(), but it ends with code 1
//   .force(reason)    ends now; an open game is written down as "stopped"
//   .dropped(why, unanswered)   the connection is gone; an open game is written down as "dropped"; the end says lost: true,
//                     unless the session was already ending over an error; unanswered: a search got no answer
//   parseRating(line) -> {name, before, after} | null
//
// States: off (not logged in) | idle | asked (search sent) | searching (confirmed) | accepting (a challenge was
// accepted, its game has not started) | playing | done. A challenge that comes during a search waits in `pending`: the
// search is cancelled first, and only when no match shows itself within settleMs is the challenge accepted. A
// challenge that cannot be taken now is turned down at once: in a game, a second challenger, another format or own
// rules, while stopping.
// It never searches from an account Showdown does not know as a bot: such an account would meet people who did not
// choose to play one. It then plays challenges only.
//
// What it tells: client.onEvent(name, data) for
//     mode {rated, reason}, searching {format}, challenge {from, format, action: "accepted"|"declined", reason},
//     battle {room, kind: "rated"|"challenge", opponent, resumed}
//   client.onUnit(unit) for every finished game or set; client.onLadderGame(line) for the rated ones;
//   client.onLadderEnd({code, error, games[, lost, unanswered]}) when it is over, code 0 only for the wanted games played or a clean stop.
//
// <gamesDir>/ladder.jsonl: one line per rated game or set, however it ended (a unit is the same with "kind"):
//   {t, format, set, room, rooms, opponent, sheets: "open"|"closed"|"unknown", off_training, won: true|false|null,
//    ended: "win"|"tie"|"forfeit"|"timeout"|"stopped"|"dropped"|"unknown", rating_before, rating_after, resumed,
//    model, model_sha[, resumed_by: {model, model_sha}]}
//   The model is the one that began the game, where its first folder says so; resumed_by: another one that finished it.
//   off_training: a closed-sheet game in it was played by a model that did not train on closed sheets.
//   A set is a "forfeit" or a "timeout" when the set itself was given up; its games' own results are in their folders.
//   "resumed": a game of an earlier session that was still open at the login (it counts towards maxGames).
//
// What the server says around a search (pinned server/ladders.ts): |updatesearch|{"searching": [formats], "games":
// {room: title} | null} at every change; a refused search is only a |popup|; a match first empties "searching" and
// then lists the game. The rating line comes in the battle room, after the end (Bo3: the room of the last game).
// Around a challenge: an accepted one is first taken off both sides' lists (the same bare "/challenge" message as when
// it is taken back) and its battle room comes right after; a failed accept is a |popup|.

const fs = require('node:fs');
const path = require('node:path');

const FORFEIT = / (?:forfeited(?: the series)?\.|forfeited by changing their name\.|was made to forfeit\.|lost by (?:having an inappropriate name|being banned|being unavailable at the start of a game)\.)$/;
const TIMEOUT = / lost (?:the series )?due to inactivity\.$|^All players are inactive\.$/;
const OFFLINE = /went offline before your battle could start/;
const LATER = /server is restarting|will be restarting soon|under attack|limited to \d+ battles/;      // no games for now
const SEARCH_OVER = /no longer looking for a battle|Couldn't search/;
const REJECT_ECHO = /is not challenging you\. Maybe they cancelled before you rejected/;
const NOT_FOUND = /^(?:The )?[Uu]ser "?(.*?)"? (?:was )?not found/;
const ONLY = {open: {bo3: true, says: 'open team sheets only: best of three'},
	closed: {bo3: false, says: 'closed team sheets only: best of one'}};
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
	constructor(client, {format, sheets = 'both', maxGames = null, rated = true, searchDelayMs = 15000, replyMs = 60000, ratingWaitMs = 15000,
		settleMs = 1000, acceptWaitMs = 15000, restartWaitMs = 300000, strangers = null} = {}) {
		this.format = toID(format);
		if (!client.formats.includes(this.format)) throw new Error(`ladder: the bot does not play ${format}`);
		if (sheets !== 'both' && !Object.hasOwn(ONLY, sheets)) throw new Error(`ladder: sheets is open, closed or both, not ${sheets}`);
		this.sheets = sheets;
		if (!this._fits(this.format)) throw new Error(`ladder: ${ONLY[sheets].says}, not ${format}`);
		if (maxGames !== null && (!Number.isInteger(maxGames) || maxGames < 1)) {
			throw new Error('ladder: maxGames must be a whole number, 1 or more, or null for no limit');
		}
		Object.assign(this, {client, maxGames, rated, searchDelayMs, replyMs, ratingWaitMs, settleMs, acceptWaitMs, restartWaitMs,
			strangers});
		this.state = 'off';
		this.unit = null;         // the open game or set
		this.pending = null;      // {from, format}: a challenge held while the search is being cancelled
		this.accepted = null;     // {from, format}: the challenge accepted last, until its game starts
		this.cancelled = false;   // a cancel was sent for the running search, so its end is no surprise
		this.fresh = true;        // nothing searched or accepted since the login: an open game is an earlier session's
		this.count = 0;
		this.stopping = false;
		this.code = 0;
		this.error = null;
		this.listed = [];         // the games the server says this account has open
		this.lost = false;        // it ends because the connection was lost
		this.over = new Set();    // rooms of finished games and sets (the server may list them a moment longer)
		this.timer = null;
		this.waiting = false;     // an open game that is not this session's unit holds the next search back
	}

	/** Can a game in this format have the team sheets this session is for? */
	_fits(format) {
		return this.sheets === 'both' || format.endsWith('bo3') === ONLY[this.sheets].bo3;
	}

	_event(name, data) {
		if (this.client.onEvent) this.client.onEvent(name, data);
	}

	_log(text) {
		if (this.client.log) this.client.log(text);
	}

	// ---- between games ----------------------------------------------------------------------------------------

	/** `settings`: the account's settings, from the server's |updateuser| line. */
	loggedIn(settings) {
		if (this.state !== 'off') return;
		let reason = this.rated ? null : '--challenges-only';
		if (this.rated && (this.strangers ?? !isLocal(this.client.url)) && !isBotAccount(settings)) {
			this.rated = false;
			reason = 'this account is not registered as a bot with Showdown, so it could be matched with people who did not ' +
				'choose to play a bot (docs/play.md says how to register)';
		}
		this._event('mode', {rated: this.rated, reason});
		this._again(this.settleMs);
	}

	_in(ms, fn) {
		clearTimeout(this.timer);
		this.waiting = false;
		this.timer = setTimeout(() => { this.timer = null; fn(); }, ms);
	}

	/** Idle, and on to the next game after `ms`. */
	_again(ms) {
		this.state = 'idle';
		this.accepted = null;
		this._in(ms, () => this._next());
	}

	_full() {
		return this.maxGames !== null && this.count >= this.maxGames;
	}

	/** The rooms of unfinished games: the ones the server lists and the ones the client is playing. */
	_open() {
		const playing = [...this.client.games.values()].filter(g => !g.finished).map(g => g.room);
		return [...new Set([...this.listed, ...playing])].filter(r => !this.over.has(r));
	}

	_next() {
		if (this.state !== 'idle') return;
		const open = this._open();
		const playing = open.some(r => this.client.games.has(r));
		if (this.stopping || this._full()) {
			if (!playing) return this._done();
		} else if (!open.length) {
			if (this.rated) this._search();
			return;
		}
		// a game beside the last unit: it is played to its end first. One that never shows itself ends the session
		clearTimeout(this.timer);
		if (!playing) this._in(this.replyMs, () => this._noSign(`the account already has a game open: ${open.join(', ')}`));
		this.waiting = true;
	}

	_search() {
		this.state = 'asked';
		this.fresh = this.cancelled = false;
		this._awaitAnswer();
		this.client.uploadTeam(this.format, null);
		this.client.send(`|/search ${this.format}`);
		this._event('searching', {format: this.format});
	}

	_awaitAnswer() {
		this._in(this.replyMs, () => {
			if (this.cancelled) this._again(this.settleMs);
			else this.client.lost('it did not answer the search', true);
		});
	}

	_cancelSearch() {
		this.cancelled = true;
		this.client.send('|/cancelsearch');
	}

	updateSearch(json) {
		let d;
		try { d = JSON.parse(json); } catch { return; }
		this.listed = Object.keys(d.games || {});
		if (this.state === 'done' || this.state === 'off') return;
		const on = (d.searching || []).length > 0;
		if (on) {
			if (this.state === 'asked') {
				this.state = 'searching';
				if (this.pending) this._awaitCancel();
				else clearTimeout(this.timer);
			}
			// a search still running when none should be: the cancel came before the server had started it, or it is
			// left over from an earlier connection
			if (this.stopping || this.pending || this.state !== 'searching') this._cancelSearch();
			if (this.unit) this._watchUnit();
			return;
		}
		if (this.unit) return this._watchUnit();
		if (this.pending) this._in(this.settleMs, () => this._takePending());
		else if (this.state === 'searching') {
			// cancelled, or matched: then the game follows
			if (this.stopping) this._in(this.settleMs, () => this._done());
			else if (this.cancelled) this._again(this.settleMs);
			else this._in(this.replyMs, () => this._noSign('the search ended without a game'));
		} else if (this.state === 'idle' && this.waiting) {
			this._in(this.settleMs, () => this._next());
		}
	}

	// ---- challenges -------------------------------------------------------------------------------------------

	challenge(from, format, body = '') {
		const who = toID(from);
		if (format === null) return this._withdrawn(who);
		if ([this.pending, this.accepted].some(c => c && toID(c.from) === who && c.format === format)) return;   // said again
		const c = {from, format};
		if (!this.client.formats.includes(format)) return this._decline(c, 'a format it does not play');
		if (!this._fits(format)) return this._decline(c, ONLY[this.sheets].says);
		if (body.includes('@@@')) return this._decline(c, 'custom rules');
		if (this.stopping || this.state === 'done') return this._decline(c, 'stopping');
		if (this.unit) return this._decline(c, 'in a game');
		if (this.pending || this.state === 'accepting') return this._decline(c, 'another challenge came first');
		if (this.state === 'asked' || this.state === 'searching') {
			this.pending = c;
			this._cancelSearch();
			this._awaitCancel();
			return;
		}
		if (this.state !== 'idle' || this._full() || this._open().length) return this._decline(c, 'in a game');
		this._accept(c);
	}

	_decline(c, reason) {
		this.client.stats.rejectedChallenges++;
		this.client.send(`|/reject ${toID(c.from)}`);
		this._event('challenge', {from: c.from, format: c.format, action: 'declined', reason});
	}

	_dropPending(reason) {
		const c = this.pending;
		this.pending = null;
		if (c) this._decline(c, reason);
	}

	_awaitCancel() {
		this._in(Math.min(this.replyMs, 10000), () => {
			this._dropPending('still searching');
			if (this.state === 'asked') this._awaitAnswer();
		});
	}

	/** The search is over and no battle room came: the waiting challenge is next. */
	_takePending() {
		if (this._open().length) {       // the match was made first; its room follows
			this._dropPending('in a game');
			this.state = 'searching';
			return this._in(this.replyMs, () => this._noSign('the search ended without a game'));
		}
		const c = this.pending;
		this.pending = null;
		this._accept(c);
	}

	_accept(c) {
		this.state = 'accepting';
		this.accepted = c;
		this.fresh = false;
		this._event('challenge', {from: c.from, format: c.format, action: 'accepted', reason: null});
		this.client.uploadTeam(c.format, c.from);
		this.client.send(`|/accept ${toID(c.from)}`);
		this._in(this.acceptWaitMs, () => this._again(this.searchDelayMs));
	}

	_withdrawn(who) {
		if (this.pending && toID(this.pending.from) === who) {
			this.pending = null;
			this._again(this.settleMs);
		} else if (this.accepted && toID(this.accepted.from) === who) {
			// taken back, or accepted: the room of an accepted one comes right after this message
			this._in(this.stopping ? this.settleMs : Math.max(this.settleMs, this.searchDelayMs), () => this._again(0));
		}
	}

	// ---- trouble and the end ----------------------------------------------------------------------------------

	popup(text) {
		if (REJECT_ECHO.test(text)) return;
		const searching = this.state === 'asked' || this.state === 'searching';
		const missing = text.match(NOT_FOUND);
		if (missing && (searching || (this.accepted && toID(missing[1]) !== toID(this.accepted.from)))) return;    // a /reject's
		if (this.state === 'accepting') {
			this._log(`the challenge of ${this.accepted.from} did not become a game: ${text}`);
			this._again(this.stopping ? this.settleMs : LATER.test(text) ? this.restartWaitMs : this.searchDelayMs);
		} else if (searching && (OFFLINE.test(text) || LATER.test(text))) {
			if (this.pending) this._in(this.settleMs, () => this._takePending());
			else this._again(this.stopping ? 0 : LATER.test(text) ? this.restartWaitMs : this.searchDelayMs);
		} else if (this.state === 'asked' || (searching && SEARCH_OVER.test(text))) {
			this._halt(`the server refused the search: ${text.replace(/\|\|/g, ' ').trim()}`, this.settleMs);
		}
	}

	/** The bot could not decide by itself in several games in a row (client.js _failedChoice), or misread the server: finish what is open, then no more games. */
	trouble(reason) {
		if (this.state === 'done' || this.state === 'off') return;
		this.code = 1;
		this.error = this.error || reason;
		this.stop();
	}

	/** What was waited for did not come: an error, or a connection on which nothing comes any more. */
	_noSign(error) {
		if (this.client.silentFor(this.replyMs)) this.client.lost('it stopped answering');
		else this._halt(error);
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
		this._cancel();
	}

	_cancel(waitMs = Math.min(this.replyMs, 10000)) {
		this._dropPending('stopping');
		if (this.unit || this.state === 'accepting') return;       // finished first; its end leads to _done
		if (this.state === 'idle') return this._next();
		if (this.state === 'off') return this._done();
		this._cancelSearch();
		// The server's answer ends the wait (updateSearch). A search it is still checking cannot be cancelled yet, and
		// a match may have been made just before the cancel arrived: that game is played.
		this._in(waitMs, () => this._done());
	}

	force(reason = 'stopped at once') {
		this._abandon('stopped', reason);
	}

	dropped(why = null, unanswered = false) {
		if (this.state === 'done') return;
		this.lost = this.code === 0;
		this.unanswered = unanswered;
		this._abandon('dropped', `the connection to the server was lost${why ? ` (${why})` : ''}`);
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
		if (onLadderEnd) onLadderEnd({code: this.code, error: this.error, games: this.count,
			...(this.lost ? {lost: true, unanswered: this.unanswered} : {})});
	}

	close() {
		clearTimeout(this.timer);
		if (this.unit) clearTimeout(this.unit.timer);
	}

	/** Is, or may the game about to start be, a Bo3 set? (It takes longer to finish.) */
	openSet() {
		const format = this.unit ? this.unit.format : this.accepted ? this.accepted.format : this.format;
		return format.endsWith('bo3');
	}

	// ---- the open game or set ---------------------------------------------------------------------------------

	_begin(format, room) {
		this._dropPending('in a game');       // the search's match was made first
		clearTimeout(this.timer);
		this.timer = null;
		this.state = 'playing';
		this.accepted = null;
		this.unit = {format, bo3: format.endsWith('bo3'), room, games: [], ended: null, winner: null, given: null,
			before: null, after: null, timer: null, began: null, resumed: this.fresh, get kind() { return this.games.some(g => g.rated) ? 'rated' : 'challenge'; }};
		this.fresh = false;
	}

	/** A new battle room. */
	battle(game) {
		if (this.state === 'done') return;
		const u = this.unit;
		if (!u) {
			this._begin(game.format, game.format.endsWith('bo3') ? null : game.room);
			this.unit.games.push(game);
		} else if (u.bo3 && game.format === u.format) u.games.push(game);
		else this._log(`${game.room} started beside ${u.room}: it is played and saved, and counts for nothing here`);
		// without the timer an opponent who walks away would hold the game open forever
		this.client.sendRoom(game.room, '/timer on');
	}

	/** Every line of a battle room. */
	battleLine(game, line) {
		const u = this.unit;
		if (!game.announced && /^\|(?:clearpoke|teampreview|start|turn)(?:\||$)/.test(line)) {      // |rated| comes before these
			game.announced = true;
			this._event('battle', {room: game.room, kind: game.rated ? 'rated' : 'challenge', opponent: game.opponentName,
				resumed: !!u && u.games.includes(game) && u.resumed});
		}
		if (!u || !u.games.includes(game)) return;
		if (!u.bo3) u.given = notPlayedOut(line) || u.given;
		const r = parseRating(line);
		if (r && toID(r.name) === toID(this.client.name)) {
			u.before = r.before;
			u.after = r.after;
			this._maybeClose();
		}
	}

	_isOver(room) {
		this.over.add(room);
		if (this.over.size > 200) this.over.delete(this.over.values().next().value);
	}

	battleEnded(game) {
		this._isOver(game.room);
		const u = this.unit;
		if (!u || !u.games.includes(game)) {
			if (this.state === 'idle' && this.waiting) this._in(this.settleMs, () => this._next());
			return;
		}
		if (!u.bo3) this._ended(game.ended === 'tie' ? null : game.winner);
		else this._maybeClose();
	}

	/** Lines of the set's own room (Bo3). */
	setRoom(room, lines) {
		if (this.state === 'done' || !room.startsWith('game-bestof') || this.over.has(room)) return;
		const format = this.client.formats.find(f => f.endsWith('bo3') && room.includes(`-${f}-`));
		if (!format) return;
		if (!this.unit) {
			if (!lines[0] || !lines[0].startsWith('|init|')) return;
			this._begin(format, room);
		}
		const u = this.unit;
		if (!u.bo3 || (u.room && u.room !== room)) return;      // another set beside the open game
		u.room = room;
		for (const line of lines) {
			u.given = notPlayedOut(line) || u.given;
			const renamed = line.match(/^\|noinit\|rename\|(game-bestof[a-z0-9-]+)/);
			if (renamed) u.room = renamed[1];
			const game = u.resumed && !u.began && line.match(/^\|uhtml\|game\d+\|<a href="\/(battle-[a-z0-9-]+)">/);
			if (game) u.began = this.client.startedBy(game[1]);       // a set's first game says which model began the set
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
		u.timer = setTimeout(() => this._close(), this.ratingWaitMs);     // for the rating, or a set's last game
		this._maybeClose();
	}

	_maybeClose() {
		const u = this.unit;
		if (u.ended && (u.after !== null || u.kind === 'challenge') && u.games.every(g => g.finished)) this._close();
	}

	/** The server no longer lists the open game: its end follows at once, or something is wrong. */
	_watchUnit() {
		const u = this.unit;
		if (u.ended) return;
		clearTimeout(u.timer);
		if (this.listed.includes(u.room) || u.games.some(g => !g.finished && this.listed.includes(g.room))) return;
		u.timer = setTimeout(() => {
			if (this.client.silentFor(this.replyMs)) return this.client.lost('it stopped answering');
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
		this._again(this.stopping || this._full() ? 0 : this.searchDelayMs);
	}

	_write() {
		const u = this.unit;
		this.unit = null;
		clearTimeout(u.timer);
		this.count++;
		for (const r of [u.room, ...u.games.map(g => g.room)]) if (r) this._isOver(r);
		const sheets = u.games.some(g => g.sheets === 'closed') ? 'closed' : u.games.some(g => g.sheets === 'open') ? 'open' : 'unknown';
		const first = u.games.find(g => g.resumedBy);
		const who = this.client.credit(u.began || (first && {model: first.model, modelSha: first.modelSha}));
		const line = {t: Date.now(), format: u.format, set: u.bo3, room: u.room, rooms: u.games.map(g => g.room),
			opponent: (u.games.find(g => g.opponentName) || {}).opponentName || null, sheets,
			off_training: u.games.some(g => this.client.offTraining(g)), won: u.winner === null ? null : toID(u.winner) === toID(this.client.name),
			ended: u.ended, rating_before: u.before, rating_after: u.after, resumed: u.resumed,
			model: who.model, model_sha: who.modelSha, ...(who.resumedBy ? {resumed_by: who.resumedBy} : {})};
		if (u.kind === 'rated' && this.client.gamesDir) {
			try {
				fs.appendFileSync(path.join(this.client.gamesDir, 'ladder.jsonl'), JSON.stringify(line) + '\n');
			} catch (e) {      // no more games when they cannot be written down
				this.code = 1;
				this.error = this.error || `cannot write ladder.jsonl: ${e.message}`;
				this.stopping = true;
			}
		}
		if (u.kind === 'rated' && this.client.onLadderGame) this.client.onLadderGame(line);
		if (this.client.onUnit) this.client.onUnit({kind: u.kind, ...line});
	}
}

module.exports = {Ladder, parseRating, notPlayedOut};
