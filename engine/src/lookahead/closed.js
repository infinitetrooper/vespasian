'use strict';
// Look-ahead, package LA5: the two seats of a world with closed sheets by guesses (V2; docs/v2-plan.md 2.5). In a simulated
// position a player is shown no more than in a real one: what the simulated lines have not named stays hidden, and the
// model's inputs are filled in with guesses exactly as BotPlayer (engine/src/bot/pipeline.js) does it at a real decision.
//
//   seats(root, battle, hidden, rng, {table, odds}) -> {mine, theirs}    as expand.js seats, for a root with beliefs
//   sameOptions(root, battle) -> whether the world gives the player the options it really has; else it is not used
//   Seat: .copy() -> Seat      .update(lines)      .position(env, battle, remaining) -> as expand.js position
//
// mine: the player's own observer and reader of the lines go on from the real decision. The guesses follow what the
// simulated lines show; the remaining spreads stay as they were (plan 4.3).
// theirs: the opponent, imagined to play closed sheets with the same odds: it knows its own team in this world, and of the
// player's team only what the real lines have shown (Shadow's reader), guesses included.

const {Teams} = require('pokemon-showdown/dist/sim/teams');
const {legalActions} = require('../actions');
const {options4} = require('../obs4');
const {readState} = require('../calc/state');
const {factsText} = require('../calc/index');
const {Beliefs, believeInput} = require('../belief');
const {BotPlayer, tokenKeys} = require('../bot/pipeline');
const {Shadow, readerState, readerFrom} = require('./shadow');
const {Observer4} = require('../obs4');
const expand = require('./expand');

class Seat {
	/** ownInput: take the player's own half of the calculator's input from the battle (the reader does not know it). */
	constructor({side, team, odds, observer, reader, ownInput}) {
		Object.assign(this, {side, team, odds, ownInput, written: null});
		const bot = this.bot = new BotPlayer({side, team, rules: 'closed'});
		Object.assign(bot, {obs: observer, state: reader, beliefs: new Beliefs({odds, state: reader}), sheetsMade: true, viewNew: []});
	}

	copy() {
		const {side, team, odds, ownInput, bot} = this;
		if (!this.written) this.written = readerState(bot.state);
		return new Seat({side, team, odds, ownInput, observer: expand.clone(bot.obs), reader: readerFrom(this.written)});
	}

	update(lines) {
		this.written = null;
		this.bot.feed(lines);
	}

	/** BotPlayer.decide, step by step, for a decision with any number of options. */
	position(env, battle, remaining) {
		const {bot, side} = this;
		const {clock} = env;
		const request = battle[side].activeRequest;
		const legal = legalActions(request);
		this.written = null;
		const input = clock('observe', () => {
			bot.state.request(request);
			let seen = bot.state.input();
			if (this.ownInput) {
				const real = readState(battle, side), foe = side === 'p1' ? 'p2' : 'p1';
				seen = {...real, sides: {...real.sides, [foe]: seen.sides[foe]}};
			}
			return believeInput(seen, side, bot.beliefs.now());
		});
		const narrowing = remaining ? {remaining: k => remaining[k]} : null;
		const facts = clock('facts', () => factsText(env.calc, input, {narrowing, table: env.table}).text);
		const [obs, text, opts] = clock('observe', () => {
			bot._shownSheets(false);
			bot.obs.update(bot.viewNew);
			bot.viewNew = [];
			bot._shownSheets(true);
			const o = bot.obs.observe(request, {facts: null});
			bot._beliefsInto(o);
			return [o, JSON.stringify(o), JSON.stringify(options4(legal))];
		});
		const block = clock('encode', () => env.encoder.encodeText(text, opts, facts, env.hideNames));
		return {block, n: legal.actions.length, actions: legal.actions, tk: tokenKeys(obs)};
	}
}

function seats(root, battle, hidden, rng, {table, odds}) {
	const opp = root.side === 'p1' ? 'p2' : 'p1';
	const spreads = expand.allSpreads(root, hidden, rng, table);
	const team = battle[opp].team.map((set, k) => ({...set, nature: spreads[k].nature, evs: spreads[k].evs}));
	const shadow = Shadow.restore(root.shadow);
	const {hpAt} = expand.exactHp(root, battle, hidden, rng);
	const observer = shadow.seat({preview: expand.previewRequest(root, battle, spreads), hpAt, team});
	shadow.reader.sides[opp].sheet = team;
	return {
		mine: new Seat({side: root.side, team: root.team, odds, observer: Observer4.restore(root.observer), reader: readerFrom(root.beliefs.reader), ownInput: false}),
		theirs: new Seat({side: opp, team: Teams.pack(team), odds, observer, reader: shadow.reader, ownInput: true}),
	};
}

/** Whether the player has the same options in this world as in the real request (a guess can trap it where nothing did). */
function sameOptions(root, battle) {
	const of = (request, o) => JSON.stringify(legalActions(request, o).actions.map(a => a.choice));
	return of(battle[root.side].activeRequest, {exclude: root.refused}) === of(root.request, {exclude: root.refused});
}

module.exports = {seats, Seat, sameOptions};
