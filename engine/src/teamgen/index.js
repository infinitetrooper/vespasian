'use strict';
// Phase 4 team generator [C15, C17] (docs/verification/phase-4.md, "Code layout" and readings 1-6; checks 4.1-4.6,
// 4.19). Every team, for either seat, is drawn on its own: with probability RANDOM_SHARE (0.7) from the random part
// (random.js: Showdown's Champions random-doubles generator, set list cut to the pool, one equal species pick per
// pool entry), otherwise from the archetype part (archetype.js: one of the 100 archetype teams, uniformly, exactly as
// written). Every Pokémon's spread is then drawn (spreads.js): 10% unusual [C17], otherwise a listed usage spread of
// its row. The team goes through Showdown's Reg M-D validator and the battle gets the validator's output. A spread
// the validator rejects is drawn again for that Pokémon (counted); a team still rejected is drawn again whole
// (counted, with the validator's first reason) [C13]. Nothing is changed silently.
// Reg M-D's item clause (user decision 2026-12-16, "option C with the guard"; items.js): in a random-part team the
// second (and any later) holder of a repeated item gets another of its own usage items (recorded as itemFrom and
// counted); if none survives the guard the team is drawn again (counted as an item-clause fallback). Archetype teams
// are never changed.
//
//   teamFromSeed(seed, {pool} = {}) -> one team, a pure function of the 32-bit team seed:
//       {team: [6 validated sets], source: 'random' | 'archetype', archetype: index | null, seed,
//        mons: [{species, pool, row, spread: 'usage' | 'unusual', spreadText, attack, itemFrom}],
//        draws: {teams, spreadRedraws, teamRedraws, reasons, itemReplaced, itemFallbacks}}
//     `itemFrom` is the builder's item when the item clause replaced it, else null; `itemReplaced` counts the kept
//     team's replaced items, `itemFallbacks` the teams dropped because a repeated item had no usable replacement.
//     `attack` is the attacking stat of an unusual spread ('atk' | 'spa'), null for a usage spread.
//   teamFromSeed(seed, {source}) -> a team of V2's team pack instead (pack.js: loadSource, and what the answer holds)
//   new TeamGenerator({seed, pool = null}): next() = teamFromSeed(derive(seed, i)) for i = 0, 1, 2, ...
//       .formatId, .validator, .pool (the list in use), .archetypesUsable, .usesArchetypes, .stats
//   new TeamGenerator({seed, source, split = 'train'}): the same over a team pack. Bit 31 of a team seed picks the
//       split, and derive() sets it for every second team, so a stream clears it (split 'heldout': sets it).
//   derive(seed, i) -> the i-th team seed of a stream: first 4 bytes (big-endian) of sha256("<seed>:<i>"), the same
//     rule as vespasian/calc/seeds.py derive, so Python can name the same teams.
//   context(pool) -> {list, pick, usable, usesArchetypes, validator} (checked once per list)
//
// Reduced-pool mode (4.19): `pool` is a list of frozen pool entries. Only listed species appear; the archetype part
// uses only teams made entirely of listed species, and only if at least MIN_ARCHETYPE_TEAMS (10) fit; otherwise every
// team comes from the random part. A listed species that can appear in neither part, or a name that is not a frozen
// pool entry, throws (the plan's stop-and-ask case for the full pool, check 4.3h).

const crypto = require('node:crypto');
const {Dex, TeamValidator} = require('pokemon-showdown');
const {FORMAT_ID} = require('../config');
const {validateTeam} = require('../teams');
const {Rng} = require('../rng');
const spreads = require('./spreads');
const random = require('./random');
const archetype = require('./archetype');
const items = require('./items');
const packs = require('./pack');

const RANDOM_SHARE = 0.7; // [C15], per team (workflow reading accepted in C15a)
const UNUSUAL_SHARE = spreads.UNUSUAL_SHARE; // [C17]
const UNUSUAL_POINTS = spreads.UNUSUAL_POINTS; // [C17]
const MIN_ARCHETYPE_TEAMS = 10; // 4.19, the workflow's number
const MAX_TEAM_DRAWS = 1000;
const MAX_SPREAD_DRAWS = 50;
const IVS = Object.freeze({hp: 31, atk: 31, def: 31, spa: 31, spd: 31, spe: 31});
// The validator writes every set at the format's level (Adjust Level = 50) and checks a set written at exactly that
// level as level 100. Floette-Eternal's generator levels fail its event's level rule, so such a set is given the
// format's level before validation (the same rule as Phase 3's provisional teams, engine/src/calc/teams3.js).
const PLAY_LEVEL = Dex.formats.getRuleTable(Dex.formats.get(FORMAT_ID)).adjustLevel || 50;
const EVENT_LEVEL = /must be at least level \d+ to be from its event/;
const SPREAD_PROBLEM = /Stat Point|[Nn]ature/;

