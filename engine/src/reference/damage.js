'use strict';
// TEST ONLY. Never loaded by the fact path (check 3.0e fails if engine/src/calc/index.js loads it).
//
// The reference for every Phase 3 check [B7 amended]: Showdown's own damage function run on a copy of the
// battle, with only the damage roll and the critical hit forced. This is Phase 0's candidate A
// (tools/phase0/inv08_facts.js, SimCandidate), copied, not moved; Phase 0's script is unchanged. What is the
// same as candidate A: the live battle is read once (Battle.toJSON, log dropped) and every computation runs on
// a copy rebuilt from it (Battle.fromJSON); the move is prepared on the copy the way Showdown prepares it
// before damage (prepareMove below is candidate A's prepare, with one step added at the U6-U8 merge: a spread
// move's other targets run the TryHit event too, as Showdown's hitStepTryHitEvent does); the critical hit is forced with
// move.willCrit; the roll is forced through the copy's randomizer; the value is Showdown's
// actions.getDamage. What is added (decisions.md, "Made during build", rows "Phase 3 reference ..."):
//   - every one of the 32 values (16 rolls x crit off / on) is computed on its OWN fresh copy, so nothing one
//     computation changes (a berry eaten, a Sash used) can reach another. Candidate A re-used a copy while a
//     cheap signature of it was unchanged; a fresh copy each time needs no signature.
//   - the roll is forced by running Showdown's own randomizer with the copy's random(16) answering 15 - i, so
//     list position i is the roll whose multiplier is 85 + i percent (lowest to highest). Candidate A
//     re-wrote the randomizer's arithmetic; here Showdown's own code does it.
//   - Showdown's tie shuffles inside Battle.speedSort (two handlers of equal order on one event, e.g. Reflect and
//     Light Screen both up) are not left to the copy's generator: every order Showdown could draw is run, each on
//     its own fresh copy (the forced-order walk, _walk; U13 finish, decisions.md row "Phase 3 3.13c: Showdown's
//     tie shuffles in the reference"), and every output must be identical across the orders (tiesDisagree false).
//   - every OTHER random draw on the copy (Fickle Beam's 30% chance, a Substitute's own damage roll and critical
//     hit while the hit is prepared, Focus Band's 10%, a shuffle outside speedSort...) is walked the same way
//     (U13 finish, user decision: decisions.md row "Phase 3 3.13c: random draws other than the damage roll,
//     critical hit and tie order"): each such draw is answered with every value it can take (random(n) /
//     random(m, n): each integer of its range; randomChance(n, d): true and false, whichever can occur; a shuffle
//     or sample outside speedSort: through its own random(m, n) draws), each sequence on its own fresh copy.
//     otherDraws counts the draws walked, otherOutcomes the most outcome sequences of one value, randomEffects the
//     effects that drew. randomDisagree is true when two outcomes gave different outputs: the value is itself
//     random, so no computed answer can equal Showdown's (compare.js makes a computed answer a mismatch; 3.13c
//     passes such a check only when the calculator answers 'not computed' with its cause).
//   - the move's own TryMove (useMoveInner, between ModifyMove and the hit) runs when it lets the move hit in this
//     action (user decision 2026-12-22, found by 4.20: Electro Shot in rain raises its user's Sp. Atk there and then
//     hits; the second turn of Fly, Dig, Dive, Bounce and Phantom Force ends its user's semi-invulnerability there). Showdown's own onTryMove decides that, on a separate copy (_hitsNow): when it gives a falsy result (a
//     charge turn, a move that fails) the move deals nothing in this action, and the values stay those of the hit
//     from the battle as it is. The other effects' TryMove handlers are not run: they stop the move, or are the
//     Metronome item's count, which the calculator marks 'not computed' where it matters (decisions.md, "Phase 3 the
//     Metronome item's count (U6)").
//   - otherRandom counts the draws that could NOT be walked (a draw of a fraction, random() with no range, or a
//     draw outside a walk); they go to the copy's own generator and 3.13c requires 0. (Candidate A forced Fickle
//     Beam's chance both ways.)
//   - `dealt`: the value after Showdown's own Battle.spreadDamage on the same copy (clamp, the Damage event
//     with Focus Sash, Sturdy and the like, the HP cap in Pokemon.damage), i.e. what the target would lose.
//   - typeMod: the type-effectiveness exponent Showdown's modifyDamage stored for the hit, or null when
//     Showdown's computation never reached modifyDamage (immunity, fixed damage, OHKO, damage callbacks).
//   - accuracy: the number Showdown's hitStepAccuracy passes to its accuracy roll (or true when it makes no
//     roll and hits, false when it makes no roll and misses), read on a separate fresh copy with the move
//     prepared up to the TryHit event, the step before accuracy in Showdown's own order.
//   - handlers: every item, ability, move and condition handler that actually ran during the computations
//     ("kind:id"), and handlerEvents ("kind:id:onEvent"), for the per-handler counts of 3.14b.
//
// const ref = new Reference(battle);   reads the live battle once; never changes it
// ref.damage({attacker: 'p1a', target: 'p2a', move: 'dragonclaw', hit = 1, targetHp?}) ->
//   {kind: 'damage' | 'immune' | 'nodamage' | 'cannot' | 'mixed',
//    rolls: (16) | null, critRolls: (16) | null,      getDamage's value; index i = roll 85 + i %
//    dealt: (16) | null, critDealt: (16) | null,      after spreadDamage (Damage event, HP cap)
//    typeMod: int | null, accuracy: int | true | false, otherRandom: int, handlers: string[],
//    handlerEvents: string[], copies: int,
//    tieOrders, tiesDisagree, tieDraws,                         the walk over tie shuffles
//    otherDraws, otherOutcomes, randomDisagree, randomEffects}   the walk over every other draw
//   With randomDisagree the lists hold the first outcome's values (every other draw answered with its first value:
//   the lowest integer, true for a chance that can be true, no swap in a shuffle).
//   kind 'damage': getDamage returned a number for all 32 (0 included); 'immune': false for all 32 (Showdown's
//   "failed": type or ability immunity, or a base-power callback returning false); 'nodamage': undefined or
//   null for all 32; 'cannot': an effect stops the move being used at all (Showdown's ModifyType / ModifyMove
//   event returns false, e.g. Throat Chop on a sound move; added in U2), with accuracy false and no lists;
//   'mixed': anything else (each list then holds number | false | null), never expected.
// ref.copies   battle copies made so far

