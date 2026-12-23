'use strict';
// In-game narrowing of an opponent's hidden spreads [C11] (U11; decisions.md, "Made during build", rows "Phase 3
// bucket statements and ruling out" and "Phase 3 hidden spreads: the guesses, the guaranteed range and narrowing
// (U11)"). Part of the fact path: it never loads the reference.
//
// One Narrowing per player (the viewer). For each of the opponent's sheet entries it keeps the remaining buckets of
// that entry's row (engine/src/calc/odds.js rowOf; before anything is observed: every bucket, the usage prior).
// Observations come from what the player saw, and a bucket is ruled out only when EVERY member spread is
// contradicted by the observation (never on its representative alone). When an observation would leave no
// bucket, the entry resets to the prior (every bucket) and the reset is counted; the set is never empty.
//
//   observeHit({input, request, observation, packed?}) -> {k, row, before, after, kept, reset, evaluations, ...}
//     input: the player's view at the start of the move action (Game.factInput(viewer)); request: {attacker,
//     target, move, hit: 1}; exactly one of the two is the opponent's Pokémon with the hidden spread.
//     observation: {kind: 'exact', loss, crit}        the hidden Pokémon hit one of mine: my Pokémon lost `loss` HP
//                  {kind: 'shown', before: [pct, mark], after: [pct, mark], crit}
//                                                    mine hit the hidden Pokémon: its shown HP went from / to
//     packed (optional): () -> pack.packState(input), for a caller that packs an input once for several observations
//     (called when this one needs it, so that a failure counts as this observation's; what it gives is not changed).
//     The calculator (calc/core/src/hidden.rs narrow_hit) tries every member at every HP its shown percentage
//     allows, with Showdown's damage step; a member it cannot compute is kept.
//   observeOrder({input, hiddenIndex, hiddenFirst, keys | order}) -> {...}
//     two move actions of equal order and priority ran one after the other; keys(stats) -> {hidden, mine} gives
//     the two action speeds with the hidden Pokémon's stats set to `stats` (the speed interface,
//     engine/src/calc/speedsource.js orderKeys). A member is consistent when the one that moved first has an
//     action speed at least the other's (an exact tie can go either way: nothing is ruled out on a tie).
//     order: {packed, hiddenSlot, hiddenMove, mySlot, myMove} in place of keys when the speeds are the calculator's own
//     (CalcSpeedSource.orderKeys with the two queued moves): the same walk, run inside the calculator in one call
//     (calc/core/src/hidden.rs narrow_order). The walk below stays for the harnesses and as its reference.
//   remaining(k) -> [bucket index] (the prior when nothing is known yet); rowOf(k)
//   snapshot() -> {k: [bucket index]} the current sets (for the view-pair check 3.11e)
//   stats: {observations, ruledOut, resets, notComputedObservations, evaluations}

const pack = require('./pack');
const odds = require('./odds');

const MARKS = {'': 0, y: 1, r: 2, g: 3};

class Narrowing {
	constructor({calc, viewer, input = null, table = odds.loadTable()}) {
		this.calc = odds.attach(calc, table);
		this.viewer = viewer;
		this.opp = viewer === 'p1' ? 'p2' : 'p1';
		this.table = table;
		this.sets = new Map(); // sheet index -> {row, remaining}
		this.stats = {observations: 0, ruledOut: 0, resets: 0, notComputedObservations: 0, evaluations: 0, noRow: 0};
		this.events = [];
		if (input) this._rows(input);
	}

	_rows(input) {
		const mons = input.sides[this.opp].mons;
		mons.forEach((m, k) => {
			if (!this.sets.has(k)) {
				const row = odds.rowOf(m.sheetSpecies, this.table);
				this.sets.set(k, {row, remaining: row ? odds.prior(this.table, row) : null});
			}
		});
	}

	rowOf(k) {
		const s = this.sets.get(k);
		return s ? s.row : null;
	}

	remaining(k) {
		const s = this.sets.get(k);
		return s && s.remaining ? s.remaining.slice() : null;
	}

	snapshot() {
		const out = {};
		for (const [k, s] of [...this.sets.entries()].sort((a, b) => a[0] - b[0])) out[k] = s.remaining ? s.remaining.slice() : null;
		return out;
	}

