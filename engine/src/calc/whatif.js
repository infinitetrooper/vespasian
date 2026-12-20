'use strict';
// What-if inputs for the C10 fact groups (U10; decisions.md, "Made during build", rows "Phase 3 U10 ..."). Part of
// the fact path: it works on the state reader's input only (plain JSON), never on a battle, so it copies no
// battle and runs none of Showdown's code (3.6c). Showdown's own result on a battle copy with the change really
// carried out (engine/src/reference/whatif.js, test only) is the ground truth it is checked against (3.9a, 3.9b),
// field by field as an input too (the transformed input must equal the state reader's input of that copy).
//
//   placeIn(input, side, index, pos, {spreadStats}) -> {input} | {notComputed: {cause}}
//     the sheet entry `index` of `side` stands in active position `pos`, as Showdown's BattleActions.switchIn
//     leaves it before its switch-in effects run (reference whatif.withSwitch with effects = false): the Pokémon
//     that was there (if standing) goes through Showdown's SwitchOut event (Natural Cure, Regenerator) and its
//     clearVolatile (its stored stats recomputed from its spread, as setSpecies does: `spreadStats` is the
//     calculator's); the one coming in gets a fresh ability and item state. Switch-in effects (entry hazards,
//     Intimidate, weather and terrain setters, ...) are NOT applied: the fact describes the board as it stands.
//   megaEvolve(input, side, index, {spreadStats}) -> {input} | {notComputed: {cause}}
//     the sheet entry Mega Evolves as Showdown's BattleActions.runMegaEvo does it (reference whatif.withMega):
//     form, types, weight, ability (the old one's End, the new one's Start), stats from its spread when known,
//     and the side's Mega used. The new ability's Start is applied where it is exactly known (weather and
//     terrain setters, Mold Breaker's message, Thermal Exchange); anything else it would set off is 'not
//     computed' with its cause [C12].
//   choosePos(input, side) -> the active position a benched Pokémon is placed in: the first one that is empty or
//     holds a fainted Pokémon, else 0.

const {Dex} = require('pokemon-showdown/dist/sim/dex');

const DEX = Dex.mod('champions');
const toID = s => String(s || '').toLowerCase().replace(/[^a-z0-9]+/g, '');
const STRONG = new Set(['desolateland', 'primordialsea', 'deltastream']);
const WEATHER_SETTERS = {drought: 'sunnyday', drizzle: 'raindance', sandstream: 'sandstorm', snowwarning: 'snowscape'};
const TERRAIN_SETTERS = {electricsurge: 'electricterrain', psychicsurge: 'psychicterrain', grassysurge: 'grassyterrain',
	mistysurge: 'mistyterrain'};
// Start handlers that only print a message
const MESSAGE_ONLY_START = new Set(['moldbreaker', 'teravolt', 'turboblaze', 'pressure', 'fairyaura', 'darkaura', 'aurabreak']);
// Abilities whose End handler changes only the ability's own state (Unnerve: its 'unnerved' flag, which the
// calculator reads from the ability itself)
const END_OWN_STATE = new Set(['unnerve']);
// Abilities whose End changes the field or others (switched-out or replaced by a Mega's): 'not computed'
const END_CHANGES_FIELD = new Set(['desolateland', 'primordialsea', 'deltastream', 'neutralizinggas', 'cloudnine',
	'airlock']);

// Abilities and items that react to a weather or terrain change (Showdown's WeatherChange / TerrainChange events)
const REACTS = {weather: new Set(), terrain: new Set()};
for (const a of DEX.abilities.all()) {
	if (a.onWeatherChange) REACTS.weather.add(`ability:${a.id}`);
	if (a.onTerrainChange) REACTS.terrain.add(`ability:${a.id}`);
}
for (const it of DEX.items.all()) {
	if (it.onWeatherChange) REACTS.weather.add(`item:${it.id}`);
	if (it.onTerrainChange) REACTS.terrain.add(`item:${it.id}`);
}

