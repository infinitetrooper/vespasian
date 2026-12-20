'use strict';
// Max-damage bot, yardstick v1 [C3], frozen at the end of Phase 3 (check 3.8): the Phase 1 build's rules,
// tie-breaks and random draws, unchanged, with every damage number now from the verified Rust fact calculator
// (engine/src/calc/binding.js), read from the same player-view input the model's facts use (Game.factInput, the
// state reader engine/src/calc/state.js). It never loads Smogon's calculator (asserted by check 3.8). The Phase 1
// build (on @smogon/calc 0.12.0) is kept, test only, as engine/src/reference/maxdamage_phase1.js for 3.8's
// information-only comparison.
//
//   new MaxDamageBot({seed, spreads, calc?})
//     seed     the bot's own random numbers (engine/src/rng.js): leads, forced replacements, and turns where
//              a Pokémon has no damaging option
//     spreads  (speciesName) -> {nature, evs} | null: the spread assumed for an opponent's Pokémon (in
//              production: its most common spread in the pinned stats table, engine/src/spreads.js)
//     calc     the fact calculator (tests); default: botCalculator(), loaded once per process
//   bot.decide({request, view, legal, exclude, factInput}) -> {choice, ranked: [{choice, score}]}
//     factInput  () -> the deciding player's calculator input (Game.factInput(side); engine/src/decide.js passes
//                it, lazily). Needed at a turn decision; preview and forced switches do not read it.
//     `ranked` lists the joint options it scored on a turn, best first (empty at preview and forced switches).
//   VERSION === 'v1'
//   botCalculator() -> the shared calculator handle: binding.load in 'production' mode once calc/manifest.json
//     exists (written by `verify phase-3 --write-manifest`); until then in 'verify' mode, as the 3.7 bench loads
//     it (same addon, same binding; verify mode also requires the addon to be the source tree's build). The mode
//     used is botCalculator().mode.
//
// It uses only what its player is shown: {request, view} (the tracker, engine/src/tracker.js: the opponent's open
// sheet at preview, each Pokémon's move actions since it came in) and the player-view calculator input (no true
// spreads: the opponent's stats come from the assumed spread). The exact rules, tie-breaks and readings are in
// docs/verification/phase-1.md, section "Max-damage bot: tie-breaks and readings" (check 1.6g). In short:
//   - Each move-and-target option of each active Pokémon gets a score: for every Pokémon it would hit,
//     expected damage (mean of the 16 rolls) as a share of that Pokémon's remaining HP, CAPPED at 100%,
//     summed over the opponents it hits, minus the same for its own partner, times the move's accuracy.
//   - A certain knockout (100% accurate, lowest roll >= the most HP the target can have) beats any option
//     that isn't one. Then the higher score, then the higher uncapped score.
//   - The Pokémon with the better best option chooses first; if its choice is a certain knockout, the other
//     ignores that target unless it has no other damaging option.
//   - Mega Evolves on the first turn it can; never switches by choice; with no damaging option a Pokémon
//     picks at random; a refused choice [C1] is replaced by the next-best still-legal option of its ranking.
//   - Preview: brings the 4 with the best type matchup; leads and forced replacements are random.
// What changed with the calculator (decisions.md, "Made during build", rows "Phase 3 U14 ..."):
//   - One damage call per (attacker, form, move, target, hit) on the packed player-view input
//     (calc.damagePacked): the calculator models the whole board as shown (field, screens, abilities, items,
//     volatiles) and applies the spread reduction from the real target count.
//   - Opponent's stats: calc.spreadStats of the assumed spread, set on the input with pack.withGuessPacked (as
//     engine/src/calc/speedsource.js sets a guess); its maximum HP is that spread's.
//   - A Mega option: the input after engine/src/calc/whatif.js megaEvolve, of which only the Mega Pokémon's own
//     entry (with its first listed ability and its status and boosts as they were) and its side's Mega flags are
//     kept: the field and every other Pokémon as currently shown, as the phase-1 rules say (the Mega form's
//     species, types, base stats and first listed ability; what its ability would set off is not anticipated).
//     When megaEvolve answers 'not computed' (an effect of the new ability it cannot work out exactly), the
//     Mega options score as no damage (counted in bot.stats.megaNotComputed).
//   - Multi-hit: the sum over hits 1..n of the calculator's per-hit answers, n as the Phase 1 build read it
//     (a fixed count; 2-5 hits: 5 with Skill Link, else 3; Parental Bond: 2 when Showdown would apply it).
//   - A 'not computed' answer [C12] scores as no damage and is counted in bot.stats.notComputed.
//   - An opponent's possible Illusion is ignored: the Pokémon shown is taken as real (user decision 2026-12-20,
//     "Attack what's shown"; shownAsReal clears the input's Illusion flag for the bot's own reading only).

