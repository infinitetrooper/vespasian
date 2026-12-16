'use strict';
// TEST ONLY. The reference for speed facts (check 3.4): Showdown's own speed code run on copies of the battle.
// Never loaded by the fact path (3.0e).
//
// referenceSpeeds(battle) -> {speeds: {slot: {stat, actionSpeed}}, order: [slot, ...],
//                             priority: {slot: {moveid: {priority, fractional}}}}
// referenceSpeedsTraced(battle) -> the same plus handlers: ['kind:id', ...] (every handler that ran; U9)
//   For every Pokémon standing in an active slot, on its own fresh copy of the battle:
//     stat        = Pokemon.getStat('spe', false, false): the Speed stat with boosts and every ModifySpe
//                   handler (Tailwind, paralysis, Choice Scarf, weather-speed abilities, ...)
//     actionSpeed = Pokemon.getActionSpeed(): what Showdown's queue sorts move actions by (Trick Room
//                   applied; the Champions format's own version when it overrides it)
//   order: the slots sorted the way Showdown's queue sorts move actions of the same priority (highest
//   actionSpeed first). Showdown breaks an exact tie with a random shuffle; the reference cannot know that
//   draw, so tied slots are listed in slot order and 3.4b excludes exact ties, as the plan says.
//   priority (added in U9): for every move in the Pokémon's move slots, what Showdown's queue gives a move
//   action of it chosen now (BattleQueue.resolveAction, on a copy): `priority` is the integer part that
//   Battle.getActionSpeed(action) computes (the base move's priority, the move's own ModifyPriority, the
//   ModifyPriority event) and `fractional` the FractionalPriority event's result, or 'random' when that event
//   drew a random number (Quick Claw, Quick Draw: a random-order effect the order checks leave out).
//   The live battle is only read (toJSON); every other random draw on a copy is counted (otherRandom) and
//   referenceSpeeds throws if there is one, since a speed that depends on a draw is not a single value.

const {slotOf, snapshotString, instrumentedCopy, Recorder} = require('./damage');

const LETTERS = 'abcdef';

function activeSlots(battle) {
	const out = [];
	for (const side of battle.sides) {
		for (const p of side.active) if (p && !p.fainted) out.push(slotOf(p));
	}
	return out;
}

function at(copy, slot) {
	return copy.sides[Number(slot[1]) - 1].active[LETTERS.indexOf(slot[2])];
}

/** A target location for a move of `p` that names an active foe (or 0: Showdown then picks one itself). */
function targetLocFor(p) {
	for (const foe of p.side.foe.active) {
		if (foe && !foe.fainted) return p.getLocOf(foe);
	}
	return 0;
}

/**
 * Each move's priority and fractional priority for the Pokémon in `slot`, on the copy `copy` (made with the
 * recorder `rec`): the move actions are resolved the way the queue resolves a chosen move at the start of a turn.
 * A random draw inside the FractionalPriority event makes that move's fractional priority 'random'; any other
 * draw (a random target when no foe stands: it never changes a priority) is not counted against the reference.
 */
function priorities(copy, slot, rec) {
	const p = at(copy, slot);
	const out = {};
	const runEvent = copy.runEvent;
	let fractionalDraws = 0;
	copy.runEvent = function (eventid, ...args) {
		if (eventid !== 'FractionalPriority') return runEvent.call(this, eventid, ...args);
		const before = rec.otherRandom;
		try {
			return runEvent.call(this, eventid, ...args);
		} finally {
			fractionalDraws += rec.otherRandom - before;
		}
	};
	try {
		for (const ms of p.moveSlots) {
			const before = rec.otherRandom;
			const drawsBefore = fractionalDraws;
			const [action] = copy.queue.resolveAction({choice: 'move', pokemon: p, moveid: ms.id, targetLoc: targetLocFor(p)})
				.filter(a => a.choice === 'move');
			const random = fractionalDraws > drawsBefore;
			// the integer part (priority + fractional is a double: round away the representation error)
			out[ms.id] = {priority: Math.round(action.priority - action.fractionalPriority) + 0,
				fractional: random ? 'random' : action.fractionalPriority};
			// draws outside the FractionalPriority event (a random target) are not the reference's concern here
			rec.otherRandom = before;
		}
	} finally {
		copy.runEvent = runEvent;
	}
	return out;
}

function compute(battle, rec) {
	const snap = snapshotString(battle);
	const speeds = {};
	const priority = {};
	for (const slot of activeSlots(battle)) { // raw fields only (side id, position, fainted)
		const stat = at(instrumentedCopy(snap, rec), slot).getStat('spe', false, false);
		const actionSpeed = at(instrumentedCopy(snap, rec), slot).getActionSpeed();
		speeds[slot] = {stat, actionSpeed};
	}
	if (rec.otherRandom) throw new Error(`reference speed: ${rec.otherRandom} random draws while reading speeds`);
	for (const slot of Object.keys(speeds)) {
		// a copy of its own for each slot: resolving actions only reads the battle, but each slot starts fresh
		priority[slot] = priorities(instrumentedCopy(snap, rec), slot, rec);
	}
	const order = Object.keys(speeds).sort((a, b) => (speeds[b].actionSpeed - speeds[a].actionSpeed) || (a < b ? -1 : 1));
	return {speeds, order, priority};
}

function referenceSpeeds(battle) {
	return compute(battle, new Recorder());
}

/** referenceSpeeds plus the handlers that ran (the scenario files' `handlers`, for 3.15b coverage). */
function referenceSpeedsTraced(battle) {
	const rec = new Recorder();
	const out = compute(battle, rec);
	return {...out, handlers: [...rec.handlers].sort()};
}

module.exports = {referenceSpeeds, referenceSpeedsTraced, activeSlots};
