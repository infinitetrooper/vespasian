'use strict';
// Look-ahead, package LA1: samples what a player cannot see (docs/think-ahead-plan.md section 3.3). Reads the root
// text's object only; every random number comes from the `rng` handed in.
//
//   sampleHidden(root, rng, {table, world = 1}) -> hidden     (rng: engine/src/rng.js Rng; table: the calculator's bucket
//                                                   table, default the shipped one; world: 1, 2, ... for closed sheets)
//   hidden = {
//     order: [sheet index x 4],                     the opponent's brought four in team order: the two in the slots first,
//                                                   the bench in a random order (where one stands there is never shown)
//     sets: {<index>: {item, ability, moves}} | null    closed sheets only: the details taken as true for the unshown ones
//     spreads: {<index>: {nature, evs}},            one per brought Pokémon: a remaining bucket by usage weight, then one
//                                                   of its member spreads uniformly; no row: a neutral spread
//     hp: {<index>: HP},                            exact HP, uniformly among the values that show the same percentage and
//                                                   colour mark for the sampled maximum
//     counters: {p1: {<index>: C}, p2: {...}}       hidden from BOTH players, for either side's Pokémon:
//       C = {sleep:     how many tries it still needs (Showdown's statusState.time),
//            confusion: the same for confusion,
//            trap:      ends of turn a partial trap still lasts,
//            rampage:   Showdown's lockedmove.trueDuration,
//            sub:       HP its Substitute has left,
//            aim:       the target location (1 or 2) of a charging move}      only the ones that apply
//   }
//   Throws HiddenError when nothing fits what was shown (the caller treats it as unsupported).
//
// Counters are drawn with Showdown's own odds given what was shown so far: a sleep lasts 2, 3 or 3 tries (Champions), a
// confusion 2 to 5, a partial trap 5 or 6 ends of turn, a rampage 2 or 3 turns; the draws that the turns seen rule out are
// left out and the rest keep their odds. Also exported: hpValues(pct, mark, maxhp), draws (the tables above).

const {Dex} = require('pokemon-showdown/dist/sim/dex');
const odds = require('../calc/odds');

const DEX = Dex.mod('champions');
const STATS = ['hp', 'atk', 'def', 'spa', 'spd', 'spe'];
const BROUGHT = 4;
const NEUTRAL = Object.freeze({nature: 'Hardy', evs: Object.freeze({hp: 0, atk: 0, def: 0, spa: 0, spd: 0, spe: 0})});

class HiddenError extends Error {}

const draws = Object.freeze({sleep: [2, 3, 3], confusion: [2, 3, 4, 5], trap: [5, 6], rampage: [2, 3]});

/** The HP values of a Pokémon with `maxhp` that are shown as this percentage and mark (Champions' getHealth). */
function hpValues(pct, mark, maxhp) {
	const out = [];
	const lo = pct <= 1 ? 1 : Math.ceil(pct * maxhp / 100);
	const hi = Math.min(maxhp, Math.ceil((pct + 1) * maxhp / 100) - 1);
	for (let h = lo; h <= hi; h++) {
		if (pct === 20 && mark !== (h * 5 > maxhp ? 'y' : 'r')) continue;
		if (pct === 50 && mark !== (h * 2 > maxhp ? 'g' : 'y')) continue;
		out.push(h);
	}
	return out;
}

function maxHpOf(baseSpeciesId, evs) {
	return DEX.species.get(baseSpeciesId).baseStats.hp + evs.hp + 75;
}

const parsed = new Map();
function memberSpread(text) {
	let s = parsed.get(text);
	if (!s) {
		const [nature, points] = text.split(':');
		const v = points.split('/').map(Number);
		s = {nature, evs: Object.fromEntries(STATS.map((k, i) => [k, v[i]]))};
		parsed.set(text, s);
	}
	return {nature: s.nature, evs: {...s.evs}};
}

/** A remaining bucket by weight, then one of its spreads; with `ok` only the spreads it accepts (null: none). */
function sampleSpread(sheetSpecies, remaining, rng, table, ok = null) {
	const row = odds.rowOf(sheetSpecies, table);
	if (!row) return !ok || ok(NEUTRAL) ? {nature: NEUTRAL.nature, evs: {...NEUTRAL.evs}} : null;
	const buckets = table.rows[row];
	const from = remaining && remaining.length ? remaining : buckets.map((_, i) => i);
	if (ok) {
		const all = [];
		for (const i of from) {
			for (const text of buckets[i].members) {
				if (ok(memberSpread(text))) all.push([text, buckets[i].weight / buckets[i].members.length]);
			}
		}
		return all.length ? memberSpread(all[pickWeighted(all.map(x => x[1]), rng)][0]) : null;
	}
	const total = from.reduce((a, i) => a + buckets[i].weight, 0);
	let u = rng.float() * total;
	let pick = from[from.length - 1];
	for (const i of from) {
		u -= buckets[i].weight;
		if (u < 0) {
			pick = i;
			break;
		}
	}
	return memberSpread(rng.pick(buckets[pick].members));
}

