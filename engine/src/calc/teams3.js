'use strict';
// Phase 3's provisional teams (implementation-plan.md, Phase 3, "Teams for this phase"; decisions.md, "Made
// during build", row "Phase 3 provisional teams"): a provisional form of the team generator's random part
// [C15], used by this phase's real-game harnesses. Phase 4 builds and verifies the real generator.
//
//   const src = new Teams3({seed});  src.next() -> a validated team (6 sets, the validator's output)
//   src.stats  {teamsBuilt, teamsRejected, draws, mons, unusual, spreadRedraws, rejectReasons}
//   src.last   per-Pokémon detail of the last team: [{species, pool, spread: 'usage' | 'unusual', text}]
//
// How a team is made:
//   1. Showdown's own Champions random-doubles generator (gen9championsrandomdoublesbattle) builds the team,
//      with its set list cut down to the pool: the generator instance gets its own copy of the doubles set list
//      holding only species whose pool entry [B4, C13] is one of the 100 (a Mega counts as its base species; a
//      forme with the base species' types and base stats, such as Meowstic-F, as its base; a different battle
//      forme such as Raichu-Alola is not in the pool). Moves, item, ability, level and gender are the
//      generator's, as written; it samples base species equally and allows one Mega per team itself.
//   2. Each set's spread (Stat Points and nature) is replaced: with probability 0.9 a spread drawn from the
//      stats table's spreads for its pool entry, in proportion to their blended usage weight; with
//      probability 0.1 an unusual spread as C17 defines it: 66 Stat Points spread randomly, one at a time,
//      over HP, Defense, Sp. Def, Speed and the attacking stat its moves use (each at most 32), and a nature
//      that never lowers that attacking stat. IVs are 31.
//   3. The team goes through the Reg M-D validator (Phase 1's validateTeam); the battle gets its output. A
//      spread the validator rejects is redrawn for that Pokémon (counted); a team still rejected is redrawn
//      whole (counted).
// Every random draw comes from `seed` (the generator's own PRNG and one sfc32 stream for the spreads), so a
// source with the same seed gives the same teams.

const {Dex, TeamValidator} = require('pokemon-showdown');
const {FORMAT_ID} = require('../config');
const {validateTeam, seedString} = require('../teams');
const {randomDoubles} = require('../teamgen/showdown_sets');
const {loadTable, parseSpread} = require('../spreads');
const {Rng} = require('../rng');

const DEX = Dex.mod('champions');
const STATS = ['hp', 'atk', 'def', 'spa', 'spd', 'spe'];
const UNUSUAL_SHARE = 0.1; // [C17]
const UNUSUAL_POINTS = 66; // [C17]
const MAX_POINTS = 32;
const MAX_DRAWS_PER_TEAM = 1000;
const MAX_SPREAD_DRAWS = 50;
// U13 (3.2d): the validator writes every set at the format's level (Adjust Level = 50) whatever its sheet level, and
// checks a set written at exactly that level as level 100. The generator's levels for Floette-Eternal (51, and 45
// for its Mega set) fail its event's level rule (72), so every team holding it was redrawn and it never appeared.
// Such a set is given the format's level before validation; the validated team is the same as for any other set.
const PLAY_LEVEL = Dex.formats.getRuleTable(Dex.formats.get(FORMAT_ID)).adjustLevel;
const EVENT_LEVEL = /must be at least level \d+ to be from its event/;

let tableCache = null;
function table() {
	if (!tableCache) tableCache = loadTable();
	return tableCache;
}

/** The pool entry (one of the 100 names) a species belongs to, or null if it is outside the pool. */
function poolEntry(name, t = table()) {
	const sp = DEX.species.get(name);
	if (!sp.exists) return null;
	const pool = new Set(t.pool);
	if (t.megas[sp.name]) return pool.has(t.megas[sp.name]) ? t.megas[sp.name] : null;
	if (pool.has(sp.name)) return sp.name;
	const base = DEX.species.get(sp.baseSpecies);
	if (base.exists && pool.has(base.name) && base.types.join('/') === sp.types.join('/') &&
		STATS.every(s => base.baseStats[s] === sp.baseStats[s])) {
		return base.name;
	}
	return null;
}

/** The doubles set list cut down to pool species (a new object; Showdown's own list is not changed). */
function poolSets(all, t = table()) {
	const out = {};
	for (const key of Object.keys(all)) if (poolEntry(key, t)) out[key] = all[key];
	return out;
}

/** The attacking stat a set's moves use: 'atk' or 'spa' (most damaging moves; ties and none drawn). */
function attackingStat(moves, rng) {
	let phys = 0, spec = 0;
	for (const m of moves) {
		const mv = DEX.moves.get(m);
		if (!mv.exists || mv.category === 'Status') continue;
		if (mv.overrideOffensiveStat || mv.overrideOffensivePokemon) continue; // Body Press, Foul Play
		if (mv.category === 'Physical') phys++;
		else spec++;
	}
	if (phys > spec) return 'atk';
	if (spec > phys) return 'spa';
	return rng.int(2) ? 'spa' : 'atk';
}

