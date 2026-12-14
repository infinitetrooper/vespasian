'use strict';
// Max-damage bot, yardstick v1 [C3] — Phase 1 build, on Smogon's calculator (@smogon/calc 0.12.0, gen 0 =
// Champions) [B7 amended]. At the end of Phase 3 it is switched to the verified Rust calculator (check 3.8).
//
//   new MaxDamageBot({seed, spreads})
//     seed     the bot's own random numbers (engine/src/rng.js): leads, forced replacements, and turns where
//              a Pokémon has no damaging option
//     spreads  (speciesName) -> {nature, evs} | null: the spread assumed for an opponent's Pokémon (in
//              production: its most common spread in the pinned stats table, wired in U5)
//   bot.decide({request, view, legal, exclude}) -> {choice, ranked: [{choice, score}]}
//     `ranked` lists the joint options it scored on a turn, best first (empty at preview and forced switches).
//
// It uses only {request, view}: its own side from the request and its own open sheet; the opponent from
// the player view (open sheet, HP percentage, boosts, status and effects shown) through engine/src/tracker.js.
// The exact rules, tie-breaks and readings are in docs/verification/phase-1.md, section "Max-damage bot:
// tie-breaks and readings" (check 1.6g). In short:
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

const calc = require('@smogon/calc');
const {Dex} = require('pokemon-showdown');
const {Rng} = require('../rng');
const {slotString} = require('../actions');
const {Tracker, parseCondition, parseIdent, detailsSpecies, detailsLevel} = require('../tracker');

const DEX = Dex.mod('champions');
const GEN0 = calc.Generations.get(0); // gen 0 = Champions in @smogon/calc 0.12.0
const STATS = ['hp', 'atk', 'def', 'spa', 'spd', 'spe'];
const DEFAULT_SPREAD = Object.freeze({nature: 'Serious', evs: Object.freeze({hp: 0, atk: 0, def: 0, spa: 0, spd: 0, spe: 0})});
const WEATHER = {
	sunnyday: 'Sun', raindance: 'Rain', sandstorm: 'Sand', snowscape: 'Snow', snow: 'Snow', hail: 'Hail',
	desolateland: 'Harsh Sunshine', primordialsea: 'Heavy Rain', deltastream: 'Strong Winds',
};
const TERRAIN = {electricterrain: 'Electric', grassyterrain: 'Grassy', mistyterrain: 'Misty', psychicterrain: 'Psychic'};
const SPECIES_FALLBACK = {aegislash: 'Aegislash-Shield'};
const SINGLE_TARGET = new Set(['normal', 'any', 'adjacentFoe', 'adjacentAlly', 'adjacentAllyOrSelf']);
const SPREAD_TARGET = new Set(['allAdjacentFoes', 'allAdjacent']);
const FIRST_TURN_ONLY = new Set(['fakeout', 'firstimpression']);
const toID = s => String(s || '').toLowerCase().replace(/[^a-z0-9]+/g, '');

const ZERO = Object.freeze({ko: false, koTargets: new Set(), score: 0, raw: 0, single: null, order: 0, rand: 0});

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

