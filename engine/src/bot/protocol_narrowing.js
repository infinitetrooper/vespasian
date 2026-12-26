'use strict';
// In-game narrowing for the bot (Phase 8, Part A; check 8.4c): the same observations the training path's in-game
// narrowing (engine/src/calc/ingame.js InGameNarrowing) makes for one player, made from the lines that player is
// shown instead of from the Battle object, and fed into the same, unchanged Narrowing (engine/src/calc/narrow.js).
//
//   const pn = new ProtocolNarrowing({viewer, state (a ProtocolState), calc, factPath, table?, beliefs?})
//   pn.narrowing        the player's Narrowing (pass to the facts as opts.narrowing)
//   pn.chose(slot, moveId)  the bot's own queued move for a slot this turn (its own choice; needed only when its
//                       Pokémon cannot move, when the move is not shown)
//   pn.reset(k)         the opponent's sheet entry k has every bucket again
//   pn.flush()          the action being read has ended (call when a request comes)
//   pn.stats            {...Narrowing stats, errors, lastError, ordersUnknown}
//
// beliefs (engine/src/belief/index.js Beliefs; docs/v2-plan.md 1.8): closed sheets with believed sets. An observation is
// then made with what is believed when it is made, not when the action began: a line of the action itself can name the item
// or ability that decided the damage. When the believed item or ability of a Pokémon changes, its buckets go back to the
// prior: what they rest on was worked out with the wrong one. (A changed guess of its moves alone does not reset them:
// an observation is of a move that was seen.)
//
// No observation is made of a transformed Pokémon, with open or closed sheets (_copied). With beliefs, none of one whose stats
// Speed Swap, Power Split, Guard Split or Power Trick changed either: they are not those of its spread. (With open sheets it is
// still made, as in training: V1's narrowing stays as V1 learned with it.)
//
// factPath is the fact path's own modules, passed in by the caller so that the bot's require graph holds no part of
// the Battle-reading training path (engine/test/bot_pipeline.test.js): {Narrowing, pack, odds}
// (engine/src/calc/narrow.js, pack.js, odds.js).
//
// The observations, as InGameNarrowing makes them (its header has the rules), for the viewer only:
//   - at the start of each move action: the viewer's input then (ProtocolState.onMoveAction gives it, read before
//     the action's first line) and which slots hold a Pokémon;
//   - hit: the action's first HP line for a target, one of attacker / target the viewer's and the other the
//     opponent's, the action's first move line the attacker's own naming its move, no '[from]', once;
//   - order: two move actions of equal priority, one per side, the second's move line seen naming its move;
//     committed at the end of the turn unless the turn's lines from its first move action on show a move-order
//     effect. The training path reads the two actions' priorities from Showdown's queue; the bot works them out
//     from the moves and what it knows of the two Pokémon (actionPriority below: the move's priority and every
//     priority change the format's Pokémon can have). The first Pokémon's move is the one its action's own move line
//     names (any tag), read when the action ends, so a move shown right after another opening line (Stance Change,
//     confusion, waking up) counts as shown. When the first Pokémon could not move and is the opponent's, its move is
//     not shown and the observation is not made (counted in ordersUnknown).
// An error is counted and the observation skipped, as in InGameNarrowing (it never stops the game).

const {Dex} = require('pokemon-showdown/dist/sim/dex');
const {believeInput} = require('../belief');

const DEX = Dex.mod('champions');
const SLOTS = 'abcdef';
const ORDER_MOVES = new Set(['afteryou', 'quash', 'instruct', 'round', 'firepledge', 'waterpledge', 'grasspledge']);
const ORDER_EFFECTS = /quickclaw|custapberry|quickdraw|Quick Claw|Custap Berry|Quick Draw|ability: Dancer/;
const FRACTION_UP = /^(item: Quick Claw|item: Custap Berry|ability: Quick Draw)$/;
const toID = s => String(s || '').toLowerCase().replace(/[^a-z0-9]+/g, '');
const ENDS = new Set(['', 'upkeep', 'turn', 'win', 'tie', 'switch']);

function parseShown(hp) {
	if (/^0( |$)/.test(hp)) return [0, ''];
	const m = /^(\d+)\/100([yrg]?)/.exec(hp);
	return m ? [Number(m[1]), m[2]] : null;
}

function parseExact(hp) {
	if (/^0( |$)/.test(hp)) return 0;
	const m = /^(\d+)\/(\d+)/.exec(hp);
	return m ? Number(m[1]) : null;
}