const fs = require('node:fs');
const {Dex} = require('pokemon-showdown/dist/sim/dex');
const {Rng} = require('../rng');
const {slotString} = require('../actions');
const {Tracker, parseIdent, detailsSpecies} = require('../tracker');
const binding = require('../calc/binding');
const pack = require('../calc/pack');
const {megaEvolve} = require('../calc/whatif');
const {MANIFEST_PATH} = require('../calc/manifest');

const VERSION = 'v1';
const DEX = Dex.mod('champions');
const STATS = ['hp', 'atk', 'def', 'spa', 'spd', 'spe'];
const DEFAULT_SPREAD = Object.freeze({nature: 'Serious', evs: Object.freeze({hp: 0, atk: 0, def: 0, spa: 0, spd: 0, spe: 0})});
const SINGLE_TARGET = new Set(['normal', 'any', 'adjacentFoe', 'adjacentAlly', 'adjacentAllyOrSelf']);
const SPREAD_TARGET = new Set(['allAdjacentFoes', 'allAdjacent']);
const FIRST_TURN_ONLY = new Set(['fakeout', 'firstimpression']);
const LETTERS = 'abcdef';
const toID = s => String(s || '').toLowerCase().replace(/[^a-z0-9]+/g, '');
const otherSide = s => (s === 'p1' ? 'p2' : 'p1');

const ZERO = Object.freeze({ko: false, koTargets: new Set(), score: 0, raw: 0, single: null, order: 0, rand: 0});
const NO_DAMAGE = Object.freeze({mean: 0, min: 0});

let shared = null;
/** The bot's calculator, loaded once per process (see the header for the mode). */
function botCalculator() {
	if (!shared) shared = binding.load({mode: fs.existsSync(MANIFEST_PATH) ? 'production' : 'verify'});
	return shared;
}

// ------------------------------------------------------------------ small helpers

/** Mean and lowest total damage from a calc result's damage (number, 16 rolls, or one list per hit). */
function damageStats(d) {
	if (typeof d === 'number') return {mean: d, min: d};
	if (!d || !d.length) return {mean: 0, min: 0};
	if (Array.isArray(d[0])) {
		let mean = 0, min = 0;
		for (const hit of d) {
			const s = damageStats(hit);
			mean += s.mean;
			min += s.min;
		}
		return {mean, min};
	}
	let sum = 0, min = Infinity;
	for (const x of d) {
		sum += x;
		if (x < min) min = x;
	}
	return {mean: sum / d.length, min};
}

/**
 * Hits a move is scored with (the Phase 1 build's reading, Smogon's calculator's defaults): a fixed multi-hit count;
 * 2-5 hits: 5 with Skill Link, else 3; Parental Bond: 2 when Showdown applies it (a damaging move that is not
 * multi-hit, not charging, not a future move, not marked noparentalbond, and not a spread hit); else 1.
 */
