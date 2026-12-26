'use strict';
// In-game narrowing for production play [C11] (U12): what the narrowing harness (engine/src/harness/calc_narrow.js,
// its Watcher in 'calc' mode) does to keep each player's remaining buckets, without any of its checks and without
// the reference. Built for check 3.7, which measures the whole C10/C11 scope (facts and narrowing) in the
// simulator workers; the facts of a decision read `narrowing(viewer)` (engine/src/calc/index.js opts.narrowing).
//
// Both players narrow (one Narrowing each, engine/src/calc/narrow.js), from the player's view only, exactly as the
// harness does (decisions.md, "Made during build", rows "Phase 3 hidden spreads: the guesses, the guaranteed range
// and narrowing (U11)" and "Phase 3 U12 in-game narrowing for production"):
//   - at the start of each move action, each player's view (Game.factInput(viewer), no true spreads) and the HP of
//     the Pokémon on the field;
//   - hit: the action's first HP line for a target ('-damage', no '[from]'; a multi-hit move's first damage line
//     only), one of attacker / target the viewer's and the other the opponent's, the action's first '|move|' line
//     the attacker's own (naming the action's move, no '[from]', once);
//   - order: two move actions of equal order and priority, one per side, the second's move line seen naming its
//     queued move; committed at the end of the turn (its residual action) unless the player's log of the turn shows
//     a move-order effect (After You, Quash, Instruct, Round, the Pledges, Dancer, Quick Claw / Custap Berry / Quick
//     Draw); the speeds come from the calculator's speed port (calc.narrowOrderPacked). A pair is not observed by a
//     player who was never shown one of the two queued moves (user decision 2026-12-18 on check 8.4c's leaks,
//     shownQueued below): the first mover is the opponent's and its action showed no move line of its own naming
//     its queued move (it could not move: sleep, flinch, ...), or the second mover is the opponent's and was
//     encored before it moved (Champions' Encore re-queues its action: the move it had queued is never shown).
//   - neither when one of the two Pokémon is transformed at the action's start: it has the stats of the one it copied, not
//     those of its own spread, and a copy of an opponent has stats its player is not shown. The bot's own reader follows
//     the same rule (engine/src/bot/protocol_narrowing.js _copied).
// It only reads the battle (its log, its queue and the state reader's view); it never changes the battle, copies it
// or calls Showdown's damage code. An error inside it is counted (`errors`, with the last message) and the
// observation skipped, so a fault rules nothing out (narrowing only ever keeps more buckets) and never stops the
// game; the bench and the equivalence test require 0 errors.
//
//   new InGameNarrowing(game, {calc, table? | tables?: {p1, p2}, viewers? = ['p1', 'p2']}) -> hooks game.battle.runAction
//     tables: each viewer's own bucket table (odds.loadTables' views); table: the same one for both
//     viewers: the players who narrow; the other's Narrowing stays at the prior (a worker leaves out who does not read it)
//   .narrowing(viewer) -> the viewer's Narrowing (pass as computeFacts' opts.narrowing)
//   .stats -> {p1: Narrowing stats, p2: ..., errors, lastError, ms: {read, hit, order}}

const {performance} = require('node:perf_hooks');
const {viewLines} = require('../view');
const odds = require('./odds');
const pack = require('./pack');
const {Narrowing} = require('./narrow');

const ORDER_MOVES = new Set(['afteryou', 'quash', 'instruct', 'round', 'firepledge', 'waterpledge', 'grasspledge']);
const ORDER_EFFECTS = /quickclaw|custapberry|quickdraw|Quick Claw|Custap Berry|Quick Draw|ability: Dancer/;
const SLOTS = 'abcdef';
const SIDES = ['p1', 'p2'];
const toID = s => String(s || '').toLowerCase().replace(/[^a-z0-9]+/g, '');
const slotOf = p => p.side.id + SLOTS[p.position];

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