// Fresh copies: copies.js gives the same objects as Battle.fromJSON(snapStr), faster (refspeed; see REFSPEED.md).
const {freshCopy} = require('./copies');
const {Dex} = require('pokemon-showdown');

const DEX = Dex.mod('champions');

const SLOT_LETTERS = 'abcdef';

/** 'p2b' -> the Pokémon in that active slot of `battle` (or null). */
function slotMon(battle, slot) {
	if (typeof slot !== 'string' || !/^p[1-4][a-f]$/.test(slot)) throw new Error(`reference: bad slot ${slot}`);
	const side = battle.sides[Number(slot[1]) - 1];
	if (!side) return null;
	return side.active[SLOT_LETTERS.indexOf(slot[2])] || null;
}

/** 'p1a' for an active Pokémon. */
function slotOf(pokemon) {
	return pokemon.side.id + SLOT_LETTERS[pokemon.position];
}

/** The live battle as a string a copy can be rebuilt from (the log is dropped, as candidate A did). */
function snapshotString(battle) {
	return JSON.stringify({...battle.toJSON(), log: []});
}

/** Handler kind for the "kind:id" tags: the four rows of the handler table, or the effect type itself. */
function kindOf(effect) {
	switch (effect.effectType) {
	case 'Item': return 'item';
	case 'Ability': return 'ability';
	case 'Move': return 'move';
	case 'Condition': case 'Weather': case 'Terrain': case 'Status': return 'condition';
	default: return String(effect.effectType || 'unknown').toLowerCase();
	}
}

/**
 * A recorder for one Reference: counts random draws the reference did not force, and which handlers ran.
 */