/** The lines of one action parsed into HP lines, crit lines, hits a Substitute took and move lines (ingame.js parseAction). */
function parseAction(lines) {
	const out = {hp: [], crit: [], sub: [], moves: []};
	lines.forEach((line, i) => {
		const parts = line.split('|');
		const slot = /^(p[12][a-f]): /.exec(parts[2] || '');
		if (['-damage', '-heal', '-sethp'].includes(parts[1]) && slot) {
			out.hp.push({i, slot: slot[1], kind: parts[1], hp: parts[3], from: parts.slice(4).some(x => x.startsWith('[from]'))});
		} else if (parts[1] === '-crit' && slot) {
			out.crit.push({i, slot: slot[1]});
		} else if (slot && (parts[1] === '-end' || (parts[1] === '-activate' && parts[4] === '[damage]')) &&
			/^(move: )?Substitute$/.test(parts[3] || '')) {
			out.sub.push({i, slot: slot[1]});
		} else if (parts[1] === 'move' && slot) {
			out.moves.push({i, slot: slot[1], move: parts[3], from: parts.slice(4).some(x => x.startsWith('[from]'))});
		}
	});
	return out;
}

/**
 * What a Pokémon's action priority depends on besides its move, read at one moment. A hidden ability or item (null) is
 * the one `belief` gives; `.given(belief)` is the same moment with another belief.
 */
function priorityContext(state, slot, belief = null) {
	const sd = state.sides[slot.slice(0, 2)];
	const k = sd.active[SLOTS.indexOf(slot[2])];
	const m = k === null || k === undefined ? null : sd.mons.get(k);
	if (!m) return null;
	const {ability, item} = state.hidden && !sd.own ? state.now(k) : m; // (null: hidden)
	const at = {k, ability, item, suppressed: m.volatiles.has('gastroacid'),
		noItem: m.volatiles.has('embargo') || state.field.pseudo.has('magicroom'),
		hpFull: sd.own ? m.hp === m.maxhp && m.hp > 0 : m.pct === 100,
		types: m.volatiles.has('roost') ? m.types.filter(t => t !== 'Flying') : m.types,
		down: state.field.pseudo.has('gravity') || m.volatiles.has('ingrain') || m.volatiles.has('smackdown'),
		up: m.volatiles.has('magnetrise') || m.volatiles.has('telekinesis'), terrain: state.field.terrain};
	return contextOf(at, belief);
}

function contextOf(at, belief) {
	const has = at.ability === null && belief ? belief.ability : at.ability;
	const held = at.item === null && belief ? belief.item : at.item;
	const ability = at.suppressed ? '' : has;
	const item = has === 'klutz' || at.noItem ? '' : held;
	let grounded = true;
	if (!at.down && item !== 'ironball' && (at.types.includes('Flying') || ability === 'levitate' || item === 'airballoon' || at.up)) {
		grounded = false;
	}
	return {k: at.k, ability, item, hpFull: at.hpFull, grounded, terrain: at.terrain, given: b => contextOf(at, b)};
}

/**
 * A move action's priority as Showdown's queue gives it (battle.ts getActionSpeed: the move's priority, the
 * ModifyPriority handlers, plus the fractional priority set when the turn's actions were made).
 */
function actionPriority(ctx, moveId, fraction = 0) {
	const mv = DEX.moves.get(moveId);
	if (!mv.exists) return null;
	let p = mv.priority;
	if (ctx.ability === 'galewings' && mv.type === 'Flying' && ctx.hpFull) p += 1;
	if (ctx.ability === 'prankster' && mv.category === 'Status') p += 1;
	if (ctx.ability === 'triage' && mv.flags.heal) p += 3;
	if (mv.id === 'grassyglide' && toID(ctx.terrain) === 'grassyterrain' && ctx.grounded) p += 1;
	let f = fraction;
	if (ctx.ability === 'myceliummight' && mv.category === 'Status') f -= 0.1;
	if (ctx.ability === 'stall') f -= 0.1;
	if (ctx.item === 'laggingtail' || ctx.item === 'fullincense') f -= 0.1;
	return p + f;
}

class ProtocolNarrowing {
	constructor({viewer, state, calc, factPath, table = null, beliefs = null}) {
		if (!factPath || !factPath.Narrowing || !factPath.pack || !factPath.odds) {
			throw new Error('ProtocolNarrowing: factPath must give Narrowing, pack and odds');
		}
		this.beliefs = beliefs;
		if (beliefs) beliefs.onChange = k => this.reset(k);
		this.viewer = viewer;
		this.state = state;
		this.calc = calc;
		this.fp = factPath;
		this.table = table || factPath.odds.loadTable();
		factPath.odds.attach(calc, this.table);
		this.narrowing = new factPath.Narrowing({calc, viewer, table: this.table});
		this.pend = null;
		this.pendingOrder = [];
		this.turnLines = null; // the turn's lines from its first move action on (null before it)
		this.fraction = new Map(); // slot -> fractional priority shown this turn (Quick Claw, Custap Berry, Quick Draw)
		this.ownMoves = new Map(); // slot -> the bot's own queued move this turn
		this.errors = 0;
		this.lastError = null;
		this.ordersUnknown = 0;
		state.onMoveAction = ev => this._guard(() => this.before(ev));
		state.onLine = (line, parts) => this._guard(() => this.line(line, parts));
	}