function hitCount(mv, ability, spreadHit) {
	if (typeof mv.multihit === 'number') return mv.multihit;
	if (Array.isArray(mv.multihit)) return ability === 'skilllink' ? mv.multihit[1] : mv.multihit[0] + 1;
	if (ability === 'parentalbond' && mv.category !== 'Status' && !mv.flags.noparentalbond && !mv.flags.charge &&
		!mv.flags.futuremove && !spreadHit) return 2;
	return 1;
}

/** Type multiplier of an attacking type against a list of types (0 for an immunity). */
function typeMultiplier(type, types) {
	if (!DEX.getImmunity(type, types)) return 0;
	return 2 ** DEX.getEffectiveness(type, types);
}

/** Attacking types of a list of moves (names or ids), damaging moves only. */
function damagingTypes(moves) {
	const out = [];
	for (const m of moves || []) {
		const mv = DEX.moves.get(m);
		if (mv.exists && mv.category !== 'Status') out.push(mv.type);
	}
	return out;
}

function bestMultiplier(attackTypes, defTypes) {
	let best = 0;
	for (const t of attackTypes) best = Math.max(best, typeMultiplier(t, defTypes));
	return best;
}

/** Strength of two slot-option values without tie-breaks: negative when `x` is stronger, 0 when equal. */
function compareStrength(x, y) {
	if (x.ko !== y.ko) return x.ko ? -1 : 1;
	if (x.score !== y.score) return y.score - x.score;
	return y.raw - x.raw;
}

/** Order of two slot-option values: negative when `x` is better. */
function compareSlot(x, y) {
	const c = compareStrength(x, y);
	if (c) return c;
	if (x.score > 0 && y.score > 0) return x.order - y.order;
	return x.rand - y.rand;
}

const standing = m => !!m && !m.fainted && (m.hp === null ? m.hpPercent !== 0 : m.hp > 0);

// ------------------------------------------------------------------ the bot

class MaxDamageBot {
	/** @param {{seed: number, spreads?: (species: string) => ({nature: string, evs: object} | null), calc?: object}} o */
	constructor({seed, spreads, calc} = {}) {
		this.rng = new Rng(seed);
		this.spreads = typeof spreads === 'function' ? spreads : () => null;
		this._calc = calc || null;
		this.tracker = null;
		this._last = null;
		this.stats = {decisions: 0, calcs: 0, notComputed: 0, megaNotComputed: 0, spreadFallbacks: 0, refusalFallbacks: 0,
			randomTurns: 0};
	}

	get calc() {
		if (!this._calc) this._calc = botCalculator();
		return this._calc;
	}

	decide({request, view, legal, exclude, factInput}) {
		const ex = new Set(exclude || []);
		const options = ex.size ? legal.actions.filter(a => !ex.has(a.choice)) : legal.actions;
		if (!options.length) throw new Error('MaxDamageBot: no legal option left');
		this.stats.decisions++;

		// [C1] a refused choice is replaced by the next-best option of the same decision's ranking.
		if (ex.size && this._last && this._last.ranked.length && ex.has(this._last.choice)) {
			const ok = new Set(options.map(a => a.choice));
			const next = this._last.ranked.find(r => ok.has(r.choice));
			if (next) {
				this.stats.refusalFallbacks++;
				this._last = {choice: next.choice, ranked: this._last.ranked};
				return {choice: next.choice, ranked: this._last.ranked};
			}
		}

		const side = request && request.side && request.side.id;
		if (!this.tracker || this.tracker.me !== side) this.tracker = new Tracker(side);
		this.tracker.update(view);

		let out;
		if (legal.kind === 'preview') out = this._preview(request, options);
		else if (legal.kind === 'move') out = this._turn(request, options, factInput);
		else out = {choice: options[this.rng.int(options.length)].choice, ranked: []};
		this._last = out;
		return out;
	}

	// ---------------------------------------------------------------- team preview