class Recorder {
	constructor() {
		this.otherRandom = 0;
		this.handlers = new Set();
		this.handlerEvents = new Set();
		// the forced walk over Showdown's random draws (decisions.md, "Made during build", rows "Phase 3 3.13c:
		// Showdown's tie shuffles in the reference" and "Phase 3 3.13c: random draws other than the damage roll,
		// critical hit and tie order"): `tie` is the script of the run being made (set by _walk; the name is kept
		// from the tie-only walk), tieDraws / otherDraws count the tie and other draws walked, tieOrders the runs made,
		// randomEffects the effects that made an other draw ("kind:id")
		this.tie = null;
		this.tieDraws = 0;
		this.tieOrders = 0;
		this.otherDraws = 0;
		this.randomEffects = new Set();
	}
	/**
	 * One walked draw with `range` possible answers, of kind 'tie' or 'other': the script's answer at this position
	 * (0 when the script is shorter), recorded with its range and kind so _walk can run every sequence.
	 */
	take(range, kind) {
		const t = this.tie;
		const k = t.pos < t.plan.length ? t.plan[t.pos] : 0;
		if (!(Number.isInteger(range) && range >= 1)) throw new Error(`reference: walked draw with range ${range}`);
		if (k >= range) throw new Error(`reference: walk: draw ${t.pos} answer ${k} out of range ${range}`);
		t.ranges[t.pos] = range;
		t.kinds[t.pos] = kind;
		t.plan[t.pos] = k;
		t.pos++;
		if (kind === 'tie') this.tieDraws++;
		else this.otherDraws++;
		return k;
	}
	ran(effect, callbackName) {
		if (!effect || !effect.id) return;
		const tag = `${kindOf(effect)}:${effect.id}`;
		this.handlers.add(tag);
		this.handlerEvents.add(`${tag}:${callbackName}`);
	}
}

/**
 * A fresh copy of the battle from its snapshot string, instrumented for the reference:
 * - its random-number generator counts every draw (rec.otherRandom); the forced roll never reaches it;
 * - every event handler that runs on it is recorded (rec.ran).
 * The instrumentation is own properties of the copy (and of its prng object); nothing shared (the dex, the
 * prototypes) is changed.
 */