/** The view lines of one action parsed into HP lines, crit lines, hits a Substitute took and move lines. */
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
 * What the viewer `v` was shown of the queued moves of the order pairs pending (user decision 2026-12-18 on check
 * 8.4c's leaks), from its view of one move action (`lines`, parsed `act`; `name` the action's queued move's name):
 *   - a pair whose first action this is: firstShown = the action showed a move line of its own naming its queued
 *     move (any tag; none when it could not move: '|cant|', a confusion self-hit, ...);
 *   - a pair whose second Pokémon has not moved yet and is shown encored here ('|-start|<its slot>: ...|Encore'):
 *     encored (Champions' Encore re-queues its action with the encored move, queue.changeAction).
 * Shared with the narrowing harness's Watcher (engine/src/harness/calc_narrow.js), which observes the same pairs.
 */
function shownQueued(pendingOrder, v, pend, lines, act, name) {
	const firstShown = act.moves.some(m => m.slot === pend.aSlot && m.move === name);
	const encored = new Set();
	for (const l of lines) {
		const p = l.split('|');
		if (p[1] !== '-start' || !/^(move: )?Encore$/.test(p[3] || '')) continue;
		const slot = /^(p[12][a-f]): /.exec(p[2] || '');
		if (slot) encored.add(slot[1]);
	}
	for (const o of pendingOrder) {
		if (o.v !== v) continue;
		if (o.first === pend) o.firstShown = firstShown;
		if (o.seen === undefined && encored.has(o.ySlot)) o.encored = true;
	}
}

/** One of these slots holds a transformed Pokémon in this input (see the header). */
const copied = (input, slots) => slots.some(slot => {
	const m = odds.slotMonOf(input, slot);
	return !!m && m.transformed;
});

/** The pair uses a queued move its viewer was never shown: the opponent's first mover's, or the opponent's second
 * mover's from before an Encore re-queued it. */
function unshownQueued(o) {
	return o.hiddenFirst ? !o.firstShown : !!o.encored;
}

class InGameNarrowing {
	constructor(game, {calc, table = null, tables = null, viewers = SIDES}) {
		this.game = game;
		this.battle = game.battle;
		this.calc = calc;
		const both = tables ? null : table || odds.loadTable();
		this.tables = tables || {p1: both, p2: both};
		this.viewers = viewers;
		this.narrow = {};
		for (const v of SIDES) this.narrow[v] = new Narrowing({calc, viewer: v, table: this.tables[v]});
		this.pendingOrder = [];
		this.turnSeen = -1;
		this.turnStart = 0;
		this.errors = 0;
		this.lastError = null;
		this.ms = {read: 0, hit: 0, order: 0};
		this.install();
	}

	narrowing(viewer) {
		return this.narrow[viewer];
	}

	get stats() {
		return {p1: {...this.narrow.p1.stats}, p2: {...this.narrow.p2.stats}, errors: this.errors, lastError: this.lastError,
			ms: {...this.ms}};
	}

	_error(e) {
		this.errors++;
		this.lastError = String((e && e.stack) || e);
	}

	install() {
		const self = this;
		const battle = this.battle;
		const orig = battle.runAction;
		battle.runAction = function (action) {
			if (action.choice === 'residual') {
				try {
					self.commitOrders();
				} catch (e) {
					self._error(e);
				}
			}
			let pend = null;
			if (action.choice === 'move' && action.pokemon && !action.pokemon.fainted && action.pokemon.isActive && action.move) {
				try {
					pend = self.before(action);
				} catch (e) {
					self._error(e);
				}
			}
			const r = orig.call(this, action);
			if (pend) {
				try {
					self.after(pend);
				} catch (e) {
					self._error(e);
				}
			}
			return r;
		};
	}

	_newTurn() {
		if (this.battle.turn !== this.turnSeen) {
			this.turnSeen = this.battle.turn;
			this.pendingOrder = []; // a turn that ended without a residual action (the game ended) commits nothing
			this.turnStart = this.battle.log.length;
		}
	}

	before(action) {
		this._newTurn();
		const t0 = performance.now();
		const battle = this.battle;
		const A = action.pokemon;
		const aSlot = slotOf(A);
		const inputs = {};
		for (const v of this.viewers) {
			inputs[v] = this.game.factInput(v);
			this.narrow[v]._rows(inputs[v]);
		}
		const pend = {action, A, aSlot, move: action.move.id, logStart: battle.log.length, inputs, packed: {}, hp: new Map()};
		for (const side of battle.sides) for (const p of side.active) if (p) pend.hp.set(slotOf(p), p.hp);
		// order: queued move actions of equal order and priority on the other side
		for (const Y of battle.queue.list) {
			if (Y.choice !== 'move' || !Y.pokemon || Y.pokemon.fainted || !Y.pokemon.isActive || Y.pokemon.side === A.side) continue;
			if (Y.order !== action.order || Y.priority !== action.priority) continue;
			for (const v of this.viewers) {
				const hiddenFirst = A.side.id !== v;
				const H = hiddenFirst ? A : Y.pokemon;
				const mine = hiddenFirst ? Y.pokemon : A;
				this.pendingOrder.push({v, Y: Y.pokemon, yMove: Y.move.id, hiddenFirst, input: inputs[v],
					hiddenIndex: H.side.team.indexOf(H.set), hSlot: slotOf(H), mSlot: slotOf(mine),
					moves: {[aSlot]: action.move.id, [slotOf(Y.pokemon)]: Y.move.id}, first: pend, ySlot: slotOf(Y.pokemon)});
			}
		}
		this.ms.read += performance.now() - t0;
		return pend;
	}

	after(pend) {
		const slice = this.battle.log.slice(pend.logStart);
		for (const v of this.viewers) {
			const lines = viewLines(slice, v);
			const act = parseAction(lines);
			shownQueued(this.pendingOrder, v, pend, lines, act, this.battle.dex.moves.get(pend.move).name);
			this._orders(v, pend, act);
			this._hits(v, pend, act);
		}
	}

	_validMove(pend, act) {
		const first = act.moves[0];
		const name = this.battle.dex.moves.get(pend.move).name;
		return first && first.slot === pend.aSlot && first.move === name && !first.from &&
			act.moves.filter(m => m.slot === pend.aSlot).length === 1;
	}

	_orders(v, pend, act) {
		for (const o of this.pendingOrder) {
			if (o.v !== v || o.Y !== pend.A || o.seen !== undefined) continue;
			o.seen = this._validMove(pend, act) && pend.move === o.yMove;
		}
	}

	commitOrders() {
		const pending = this.pendingOrder;
		this.pendingOrder = [];
		if (!pending.length) return;
		const excluded = {};
		for (const v of this.viewers) {
			excluded[v] = viewLines(this.battle.log.slice(this.turnStart), v).some(l => {
				const p = l.split('|');
				return (p[1] === 'move' && ORDER_MOVES.has(toID(p[3]))) || ORDER_EFFECTS.test(l);
			});
		}
		for (const o of pending) {
			if (!o.seen || excluded[o.v] || unshownQueued(o)) continue;
			const t0 = performance.now();
			try {
				this._orderObservation(o.v, o);
			} catch (e) {
				this._error(e);
			}
			this.ms.order += performance.now() - t0;
		}
	}

	/** The packed form of what `v` saw at an action's start: made when an observation first needs it, for all of them. */
	_packed(pend, v) {
		if (!pend.packed[v]) pend.packed[v] = pack.packState(pend.inputs[v]);
		return pend.packed[v];
	}

	_orderObservation(v, o) {
		const n = this.narrow[v];
		if (!n.rowOf(o.hiddenIndex) || copied(o.input, [o.hSlot, o.mSlot])) return;
		const packed = this._packed(o.first, v); // o.input is o.first's
		n.observeOrder({input: o.input, hiddenIndex: o.hiddenIndex, hiddenFirst: o.hiddenFirst,
			order: {packed, hiddenSlot: o.hSlot, hiddenMove: o.moves[o.hSlot], mySlot: o.mSlot, myMove: o.moves[o.mSlot]}});
	}

	_hits(v, pend, act) {
		if (!this._validMove(pend, act)) return;
		const m = this.battle.dex.moves.get(pend.move);
		const multi = !!m.multihit || m.id === 'beatup' || !!m.smartTarget;
		const seen = new Set();
		const damageLines = act.hp.filter(x => x.kind === '-damage' && !x.from);
		const input = pend.inputs[v];
		for (const [tSlot] of pend.hp) {
			if (tSlot === pend.aSlot) continue;
			const aMine = pend.aSlot.startsWith(v), tMine = tSlot.startsWith(v);
			if (aMine === tMine) continue; // one must be mine and the other the opponent's
			const first = act.hp.find(x => x.slot === tSlot);
			if (!first || first.kind !== '-damage' || first.from) continue;
			if (multi && damageLines.indexOf(first) !== 0) continue;
			if (seen.has(tSlot)) continue;
			seen.add(tSlot);
			// a Substitute took an earlier hit of this move: the first HP line is a later hit's, and the critical hit before it
			// and the hit's number are not known to be its own
			if (act.sub.some(x => x.slot === tSlot && x.i < first.i)) continue;
			const crit = act.crit.some(c => c.slot === tSlot && c.i < first.i);
			let observation;
			if (tMine) {
				const after = parseExact(first.hp);
				const before = odds.slotMonOf(input, tSlot).hp;
				if (after === null || !Number.isInteger(before)) continue;
				observation = {kind: 'exact', loss: before - after, crit};
			} else {
				const after = parseShown(first.hp);
				const tm = odds.slotMonOf(input, tSlot);
				if (!after || !tm) continue;
				observation = {kind: 'shown', before: [tm.hpPercent, tm.hpMark || ''], after, crit};
			}
			this._hitObservation(v, pend, tSlot, observation);
		}
	}

	_hitObservation(v, pend, tSlot, observation) {
		const hiddenSlot = observation.kind === 'exact' ? pend.aSlot : tSlot;
		const side = this.battle.sides[Number(hiddenSlot[1]) - 1];
		const H = side.active[SLOTS.indexOf(hiddenSlot[2])] || null;
		if (!H) return;
		const k = H.side.team.indexOf(H.set);
		if (!this.narrow[v].rowOf(k) || copied(pend.inputs[v], [pend.aSlot, tSlot])) return;
		const t0 = performance.now();
		this.narrow[v].observeHit({input: pend.inputs[v], request: {attacker: pend.aSlot, target: tSlot, move: pend.move, hit: 1},
			observation, packed: () => this._packed(pend, v)});
		this.ms.hit += performance.now() - t0;
	}
}

module.exports = {InGameNarrowing, parseAction, parseShown, parseExact, shownQueued, unshownQueued};