	_preview(request, options) {
		const foeSheet = this.tracker.sides[this.tracker.foe].sheet;
		const own = request.side.pokemon.map(p => ({
			types: DEX.species.get(detailsSpecies(p.details)).types,
			attack: damagingTypes(p.moves),
		}));
		const opp = foeSheet.map(s => ({types: DEX.species.get(s.species).types, attack: damagingTypes(s.moves)}));
		const scored = own.map((o, i) => {
			let score = 0;
			for (const f of opp) score += bestMultiplier(o.attack, f.types) - bestMultiplier(f.attack, o.types);
			return {pos: i + 1, score};
		});
		scored.sort((x, y) => (y.score - x.score) || (x.pos - y.pos));
		const n = Math.min(request.maxChosenTeamSize || 4, scored.length);
		const bring = scored.slice(0, n).map(s => s.pos).sort((x, y) => x - y).join(',');
		let cands = options.filter(a => a.bring && a.bring.slice().sort((x, y) => x - y).join(',') === bring);
		if (!cands.length) cands = options;
		return {choice: cands[this.rng.int(cands.length)].choice, ranked: []};
	}

	// ---------------------------------------------------------------- a turn

	_turn(request, options, factInput) {
		const noSwitch = options.filter(a => a.slots.every(s => s.type !== 'switch'));
		if (!noSwitch.length) {
			this.stats.randomTurns++;
			return {choice: options[this.rng.int(options.length)].choice, ranked: []};
		}
		if (typeof factInput !== 'function') {
			throw new Error('MaxDamageBot v1: a turn decision needs factInput (the player\'s calculator input, Game.factInput)');
		}
		const ctx = this._context(request, shownAsReal(factInput()));
		const nSlots = noSwitch[0].slots.length;

		// Every distinct option of each slot, in the order the legal list first shows it.
		const slotOpts = [];
		for (let i = 0; i < nSlots; i++) {
			const seen = new Map();
			for (const a of noSwitch) {
				const key = slotString(a.slots[i]);
				if (!seen.has(key)) seen.set(key, a.slots[i]);
			}
			slotOpts.push(seen);
		}
		// Values; random ranks (a fresh shuffle from the bot's seed each turn) break ties among options that
		// score zero or less, so a Pokémon with no damaging option picks at random.
		const values = slotOpts.map((seen, i) => {
			const keys = [...seen.keys()];
			const rand = this._shuffle(keys.length);
			const m = new Map();
			keys.forEach((k, j) => m.set(k, {...this._slotValue(ctx, i, seen.get(k)), order: j, rand: rand[j]}));
			return m;
		});
		const best = values.map(m => [...m.values()].sort(compareSlot)[0] || ZERO);
		// The Pokémon with the stronger best option chooses first; equal strength: the left slot (a).
		const lead = nSlots > 1 && compareStrength(best[1], best[0]) < 0 ? 1 : 0;
		const follow = nSlots > 1 ? 1 - lead : -1;

		// Does the follower have a damaging option outside a set of knocked-out targets?
		const otherCache = new Map();
		const followerHasOther = koTargets => {
			const sig = [...koTargets].sort().join(',');
			if (!otherCache.has(sig)) {
				let found = false;
				for (const v of values[follow].values()) {
					if (v.score > 0 && !(v.single !== null && koTargets.has(v.single))) { found = true; break; }
				}
				otherCache.set(sig, found);
			}
			return otherCache.get(sig);
		};
		const canMega = noSwitch.some(a => a.slots.some(s => s.type === 'move' && s.mega));

		const joint = noSwitch.map(a => {
			const v = a.slots.map((s, i) => values[i].get(slotString(s)));
			const mega = a.slots.some(s => s.type === 'move' && s.mega);
			if (follow >= 0) {
				// No double overkill: if the leader's option is a certain knockout, a follower option aimed at
				// that same target is ignored (valued as a zero-score option) while the follower has another
				// damaging option.
				const L = v[lead], F = v[follow];
				if (L.koTargets.size > 0 && F.single !== null && L.koTargets.has(F.single) && followerHasOther(L.koTargets)) {
					v[follow] = {...ZERO, order: F.order, rand: F.rand, ignored: true};
				}
			}
			const score = 100 * v.reduce((t, x) => t + x.score, 0);
			return {choice: a.choice, v, mega, score};
		});
		joint.sort((x, y) => {
			if (canMega && x.mega !== y.mega) return x.mega ? -1 : 1;
			let c = compareSlot(x.v[lead], y.v[lead]);
			if (c) return c;
			if (follow >= 0) {
				c = compareSlot(x.v[follow], y.v[follow]);
				if (c) return c;
			}
			return x.choice < y.choice ? -1 : x.choice > y.choice ? 1 : 0;
		});
		const ranked = joint.map(j => ({choice: j.choice, score: j.score}));
		return {choice: ranked[0].choice, ranked};
	}