function instrumentedCopy(snapStr, rec) {
	const copy = freshCopy(snapStr); // = Battle.fromJSON(snapStr), object for object (copies.js)
	copy.send = () => {};
	// The copy carries no log (dropped before copying); these two only edit log lines (as candidate A).
	copy.retargetLastMove = () => {};
	copy.attrLastMove = () => {};
	if (rec) {
		const prng = copy.prng;
		const draw = prng.random;
		const effectTag = () => {
			const e = copy.effect;
			return e && e.id ? `${kindOf(e)}:${e.id}` : 'none';
		};
		// Every other draw (decisions.md row "Phase 3 3.13c: random draws other than the damage roll, critical hit
		// and tie order", user decision, Option A). While a walk script is set (always, inside damage()), an integer
		// draw random(n) / random(m, n) takes each value of its range in turn from the script, with PRNG.random's
		// own range arithmetic (from and to floored when given; `to` falsy means 0 ... from - 1). A draw of a
		// fraction (no range) has no finite set of outcomes: it goes to the copy's generator and is counted in
		// otherRandom (3.13c requires 0), as is any draw made outside a walk.
		prng.random = function (from, to) {
			if (rec.tie && from !== undefined) {
				let lo, n;
				if (from) from = Math.floor(from);
				if (to) to = Math.floor(to);
				if (!to) { lo = 0; n = from; } else { lo = from; n = to - from; }
				if (n === 0) n = 1; // PRNG.random gives `lo` whatever the generator says
				if (n >= 1) {
					rec.randomEffects.add(effectTag());
					return lo + rec.take(n, 'other');
				}
			}
			rec.otherRandom++;
			return draw.call(this, from, to);
		};
		// randomChance(n, d) is random(d) < n: its only values are true and false. While a walk script is set it is
		// one walked draw over the values it can take (true first; only true when n >= d, only false when n <= 0).
		const chance = prng.randomChance;
		prng.randomChance = function (numerator, denominator) {
			if (!rec.tie) return chance.call(this, numerator, denominator);
			const outcomes = numerator >= denominator ? [true] : numerator <= 0 ? [false] : [true, false];
			rec.randomEffects.add(effectTag());
			return outcomes[rec.take(outcomes.length, 'other')];
		};
		// Showdown's tie shuffles: Battle.speedSort breaks a tie between handlers (or Pokemon) of equal order with
		// prng.shuffle. Inside speedSort only, and only while a walk script is set (rec.tie), the shuffle takes each
		// of its draws from the script instead of the generator (the same Fisher-Yates steps as PRNG.shuffle); every
		// draw's range is recorded so _walk can run every sequence. Any other shuffle, and any shuffle when no
		// script is set, goes to the generator and is counted in otherRandom as before.
		let inSpeedSort = 0;
		const speedSort = copy.speedSort;
		copy.speedSort = function (...args) {
			inSpeedSort++;
			try {
				return speedSort.apply(this, args);
			} finally {
				inSpeedSort--;
			}
		};
		const shuffle = prng.shuffle;
		prng.shuffle = function (items, start = 0, end = items.length) {
			// a shuffle outside speedSort runs PRNG.shuffle's own steps, whose random(start, end) draws are walked as
			// other draws (above)
			if (!inSpeedSort || !rec.tie) return shuffle.call(this, items, start, end);
			while (start < end - 1) {
				const k = rec.take(end - start, 'tie');
				const nextIndex = start + k;
				if (start !== nextIndex) [items[start], items[nextIndex]] = [items[nextIndex], items[start]];
				start++;
			}
		};
		// runEvent: every handler (found by findEventHandlers, or the effect's own onEffect handler) goes
		// through resolvePriority, which returns a fresh listener object; its callback is wrapped there.
		// A handler may also be a constant (Battle Armor's `onCriticalHit: false`): runEvent then takes the
		// constant as the event's result. Inside runEvent (never in fieldEvent, which tests the callback's
		// truthiness) such a constant is replaced by a function that records it and returns the same constant;
		// runEvent treats the two alike, because every constant handler in the pinned data has a state object
		// (an ability's, item's or volatile's), so no new state is made (added in U4).
		let inRunEvent = 0;
		const runEvent = copy.runEvent;
		copy.runEvent = function (...args) {
			inRunEvent++;
			try {
				return runEvent.apply(this, args);
			} finally {
				inRunEvent--;
			}
		};
		const resolvePriority = copy.resolvePriority;
		copy.resolvePriority = function (h, callbackName) {
			const out = resolvePriority.call(this, h, callbackName);
			if (out && typeof out.callback === 'function') {
				const cb = out.callback;
				const effect = out.effect;
				out.callback = function (...args) {
					rec.ran(effect, callbackName);
					return cb.apply(this, args);
				};
			} else if (out && out.callback !== undefined && inRunEvent > 0 && out.state) {
				const value = out.callback;
				const effect = out.effect;
				out.callback = function () {
					rec.ran(effect, callbackName);
					return value;
				};
			}
			return out;
		};
		// singleEvent: the effect's own on<Event> callback, passed as Showdown's customCallback (which
		// singleEvent uses in place of effect['on' + eventid]); suppression checks are Showdown's, unchanged.
		const singleEvent = copy.singleEvent;
		copy.singleEvent = function (eventid, effect, state, target, source, sourceEffect, relayVar, customCallback) {
			if (customCallback === undefined && effect && typeof effect[`on${eventid}`] === 'function') {
				const cb = effect[`on${eventid}`];
				customCallback = function (...args) {
					rec.ran(effect, `on${eventid}`);
					return cb.apply(this, args);
				};
			}
			return singleEvent.call(this, eventid, effect, state, target, source, sourceEffect, relayVar, customCallback);
		};
	}
	return copy;
}

