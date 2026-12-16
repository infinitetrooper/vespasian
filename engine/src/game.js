'use strict';
// One battle, driven by direct calls on Showdown's Battle object (Phase 0's faster mode; decisions.md,
// "Games driven by direct calls").
//
// Contract (tests: engine/test/game.test.js, turncap.test.js, replay.test.js, scenarios.test.js):
//   new Game({gameId, seed, teams: {p1, p2}, formatid?, turnCap = 150, onEnd?})
//     seed: a 32-bit integer or a Showdown seed string; teams: arrays of validated sets or packed strings.
//     formatid must be the run's (1.1c); the battle runs FORMAT_SPEC (open team sheets by custom rules).
//   g.formatid           read back from the battle object (battle.format.id), asserted equal to the run's
//   g.waiting()          sides that owe a choice now
//   g.request(side)      copy of Showdown's request for that side (what the player is shown)
//   g.legal(side)        legal list from the request, minus options refused at this decision [C1]
//   g.requestAndLegal(side)  {request, legal}: both from one copy of the request (used by the worker)
//   g.playerInput(side)  {request, view}: everything a player or bot may use
//   g.roundOf(side)      the decision round of the side's current request (Phase 2): requests Showdown makes
//                        together (both sides' at one makeRequest) share a round; a later request has a
//                        higher round. Showdown's own rqid is not set in direct mode, so the Game counts
//                        rounds itself; an updated request after a refusal [C1] keeps its round.
//   g.choose(side, c)    {ok: true} | {ok: false, kind: 'unavailable' | 'invalid', message}
//   g.refusals           {unavailable, invalid}
//   g.ended, g.result    {winner: 'p1'|'p2'|null, draw, reason: 'win'|'tie'|'turncap', score: {p1, p2}, turns}
//   g.record()           {gameId, formatid, seed, turnCap, teams (packed), choices: [{side, choice, outcome}], result}
//   g.protocolLog()      Showdown's full log without wall-clock '|t:|' lines
//   g.factInput(side, opts)  the fact calculator's input for that player (engine/src/calc/state.js, readState
//                        on this game's battle: raw fields only, the player's view; opts.trueSpreads is test-only)
//   g.battle             the Showdown Battle; for tests only — product code outside this file never uses it.
//
// The 150-turn cap [C2]: a game still running after its 150th turn has resolved (the battle has moved
// on to turn 151) is ended by Showdown's own tie() and recorded as reason 'turncap'. A capped game or an
// engine tie is a draw worth 0.5 to each side. onEnd is called exactly once.

const {Teams} = require('pokemon-showdown');
const {Battle} = require('pokemon-showdown/dist/sim/battle');
const {FORMAT_ID, FORMAT_SPEC, TURN_CAP, DRAW_SCORE, assertFormatId} = require('./config');
const {legalActions} = require('./actions');
const {viewLines} = require('./view');
const {seedString} = require('./teams');
const {readState} = require('./calc/state');

const SIDES = ['p1', 'p2'];
const NAMES = {p1: 'P1', p2: 'P2'};

class Game {
	constructor({gameId, seed, teams, formatid = FORMAT_ID, turnCap = TURN_CAP, onEnd} = {}) {
		assertFormatId(formatid);
		if (typeof seed === 'number') seed = seedString(seed);
		if (typeof seed !== 'string' || !seed) throw new Error(`Game ${gameId}: a seed is required`);
		if (!teams || !teams.p1 || !teams.p2) throw new Error(`Game ${gameId}: teams.p1 and teams.p2 are required`);
		if (!(Number.isInteger(turnCap) && turnCap >= 1)) throw new Error(`Game ${gameId}: bad turnCap ${turnCap}`);
		this.gameId = gameId;
		this.seed = seed;
		this.turnCap = turnCap;
		this.onEnd = onEnd || null;
		this.packedTeams = {};
		for (const s of SIDES) this.packedTeams[s] = typeof teams[s] === 'string' ? teams[s] : Teams.pack(teams[s]);

		this.refusals = {unavailable: 0, invalid: 0};
		this.choices = [];
		this.ended = false;
		this.result = null;
		this._lastError = {p1: null, p2: null};
		this._errorCount = {p1: 0, p2: 0};
		this._accepted = {p1: null, p2: null}; // the request object each side last answered
		this._refused = {p1: [], p2: []}; // choices refused at the side's current decision
		this._viewPos = 0;
		this._views = {p1: [], p2: []};
		this._viewText = {p1: null, p2: null};
		this._round = 0;
		this._roundReq = {p1: null, p2: null}; // the request object each side's round was read from
		this._roundOf = {p1: 0, p2: 0};

		this.battle = new Battle({formatid: FORMAT_SPEC, seed, send: (type, data) => this._onSend(type, data)});
		this.formatid = this.battle.format.id;
		assertFormatId(this.formatid);
		for (const s of SIDES) this.battle.setPlayer(s, {name: NAMES[s], team: this.packedTeams[s]});
		this._syncViews();
		this._afterChoice();
		this._trackRounds();
	}