	get stats() {
		return {...this.narrowing.stats, errors: this.errors, lastError: this.lastError, ordersUnknown: this.ordersUnknown};
	}

	chose(slot, moveId) {
		this.ownMoves.set(slot, toID(moveId));
	}

	reset(k) {
		const s = this.narrowing.sets.get(k);
		if (!s) return;
		s.row = this.fp.odds.rowOf(this.state.sides[this.narrowing.opp].sheet[k].species, this.table);
		s.remaining = s.row ? this.fp.odds.prior(this.table, s.row) : null;
	}

	/** The input at an action's start as it is known now, and its packed form: made when an observation first needs them. */
	_known(pend) {
		const version = this.beliefs ? (this.beliefs.now(), this.beliefs.version) : 0;
		if (!pend.known || pend.known.version !== version) {
			const input = this.beliefs ? believeInput(pend.input, this.viewer, this.beliefs.list) : pend.input;
			pend.known = {version, input, packed: this.fp.pack.packState(input)};
		}
		return pend.known;
	}

	_guard(fn) {
		try {
			fn();
		} catch (e) {
			this.errors++;
			this.lastError = String((e && e.stack) || e);
		}
	}

	/** The action being read has ended (a request has come: Showdown asks only between actions). */
	flush() {
		this._guard(() => this._finish());
	}

	/** Every view line, before the state reads it (and after an action it starts has begun). */
	line(line, parts) {
		const cmd = parts[1];
		if (ENDS.has(cmd)) {
			this._finish();
			if (cmd === 'turn') {
				this.pendingOrder = [];
				this.turnLines = null;
				this.fraction.clear();
				this.ownMoves.clear();
			}
		} else if (this.pend) {
			this.pend.lines.push(line);
		}
		if (cmd === '-activate' && FRACTION_UP.test(parts[3] || '')) {
			const slot = /^(p[12][a-f]): /.exec(parts[2] || '');
			if (slot) this.fraction.set(slot[1], 0.1);
		}
		if (cmd === '-start' && /^(move: )?Encore$/.test(parts[3] || '')) {
			// Champions' Encore replaces a queued move with the encored one (queue.changeAction): an order pair whose
			// second Pokémon is encored before it moves is seen only if its move did not change, which the bot knows
			// for its own Pokémon (its choice) and not for the opponent's
			const slot = /^(p[12][a-f]): /.exec(parts[2] || '');
			if (slot) for (const o of this.pendingOrder) if (o.yNow === slot[1] && o.seen === undefined) o.encored = true;
			// the bot's own Pokémon encored before it moves: from now on its queued move is the encored one (its last
			// move), as Champions' Encore changes the queued action (unless it holds a Mental Herb, which keeps the
			// action and cures the Encore). Order pairs made before this keep the move queued when they were made, as
			// the training path's do (it reads the queue when the first Pokémon moves).
			if (slot && slot[1].slice(0, 2) === this.viewer && this.ownMoves.has(slot[1]) && this.state.willAct(slot[1])) {
				const m = this.state._mon(parts[2]);
				if (m && m.lastMove && m.item !== 'mentalherb') this.ownMoves.set(slot[1], toID(m.lastMove));
			}
		}
		if (cmd === 'swap') this._swapped(parts);
		if (this.turnLines && cmd !== 'turn') this.turnLines.push(line);
		if (cmd === 'upkeep') this._commitOrders();
	}

	/** Ally Switch: what was kept for each of the two slots goes with its Pokémon. */
	_swapped(parts) {
		const slot = /^(p[12])([ab]): /.exec(parts[2] || '');
		if (!slot || SLOTS[Number(parts[3])] === slot[2]) return;
		const a = slot[1] + 'a', b = slot[1] + 'b';
		for (const kept of [this.ownMoves, this.fraction]) {
			const x = kept.get(a), y = kept.get(b);
			kept.delete(a);
			kept.delete(b);
			if (x !== undefined) kept.set(b, x);
			if (y !== undefined) kept.set(a, y);
		}
		for (const o of this.pendingOrder) if (o.yNow === a || o.yNow === b) o.yNow = o.yNow === a ? b : a;
	}