/**
 * Candidate A's prepare (one step added at the U6-U8 merge: the other targets' TryHit for a spread move): prepare the move on the copy the way Showdown does before damage:
 * useMoveInner (ModifyType / ModifyMove), trySpreadMoveHit (spread flag from the real target count,
 * PrepareHit), hitStepTryHitEvent (TryHit), spreadMoveHit's own singleEvent TryHit (Brick Break / Psychic
 * Fangs break screens here) and its tryPrimaryHitEvent (TryPrimaryHit: Gems are used here).
 * `tryMove`: the move's own singleEvent TryMove runs too (only for a move that hits in this action; Reference._hitsNow).
 * `upTo: 'TryMove'` returns that event's result; `upTo: 'TryHit'` stops after the TryHit event, the step before
 * accuracy in Showdown's order.
 */
function prepareMove(copy, att, tgt, moveId, hit, {upTo = null, tryMove = false} = {}) {
	let move = copy.dex.getActiveMove(moveId);
	copy.setActiveMove(move, att, tgt);
	copy.singleEvent('ModifyType', move, null, att, tgt, move, move);
	copy.singleEvent('ModifyMove', move, null, att, tgt, move, move);
	move = copy.runEvent('ModifyType', att, tgt, move, move);
	if (!move || typeof move !== 'object') return null; // an effect stops the move being used
	move = copy.runEvent('ModifyMove', att, tgt, move, move);
	if (!move || typeof move !== 'object') return null; // e.g. Throat Chop on a sound move
	const {targets} = att.getMoveTargets(move, tgt);
	if (tryMove || upTo === 'TryMove') {
		const goes = copy.singleEvent('TryMove', move, null, att, tgt, move);
		if (upTo === 'TryMove') return goes;
		if (!goes) throw new Error(`reference: ${moveId}'s TryMove stopped a move that goes on to hit`);
	}
	if (targets.length > 1 && !move.smartTarget) move.spreadHit = true;
	const first = targets[0] || tgt;
	copy.singleEvent('PrepareHit', move, {}, first, att, move);
	copy.runEvent('PrepareHit', att, first, move);
	// hitStepTryHitEvent runs the TryHit event over every target that passed hitStepInvulnerabilityEvent, before any
	// accuracy check; another target's handlers can reach this target's facts (Flash Fire sets move.accuracy = true
	// on the shared move; a Protect-family shield changes a contact attacker). Added at the U6-U8 merge (found by the
	// real-game check 3.5d). Each other target's chain is run on its own (the chains are separate and their effects
	// commute; one runEvent over the array would speed-sort ties between targets with random draws), then this one.
	if (move.spreadHit) {
		for (const t of targets) {
			if (t === tgt) continue;
			if (t.volatiles['commanding'] || copy.runEvent('Invulnerability', t, att, move) === false) continue;
			copy.runEvent('TryHit', [t], att, move);
		}
	}
	copy.runEvent('TryHit', [tgt], att, move);
	if (upTo === 'TryHit') return move;
	// Showdown's hitStepMoveHitLoop sets move.hit before spreadMoveHit runs the move's own TryHit and the
	// TryPrimaryHit event for that hit, and each earlier hit has taken one entry off Beat Up's per-hit attacker
	// list (move.allies) by then. Bug hunt round 2: these two lines came after TryPrimaryHit, so a Substitute's
	// own getDamage read move.hit unset and took Beat Up's first ally, and the value's getDamage then read the
	// next ally (or none on the last hit: Showdown's basePowerCallback threw).
	move.hit = hit;
	if (move.allies) move.allies.splice(0, hit - 1);
	const allies = move.allies ? move.allies.slice() : null;
	copy.singleEvent('TryHit', move, {}, tgt, att, move); // the move's own onTryHit (spreadMoveHit)
	copy.runEvent('TryPrimaryHit', tgt, att, move);
	// A Substitute's onTryPrimaryHit computes this same hit with its own getDamage and returns HIT_SUBSTITUTE, and
	// Showdown then makes no second getDamage for this target in this hit: the hit's damage comes from the same
	// ally. The value's getDamage below is that hit again, so it reads the same entry (bug hunt round 2).
	if (allies) move.allies = allies;
	return move;
}

/** Wrap the move's own callbacks that getDamage calls directly (not through an event), to record them. */
function recordMoveCallbacks(move, rec) {
	for (const name of ['basePowerCallback', 'damageCallback']) {
		const cb = move[name];
		if (typeof cb !== 'function') continue;
		// The ActiveMove is this copy's own object (Dex.getActiveMove deep-copies the data), so this
		// own-property change reaches nothing shared.
		move[name] = function (...args) {
			rec.ran(move, name);
			return cb.apply(this, args);
		};
	}
}