/** One of `values` minus the turns already seen, among those still above 0. */
function left(values, seen, rng) {
	const ok = values.map(v => v - seen).filter(v => v >= 1);
	return ok.length ? rng.pick(ok) : 1;
}

function shuffle(list, rng) {
	for (let i = list.length - 1; i > 0; i--) {
		const j = rng.int(i + 1);
		[list[i], list[j]] = [list[j], list[i]];
	}
	return list;
}

/** Closed sheets: the details taken as true, one draw per entry (world 1: the belief itself). */
function sampleSets(root, rng, world) {
	const b = root.beliefs;
	if (!b || !b.sets) throw new HiddenError('closed-sheets:no-beliefs');
	const out = {};
	for (const k of Object.keys(b.sets)) {
		const believed = b.sets[k];
		const rows = (world > 1 && b.odds && b.odds[k]) || [];
		const set = rows.length ? rows[pickWeighted(rows.map(r => r.weight), rng)] : believed;
		out[k] = {item: set.item, ability: set.ability, moves: set.moves.map(m => (typeof m === 'string' ? m : m.id))};
	}
	return out;
}

function pickWeighted(weights, rng) {
	let u = rng.float() * weights.reduce((a, b) => a + b, 0);
	for (let i = 0; i < weights.length; i++) {
		u -= weights[i];
		if (u < 0) return i;
	}
	return weights.length - 1;
}

function sampleHidden(root, rng, {table = odds.loadTable(), world = 1} = {}) {
	const opp = root.side === 'p1' ? 'p2' : 'p1';
	const theirs = root.input.sides[opp];
	const n = Math.min(BROUGHT, theirs.mons.length);
	const active = theirs.active.filter(k => k !== null);
	const seen = theirs.mons.map((_, k) => k).filter(k => theirs.mons[k].inPlay && !active.includes(k));
	const unseen = shuffle(theirs.mons.map((_, k) => k).filter(k => !theirs.mons[k].inPlay && !active.includes(k)), rng);
	if (active.length + seen.length > n) throw new HiddenError('more-than-four-shown');
	const bench = shuffle([...seen, ...unseen.slice(0, n - active.length - seen.length)], rng);
	const order = [...active, ...bench];

	const spreads = {}, hp = {};
	for (const k of order.slice().sort((a, b) => a - b)) {
		const m = theirs.mons[k];
		const remaining = root.remaining ? root.remaining[k] : null;
		const fits = spread => {
			const max = maxHpOf(m.baseSpeciesId, spread.evs);
			return m.fainted ? [0] : m.inPlay ? hpValues(m.hpPercent, m.hpMark, max) : [max];
		};
		let values = [];
		for (let tries = 0; tries < 8 && !values.length; tries++) {
			spreads[k] = sampleSpread(m.sheetSpecies, remaining, rng, table);
			values = fits(spreads[k]);
		}
		if (!values.length) { // below 100 maximum HP some percentages exist only for some spreads: draw among those
			spreads[k] = sampleSpread(m.sheetSpecies, remaining, rng, table, s => fits(s).length > 0);
			values = spreads[k] ? fits(spreads[k]) : [];
		}
		if (!values.length) throw new HiddenError('hp-percentage');
		hp[k] = values.length === 1 ? values[0] : rng.pick(values);
	}

	const counters = {p1: {}, p2: {}};
	for (const s of ['p1', 'p2']) {
		root.input.sides[s].mons.forEach((m, k) => {
			const t = root.timers.mons[s][k];
			if (!t || !m.inPlay || m.fainted) return;
			const c = {};
			if (m.status === 'slp' && t.status) {
				c.sleep = left(t.status.fixed ? [t.status.fixed] : draws.sleep, t.status.seen, rng);
			}
			for (const v of m.volatiles) {
				const r = t.vol[v.id];
				if (!r) continue;
				if (v.id === 'confusion') c.confusion = left(draws.confusion, r.hits, rng);
				else if (v.id === 'partiallytrapped') {
					const by = r.by && root.input.sides[r.by[0]].mons[r.by[1]];
					c.trap = left(by && by.item === 'gripclaw' ? [8] : draws.trap, r.ticks, rng);
				} else if (v.id === 'lockedmove') c.rampage = left(draws.rampage, r.ticks, rng);
				else if (v.id === 'substitute') {
					const [bs, bk] = r.by || [s, k];
					const maker = root.input.sides[bs].mons[bk];
					const max = maker.maxhp !== null ? maker.maxhp : spreads[bk] ? maxHpOf(maker.baseSpeciesId, spreads[bk].evs) : 0;
					const full = Math.max(1, Math.floor(max / 4));
					c.sub = r.hits && full > 1 ? 1 + rng.int(full - 1) : full;
				} else if (v.id === 'twoturnmove') c.aim = 1 + rng.int(2);
			}
			if (Object.keys(c).length) counters[s][k] = c;
		});
	}
	return {order, sets: root.rules === 'closed' ? sampleSets(root, rng, world) : null, spreads, hp, counters};
}

module.exports = {sampleHidden, sampleSpread, hpValues, maxHpOf, draws, HiddenError, NEUTRAL};