	_shuffle(n) {
		const a = Array.from({length: n}, (_, i) => i);
		for (let i = n - 1; i > 0; i--) {
			const j = this.rng.int(i + 1);
			[a[i], a[j]] = [a[j], a[i]];
		}
		return a;
	}

	// ---------------------------------------------------------------- what the bot knows this turn

	/** The turn's context: own and opposing active Pokémon, and the packed input with the assumed spreads set. */
	_context(request, input) {
		const t = this.tracker;
		const me = input.side, opp = otherSide(me);
		if (me !== t.me) throw new Error(`MaxDamageBot: factInput is ${me}'s, the request ${t.me}'s`);
		const nActive = request.active.length;
		const own = [];
		for (let i = 0; i < nActive; i++) own.push(this._ownMon(request, input, i, t.sides[t.me]));
		const foes = [];
		const spreadMemo = new Map();
		let packed = pack.packState(input);
		for (let i = 0; i < nActive; i++) {
			const f = this._foeMon(input, opp, i, spreadMemo);
			foes.push(f);
			if (f) packed = pack.withGuessPacked(packed, {side: opp, index: f.index, stats: f.stats});
		}
		return {request, input, me, opp, own, foes, packed, guesses: foes.filter(Boolean), megaPacked: new Map(), memo: new Map()};
	}

	_spread(species, memo) {
		if (memo.has(species)) return memo.get(species);
		let s = this.spreads(species);
		if (!s) {
			const base = DEX.species.get(species).baseSpecies;
			if (base && base !== species) s = this.spreads(base);
		}
		if (!s) {
			this.stats.spreadFallbacks++;
			s = DEFAULT_SPREAD;
		}
		memo.set(species, s);
		return s;
	}

	/** Own active Pokémon in slot i (null when fainted or absent): exact HP from the input; Mega form on demand. */
	_ownMon(request, input, i, me) {
		const p = request.side.pokemon[i];
		const data = request.active[i];
		const sd = input.sides[input.side];
		const index = sd.active[i];
		const m = index === null || index === undefined ? null : sd.mons[index];
		if (!p || !data || !standing(m)) return null;
		const id = parseIdent(p.ident);
		const tm = id ? me.mons.get(id.name) : null;
		return {pos: i, index, hp: m.hp, ability: m.ability, canMega: !!(data.canMegaEvo || data.canMegaEvoX || data.canMegaEvoY),
			moveActions: tm ? tm.moveActions : 0};
	}