// The forced walk's limit per value (decisions.md rows "Phase 3 3.13c: ...": a walk that cannot finish fails loudly,
// never a silent cap). 7! orders of one tied group of seven; a Substitute's own roll and crit are 32 sequences.
const MAX_TIE_ORDERS = 5040;

/**
 * The forced walk (see Reference._walk): run fn() once per sequence of answers to the random draws Showdown makes
 * on the copies fn() builds with the recorder `rec`, each on its own fresh copy. Shared by the damage reference and
 * the speed reference (engine/src/reference/speed.js; added after formal run 2, which met a tie between two Unaware
 * handlers while reading speeds).
 */
function walkDraws(rec, fn) {
	let plan = [];
	const runs = [];
	for (;;) {
		const t = {plan: plan.slice(), pos: 0, ranges: [], kinds: []};
		rec.tie = t;
		let out;
		try {
			out = fn();
		} finally {
			rec.tie = null;
		}
		// the draws actually made in this run (a shorter run drops the unused tail of the script)
		const made = t.plan.slice(0, t.pos), ranges = t.ranges.slice(0, t.pos), kinds = t.kinds.slice(0, t.pos);
		runs.push({out, other: JSON.stringify(made.map((k, j) => (kinds[j] === 'other' ? [k, ranges[j]] : null))
			.filter(x => x))});
		rec.tieOrders++;
		if (runs.length > MAX_TIE_ORDERS) throw new Error(`reference: random-draw walk exceeded ${MAX_TIE_ORDERS} runs`);
		let j = made.length - 1;
		while (j >= 0 && made[j] + 1 >= ranges[j]) j--;
		if (j < 0) break;
		plan = made.slice(0, j);
		plan.push(made[j] + 1);
	}
	const key = o => JSON.stringify(o, (k, v) => (v === undefined ? '__undefined__' : v));
	const groups = new Map();
	for (const r of runs) {
		const k = key(r.out);
		if (!groups.has(r.other)) groups.set(r.other, new Set());
		groups.get(r.other).add(k);
	}
	let tieAgree = true, tieOrders = 0;
	const firsts = new Set();
	for (const [other, outs] of groups) {
		if (outs.size !== 1) tieAgree = false;
		firsts.add([...outs][0]);
		tieOrders = Math.max(tieOrders, runs.filter(r => r.other === other).length);
	}
	const randomAgree = tieAgree ? firsts.size === 1 : true;
	return {out: runs[0].out, orders: runs.length, tieOrders, outcomes: groups.size, tieAgree, randomAgree,
		agree: new Set(runs.map(r => key(r.out))).size === 1};
}

const hasTryMove = moveId => typeof DEX.moves.get(moveId).onTryMove === 'function';

/** Reference._hitsNow's question, on a plain copy of the snapshot (no draw is walked or counted, and a guessed spread
 * cannot change the answer); also for a caller that prepares the move itself (harness/calc_reference.js direct). */
function hitsNow(snapStr, {attacker, target, move: moveId, hit}) {
	if (!hasTryMove(moveId)) return false;
	const copy = instrumentedCopy(snapStr, null);
	const att = slotMon(copy, attacker), tgt = slotMon(copy, target);
	if (!att || !tgt) throw new Error(`reference: slot empty on the copy (${attacker} -> ${target})`);
	return !!prepareMove(copy, att, tgt, moveId, hit, {upTo: 'TryMove'});
}

class Reference {
	/** @param {Battle} battle the live battle; it is read once here (toJSON) and never changed. */
	constructor(battle) {
		this.snapStr = snapshotString(battle);
		this.copies = 0;
		this.hitsNow = new Map();
	}

	_copy(rec) {
		this.copies++;
		return instrumentedCopy(this.snapStr, rec);
	}