// Handlers that take part in a stat change (Battle.boost: ChangeBoost, TryBoost, AfterEachBoost, AfterBoost, on the
// target, its allies, its foes or anyone), and White Herb (it restores a lowered stat on Update)
const BOOST_EVENT = /^on(Ally|Foe|Any|Source)?(ChangeBoost|TryBoost|AfterEachBoost|AfterBoost)$/;
const hasBoostHandler = def => !!def && Object.keys(def).some(k => BOOST_EVENT.test(k));
const BOOST_REACTS = {ability: new Set(), item: new Set(['whiteherb']), condition: new Set()};
for (const a of DEX.abilities.all()) if (hasBoostHandler(a)) BOOST_REACTS.ability.add(a.id);
for (const it of DEX.items.all()) if (hasBoostHandler(it)) BOOST_REACTS.item.add(it.id);
for (const c of DEX.conditions.all ? DEX.conditions.all() : []) if (hasBoostHandler(c)) BOOST_REACTS.condition.add(c.id);
const conditionReactsToBoost = id => BOOST_REACTS.condition.has(id) || hasBoostHandler(DEX.conditions.get(id));

function clone(x) {
	return JSON.parse(JSON.stringify(x));
}

function shown(hp, maxhp) {
	if (!hp) return {pct: 0, mark: ''};
	const pct = Math.floor(100 * hp / maxhp) || 1;
	let mark = '';
	if (pct === 20) mark = hp * 5 > maxhp ? 'y' : 'r';
	else if (pct === 50) mark = hp * 2 > maxhp ? 'g' : 'y';
	return {pct, mark};
}

const standing = m => !!m && !m.fainted && (m.hp === null ? m.hpPercent !== 0 : m.hp > 0);

function choosePos(input, side) {
	const sd = input.sides[side];
	for (let i = 0; i < sd.active.length; i++) {
		const k = sd.active[i];
		if (k === null || k === undefined || !standing(sd.mons[k])) return i;
	}
	return 0;
}

/** Whether a Pokémon's ability is switched off (Gastro Acid, or an active Neutralizing Gas on the field). */
function abilitySuppressed(input, m) {
	if (m.volatiles.some(v => v.id === 'gastroacid')) return true;
	for (const s of ['p1', 'p2']) {
		const sd = input.sides[s];
		for (const k of sd.active) {
			if (k === null || k === undefined) continue;
			const o = sd.mons[k];
			if (o !== m && standing(o) && o.ability === 'neutralizinggas' && !o.volatiles.some(v => v.id === 'gastroacid')) return true;
		}
	}
	return false;
}

/** clearVolatile (the Champions mod's) on a Pokémon leaving the field, plus switchIn's resets of the old one. */
function clearLeaving(m, spreadStats) {
	m.boosts = {atk: 0, def: 0, spa: 0, spd: 0, spe: 0, accuracy: 0, evasion: 0};
	m.ability = m.baseAbility;
	m.transformed = false;
	m.volatiles = [];
	m.moveLastTurnResult = null;
	m.attackedBy = [];
	m.hurtThisTurn = false;
	m.newlySwitched = true;
	m.timesAttacked = 0;
	m.statsRaisedThisTurn = false;
	m.statsLoweredThisTurn = false;
	m.willMove = 0;
	// setSpecies(baseSpecies): the base species' types and weight; no added type; the stored stats recomputed
	// from the spread (spreadModify), which undoes Power Trick, Power Split, Guard Split, Speed Swap and Transform
	const sp = DEX.species.get(m.baseSpeciesId);
	m.speciesId = sp.id;
	m.types = sp.types.slice();
	m.addedType = '';
	m.weighthg = sp.weighthg;
	if (m.stats) {
		if (!m.spread || typeof spreadStats !== 'function') {
			return {notComputed: {cause: 'the stats of the Pokémon leaving the slot need its spread'}};
		}
		const st = statsOf(spreadStats, sp.id, m.spread);
		if (!st) return {notComputed: {cause: `no stats for ${sp.id}`}};
		m.stats = {atk: st[1], def: st[2], spa: st[3], spd: st[4], spe: st[5]};
	}
	return null;
}