function megaSpeciesFor(itemName, speciesName) {
	const item = DEX.items.get(itemName);
	if (!item.exists || !item.megaStone) return null;
	if (typeof item.megaStone === 'string') return item.megaStone;
	const base = DEX.species.get(speciesName).baseSpecies;
	return item.megaStone[speciesName] || item.megaStone[base] || Object.values(item.megaStone)[0] || null;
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

// ------------------------------------------------------------------ the bot

class MaxDamageBot {
	/** @param {{seed: number, spreads?: (species: string) => ({nature: string, evs: object} | null)}} o */
	constructor({seed, spreads} = {}) {
		this.rng = new Rng(seed);
		this.spreads = typeof spreads === 'function' ? spreads : () => null;
		this.tracker = null;
		this._last = null;
		this.stats = {decisions: 0, calcs: 0, calcErrors: 0, spreadFallbacks: 0, speciesFallbacks: 0, natureFallbacks: 0,
			refusalFallbacks: 0, randomTurns: 0};
	}

	decide({request, view, legal, exclude}) {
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
		else if (legal.kind === 'move') out = this._turn(request, options);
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

	_turn(request, options) {
		const noSwitch = options.filter(a => a.slots.every(s => s.type !== 'switch'));
		if (!noSwitch.length) {
			this.stats.randomTurns++;
			return {choice: options[this.rng.int(options.length)].choice, ranked: []};
		}
		const ctx = this._context(request);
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

	_context(request) {
		const t = this.tracker;
		const me = t.sides[t.me], foe = t.sides[t.foe];
		const nActive = request.active.length;
		const own = [];
		for (let i = 0; i < nActive; i++) own.push(this._ownMon(request, i, me));
		const foes = [];
		const spreadMemo = new Map();
		for (let i = 0; i < nActive; i++) foes.push(this._foeMon(foe.active[i], spreadMemo));
		const field = (defSide) => new calc.Field({
			gameType: 'Doubles',
			weather: WEATHER[t.field.weather] || undefined,
			terrain: TERRAIN[t.field.terrain] || undefined,
			isGravity: t.field.pseudo.has('gravity'),
			isMagicRoom: t.field.pseudo.has('magicroom'),
			isWonderRoom: t.field.pseudo.has('wonderroom'),
			attackerSide: sideFlags(me),
			defenderSide: sideFlags(defSide),
		});
		return {request, own, foes, fieldVsFoe: field(foe), fieldVsAlly: field(me), memo: new Map()};
	}

	_calcSpecies(name) {
		if (GEN0.species.get(toID(name))) return name;
		this.stats.speciesFallbacks++;
		if (SPECIES_FALLBACK[toID(name)]) return SPECIES_FALLBACK[toID(name)];
		return DEX.species.get(name).baseSpecies || name;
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

	/** Own active Pokémon in slot i: its current form and, if it can Mega Evolve now, its Mega form. */
	_ownMon(request, i, me) {
		const p = request.side.pokemon[i];
		const data = request.active[i];
		const cond = parseCondition(p && p.condition);
		if (!p || !data || !cond || cond.fainted) return null;
		const id = parseIdent(p.ident);
		const tm = id ? me.mons.get(id.name) : null;
		const species = detailsSpecies(p.details);
		const level = detailsLevel(p.details);
		const ability = p.ability ? DEX.abilities.get(p.ability).name : '';
		const item = p.item ? DEX.items.get(p.item).name : '';
		let nature = tm && tm.sheet && tm.sheet.nature;
		if (!nature) {
			const entry = me.sheet.find(s => s.species === species) ||
				me.sheet.find(s => DEX.species.get(s.species).baseSpecies === DEX.species.get(species).baseSpecies);
			nature = entry && entry.nature;
		}
		if (!nature) {
			this.stats.natureFallbacks++;
			nature = 'Serious';
		}
		const evs = invertStatPoints(species, nature, cond.max, p.stats);
		const boosts = tm ? boostsOf(tm) : {};
		const status = cond.status || '';
		const make = (sp, ab, forceStats) => {
			const mon = new calc.Pokemon(GEN0, this._calcSpecies(sp), {
				level, ability: ab || undefined, item: item || undefined, nature, evs, boosts, status, curHP: cond.now,
			});
			if (forceStats) {
				mon.rawStats.hp = cond.max;
				for (const s of STATS) if (s !== 'hp' && p.stats[s]) mon.rawStats[s] = p.stats[s];
				for (const s of STATS) mon.stats[s] = mon.rawStats[s];
				mon.originalCurHP = cond.now;
			}
			if (tm && tm.types) mon.types = tm.types.slice(0, 2);
			return mon;
		};
		const current = make(species, ability, true);
		let mega = null;
		if (data.canMegaEvo || data.canMegaEvoX || data.canMegaEvoY) {
			const megaName = megaSpeciesFor(item, species);
			if (megaName) mega = make(megaName, DEX.species.get(megaName).abilities['0'], false);
		}
		return {current, mega, hp: cond.now, hpMax: cond.now, full: cond.now === cond.max, item, ability,
			moveActions: tm ? tm.moveActions : 0};
	}

	/** An opponent's active Pokémon as the bot sees it, with the assumed spread. */
	_foeMon(m, spreadMemo) {
		if (!m || m.fainted || !m.hp || !m.hp.now) return null;
		const spread = this._spread(m.species, spreadMemo);
		const mon = new calc.Pokemon(GEN0, this._calcSpecies(m.species), {
			level: m.level || 50, ability: m.ability || undefined, item: m.item || undefined,
			nature: spread.nature || 'Serious', evs: {...spread.evs}, boosts: boostsOf(m), status: m.status || '',
		});
		if (m.types) mon.types = m.types.slice(0, 2);
		const max = mon.maxHP();
		const pct = m.hp.now / (m.hp.max || 100);
		// Shown percentages are rounded down (Showdown's Champions display), so the true HP is at most the
		// largest whole number that still shows this percentage.
		const shown = Math.round(pct * 100);
		const hpMax = shown >= 100 ? max : Math.min(max, Math.ceil((shown + 1) * max / 100) - 1);
		const hp = Math.max(1, pct * max);
		mon.originalCurHP = Math.max(1, Math.min(max, Math.round(hp)));
		return {current: mon, hp, hpMax: Math.max(hpMax, 1), full: shown >= 100, item: m.item || '', ability: m.ability || ''};
	}

	// ---------------------------------------------------------------- one slot option

	_slotValue(ctx, slot, o) {
		if (o.type !== 'move') return ZERO;
		const user = ctx.own[slot];
		if (!user) return ZERO;
		const mv = DEX.moves.get(o.id);
		if (!mv.exists || mv.category === 'Status') return ZERO;
		if (FIRST_TURN_ONLY.has(mv.id) && user.moveActions > 0) return ZERO;
		const attacker = o.mega && user.mega ? user.mega : user.current;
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
		const spread = SPREAD_TARGET.has(mv.target) && nTargets > 1;

		let capped = 0, raw = 0;
		const koTargets = new Set();
		let allKo = foeHits.length > 0;
		for (const pos of foeHits) {
			const f = ctx.foes[pos];
			const d = this._damage(ctx, slot, o.mega, attacker, f.current, mv, spread, ctx.fieldVsFoe, `f${pos}`);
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
			const d = this._damage(ctx, slot, o.mega, attacker, ally.current, mv, spread, ctx.fieldVsAlly, 'ally');
			capped -= Math.min(1, d.mean / ally.hp);
			raw -= d.mean / ally.hp;
		}
		return {ko: koTargets.size > 0, koTargets, score: capped * acc, raw: raw * acc, single, order: 0, rand: 0};
	}

	_damage(ctx, slot, mega, attacker, defender, mv, spread, field, defKey) {
		const key = `${slot}|${mega ? 1 : 0}|${mv.id}|${spread ? 1 : 0}|${defKey}`;
		const hit = ctx.memo.get(key);
		if (hit) return hit;
		let out = {mean: 0, min: 0};
		try {
			const move = new calc.Move(GEN0, mv.name, {
				ability: attacker.ability, item: attacker.item, species: attacker.name,
				overrides: {target: spread ? mv.target : 'normal'},
			});
			this.stats.calcs++;
			out = damageStats(calc.calculate(GEN0, attacker, defender, move, field).damage);
		} catch (e) {
			this.stats.calcErrors++;
		}
		ctx.memo.set(key, out);
		return out;
	}
}

function boostsOf(m) {
	const b = m.boosts || {};
	return {atk: b.atk || 0, def: b.def || 0, spa: b.spa || 0, spd: b.spd || 0, spe: b.spe || 0};
}

function sideFlags(side) {
	const c = side.conditions;
	return {
		isReflect: c.has('reflect'), isLightScreen: c.has('lightscreen'), isAuroraVeil: c.has('auroraveil'),
		isTailwind: c.has('tailwind'),
	};
}

/**
 * Own Stat Points from the stats Showdown shows in the request (Champions: HP = base + SP + 75; other
 * stats = floor(nature x (base + SP + 20))). The smallest matching value per stat; 0 if none matches
 * (the shown stats are then used as they are for the current form).
 */
function invertStatPoints(species, nature, maxHp, stats) {
	const sp = DEX.species.get(species);
	const nat = DEX.natures.get(nature);
	const evs = {hp: 0, atk: 0, def: 0, spa: 0, spd: 0, spe: 0};
	if (!sp.exists) return evs;
	evs.hp = Math.max(0, Math.min(32, maxHp - sp.baseStats.hp - 75));
	for (const s of ['atk', 'def', 'spa', 'spd', 'spe']) {
		const n = nat.plus === s && nat.minus !== s ? 1.1 : nat.minus === s && nat.plus !== s ? 0.9 : 1;
		const want = stats && stats[s];
		for (let x = 0; x <= 32; x++) {
			if (Math.floor(n * (sp.baseStats[s] + x + 20)) === want) { evs[s] = x; break; }
		}
	}
	return evs;
}

/** The fixed spread every opponent gets when no provider is given (and the provider's fallback). */
function defaultSpreads() {
	return {nature: DEFAULT_SPREAD.nature, evs: {...DEFAULT_SPREAD.evs}};
}

module.exports = {MaxDamageBot, DEFAULT_SPREAD, defaultSpreads, typeMultiplier, damageStats, invertStatPoints};