function derive(seed, i) {
	const d = crypto.createHash('sha256').update(`${seed}:${i}`).digest();
	return d.readUInt32BE(0);
}

const contexts = new Map();
function context(pool = null) {
	const full = spreads.table().pool;
	const list = pool ? [...new Set(pool)] : full.slice();
	const key = pool ? list.join('\n') : '';
	let c = contexts.get(key);
	if (c) return c;
	const frozen = new Set(full);
	const outside = list.filter(x => !frozen.has(x));
	if (outside.length) throw new Error(`reduced pool: ${outside.join(', ')} not in the frozen pool list`);
	if (!list.length) throw new Error('reduced pool: the list is empty');
	const pick = random.speciesPickPool(list);
	const usable = archetype.fits(list);
	const usesArchetypes = pool ? usable.length >= MIN_ARCHETYPE_TEAMS : true;
	if (!pool && usable.length !== 100) throw new Error(`full pool: ${usable.length} archetype teams fit, not 100`);
	const reach = new Set(pick);
	if (usesArchetypes) for (const i of usable) for (const s of archetype.teams()[i].sets) reach.add(spreads.poolEntry(s.species));
	const unreachable = list.filter(x => !reach.has(x));
	if (unreachable.length) {
		throw new Error(`STOP AND ASK (4.3h): pool species that can appear in neither part: ${unreachable.join(', ')}`);
	}
	c = {list, listed: new Set(list), pick, usable, usesArchetypes, validator: TeamValidator.get(FORMAT_ID), key};
	contexts.set(key, c);
	return c;
}

/** One Pokémon's spread: unusual with probability 0.1, otherwise a listed spread of its row. */
function drawSpread(set, row, rng) {
	if (rng.float() < UNUSUAL_SHARE) {
		const u = spreads.unusual(set, rng);
		return {kind: 'unusual', nature: u.nature, evs: u.evs, attack: u.attack};
	}
	const d = spreads.drawUsage(row, rng);
	if (!d) throw new Error(`no usage spread listed for ${row}`); // never silently replaced (every row has spreads)
	return {kind: 'usage', nature: d.nature, evs: d.evs, attack: null};
}

/** Spreads for six sets, then the team validator. Returns {ok, team, mons} or {ok: false, reason}. */
function build(raw, ctx, rng, counts, itemFrom = []) {
	const sets = [], mons = [];
	for (const [j, set] of raw.entries()) {
		const entry = spreads.poolEntry(set.speciesId || set.species);
		if (!entry || !ctx.listed.has(entry)) return {ok: false, reason: `${set.species} is outside the pool list`};
		const row = spreads.rowFor(set);
		let chosen = null;
		for (let k = 0; k < MAX_SPREAD_DRAWS && !chosen; k++) {
			const sp = drawSpread(set, row, rng);
			const candidate = {...set, nature: sp.nature, evs: {...sp.evs}, ivs: {...IVS}};
			let alone = validateTeam([candidate], ctx.validator);
			if (!alone.ok && candidate.level !== PLAY_LEVEL && alone.problems.some(p => EVENT_LEVEL.test(p))) {
				candidate.level = PLAY_LEVEL;
				alone = validateTeam([candidate], ctx.validator);
			}
			if (alone.ok || !alone.problems.some(p => SPREAD_PROBLEM.test(p))) chosen = {candidate, sp};
			else counts.spreadRedraws++;
		}
		if (!chosen) return {ok: false, reason: `no spread the validator accepts for ${set.species}`};
		sets.push(chosen.candidate);
		mons.push({pool: entry, row, spread: chosen.sp.kind, spreadText: spreads.spreadText(chosen.sp.nature, chosen.sp.evs),
			attack: chosen.sp.attack, itemFrom: itemFrom[j] || null});
	}
	const v = validateTeam(sets, ctx.validator);
	if (!v.ok) return {ok: false, reason: v.problems[0]};
	return {ok: true, team: v.team, mons: mons.map((m, i) => ({species: v.team[i].species, ...m}))};
}