const STATS_CACHE = new Map();
/** spreadStats(species, nature, Stat Points) -> [hp, atk, def, spa, spd, spe], cached per species and spread. */
function statsOf(spreadStats, speciesId, spread) {
	const sp6 = ['hp', 'atk', 'def', 'spa', 'spd', 'spe'].map(s => spread.evs[s]);
	const key = `${speciesId}|${spread.nature}|${sp6.join(',')}`;
	let st = STATS_CACHE.get(key);
	if (st === undefined) {
		st = spreadStats(speciesId, spread.nature, sp6) || null;
		if (STATS_CACHE.size > 50000) STATS_CACHE.clear();
		STATS_CACHE.set(key, st);
	}
	return st;
}

function placeIn(input, side, index, pos, {spreadStats} = {}) {
	const out = clone(input);
	const sd = out.sides[side];
	const m = sd.mons[index];
	if (!m) throw new Error(`whatif: no sheet entry ${index} on ${side}`);
	if (sd.active.includes(index)) throw new Error(`whatif: entry ${index} of ${side} is already active`);
	const oldK = sd.active[pos];
	const old = oldK === null || oldK === undefined ? null : sd.mons[oldK];
	if (old && standing(old)) {
		const ab = old.ability;
		if (END_CHANGES_FIELD.has(ab)) {
			return {notComputed: {cause: `the Pokémon leaving the slot has ${ab}, whose end changes the field (not computed)`}};
		}
		const suppressed = abilitySuppressed(input, input.sides[side].mons[oldK]);
		if (!suppressed && ab === 'naturalcure') old.status = '';
		if (!suppressed && ab === 'regenerator') {
			if (old.hp === null) {
				return {notComputed: {cause: 'Regenerator heals the hidden HP of the Pokémon leaving the slot'}};
			}
			const heal = Math.max(1, Math.trunc(old.maxhp / 3));
			if (old.hp < old.maxhp) old.hp = Math.min(old.maxhp, old.hp + heal);
			const h = shown(old.hp, old.maxhp);
			old.hpPercent = h.pct;
			old.hpMark = h.mark;
		}
		if (!suppressed && ab === 'zerotohero') {
			return {notComputed: {cause: 'Zero to Hero changes the form of the Pokémon leaving the slot'}};
		}
		const r = clearLeaving(old, spreadStats);
		if (r) return r;
	} else if (old) {
		// a fainted Pokémon in the slot: switchIn's resets of the old one only
		old.status = '';
		old.statsRaisedThisTurn = false;
		old.statsLoweredThisTurn = false;
	}
	// the Pokémon coming in: on the field from now on (previouslySwitchedIn), a fresh ability and item state
	if (!m.inPlay) {
		// the opponent's entry never seen before: read from its Pokémon from now on (a Pokémon never on the field
		// has its sheet values, full HP and the flags of its construction)
		m.inPlay = true;
		m.newlySwitched = true;
		if (m.hpPercent === null && m.hp !== null) {
			const h = shown(m.hp, m.maxhp);
			m.hpPercent = h.pct;
			m.hpMark = h.mark;
		}
	}
	m.activeTurns = 0;
	m.activeMoveActions = 0;
	m.proteanUsed = false;
	m.fallen = 0;
	m.abilityCounter = 0;
	m.berryWeaken = false;
	m.willMove = 0;
	sd.active[pos] = index;
	return {input: out};
}

