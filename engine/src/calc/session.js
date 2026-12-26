'use strict';
// The facts of a simulator worker (U12, check 3.7): the whole C10/C11 scope at every decision a player makes with
// more than one legal option, uncached (decisions.md, "Made during build", rows "Phase 3 what 3.7 counts" and
// "Phase 3 U12 ..."). One FactSession per worker process; one InGameNarrowing per game (both players narrow from
// their own view as the game is played, engine/src/calc/ingame.js).
//
//   new FactSession({calc, table?, costCounters = true})
//   .startGame(game, {tables?, viewers?})   hooks the game's narrowing (call before the game's first choice)
//                                        tables: {p1, p2}, each player's own bucket table, for its narrowing and its facts
//                                        (odds.loadTables' views; default: the session's `table` for both); viewers: the
//                                        players whose facts will be asked for (default: both)
//   .decide(game, side) -> {text, rows, notComputed, illusion}   every fact of `side`'s view now (one call into the
//                                        calculator with that player's narrowing, U12), as the frame's `facts` JSON
//                                        text (engine/src/calc/wire.js's form; the worker puts it into the decide
//                                        frame as it is) and its counts
//   .endGame(game)
//   .counters -> {factDecisions, facts, notComputedFacts, notComputedNonIllusion, ns: {total, stateRead, modifiers,
//       rolls, probabilities, narrowing, send}, computations, narrowingErrors, lastNarrowingError}
//     Cost split (nanoseconds, summed over fact decisions; divide by factDecisions for a per-decision figure):
//       stateRead      the state reader (Game.factInput) and packing its input for the calculator
//       modifiers      time inside the calculator's damage computations outside the 16-roll loops: the move's
//                      preparation, accuracy, immunity, type effectiveness, base power, stats and every modifier
//                      before the roll, worked out once per matchup and guess
//       rolls          the 16 rolls x (no crit, crit) and their values after the damage step
//       probabilities  the rest of the fact path: the bucket guesses and their odds, the guaranteed ranges'
//                      set-up, the speed odds, what-ifs, KO flags and the calls into the calculator
//       narrowing      the in-game narrowing of both players (its own state reads and observations), made while
//                      the game is played between decisions
//       send           0 since U12: the calculator writes the frame's form itself, inside `probabilities`
//     modifiers and rolls come from the calculator's own clock counters (calc.costCounters), switched on with
//     `costCounters`; they only read the clock and change no value.
// There is no cache of any kind: every fact of every decision is computed from that decision's state; nothing is
// kept from one decision to the next (the per-call packing and the per-call reuse of a case the read-tracking rule
// proves identical live only inside one computeFacts call).

const {performance} = require('node:perf_hooks');
const {factsText} = require('./index');
const pack = require('./pack');
const odds = require('./odds');
const {InGameNarrowing} = require('./ingame');

const NS = 1e6; // ns per ms

class FactSession {
	constructor({calc, table = odds.loadTable(), costCounters = true}) {
		this.calc = calc;
		this.table = table;
		odds.attach(calc, table);
		this.costCounters = !!costCounters && typeof calc.costCounters === 'function';
		if (this.costCounters) {
			calc.costCounters(true);
			calc.costTake();
		}
		this.games = new WeakMap();
		this.c = {factDecisions: 0, facts: 0, notComputedFacts: 0, notComputedIllusion: 0, computations: 0,
			ns: {total: 0, stateRead: 0, modifiers: 0, rolls: 0, probabilities: 0, narrowing: 0, send: 0},
			narrowingErrors: 0, lastNarrowingError: null};
		this.ended = {errors: 0, narrowMs: 0, narrowStats: {}};
	}

	startGame(game, {tables = {p1: this.table, p2: this.table}, viewers = undefined} = {}) {
		const n = new InGameNarrowing(game, {calc: this.calc, tables, viewers});
		this.games.set(game, n);
		return n;
	}

	_narrowMs(n) {
		return n.ms.read + n.ms.hit + n.ms.order;
	}

	static _addStats(into, n) {
		for (const v of ['p1', 'p2']) {
			for (const [k, x] of Object.entries(n.narrow[v].stats)) into[k] = (into[k] || 0) + x;
		}
	}

	endGame(game) {
		const n = this.games.get(game);
		if (!n) return;
		this.ended.errors += n.errors;
		this.ended.narrowMs += this._narrowMs(n);
		FactSession._addStats(this.ended.narrowStats, n);
		if (n.lastError) this.c.lastNarrowingError = n.lastError;
		this.games.delete(game);
	}

	decide(game, side) {
		const n = this.games.get(game);
		if (!n) throw new Error('FactSession.decide: the game was not started with startGame');
		if (!n.viewers.includes(side)) throw new Error(`FactSession.decide: ${side} is not one of the game's viewers`);
		if (this.costCounters) this.calc.costTake(); // the narrowing's computations since the last decision are its own
		const t0 = performance.now();
		const input = game.factInput(side);
		const packed = pack.packState(input);
		const t1 = performance.now();
		const out = factsText(this.calc, input, {narrowing: n.narrowing(side), table: n.tables[side], packed});
		const t2 = performance.now();
		const t3 = t2;
		const c = this.c;
		c.factDecisions++;
		c.facts += out.rows;
		c.notComputedFacts += out.notComputed;
		c.notComputedIllusion += out.illusion;
		let damageNs = 0, rollsNs = 0;
		if (this.costCounters) {
			const k = this.calc.costTake();
			damageNs = k.damageNs;
			rollsNs = k.rollsNs;
			c.computations += k.computations;
		}
		const readNs = (t1 - t0) * NS, factsNs = (t2 - t1) * NS;
		c.ns.stateRead += readNs;
		c.ns.rolls += rollsNs;
		c.ns.modifiers += damageNs - rollsNs;
		c.ns.probabilities += Math.max(0, factsNs - damageNs);
		c.ns.send += (t3 - t2) * NS;
		c.ns.total += (t3 - t0) * NS;
		return out;
	}

	/** Totals so far; narrowing time includes games still running. */
	get counters() {
		let narrowMs = this.ended.narrowMs, errors = this.ended.errors;
		// games still running are not enumerable from the WeakMap; their share is added by the caller via liveNarrowing
		const c = this.c;
		return {...c, ns: {...c.ns, narrowing: narrowMs * NS}, narrowingErrors: errors,
			narrowStats: {...this.ended.narrowStats}};
	}

	/** Counters including the narrowing of the given running games. */
	countersWith(liveGames) {
		const out = this.counters;
		for (const g of liveGames) {
			const n = this.games.get(g);
			if (!n) continue;
			out.ns.narrowing += this._narrowMs(n) * NS;
			out.narrowingErrors += n.errors;
			FactSession._addStats(out.narrowStats, n);
			if (n.lastError) out.lastNarrowingError = n.lastError;
		}
		return out;
	}
}

module.exports = {FactSession};