	/**
	 * Whether the move's own onTryMove lets it go on to hit in this action (see the header), asked of Showdown on a
	 * copy of its own: on a charge turn the handler also changes the battle (the raise, the charging volatile), so it
	 * may not run on the copy a value is computed on. False for a move without the handler (there is nothing to run).
	 */
	_hitsNow(q) {
		if (!hasTryMove(q.move)) return false;
		const key = `${q.attacker}|${q.target}|${q.move}`;
		if (!this.hitsNow.has(key)) {
			this.copies++;
			this.hitsNow.set(key, hitsNow(this.snapStr, q));
		}
		return this.hitsNow.get(key);
	}

	/**
	 * One forced computation on its own fresh copy: roll i (multiplier 85 + i %), crit forced on or off.
	 * Returns {value: getDamage's result, dealt, typeMod, rolled}.
	 */
	_one(rec, {attacker, target, move: moveId, hit, targetHp}, i, crit) {
		const copy = this._copy(rec);
		const att = slotMon(copy, attacker), tgt = slotMon(copy, target);
		if (!att || !tgt) throw new Error(`reference: slot empty on the copy (${attacker} -> ${target})`);
		if (targetHp !== undefined) tgt.hp = targetHp;
		const move = prepareMove(copy, att, tgt, moveId, hit, {tryMove: this._hitsNow({attacker, target, move: moveId, hit})});
		if (!move) return {value: undefined, dealt: null, typeMod: null, cannot: true};
		recordMoveCallbacks(move, rec);
		move.willCrit = crit;
		// The roll: Showdown's own randomizer, with the copy's random(16) answering 15 - i. Any other draw
		// inside the randomizer would be a change in Showdown's code: refused loudly.
		let rolled = 0;
		const randomizer = copy.randomizer;
		copy.randomizer = function (baseDamage) {
			rolled++;
			const own = Object.prototype.hasOwnProperty.call(this, 'random');
			const saved = this.random;
			this.random = (m, n) => {
				if (m === 16 && n === undefined) return 15 - i;
				throw new Error(`reference: unexpected draw random(${m}, ${n}) inside the randomizer`);
			};
			try {
				return randomizer.call(this, baseDamage);
			} finally {
				if (own) this.random = saved;
				else delete this.random;
			}
		};
		const value = copy.actions.getDamage(att, tgt, move, true);
		if (rolled > 1) throw new Error(`reference: the randomizer ran ${rolled} times in one getDamage`);
		// modifyDamage stores the clamped type-effectiveness exponent before it returns; it ran iff the roll did
		const typeMod = rolled ? tgt.getMoveHitData(move).typeMod : null;
		let dealt = null;
		if (typeof value === 'number') {
			const r = copy.spreadDamage([value], [tgt], att, move)[0];
			dealt = typeof r === 'number' ? r : (r === false ? false : null);
		}
		return {value, dealt, typeMod};
	}

	/**
	 * The forced walk: run fn() once per sequence of answers to the random draws Showdown makes on the copy (tie
	 * shuffles inside speedSort, and every other draw; depth first, since one answer can change which later draws
	 * occur), each on its own fresh copy. The runs are grouped by their answers to the OTHER draws: within a group
	 * only the tie order differs, and every output must be identical (tieAgree; decisions.md row "Phase 3 3.13c:
	 * Showdown's tie shuffles in the reference"); across groups the outputs may differ only as a value that is
	 * itself random (randomAgree false; row "Phase 3 3.13c: random draws other than the damage roll, critical hit
	 * and tie order"). Returns {out: the first run's output (every draw answered 0), orders: runs made, tieOrders:
	 * the largest group, outcomes: the number of groups, tieAgree, randomAgree, agree}. More than MAX_TIE_ORDERS
	 * runs throws.
	 */
	_walk(rec, fn) {
		return walkDraws(rec, fn);
	}