function megaEvolve(input, side, index, {spreadStats} = {}) {
	const out = clone(input);
	const sd = out.sides[side];
	const m = sd.mons[index];
	if (!m || !m.canMega || sd.megaUsed) throw new Error(`whatif: entry ${index} of ${side} cannot Mega Evolve`);
	const sp = DEX.species.get(m.canMega);
	if (!sp.exists) throw new Error(`whatif: unknown Mega form ${m.canMega}`);
	const pos = sd.active.indexOf(index);
	if (pos < 0) throw new Error(`whatif: entry ${index} of ${side} is not active`);
	const oldAbility = m.ability;
	const newAbility = toID(sp.abilities['0']);
	// formeChange(isPermanent): setSpecies, then setAbility(..., isFromFormeChange): the old ability's End, the new
	// one's Start (under Neutralizing Gas or Gastro Acid neither runs: Showdown's singleEvent skips a suppressed
	// ability)
	const suppressed = abilitySuppressed(input, input.sides[side].mons[index]);
	if (!suppressed && END_CHANGES_FIELD.has(oldAbility)) {
		return {notComputed: {cause: `Mega Evolution ends ${oldAbility}, which changes the field (not computed)`}};
	}
	const oldDef = DEX.abilities.get(oldAbility);
	if (!suppressed && oldDef.exists && oldDef.onEnd && !['protosynthesis', 'quarkdrive'].includes(oldAbility) &&
		!END_OWN_STATE.has(oldAbility)) {
		return {notComputed: {cause: `Mega Evolution ends ${oldAbility}, whose End handler is not computed`}};
	}
	if (!suppressed && ['protosynthesis', 'quarkdrive'].includes(oldAbility)) {
		m.volatiles = m.volatiles.filter(v => v.id !== oldAbility);
	}
	m.speciesId = sp.id;
	m.baseSpeciesId = sp.id;
	m.types = sp.types.slice();
	m.addedType = '';
	m.weighthg = sp.weighthg;
	m.ability = newAbility;
	m.baseAbility = newAbility;
	m.proteanUsed = false;
	m.fallen = 0;
	m.abilityCounter = 0;
	m.berryWeaken = false;
	if (m.stats) {
		if (!m.spread || typeof spreadStats !== 'function') {
			return {notComputed: {cause: 'the Mega form\'s stats need the spread'}};
		}
		const st = spreadStats(sp.id, m.spread.nature, ['hp', 'atk', 'def', 'spa', 'spd', 'spe'].map(s => m.spread.evs[s]));
		if (!st) return {notComputed: {cause: `no stats for ${sp.id}`}};
		m.stats = {atk: st[1], def: st[2], spa: st[3], spd: st[4], spe: st[5]};
		if (m.maxhp !== null && st[0] !== m.maxhp) return {notComputed: {cause: 'the Mega form changes the max HP'}};
	}
	for (const x of sd.mons) x.canMega = '';
	sd.megaUsed = true;
	// The new ability's Start (and Update) handlers
	if (!suppressed) {
		const r = startEffects(out, side, index, newAbility);
		if (r) return r;
	}
	// runMegaEvo's AfterMega event: Opportunist and Mirror Herb copy the boosts they have stored (a state the
	// input does not hold), White Herb restores lowered stats
	for (const {m: x} of activeMons(out)) {
		if (x.ability === 'opportunist' && !abilitySuppressed(out, x)) {
			return {notComputed: {cause: 'Opportunist acts after the Mega Evolution with boosts it stored (not computed)'}};
		}
		if (x.item === 'mirrorherb') return {notComputed: {cause: 'Mirror Herb acts after the Mega Evolution with boosts it stored (not computed)'}};
		if (x.item === 'whiteherb' && Object.values(x.boosts).some(b => b < 0)) {
			return {notComputed: {cause: 'White Herb restores a lowered stat after the Mega Evolution (not computed)'}};
		}
	}
	return {input: out};
}

function activeMons(input) {
	const out = [];
	for (const s of ['p1', 'p2']) {
		const sd = input.sides[s];
		sd.active.forEach((k, pos) => {
			if (k !== null && k !== undefined && standing(sd.mons[k])) out.push({side: s, pos, k, m: sd.mons[k]});
		});
	}
	return out;
}

function reactsTo(input, kind) {
	for (const {m} of activeMons(input)) {
		if (REACTS[kind].has(`ability:${m.ability}`) && !abilitySuppressed(input, m)) return `ability ${m.ability}`;
		if (REACTS[kind].has(`item:${m.item}`)) return `item ${m.item}`;
	}
	return null;
}