	/** Gives every request Showdown has made since the last look its round (one round per makeRequest). */
	_trackRounds() {
		let fresh = false;
		for (const s of SIDES) if (this.battle[s].activeRequest !== this._roundReq[s]) fresh = true;
		if (!fresh) return;
		this._round++;
		for (const s of SIDES) {
			const req = this.battle[s].activeRequest;
			if (req !== this._roundReq[s]) {
				this._roundReq[s] = req;
				this._roundOf[s] = this._round;
			}
		}
	}

	roundOf(side) {
		if (!SIDES.includes(side)) throw new Error(`unknown side ${side}`);
		return this._roundOf[side];
	}

	_onSend(type, data) {
		if (type !== 'sideupdate') return;
		const nl = data.indexOf('\n');
		const side = data.slice(0, nl);
		const text = data.slice(nl + 1);
		if (text.startsWith('|error|')) {
			this._lastError[side] = text.slice(7);
			this._errorCount[side]++;
		}
	}

	/** Brings both players' views up to date (called after every input, as Showdown's stream does). */
	_syncViews() {
		const log = this.battle.log;
		if (this._viewPos >= log.length) return;
		const chunk = log.slice(this._viewPos);
		this._viewPos = log.length;
		for (const s of SIDES) {
			const lines = viewLines(chunk, s);
			if (lines.length) {
				for (const l of lines) this._views[s].push(l);
				this._viewText[s] = null;
			}
		}
	}

	waiting() {
		if (this.ended) return [];
		const out = [];
		for (const s of SIDES) {
			const req = this.battle[s].activeRequest;
			if (req && !req.wait && this._accepted[s] !== req) out.push(s);
		}
		return out;
	}

	request(side) {
		const req = this.battle[side].activeRequest;
		return req ? JSON.parse(JSON.stringify(req)) : null;
	}

	legal(side) {
		return legalActions(this.request(side), {exclude: this._refused[side]});
	}

	/** {request, legal} from one copy of the request (the worker sends both; saves a second copy). */
	requestAndLegal(side) {
		const request = this.request(side);
		return {request, legal: legalActions(request, {exclude: this._refused[side]})};
	}

	/** The player's view as one string (the lines this player has been sent so far). */
	view(side) {
		if (this._viewText[side] === null) this._viewText[side] = this._views[side].join('\n');
		return this._viewText[side];
	}

	/** The player's view as lines, from line `from` on (for incremental senders). */
	viewLines(side, from = 0) {
		return this._views[side].slice(from);
	}

	playerInput(side) {
		return {request: this.request(side), view: this.view(side)};
	}

	choose(side, choice) {
		if (!SIDES.includes(side)) throw new Error(`unknown side ${side}`);
		const s = this.battle[side];
		const req = s.activeRequest;
		const errorsBefore = this._errorCount[side];
		const ok = typeof choice === 'string' && this.battle.choose(side, choice);
		if (ok) {
			this.choices.push({side, choice, outcome: 'accepted'});
			this._accepted[side] = req;
			this._refused[side] = [];
			this._syncViews();
			this._afterChoice();
			this._trackRounds();
			return {ok: true};
		}
		const message = this._errorCount[side] > errorsBefore ? this._lastError[side] : `refused: ${choice}`;
		const kind = /^\[Unavailable choice\]/.test(message) ? 'unavailable' : 'invalid';
		this.refusals[kind]++;
		this.choices.push({side, choice: String(choice), outcome: kind});
		this._refused[side].push(String(choice));
		// A refused choice leaves nothing pending: Showdown would otherwise keep the half-built choice
		// (and its no-undo flag after a possibly-trapped switch), which could block the player's next try.
		if (s.requestState && !this.battle.ended) s.clearChoice();
		this._syncViews();
		return {ok: false, kind, message};
	}

	_afterChoice() {
		if (this.ended) return;
		if (this.battle.ended) {
			const w = this.battle.winner;
			const winner = w ? SIDES.find(s => this.battle[s].name === w) || null : null;
			this._finish(winner ? 'win' : 'tie', winner, this.battle.turn);
		} else if (this.battle.turn > this.turnCap) {
			this.battle.tie();
			this._syncViews();
			this._finish('turncap', null, this.turnCap);
		}
	}

	_finish(reason, winner, turns) {
		const draw = !winner;
		const score = draw ? {p1: DRAW_SCORE, p2: DRAW_SCORE} :
			{p1: winner === 'p1' ? 1 : 0, p2: winner === 'p2' ? 1 : 0};
		this.ended = true;
		this.result = {winner: winner || null, draw, reason, score, turns};
		if (this.onEnd) this.onEnd(this.result);
	}

	record() {
		return {
			gameId: this.gameId,
			formatid: this.formatid,
			seed: this.seed,
			turnCap: this.turnCap,
			teams: {p1: this.packedTeams.p1, p2: this.packedTeams.p2},
			choices: this.choices.map(c => ({...c})),
			result: this.result ? {...this.result, score: {...this.result.score}} : null,
		};
	}

	factInput(side, opts = {}) {
		if (!SIDES.includes(side)) throw new Error(`unknown side ${side}`);
		return readState(this.battle, side, opts);
	}

	protocolLog() {
		return this.battle.log.filter(l => !l.startsWith('|t:|'));
	}
}

module.exports = {Game, SIDES};