	_apply(k, keptMask, info) {
		const s = this.sets.get(k);
		const before = s.remaining.slice();
		let after = before.filter((b, i) => keptMask[i]);
		let reset = false;
		const w = odds.weightsOf(this.table, s.row);
		if (!after.length || !(odds.fsum(after.map(b => w[b])) > 0)) {
			after = odds.prior(this.table, s.row);
			reset = true;
			this.stats.resets++;
		}
		this.stats.ruledOut += before.length - before.filter((b, i) => keptMask[i]).length;
		s.remaining = after;
		const ev = {k, row: s.row, before, after: after.slice(), kept: before.filter((b, i) => keptMask[i]), reset, ...info};
		this.events.push(ev);
		return ev;
	}

	observeHit({input, request, observation, packed: shared = null}) {
		this._rows(input);
		this.stats.observations++;
		let packed = shared ? shared() : pack.packState(input);
		if (shared) packed = {...packed, strings: packed.strings.slice()}; // packRequest may add a move's name to them
		const req = pack.packRequest(request, packed);
		// the calculator's own rule in JS; the calculator itself is asked only when that finds no one to narrow
		let {hidden} = odds.findHidden(input, request);
		if (!hidden || !this.rowOf(hidden.index)) {
			const probe = this.calc.hiddenPairPacked(packed, req, {row: null, range: false});
			if (!probe.hidden) {
				this.stats.notComputedObservations++;
				return {skipped: probe.notComputed ? probe.notComputed.cause : 'no hidden Pokémon in the pair'};
			}
			hidden = probe.hidden;
		}
		const k = hidden.index;
		const s = this.sets.get(k);
		if (!s || !s.row) {
			this.stats.noRow++;
			return {k, skipped: 'no usage statistics row'};
		}
		const crit = observation.crit ? 1 : 0;
		const obs = observation.kind === 'exact' ? [0, observation.loss, crit] :
			[1, observation.before[0], MARKS[observation.before[1] || ''], observation.after[0], MARKS[observation.after[1] || ''], crit];
		const r = this.calc.narrowHitPacked(packed, req, s.row, s.remaining, obs);
		if (r.notComputed) {
			this.stats.notComputedObservations++;
			return {k, skipped: r.notComputed.cause};
		}
		this.stats.evaluations += r.evaluations;
		return this._apply(k, r.kept, {type: 'hit', role: hidden.role, evaluations: r.evaluations,
			notComputedMembers: r.notComputedMembers, blocked: r.blocked || null});
	}

	/**
	 * keys(stats) -> {hidden, mine} | {notComputed}: the two action speeds with the hidden Pokémon's stats set
	 * (the speed interface). memberStats: this row's buckets as stats (calc.bucketMemberStats), so each distinct
	 * Speed is asked once.
	 */
	observeOrder({input, hiddenIndex, hiddenFirst, keys, order = null}) {
		this._rows(input);
		this.stats.observations++;
		const s = this.sets.get(hiddenIndex);
		if (!s || !s.row) {
			this.stats.noRow++;
			return {k: hiddenIndex, skipped: 'no usage statistics row'};
		}
		const species = input.sides[this.opp].mons[hiddenIndex].speciesId;
		if (order) {
			const r = this.calc.narrowOrderPacked(order.packed, {...order, hiddenIndex, hiddenFirst},
				odds.memberStatsFlat(this.calc, s.row, species), s.remaining);
			return this._apply(hiddenIndex, r.kept, {type: 'order', hiddenFirst, speeds: r.speeds});
		}
		const members = odds.memberStats(this.calc, s.row, species);
		const bySpe = new Map();
		const consistent = stats => {
			const key = stats[5];
			if (!bySpe.has(key)) {
				const k = keys(stats);
				if (!k || k.notComputed) bySpe.set(key, true); // not computed: never ruled out
				else bySpe.set(key, hiddenFirst ? k.hidden >= k.mine : k.mine >= k.hidden);
			}
			return bySpe.get(key);
		};
		const kept = s.remaining.map(b => members[b].members.some(consistent));
		return this._apply(hiddenIndex, kept, {type: 'order', hiddenFirst, speeds: [...bySpe.keys()].length});
	}
}

module.exports = {Narrowing, MARKS};
