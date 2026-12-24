'use strict';
// The root text (docs/think-ahead-plan.md 4.4): everything the look-ahead is told about a decision, as one JSON text. It
// is written from what the player has been shown, and nothing else ever crosses into the look-ahead.
//
//   rootText(fields) -> string          checks the fields and writes them, always in the same order and form:
//       {v, side, rules, profile, team, input, request, refused, remaining, observer, shadow, timers, beliefs}
//       refused: the player's choices Showdown refused at this decision (the legal list is the request's without them,
//       engine/src/actions.js; candidates are indices into that list)
//   fromPlayer(botPlayer, request, {refused = [], profile = null}) -> string     producer 1: from a BotPlayer
//       (engine/src/bot/pipeline.js), right after its decide(request); it holds view lines and requests, no battle
//   refuseBattle(x, where)              the door: throws on an object with a `battle` or `sides` property
//
// Producer 2 (from the worker's open-sheet path) is fromGame in engine/src/lookahead_seam.js. It ends in the same
// rootText, so the two texts of one decision are equal byte for byte (check LA2.2).
//
// The calculator's input is written by the state reader's SCHEMA, field by field: a field it does not name cannot get
// into the text, and an opponent's exact number (HP, max HP, stats, spread, damage taken) is refused.

const {SCHEMA} = require('../calc/state');
const {legalActions} = require('../actions');
const {readTimers} = require('./timers');
const {Shadow} = require('./shadow');

const OPP = {p1: 'p2', p2: 'p1'};
const RULES = new Set(['open', 'closed']);

function refuseBattle(x, where) {
	if (x !== null && typeof x === 'object' && ('battle' in x || 'sides' in x)) {
		throw new Error(`look-ahead: ${where} must not hold a battle`);
	}
	return x;
}

/** A value written by its type in the reader's SCHEMA: only the fields named there, in that order. */
function bySchema(type, x, path) {
	if (type.nullable) return x === null || x === undefined ? null : bySchema(type.nullable, x, path);
	if (type.list) {
		if (!Array.isArray(x)) throw new Error(`look-ahead: ${path} is not a list`);
		return x.map((v, i) => bySchema(type.list, v, `${path}[${i}]`));
	}
	if (type.obj) {
		if (x === null || typeof x !== 'object') throw new Error(`look-ahead: ${path} is missing`);
		const out = {};
		for (const [k, t] of type.obj) out[k] = bySchema(t, x[k], `${path}.${k}`);
		return out;
	}
	const ok = type === 'int?' ? x === null || Number.isInteger(x) : type === 'int' ? Number.isInteger(x) :
		type === 'str' ? typeof x === 'string' : typeof x === 'boolean';
	if (!ok) throw new Error(`look-ahead: ${path} is ${JSON.stringify(x)}, not ${type}`);
	return x;
}

/** The opponent's numbers the player is never shown must be absent (the reader leaves them null). */
function refuseHidden(input, side) {
	input.sides[OPP[side]].mons.forEach((m, k) => {
		for (const f of ['hp', 'maxhp', 'stats', 'spread']) {
			if (m[f] !== null) throw new Error(`look-ahead: the opponent's exact ${f} (entry ${k}) is in the input`);
		}
		if (m.attackedBy.some(a => a.damage !== null)) throw new Error(`look-ahead: exact damage to the opponent (entry ${k}) is in the input`);
	});
}

/** The lines the producers read timers from: the player's view without empty and wall-clock lines. */
function plainLines(lines) {
	return lines.filter(l => l && l[0] === '|' && !l.startsWith('|t:|'));
}

/** Every opponent entry's remaining buckets (null: no row in the odds table), in sheet order. */
function remainingOf(narrowing, input) {
	narrowing._rows(input); // the entries it has not met yet start from the prior, as at its first observation
	return narrowing.snapshot();
}

function rootText({side, rules, profile = null, team, input, request, refused = [], remaining, observer, shadow, lines, beliefs = null,
	plant = null}) {
	if (!OPP[side]) throw new Error(`look-ahead: unknown side ${side}`);
	if (!RULES.has(rules)) throw new Error(`look-ahead: rules must be 'open' or 'closed', not ${rules}`);
	if (typeof team !== 'string' || !team) throw new Error('look-ahead: the player\'s own packed team is required');
	if (!request || !request.side || request.side.id !== side) throw new Error(`look-ahead: the request is not ${side}'s`);
	refuseBattle(request, 'the request');
	refuseBattle(beliefs, 'the beliefs');
	if (observer.side !== side || shadow.side !== OPP[side]) throw new Error('look-ahead: the observers are not of this side');
	if (observer.rules !== rules || shadow.rules !== rules) throw new Error('look-ahead: the observers have other rules');
	const clean = bySchema(SCHEMA, input, 'input');
	if (clean.side !== side) throw new Error(`look-ahead: the input is ${clean.side}'s view`);
	refuseHidden(clean, side);
	if (observer.t.turn !== clean.turn || shadow.ob.t.turn !== clean.turn) {
		throw new Error(`look-ahead: an observer is behind (turn ${observer.t.turn}, ${shadow.ob.t.turn}, not ${clean.turn})`);
	}
	const {rqid, ...req} = request; // the server's running number: not part of the position
	const root = {v: 1, side, rules, profile, team, input: clean, request: req, refused: refused.map(String), remaining,
		observer: observer.snapshot(), shadow: shadow.snapshot(), timers: readTimers(plainLines(lines), side, clean), beliefs};
	if (plant) plant(root); // TEST ONLY: a leak put in on purpose (harness/lookahead_leak.js)
	return JSON.stringify(root);
}

// ---------------------------------------------------------------- producer 1
const shadows = new WeakMap(); // BotPlayer -> {lines (its list of view lines), at, shadow}

/** The opponent-seat observer of a BotPlayer, brought up to date with the lines it has been sent. */
function shadowOf(player) {
	const lines = player.allLines || [];
	let s = shadows.get(player);
	if (!s || s.lines !== lines) { // (setRules starts the player's list again)
		s = {lines, at: 0, shadow: new Shadow(player.side, {rules: player.rules})};
		shadows.set(player, s);
	}
	if (s.at < lines.length) {
		s.shadow.update(plainLines(lines.slice(s.at)));
		s.at = lines.length;
	}
	return s.shadow;
}

function fromPlayer(player, request, {refused = [], profile = null, plant = null} = {}) {
	refuseBattle(player, 'the player');
	if (!player.side || !player.obs || !player.state) throw new Error('look-ahead: the player has not decided anything yet');
	if (!player.narrowing) throw new Error('look-ahead: the player has no calculator, so no remaining spreads');
	if (player.viewNew.length) throw new Error('look-ahead: call decide(request) first: the player has unread lines');
	if (legalActions(request, {exclude: refused}).kind !== 'move') throw new Error('look-ahead: only turn decisions are looked ahead');
	const input = player.state.input();
	return rootText({side: player.side, rules: player.rules, profile, team: player.team, input, request, refused,
		remaining: remainingOf(player.narrowing.narrowing, input), observer: player.obs, shadow: shadowOf(player),
		lines: player.allLines, beliefs: player.beliefs || null, plant});
}

module.exports = {rootText, fromPlayer, remainingOf, refuseBattle, bySchema};