	/** An opponent's active Pokémon in slot i as the bot sees it, with the assumed spread's stats and HP. */
	_foeMon(input, opp, i, spreadMemo) {
		const sd = input.sides[opp];
		const index = sd.active[i];
		const m = index === null || index === undefined ? null : sd.mons[index];
		if (!m || m.fainted || !m.hpPercent) return null;
		const species = DEX.species.get(m.speciesId);
		const spread = this._spread(species.exists ? species.name : m.speciesId, spreadMemo);
		const stats = this.calc.spreadStats(m.speciesId, spread.nature || 'Serious', STATS.map(s => spread.evs[s] || 0));
		if (!stats) throw new Error(`MaxDamageBot: no stats for ${m.speciesId} with the spread ${JSON.stringify(spread)}`);
		const max = stats[0];
		// Shown percentages are rounded down (Showdown's Champions display), so the true HP is at most the
		// largest whole number that still shows this percentage.
		const shown = m.hpPercent;
		const hpMax = shown >= 100 ? max : Math.min(max, Math.ceil((shown + 1) * max / 100) - 1);
		const hp = Math.max(1, shown / 100 * max);
		return {pos: i, index, stats, hp, hpMax: Math.max(hpMax, 1), full: shown >= 100, item: m.item || '', ability: m.ability || ''};
	}

	/** The packed input with own slot `slot`'s Pokémon Mega Evolved (null: it cannot; {notComputed}). */
	_megaPacked(ctx, slot) {
		if (ctx.megaPacked.has(slot)) return ctx.megaPacked.get(slot);
		const user = ctx.own[slot];
		const sd = ctx.input.sides[ctx.me];
		let out = null;
		if (user.canMega && sd.mons[user.index].canMega && !sd.megaUsed) {
			const r = megaEvolve(ctx.input, ctx.me, user.index, {spreadStats: this.calc.spreadStats});
			if (r.notComputed) {
				out = {notComputed: r.notComputed};
			} else {
				// only the Mega Pokémon's own entry (with its first listed ability, and its status and boosts as they
				// were) and its side's Mega flags; the field and every other Pokémon as currently shown
				const after = r.input.sides[ctx.me];
				const was = sd.mons[user.index];
				const input = {...ctx.input, sides: {...ctx.input.sides}};
				const side = {...sd, megaUsed: after.megaUsed};
				side.mons = sd.mons.map((x, k) => (k === user.index ?
					{...after.mons[k], ability: after.mons[k].baseAbility, status: was.status, boosts: was.boosts} :
					{...x, canMega: after.mons[k].canMega}));
				input.sides[ctx.me] = side;
				let packed = pack.packState(input);
				for (const f of ctx.guesses) packed = pack.withGuessPacked(packed, {side: ctx.opp, index: f.index, stats: f.stats});
				out = {packed, ability: side.mons[user.index].ability};
			}
		}
		ctx.megaPacked.set(slot, out);
		return out;
	}

	// ---------------------------------------------------------------- one slot option

	_slotValue(ctx, slot, o) {
		if (o.type !== 'move') return ZERO;
		const user = ctx.own[slot];
		if (!user) return ZERO;
		const mv = DEX.moves.get(o.id);
		if (!mv.exists || mv.category === 'Status') return ZERO;
		if (FIRST_TURN_ONLY.has(mv.id) && user.moveActions > 0) return ZERO;
		const acc = mv.accuracy === true ? 1 : mv.accuracy / 100;
		const allyIdx = 1 - slot;
		const ally = ctx.own.length > 1 ? ctx.own[allyIdx] : null;
		const liveFoes = ctx.foes.map((f, i) => (f ? i : -1)).filter(i => i >= 0);

		// Which Pokémon the option hits.
		let foeHits = [], allyHit = false, average = false, single = null;
		if (o.target !== null && o.target !== undefined) {
			if (o.target > 0) {
				const pos = o.target - 1;
				if (ctx.foes[pos]) foeHits = [pos];
				single = pos;
			} else if (-o.target - 1 === allyIdx) {
				allyHit = !!ally;
			}
		} else if (SPREAD_TARGET.has(mv.target)) {
			foeHits = liveFoes;
			allyHit = mv.target === 'allAdjacent' && !!ally;
		} else if (mv.target === 'randomNormal' || SINGLE_TARGET.has(mv.target)) {
			foeHits = liveFoes; // a locked or random-target move: the average over the opponents
			average = true;
		} else {
			return ZERO; // damage that can't be read from the board (Counter, Metal Burst, ...)
		}
		const nTargets = foeHits.length + (allyHit ? 1 : 0);
		const spreadHit = SPREAD_TARGET.has(mv.target) && nTargets > 1;

		let capped = 0, raw = 0;
		const koTargets = new Set();
		let allKo = foeHits.length > 0;
		for (const pos of foeHits) {
			const f = ctx.foes[pos];
			const d = this._damage(ctx, slot, o.mega, mv, `${ctx.opp}${LETTERS[pos]}`, spreadHit);
			capped += Math.min(1, d.mean / f.hp);
			raw += d.mean / f.hp;
			const guarded = f.full && (toID(f.item) === 'focussash' || toID(f.ability) === 'sturdy');
			if (acc === 1 && !guarded && d.min >= f.hpMax) koTargets.add(pos);
			else allKo = false;
		}
		if (average && foeHits.length) {
			capped /= foeHits.length;
			raw /= foeHits.length;
			if (!allKo) koTargets.clear();
		}
		if (allyHit) {
			const d = this._damage(ctx, slot, o.mega, mv, `${ctx.me}${LETTERS[allyIdx]}`, spreadHit);
			capped -= Math.min(1, d.mean / ally.hp);
			raw -= d.mean / ally.hp;
		}
		return {ko: koTargets.size > 0, koTargets, score: capped * acc, raw: raw * acc, single, order: 0, rand: 0};
	}

