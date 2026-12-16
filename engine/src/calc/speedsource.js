'use strict';
// The speed interface of the hidden-spread odds and narrowing (U11), joined to the speed unit's port (U9) at the
// merge: every read of turn order or Speed by the odds and narrowing goes through this one small interface.
// Places that use it:
//   - engine/src/calc/odds.js speedOdds              faster / slower odds per bucket representative (C10)
//   - engine/src/calc/narrow.js Narrowing.observeOrder  ruling buckets out from the order two moves ran in (C11)
//   - engine/src/harness/calc_narrow.js              narrows through CalcSpeedSource and compares it with the
//                                                    reference (ReferenceSpeedSource): 3.16a speeds, 3.16c orders
//   - engine/src/calc/gen/differential.js            speed mode: the bucket speeds of generated situations (3.16a)
//
// A speed source answers, for the player's view `input` with one hidden Pokémon's stats set to a guess
// (guess = {side: 'p1' | 'p2', index: sheet index, stats: [hp, atk, def, spa, spd, spe]}, or null):
//   speeds(input, guess, packed?) -> {speeds: {slot: {stat, actionSpeed}}, trickRoom} | {notComputed: {cause}}
//       stat: the effective Speed (Pokemon.getStat('spe')); actionSpeed: Pokemon.getActionSpeed (Trick Room in)
//   orderKeys(input, guess, slots, running?, moves?) -> {slot: {order, priority, speed}} | {notComputed: {cause}}
//       the sort keys Showdown's queue gives the slots' queued move actions (order, priority with fractional
//       priority, action speed), with the guess set
//
// CalcSpeedSource(calc) is the fact path's source: the calculator's own speed port (calc.speeds, U9:
// calc/core/src/speed.rs). Joined at the U9/U11 merge (decisions.md, "Made during build", row "Phase 3 merge 2:
// the speed interface joined to U9's port"): speeds() is calc.speeds with the guess set, per slot; orderKeys()
// is the sort keys Showdown's queue gives two move actions (order 200, priority from calc.speeds' move
// priorities, action speed). A slot the port marks 'not computed' (hidden stats, a possible Illusion on the
// viewer's opponent's side, a weather-speed Pokémon of the viewer's own facing a possibly disguised Cloud Nine)
// makes the answer 'not computed' with that cause, and narrowing then rules nothing out [C12].
// ReferenceSpeedSource (engine/src/reference/spread.js: Showdown's own speed on a battle copy) is TEST ONLY: the
// harnesses use it as the reference the calculator's answers are compared with (3.16a, 3.16c), never as the
// source narrowing or odds read.

function withGuess(input, guess) {
	if (!guess) return input;
	const out = JSON.parse(JSON.stringify(input));
	const m = out.sides[guess.side].mons[guess.index];
	const [, atk, def, spa, spd, spe] = guess.stats;
	m.stats = {atk, def, spa, spd, spe};
	return out;
}

const pack = require('./pack');

const MOVE_ORDER = 200; // Showdown's queue: every move action has order 200 (sim/battle-queue.ts resolveAction)

class CalcSpeedSource {
	constructor(calc) {
		this.calc = calc;
	}

	/**
	 * packed (optional): pack.packState(input), when the caller already has it. The guess is set on the packed
	 * input (pack.withGuessPacked: the same ints as packing withGuess(input, guess); tested), so the input is
	 * neither copied nor packed again for each guess (U12, check 3.7).
	 */
	_answer(input, guess, packed = null) {
		if (guess) return this._answers(input, guess.side, guess.index, [guess.stats], packed)[0];
		const r = this.calc.speedsPacked(packed || pack.packState(input));
		if (!r || r.notComputed) return {notComputed: (r && r.notComputed) || {cause: 'speed'}};
		return r;
	}

	/** The port's answers with sheet entry `index` of `side` given each stats list in turn (one calculator call). */
	_answers(input, side, index, statsList, packed = null) {
		const rs = this.calc.speedsGuessesPacked(packed || pack.packState(input), side, index, statsList);
		return rs.map(r => (!r || r.notComputed ? {notComputed: (r && r.notComputed) || {cause: 'speed'}} : r));
	}

	/**
	 * speedsMany(input, side, index, statsList, packed?) -> [speeds(input, {side, index, stats}) for each stats]
	 * (U12): the same answers as one speeds() call per guess, from one calculator call.
	 */
	speedsMany(input, side, index, statsList, packed = null) {
		const tr = (input.field.pseudoWeather || []).some(x => x.id === 'trickroom');
		return this._answers(input, side, index, statsList, packed).map(r => (r.notComputed ? r : {speeds: r.speeds, trickRoom: tr}));
	}

	/** {speeds: {slot: {stat, actionSpeed} | {notComputed}}, trickRoom}: the port's own per-slot answer. */
	speeds(input, guess = null, packed = null) {
		const r = this._answer(input, guess, packed);
		if (r.notComputed) return r;
		const tr = (input.field.pseudoWeather || []).some(x => x.id === 'trickroom');
		return {speeds: r.speeds, trickRoom: tr};
	}

	/**
	 * orderKeys(input, guess, slots, running = null, moves = null) -> {slot: {order, priority, fractional, speed}}
	 * | {notComputed: {cause}}. moves: {slot: move id} (each slot's queued move; `running.move` for the running
	 * action's slot when not given). priority is the integer priority plus the fractional one (null with
	 * fractional 'random' when Showdown draws for it: Quick Claw, Quick Draw); speed is the action speed.
	 */
	orderKeys(input, guess, slots, running = null, moves = null, packed = null) {
		const r = this._answer(input, guess, packed);
		if (r.notComputed) return r;
		const out = {};
		for (const slot of slots) {
			const sp = r.speeds[slot];
			if (!sp) return {notComputed: {cause: `speed: ${slot} is not an active Pokemon`}};
			if (sp.notComputed) return {notComputed: sp.notComputed};
			const move = (moves && moves[slot]) || (running && running.slot === slot ? running.move : null);
			let priority = null, fractional = null;
			if (move) {
				const pr = r.priority && r.priority[slot];
				if (!pr) return {notComputed: {cause: `speed: no priority for ${slot}`}};
				if (pr.notComputed) return {notComputed: pr.notComputed};
				const m = pr[move];
				if (!m) return {notComputed: {cause: `speed: ${move} is not in ${slot}'s move slots`}};
				fractional = m.fractional;
				priority = m.fractional === 'random' ? null : m.priority + m.fractional;
			}
			out[slot] = {order: MOVE_ORDER, priority, fractional, speed: sp.actionSpeed};
		}
		return out;
	}
}

module.exports = {CalcSpeedSource, withGuess, MOVE_ORDER};