	before(ev) {
		this._finish();
		const {slot, input, line} = ev;
		const st = this.state;
		if (!this.turnLines) this.turnLines = [];
		this.narrowing._rows(input);
		const active = [], moved = [];
		for (const s of ['p1', 'p2']) {
			st.sides[s].active.forEach((k, pos) => {
				if (k === null || k === undefined) return;
				active.push(s + SLOTS[pos]);
				if (st.sides[s].mons.get(k).statsMoved) moved.push(s + SLOTS[pos]);
			});
		}
		const parts = line.split('|');
		const shownMove = parts[1] === 'move' ? toID(parts[3]) : null;
		const aSide = slot.slice(0, 2);
		const aMove = shownMove || (aSide === this.viewer ? this.ownMoves.get(slot) || null : null);
		const aCtx = priorityContext(st, slot);
		const pend = {slot, k: ev.k, input, active, moved, lines: [], aMove};
		this.pend = pend;
		// order: the other side's Pokémon still to move this turn
		for (const ySlot of active) {
			if (ySlot.slice(0, 2) === aSide || !st.willAct(ySlot)) continue;
			const yCtx = priorityContext(st, ySlot);
			if (!yCtx || !aCtx) continue;
			const hiddenFirst = aSide !== this.viewer;
			const hSlot = hiddenFirst ? slot : ySlot;
			const mSlot = hiddenFirst ? ySlot : slot;
			const hiddenIndex = hiddenFirst ? ev.k : yCtx.k;
			const aFraction = this.fraction.get(slot) || 0;
			this.pendingOrder.push({ySlot, yNow: ySlot, yK: yCtx.k, yCtx, yFraction: this.fraction.get(ySlot) || 0, aMove, aSlot: slot,
				yHint: ySlot.slice(0, 2) === this.viewer ? this.ownMoves.get(ySlot) || null : null,
				aPrio: aMove ? actionPriority(aCtx, aMove, aFraction) : null, aCtx, aFraction, first: pend, hiddenFirst,
				hiddenIndex, hSlot, mSlot});
		}
	}

	_finish() {
		const pend = this.pend;
		if (!pend) return;
		this.pend = null;
		const act = parseAction(pend.lines);
		this._shownFirstMove(pend, act);
		const valid = this._validMove(pend, act);
		this._orders(pend, valid);
		this._hits(pend, act, valid);
	}

	/**
	 * The action's own move line (the first naming this Pokémon, any tag) gives its move when the action's opening line
	 * did not (Stance Change, confusion, waking up open it): the order pairs it moved first in get that move.
	 */
	_shownFirstMove(pend, act) {
		if (pend.aMove) return;
		const own = act.moves.find(m => m.slot === pend.slot);
		const mv = own ? DEX.moves.get(own.move) : null;
		if (!mv || !mv.exists) return;
		pend.aMove = mv.id;
		for (const o of this.pendingOrder) {
			if (o.first !== pend || o.aMove) continue;
			o.aMove = mv.id;
			o.aPrio = actionPriority(o.aCtx, mv.id, o.aFraction);
		}
	}

	_validMove(pend, act) {
		const first = act.moves[0];
		if (!first || first.slot !== pend.slot || first.from) return false;
		const mv = DEX.moves.get(first.move);
		if (!mv.exists || (pend.aMove && mv.id !== pend.aMove)) return false;
		pend.move = mv.id;
		return act.moves.filter(m => m.slot === pend.slot).length === 1;
	}

	_orders(pend, valid) {
		for (const o of this.pendingOrder) {
			if (o.yNow !== pend.slot || o.yK !== pend.k || o.seen !== undefined) continue;
			if (!valid) { o.seen = false; continue; }
			if (o.aPrio === null) { // the first Pokémon's move was not shown
				o.seen = false;
				this.ordersUnknown++;
				continue;
			}
			// the second Pokémon must use the move it had queued when the first moved (the training path compares the
			// queue's move with the one used)
			if (o.yHint && o.yHint !== pend.move) { o.seen = false; continue; }
			if (o.encored && !o.yHint) { // an opponent's queued move before Encore changed it is not shown
				o.seen = false;
				this.ordersUnknown++;
				continue;
			}
			o.seen = true;
			o.yMove = pend.move;
			o.moves = {[o.aSlot]: o.aMove, [o.ySlot]: pend.move};
		}
	}