/** A Mega ability's Start on the transformed input; null when applied, else {notComputed}. */
function startEffects(input, side, index, ability) {
	const def = DEX.abilities.get(ability);
	const f = input.field;
	if (WEATHER_SETTERS[ability]) {
		const w = WEATHER_SETTERS[ability];
		if (f.weather === w || STRONG.has(f.weather)) return null; // Field.setWeather fails: weather unchanged
		f.weather = w;
		f.weatherTurns = 5; // the setter holds its Mega Stone, not a weather rock
		const who = reactsTo(input, 'weather');
		if (who) return {notComputed: {cause: `the Mega's ${ability} changes the weather, and ${who} reacts to it (not computed)`}};
		return null;
	}
	if (TERRAIN_SETTERS[ability]) {
		const t = TERRAIN_SETTERS[ability];
		if (f.terrain === t) return null;
		f.terrain = t;
		f.terrainTurns = 5; // the setter holds its Mega Stone, not a Terrain Extender
		const who = reactsTo(input, 'terrain');
		if (who) return {notComputed: {cause: `the Mega's ${ability} changes the terrain, and ${who} reacts to it (not computed)`}};
		return null;
	}
	if (ability === 'thermalexchange') {
		const m = input.sides[side].mons[index];
		if (m.status === 'brn') m.status = '';
		return null;
	}
	if (ability === 'trace') {
		// Trace (data/abilities.ts): on Start it seeks (not with Ability Shield, nor when a foe has No Ability), then
		// copies the ability of one of the adjacent foes whose ability can be traced, drawn at random: exact when
		// they all have the same ability (or there is none to copy: it keeps seeking)
		const m = input.sides[side].mons[index];
		if (m.item === 'abilityshield') return {notComputed: {cause: 'Trace with Ability Shield (not computed)'}};
		const foes = activeMons(input).filter(x => x.side !== side).map(x => x.m);
		if (foes.some(f => f.ability === 'noability')) return null;
		const ids = [...new Set(foes.filter(f => !DEX.abilities.get(f.ability).flags.notrace && f.ability !== 'noability')
			.map(f => f.ability))];
		if (!ids.length) return null;
		if (ids.length > 1) return {notComputed: {cause: 'Trace copies one of two different abilities at random (not computed)'}};
		m.ability = ids[0];
		return startEffects(input, side, index, ids[0]);
	}
	if (ability === 'intimidate') {
		// Intimidate (data/abilities.ts): each adjacent foe's Attack -1 through Battle.boost (none behind a
		// substitute); exact when no Pokémon on the field, no side condition and no volatile has a handler in the
		// stat change, and the foe is not holding White Herb
		for (const {side: s2, m} of activeMons(input)) {
			const why = BOOST_REACTS.ability.has(m.ability) && !abilitySuppressed(input, m) ? `ability ${m.ability}` :
				BOOST_REACTS.item.has(m.item) ? `item ${m.item}` :
					(m.volatiles.find(v => conditionReactsToBoost(v.id)) || {}).id;
			if (why) return {notComputed: {cause: `the Mega's Intimidate meets ${why}, which acts in the stat change (not computed)`}};
			const sc = (input.sides[s2].conditions || []).find(c => conditionReactsToBoost(c.id));
			if (sc) return {notComputed: {cause: `the Mega's Intimidate meets ${sc.id}, which acts in the stat change (not computed)`}};
		}
		for (const {side: s2, m} of activeMons(input)) {
			if (s2 === side || m.volatiles.some(v => v.id === 'substitute')) continue;
			if (m.boosts.atk > -6) {
				m.boosts.atk -= 1;
				m.statsLoweredThisTurn = true;
			}
		}
		return null;
	}
	if (MESSAGE_ONLY_START.has(ability)) return null;
	const events = Object.keys(def).filter(k => /^on(Start|Update|SwitchIn|AnySwitchIn|AfterMega|AnyAfterMega)/.test(k));
	if (events.length) {
		return {notComputed: {cause: `the Mega's ability ${ability} acts as it starts (${events.join(', ')}; not computed)`}};
	}
	return null;
}

// (U12) the rule sets are exported for engine/src/calc/factdata.js, which hands them to the Rust form (whatif.rs)
module.exports = {placeIn, megaEvolve, choosePos, standing, abilitySuppressed, REACTS, BOOST_REACTS, conditionReactsToBoost,
	MESSAGE_ONLY_START, END_OWN_STATE, END_CHANGES_FIELD, WEATHER_SETTERS, TERRAIN_SETTERS, STRONG};