	/** Expected and lowest total damage of slot `slot`'s move into `target` (a slot such as 'p2a'). */
	_damage(ctx, slot, mega, mv, target, spreadHit) {
		const key = `${slot}|${mega ? 1 : 0}|${mv.id}|${target}`;
		const hit = ctx.memo.get(key);
		if (hit) return hit;
		let packed = ctx.packed, ability = ctx.own[slot].ability;
		if (mega) {
			const m = this._megaPacked(ctx, slot);
			if (m && m.notComputed) {
				this.stats.notComputed++;
				this.stats.megaNotComputed++;
				ctx.memo.set(key, NO_DAMAGE);
				return NO_DAMAGE;
			}
			if (m) ({packed, ability} = m);
		}
		const attacker = `${ctx.me}${LETTERS[slot]}`;
		const hits = hitCount(mv, ability, spreadHit);
		let mean = 0, min = 0;
		for (let h = 1; h <= hits; h++) {
			const r = this.calc.damagePacked(packed, pack.packRequest({attacker, target, move: mv.id, hit: h}, packed));
			this.stats.calcs++;
			if (r.notComputed) {
				this.stats.notComputed++;
				mean = 0;
				min = 0;
				break;
			}
			if (r.kind !== 'damage') continue;
			const s = damageStats(r.rolls);
			mean += s.mean;
			min += s.min;
		}
		const out = {mean, min};
		ctx.memo.set(key, out);
		return out;
	}
}

/** The fixed spread every opponent gets when no provider is given (and the provider's fallback). */
function defaultSpreads() {
	return {nature: DEFAULT_SPREAD.nature, evs: {...DEFAULT_SPREAD.evs}};
}

/**
 * The bot's reading of an opponent's possible Illusion (user decision 2026-12-20): the Pokémon shown is taken as real,
 * so the calculator is asked as if the opponent's sheet held no undisclosed Illusion user. A copy; the input is
 * not changed. The model's facts keep their 'not computed' marker [C12]: this is the yardstick's reading only.
 */
function shownAsReal(input) {
	const opp = otherSide(input.side);
	if (!input.sides[opp] || !input.sides[opp].illusion) return input;
	return {...input, sides: {...input.sides, [opp]: {...input.sides[opp], illusion: false}}};
}

module.exports = {shownAsReal, MaxDamageBot, VERSION, DEFAULT_SPREAD, defaultSpreads, typeMultiplier, damageStats, hitCount, botCalculator};