	_commitOrders() {
		const pending = this.pendingOrder;
		this.pendingOrder = [];
		if (!pending.length) return;
		const excluded = (this.turnLines || []).some(l => {
			const p = l.split('|');
			return (p[1] === 'move' && ORDER_MOVES.has(toID(p[3]))) || ORDER_EFFECTS.test(l);
		});
		if (excluded) return;
		for (const o of pending) {
			if (!o.seen || !this._samePriority(o)) continue;
			this._guard(() => this._orderObservation(o));
		}
	}

	/** Only the Speed decided who moved first: the two had the same priority, with hidden abilities and items as believed now. */
	_samePriority(o) {
		let {aPrio, yCtx} = o;
		if (this.beliefs) {
			const hidden = this.beliefs.now()[o.hiddenIndex];
			if (o.hiddenFirst) aPrio = actionPriority(o.aCtx.given(hidden), o.aMove, o.aFraction);
			else yCtx = yCtx.given(hidden);
		}
		const yPrio = actionPriority(yCtx, o.yMove, o.yFraction);
		return aPrio !== null && yPrio !== null && Math.abs(yPrio - aPrio) < 1e-9;
	}

	/**
	 * One of these slots holds a transformed Pokémon: it has the stats of the one it copied, not those of its own spread, and
	 * a copy of an opponent has stats that the player is not shown. Such an observation would rule out true spreads, with open
	 * and with closed sheets. The same goes for stats that a move changed (header: with beliefs only).
	 */
	_copied(pend, slots) {
		return slots.some(slot => {
			const m = this.fp.odds.slotMonOf(pend.input, slot);
			return !!m && (m.transformed || (!!this.beliefs && pend.moved.includes(slot)));
		});
	}

	_orderObservation(o) {
		const n = this.narrowing;
		if (!n.rowOf(o.hiddenIndex) || this._copied(o.first, [o.hSlot, o.mSlot])) return;
		const {input, packed} = this._known(o.first);
		n.observeOrder({input, hiddenIndex: o.hiddenIndex, hiddenFirst: o.hiddenFirst,
			order: {packed, hiddenSlot: o.hSlot, hiddenMove: o.moves[o.hSlot], mySlot: o.mSlot, myMove: o.moves[o.mSlot]}});
	}

	_hits(pend, act, valid) {
		if (!valid) return;
		const v = this.viewer;
		const m = DEX.moves.get(pend.move);
		const multi = !!m.multihit || m.id === 'beatup' || !!m.smartTarget;
		const seen = new Set();
		const damageLines = act.hp.filter(x => x.kind === '-damage' && !x.from);
		const input = pend.input;
		for (const tSlot of pend.active) {
			if (tSlot === pend.slot) continue;
			const aMine = pend.slot.startsWith(v), tMine = tSlot.startsWith(v);
			if (aMine === tMine) continue;
			const first = act.hp.find(x => x.slot === tSlot);
			if (!first || first.kind !== '-damage' || first.from) continue;
			if (multi && damageLines.indexOf(first) !== 0) continue;
			if (seen.has(tSlot)) continue;
			seen.add(tSlot);
			// a Substitute took an earlier hit of this move (ingame.js _hits)
			if (act.sub.some(x => x.slot === tSlot && x.i < first.i)) continue;
			const crit = act.crit.some(c => c.slot === tSlot && c.i < first.i);
			let observation;
			if (tMine) {
				const after = parseExact(first.hp);
				const before = this.fp.odds.slotMonOf(input, tSlot).hp;
				if (after === null || !Number.isInteger(before)) continue;
				observation = {kind: 'exact', loss: before - after, crit};
			} else {
				const after = parseShown(first.hp);
				const tm = this.fp.odds.slotMonOf(input, tSlot);
				if (!after || !tm) continue;
				observation = {kind: 'shown', before: [tm.hpPercent, tm.hpMark || ''], after, crit};
			}
			this._guard(() => this._hitObservation(pend, tSlot, observation));
		}
	}

	_hitObservation(pend, tSlot, observation) {
		// the hidden Pokémon is the one in its slot when the action ends (as InGameNarrowing reads it)
		const hiddenSlot = observation.kind === 'exact' ? pend.slot : tSlot;
		const sd = this.state.sides[hiddenSlot.slice(0, 2)];
		const k = sd.active[SLOTS.indexOf(hiddenSlot[2])];
		if (k === null || k === undefined) return;
		if (!this.narrowing.rowOf(k) || this._copied(pend, [pend.slot, tSlot])) return;
		this.narrowing.observeHit({input: this._known(pend).input, observation, packed: () => this._known(pend).packed,
			request: {attacker: pend.slot, target: tSlot, move: pend.move, hit: 1}});
	}
}

module.exports = {ProtocolNarrowing, parseAction, actionPriority, priorityContext};