/** An unusual spread [C17] for a set. */
function unusualSpread(set, rng) {
	const attack = attackingStat(set.moves, rng);
	const stats = ['hp', 'def', 'spd', 'spe', attack];
	const evs = {hp: 0, atk: 0, def: 0, spa: 0, spd: 0, spe: 0};
	for (let left = UNUSUAL_POINTS; left > 0; left--) {
		const open = stats.filter(s => evs[s] < MAX_POINTS);
		evs[open[rng.int(open.length)]]++;
	}
	const natures = DEX.natures.all().filter(n => n.minus !== attack).map(n => n.name).sort();
	return {nature: natures[rng.int(natures.length)], evs, attack};
}

/** Usage spreads of a pool entry: [{text, nature, evs, w}] with cumulative weights. */
const usageCache = new Map();
function usageSpreads(entry, t = table()) {
	let u = usageCache.get(entry);
	if (u) return u;
	const row = t.entries[entry];
	const list = [];
	let total = 0;
	for (const [text, w] of Object.entries((row && row.spreads) || {}).sort((a, b) => (a[0] < b[0] ? -1 : 1))) {
		const s = parseSpread(text);
		if (!s || !(w > 0)) continue;
		total += w;
		list.push({text, ...s, cum: total});
	}
	u = {list, total};
	usageCache.set(entry, u);
	return u;
}

function drawUsage(entry, rng) {
	const {list, total} = usageSpreads(entry);
	if (!list.length) return null;
	const x = rng.float() * total;
	let lo = 0, hi = list.length - 1;
	while (lo < hi) {
		const mid = (lo + hi) >> 1;
		if (list[mid].cum > x) hi = mid;
		else lo = mid + 1;
	}
	return list[lo];
}

class Teams3 {
	constructor({seed}) {
		if (seed === undefined || seed === null) throw new Error('Teams3 needs a seed');
		const n = typeof seed === 'number' ? seed >>> 0 : null;
		this.seed = typeof seed === 'string' ? seed : seedString(n);
		this.generator = randomDoubles(this.seed);
		this.generator.randomDoublesSets = poolSets(this.generator.randomDoublesSets);
		// The spread stream is seeded from the same seed, separately from the generator's PRNG.
		const s = n !== null ? n : [...this.seed].reduce((h, c) => (Math.imul(h, 31) + c.charCodeAt(0)) >>> 0, 7);
		this.rng = new Rng((s ^ 0x5bd1e995) >>> 0);
		this.validator = TeamValidator.get(FORMAT_ID);
		this.stats = {teamsBuilt: 0, teamsRejected: 0, draws: 0, mons: 0, unusual: 0, spreadRedraws: 0,
			noUsageSpread: 0, rejectReasons: {}};
		this.last = null;
	}

	_spread(set, entry) {
		if (this.rng.float() < UNUSUAL_SHARE) {
			const u = unusualSpread(set, this.rng);
			return {nature: u.nature, evs: u.evs, kind: 'unusual', text: null};
		}
		const d = drawUsage(entry, this.rng);
		if (!d) {
			this.stats.noUsageSpread++;
			const u = unusualSpread(set, this.rng);
			return {nature: u.nature, evs: u.evs, kind: 'unusual', text: null};
		}
		return {nature: d.nature, evs: {...d.evs}, kind: 'usage', text: d.text};
	}

	next() {
		for (let i = 0; i < MAX_DRAWS_PER_TEAM; i++) {
			const raw = this.generator.getTeam();
			this.stats.draws++;
			const team = [], detail = [];
			let ok = true;
			for (const set of raw) {
				const entry = poolEntry(set.speciesId || set.species);
				if (!entry) { ok = false; break; } // cannot happen with the cut-down list; counted as a rejection
				let chosen = null;
				for (let k = 0; k < MAX_SPREAD_DRAWS && !chosen; k++) {
					const sp = this._spread(set, entry);
					const candidate = {...set, nature: sp.nature, evs: sp.evs,
						ivs: {hp: 31, atk: 31, def: 31, spa: 31, spd: 31, spe: 31}};
					let alone = validateTeam([candidate], this.validator);
					if (!alone.ok && PLAY_LEVEL && candidate.level !== PLAY_LEVEL && alone.problems.some(x => EVENT_LEVEL.test(x))) {
						candidate.level = PLAY_LEVEL;
						alone = validateTeam([candidate], this.validator);
					}
					const fine = alone.ok || !alone.problems.some(p => /Stat Point|[Nn]ature/.test(p));
					if (fine) chosen = {candidate, sp};
					else this.stats.spreadRedraws++;
				}
				if (!chosen) { ok = false; break; }
				team.push(chosen.candidate);
				detail.push({species: set.species, pool: entry, spread: chosen.sp.kind, text: chosen.sp.text});
			}
			const v = ok ? validateTeam(team, this.validator) :
				{ok: false, problems: ['a set outside the pool, or no spread the validator accepts']};
			if (v.ok) {
				this.stats.teamsBuilt++;
				this.stats.mons += detail.length;
				this.stats.unusual += detail.filter(d => d.spread === 'unusual').length;
				this.last = detail;
				return v.team;
			}
			this.stats.teamsRejected++;
			const key = v.problems[0].slice(0, 80);
			this.stats.rejectReasons[key] = (this.stats.rejectReasons[key] || 0) + 1;
		}
		throw new Error(`Teams3: no valid team in ${MAX_DRAWS_PER_TEAM} draws`);
	}
}

module.exports = {Teams3, poolEntry, poolSets, attackingStat, unusualSpread, usageSpreads, UNUSUAL_SHARE, PLAY_LEVEL};