	/** Showdown's accuracy for the move against the target (see the header). */
	_accuracy(rec, {attacker, target, move: moveId, hit, targetHp}) {
		const copy = this._copy(rec);
		const att = slotMon(copy, attacker), tgt = slotMon(copy, target);
		if (!att || !tgt) throw new Error(`reference: slot empty on the copy (${attacker} -> ${target})`);
		if (targetHp !== undefined) tgt.hp = targetHp;
		const move = prepareMove(copy, att, tgt, moveId, hit, {upTo: 'TryHit', tryMove: this._hitsNow({attacker, target, move: moveId, hit})});
		if (!move) return false; // the move cannot be used
		const calls = [];
		copy.randomChance = (numerator, denominator) => {
			calls.push([numerator, denominator]);
			return true;
		};
		const res = copy.actions.hitStepAccuracy([tgt], att, move);
		if (calls.length > 1) {
			throw new Error(`reference: ${calls.length} chance rolls while computing accuracy (${JSON.stringify(calls)})`);
		}
		if (calls.length === 1) {
			const [num, den] = calls[0];
			if (den !== 100) throw new Error(`reference: accuracy roll out of ${den}, not 100`);
			return num;
		}
		return res[0] === false ? false : true;
	}

	/**
	 * Showdown's own damage for one attacker, move, target and hit, every roll, crit off and on.
	 * @param {{attacker: string, target: string, move: string, hit?: number, targetHp?: number}} q
	 */
	damage({attacker, target, move, hit = 1, targetHp}) {
		const q = {attacker, target, move, hit, targetHp};
		const rec = new Recorder();
		const copiesBefore = this.copies;
		const raw = {false: [], true: []}, dealt = {false: [], true: []};
		const typeMods = new Set();
		let cannot = 0;
		let tieOrders = 1, tiesDisagree = false, otherOutcomes = 1, randomDisagree = false;
		const walked = fn => {
			const w = this._walk(rec, fn);
			tieOrders = Math.max(tieOrders, w.tieOrders);
			otherOutcomes = Math.max(otherOutcomes, w.outcomes);
			if (!w.tieAgree) tiesDisagree = true;
			if (!w.randomAgree) randomDisagree = true;
			return w.out;
		};
		for (const crit of [false, true]) {
			for (let i = 0; i < 16; i++) {
				const one = walked(() => this._one(rec, q, i, crit));
				if (one.cannot) cannot++;
				raw[crit].push(one.value);
				dealt[crit].push(one.dealt);
				typeMods.add(one.typeMod);
			}
		}
		if (typeMods.size !== 1) throw new Error(`reference: typeMod differs between rolls (${[...typeMods]})`);
		const accuracy = walked(() => this._accuracy(rec, q));
		const all = raw.false.concat(raw.true);
		let kind;
		if (cannot && cannot !== 32) throw new Error(`reference: the move could be used in only ${32 - cannot} of 32 runs`);
		if (cannot) kind = 'cannot';
		else if (all.every(v => typeof v === 'number')) kind = 'damage';
		else if (all.every(v => v === false)) kind = 'immune';
		else if (all.every(v => v === undefined || v === null)) kind = 'nodamage';
		else kind = 'mixed';
		const norm = v => (typeof v === 'number' || v === false ? v : null);
		const lists = kind === 'damage' || kind === 'mixed';
		return {
			kind,
			rolls: lists ? raw.false.map(norm) : null,
			critRolls: lists ? raw.true.map(norm) : null,
			dealt: lists ? dealt.false : null,
			critDealt: lists ? dealt.true : null,
			typeMod: [...typeMods][0],
			accuracy,
			otherRandom: rec.otherRandom,
			// the forced walk: the most tie orders run for one outcome of the other draws (1 = no tie shuffle), whether
			// every tie order gave identical outputs, and the tie draws made in all
			tieOrders, tiesDisagree, tieDraws: rec.tieDraws,
			// every other draw walked: the draws made in all, the most outcome sequences of one value (1 = none), whether
			// two outcomes gave different outputs (the value is itself random), and the effects that drew
			otherDraws: rec.otherDraws, otherOutcomes, randomDisagree, randomEffects: [...rec.randomEffects].sort(),
			handlers: [...rec.handlers].sort(),
			handlerEvents: [...rec.handlerEvents].sort(),
			copies: this.copies - copiesBefore,
		};
	}
}

module.exports = {Reference, slotMon, slotOf, snapshotString, instrumentedCopy, prepareMove, hitsNow, Recorder, kindOf, walkDraws};