function teamFromSeed(seed, {pool = null, source: pack = null} = {}) {
	if (pack) {
		if (pool) throw new Error('teamgen: a team pack is drawn from whole; a pool list cannot be given with it');
		return packs.teamFromPack(seed, pack);
	}
	if (!Number.isInteger(seed) || seed < 0 || seed > 0xffffffff) throw new Error(`team seed must be a 32-bit unsigned integer, got ${seed}`);
	const ctx = context(pool);
	const rng = new Rng(seed);
	const part = rng.float();
	const archDraw = rng.u32();
	const genSeed = rng.u32();
	const spreadSeed = rng.u32();
	const itemSeed = rng.u32();
	const source = ctx.usesArchetypes && part >= RANDOM_SHARE ? 'archetype' : 'random';
	const index = source === 'archetype' ? ctx.usable[new Rng(archDraw).int(ctx.usable.length)] : null;
	const srng = new Rng(spreadSeed);
	const irng = new Rng(itemSeed);
	const gen = source === 'random' ? random.makeGenerator(genSeed, ctx.list) : null;
	const counts = {teams: 0, spreadRedraws: 0, teamRedraws: 0, reasons: {}, itemReplaced: 0, itemFallbacks: 0};
	for (let d = 0; d < MAX_TEAM_DRAWS; d++) {
		let raw, itemFrom = [], replacedHere = 0, r = null;
		counts.teams++;
		if (gen) {
			raw = gen.getTeam();
			const ic = items.applyItemClause(raw, irng);
			if (ic.ok) {
				raw = ic.sets;
				for (const x of ic.replaced) itemFrom[x.index] = x.from;
				replacedHere = ic.replaced.length;
			} else {
				counts.itemFallbacks++;
				r = {ok: false, reason: `item clause: no usable item for ${raw[ic.index].species} (repeats ${ic.from})`};
			}
		} else {
			raw = archetype.setsOf(index).map(s => ({...s, level: PLAY_LEVEL}));
		}
		if (!r) r = raw.length === 6 ? build(raw, ctx, srng, counts, itemFrom) : {ok: false, reason: `a team of ${raw.length}`};
		if (r.ok) {
			counts.itemReplaced = replacedHere;
			return {team: r.team, source, archetype: index, seed, mons: r.mons, draws: counts};
		}
		counts.teamRedraws++;
		const k = String(r.reason).replace(/\d+/g, 'N').slice(0, 80);
		counts.reasons[k] = (counts.reasons[k] || 0) + 1;
	}
	throw new Error(`teamgen: no valid team in ${MAX_TEAM_DRAWS} draws (team seed ${seed}, ${source})`);
}

function newStats(parts) {
	const zeros = () => Object.fromEntries(parts.map(p => [p, 0]));
	return {teams: 0, byPart: zeros(), mons: zeros(), unusual: zeros(), draws: 0, spreadRedraws: 0, teamRedraws: 0,
		rejectReasons: {}};
}

class TeamGenerator {
	constructor({seed, pool = null, source = null, split = null, randomShare = RANDOM_SHARE} = {}) {
		if (seed === undefined || seed === null || !Number.isInteger(seed) || seed < 0) throw new Error('TeamGenerator needs a non-negative integer seed');
		if (randomShare !== RANDOM_SHARE) throw new Error(`the random share is fixed at ${RANDOM_SHARE} [C15]; got ${randomShare}`);
		this.seed = seed;
		this.i = 0;
		this.formatId = FORMAT_ID;
		this.source = source;
		if (source) {
			if (pool) throw new Error('teamgen: a team pack is drawn from whole; a pool list cannot be given with it');
			if (![null, 'train', 'heldout'].includes(split)) throw new Error(`the split is train or heldout, got ${split}`);
			this.split = split || 'train';
			this.pool = source.pool;
			this.validator = source.validator;
			this.stats = newStats(['top', 'mutant', 'legal']);
			return;
		}
		if (split) throw new Error('teamgen: only a team pack has a split');
		const ctx = context(pool);
		this.poolOption = pool ? ctx.list : null;
		this.pool = ctx.list;
		this.validator = ctx.validator;
		this.archetypesUsable = ctx.usable.length;
		this.usesArchetypes = ctx.usesArchetypes;
		this.stats = {...newStats(['random', 'archetype']), itemReplaced: 0, itemFallbacks: 0};
	}

	_make(seed) {
		if (!this.source) return teamFromSeed(seed, {pool: this.poolOption});
		return packs.teamFromPack(this.split === 'train' ? seed & 0x7fffffff : (seed | 0x80000000) >>> 0, this.source);
	}

	next() {
		const t = this._make(derive(this.seed, this.i++));
		const s = this.stats;
		s.teams++;
		s.byPart[t.source]++;
		s.mons[t.source] += t.mons.length;
		s.unusual[t.source] += t.mons.filter(m => m.spread === 'unusual').length;
		s.draws += t.draws.teams;
		s.spreadRedraws += t.draws.spreadRedraws;
		s.teamRedraws += t.draws.teamRedraws;
		if (!this.source) {
			s.itemReplaced += t.draws.itemReplaced;
			s.itemFallbacks += t.draws.itemFallbacks;
		}
		for (const [k, n] of Object.entries(t.draws.reasons)) s.rejectReasons[k] = (s.rejectReasons[k] || 0) + n;
		return t;
	}
}

module.exports = {
	TeamGenerator, teamFromSeed, derive, context, RANDOM_SHARE, UNUSUAL_SHARE, UNUSUAL_POINTS, MIN_ARCHETYPE_TEAMS,
	PLAY_LEVEL,
};
