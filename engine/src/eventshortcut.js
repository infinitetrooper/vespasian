'use strict';
// A shorter way to the same event handlers (decisions.md "Showdown event lookup speed work").
//
// For every event Showdown asks every status, volatile, ability, item, species, slot, side and field condition near
// the target for up to five callbacks (onX, onAllyX, onFoeX, onAnyX, onSourceX). Most of those callback names are
// defined by no effect at all. This module replaces Battle.prototype.findEventHandlers with one that looks a callback
// name up only when some effect defines it, and otherwise walks the same effects in the same order. The handler list is
// the same list: same handlers, same order, same fields (the order matters: speed ties are broken by the battle's RNG).
// Only findEventHandlers is replaced; fieldEvent and the find*EventHandlers functions are Showdown's own.
//
//   install(mode) -> mode    'on'    the shortcut (the worker's default)
//                            'off'   Showdown's own function, put back exactly
//                            'check' both, at every event; throws EventShortcutMismatch when the lists differ (tests)
//   stats()                  {mode, checked, fallbacks, names} (checked, fallbacks: since the last install; fallbacks:
//                            the battles left to Showdown's function)
//
// Which names exist (class Names, one per dex) is read from Showdown itself, never typed:
//   1. every key that starts with 'on', at any depth, of every table of the format's merged dex data (abilities, items,
//      moves with their condition blocks, conditions, rulesets, species, natures, ...; mods are merged in, so an
//      inherited handler is there). Showdown builds every effect from these tables;
//   2. every effect object put into the dex's condition, ability, item or species cache: those already there, and each
//      later one as it is stored, which is before it can be on a Pokémon, a side or the field (runtime effects such as
//      'item:x', a move's condition or a rule are built there);
//   3. at each battle's first event: its format object, and again every cached effect that is not frozen (the rules);
//   4. every species object handed to or returned by Pokemon.setSpecies (the way to pokemon.baseSpecies).
// Values do not count, only keys, so the set can only be too large, which costs time and changes nothing.
//
// Showdown's own function answers instead whenever: the battle's dex is not the run's format's; the battle, format or
// mod has its own version of a function this one stands in for; the battle has custom handlers (battle.onEvent); the
// target is a list (Showdown's loop, which comes back here for each member); the event is SwitchIn (getCallback's
// onStart rule).
//
// Rule for a later editor: nobody adds an 'on...' key to an effect that already exists (moves in play excepted: they are
// never searched). engine/test/eventshortcut.test.js fails naming any line of the pinned Showdown that does, and
// compares fingerprints of the Showdown functions copied here, so a new Showdown version cannot slip past.

const {Battle} = require('pokemon-showdown/dist/sim/battle');
const {Pokemon} = require('pokemon-showdown/dist/sim/pokemon');
const {Side} = require('pokemon-showdown/dist/sim/side');
const {Dex} = require('pokemon-showdown/dist/sim/dex');
const {FORMAT_ID} = require('./config');

const MODES = ['on', 'off', 'check'];
const UNPREFIXED = ['BeforeTurn', 'Update', 'Weather', 'WeatherChange', 'TerrainChange']; // as in findEventHandlers
const CACHES = [['conditions', 'conditionCache'], ['abilities', 'abilityCache'], ['items', 'itemCache'], ['species', 'speciesCache']];
// the functions whose work the shortcut does itself: a battle with another version of one is left to Showdown
const STOOD_IN = ['findPokemonEventHandlers', 'findSideEventHandlers', 'findFieldEventHandlers', 'findBattleEventHandlers', 'getCallback'];

const P = Battle.prototype;
const ORIGINAL = P.findEventHandlers;
const ORIGINAL_SET_SPECIES = Pokemon.prototype.setSpecies;
const SHOWDOWNS = Object.fromEntries(STOOD_IN.map(k => [k, P[k]]));

class EventShortcutMismatch extends Error {}

let mode = 'off';
let checked = 0;
let fallbacks = 0;

/** The callback names some effect of a dex defines, and per event the ones worth looking up. */
class Names {
	constructor(dex) {
		this.set = new Set();
		this.plans = new Map();
		this.unfrozen = new Set();
		this.seen = new WeakSet();
		this.walk(dex.data);
		for (const [table, cache] of CACHES) {
			const map = dex[table][cache];
			if (!(map instanceof Map)) throw new Error(`Showdown's dex.${table}.${cache} is not a Map`);
			for (const effect of map.values()) this.effect(effect);
			const set = map.set;
			map.set = (id, effect) => {
				this.effect(effect);
				return set.call(map, id, effect);
			};
		}
	}

	add(key) {
		if (this.set.has(key)) return;
		this.set.add(key);
		this.plans.clear();
	}

	/** Every 'on...' key at any depth under a data table. */
	walk(top) {
		const todo = [top];
		while (todo.length) {
			const o = todo.pop();
			if (this.seen.has(o)) continue;
			this.seen.add(o);
			for (const k in o) {
				if (k.startsWith('on')) this.add(k);
				const v = o[k];
				if (v !== null && typeof v === 'object') todo.push(v);
			}
		}
	}

	/** An effect object's own and inherited 'on...' keys. */
	keys(effect) {
		for (const k in effect) if (k.startsWith('on')) this.add(k);
	}

	effect(effect) {
		if (effect === null || typeof effect !== 'object') return;
		this.keys(effect);
		if (!Object.isFrozen(effect)) this.unfrozen.add(effect);
	}

	/** The names to look up for an event, each null when no effect has it. */
	plan(eventName) {
		const has = name => (this.set.has(name) ? name : null);
		const prefixed = !UNPREFIXED.includes(eventName);
		const plan = {
			on: has(`on${eventName}`),
			ally: prefixed ? has(`onAlly${eventName}`) : null,
			foe: prefixed ? has(`onFoe${eventName}`) : null,
			any: prefixed ? has(`onAny${eventName}`) : null,
			source: prefixed ? has(`onSource${eventName}`) : null,
		};
		this.plans.set(eventName, plan);
		return plan;
	}
}

const byDex = new WeakMap(); // dex -> Names
let runDex = null;
let byBattle = new WeakMap(); // battle -> Names, or null when Showdown's function answers for the battle
let lastBattle = null;
let lastNames = null;

function namesFor(battle) {
	let names = byBattle.get(battle);
	if (names === undefined) {
		names = open(battle);
		if (names === null) fallbacks++;
		byBattle.set(battle, names);
	}
	lastBattle = battle;
	lastNames = names;
	return names;
}

/** A battle's first event. */
function open(battle) {
	if (runDex === null) runDex = Dex.forFormat(Dex.formats.get(FORMAT_ID, true));
	const {dex, format} = battle;
	if (dex !== runDex) return null;
	for (const k of STOOD_IN) if (battle[k] !== SHOWDOWNS[k]) return null;
	for (const own of [dex.data.Scripts.pokemon, format.pokemon]) if (own && own.setSpecies) return null;
	let names = byDex.get(dex);
	if (!names) byDex.set(dex, names = new Names(dex));
	names.keys(format);
	for (const effect of names.unfrozen) names.keys(effect);
	for (const side of battle.sides) for (const p of side ? side.pokemon : []) names.keys(p.baseSpecies); // switched on late
	return names;
}

// ------------------------------------------------------------------ the search (Showdown's functions, no getKey)
// getCallback is effect[name] for every name but onSwitchIn, which never comes here.
function fromPokemon(battle, handlers, pokemon, name) {
	const conditions = battle.dex.conditions;
	const status = pokemon.getStatus();
	let callback = status[name];
	if (callback !== undefined) {
		handlers.push(battle.resolvePriority({effect: status, callback, state: pokemon.statusState,
			end: pokemon.clearStatus, effectHolder: pokemon}, name));
	}
	for (const id in pokemon.volatiles) {
		const volatile = conditions.getByID(id);
		callback = volatile[name];
		if (callback !== undefined) {
			handlers.push(battle.resolvePriority({effect: volatile, callback, state: pokemon.volatiles[id],
				end: pokemon.removeVolatile, effectHolder: pokemon}, name));
		}
	}
	const ability = pokemon.getAbility();
	callback = ability[name];
	if (callback !== undefined) {
		handlers.push(battle.resolvePriority({effect: ability, callback, state: pokemon.abilityState,
			end: pokemon.clearAbility, effectHolder: pokemon}, name));
	}
	const item = pokemon.getItem();
	callback = item[name];
	if (callback !== undefined) {
		handlers.push(battle.resolvePriority({effect: item, callback, state: pokemon.itemState,
			end: pokemon.clearItem, effectHolder: pokemon}, name));
	}
	const species = pokemon.baseSpecies;
	callback = species[name];
	if (callback !== undefined) {
		handlers.push(battle.resolvePriority({effect: species, callback, state: pokemon.speciesState,
			end() {}, effectHolder: pokemon}, name));
	}
	const side = pokemon.side;
	const slot = side.slotConditions[pokemon.position];
	for (const id in slot) {
		const condition = conditions.getByID(id);
		callback = condition[name];
		if (callback !== undefined) {
			handlers.push(battle.resolvePriority({effect: condition, callback, state: slot[id],
				end: side.removeSlotCondition, endCallArgs: [side, pokemon, condition.id], effectHolder: pokemon}, name));
		}
	}
}

function fromSide(battle, handlers, side, name) {
	for (const id in side.sideConditions) {
		const condition = battle.dex.conditions.getByID(id);
		const callback = condition[name];
		if (callback !== undefined) {
			handlers.push(battle.resolvePriority({effect: condition, callback, state: side.sideConditions[id],
				end: side.removeSideCondition, effectHolder: side}, name));
		}
	}
}

function search(battle, plan, target, source) {
	const handlers = [];
	const {on, ally, foe, any} = plan;
	const bubbleDown = target instanceof Side;
	if (target instanceof Pokemon && (target.isActive || source?.isActive)) {
		if (on !== null) fromPokemon(battle, handlers, target, on);
		if (ally !== null || any !== null) {
			for (const active of target.alliesAndSelf()) {
				if (ally !== null) fromPokemon(battle, handlers, active, ally);
				if (any !== null) fromPokemon(battle, handlers, active, any);
			}
		}
		if (foe !== null || any !== null) {
			for (const active of target.foes()) {
				if (foe !== null) fromPokemon(battle, handlers, active, foe);
				if (any !== null) fromPokemon(battle, handlers, active, any);
			}
		}
		target = target.side;
	}
	if (source && plan.source !== null) fromPokemon(battle, handlers, source, plan.source);
	if (target instanceof Side) {
		for (const side of battle.sides) {
			const own = side === target || side === target.allySide;
			const name = own ? on : foe;
			if (bubbleDown) {
				for (const active of side.active) {
					if (name !== null) fromPokemon(battle, handlers, active, name);
					if (any !== null) fromPokemon(battle, handlers, active, any);
				}
			}
			if (side.n < 2 || !side.allySide) {
				if (name !== null) fromSide(battle, handlers, side, name);
				if (any !== null) fromSide(battle, handlers, side, any);
			}
		}
	}
	if (on !== null) {
		for (const h of battle.findFieldEventHandlers(battle.field, on)) handlers.push(h);
		for (const h of battle.findBattleEventHandlers(on)) handlers.push(h);
	}
	return handlers;
}

function shortcut(target, eventName, source) {
	const names = this === lastBattle ? lastNames : namesFor(this);
	if (names === null || this.events || eventName === 'SwitchIn' || Array.isArray(target)) {
		return ORIGINAL.call(this, target, eventName, source);
	}
	// an empty place on a side: Showdown's search fails there whatever the event is
	if (target instanceof Side && this.sides.some(side => side.active.includes(null))) {
		return ORIGINAL.call(this, target, eventName, source);
	}
	return search(this, names.plans.get(eventName) || names.plan(eventName), target, source);
}

// ------------------------------------------------------------------ the self-check
/** Why two handler lists differ, or null. */
function difference(a, b) {
	if (a.length !== b.length) return `${a.length} handlers instead of ${b.length}`;
	for (let i = 0; i < a.length; i++) {
		const ka = Object.keys(a[i]), kb = Object.keys(b[i]);
		if (ka.join() !== kb.join()) return `handler ${i} has the fields ${ka} instead of ${kb}`;
		for (const k of kb) {
			const x = a[i][k], y = b[i][k];
			if (Object.is(x, y)) continue;
			if (k === 'endCallArgs' && x.length === y.length && x.every((v, j) => v === y[j])) continue;
			// a species' end is a new empty function in every list
			if (k === 'end' && b[i].effect.effectType === 'Pokemon' && typeof x === 'function' && typeof y === 'function') continue;
			return `handler ${i} (${b[i].effect.id}) differs in ${k}`;
		}
	}
	return null;
}

function checkedShortcut(target, eventName, source) {
	const got = shortcut.call(this, target, eventName, source);
	if (Array.isArray(target)) return got; // each member was checked on its own
	const why = difference(got, ORIGINAL.call(this, target, eventName, source));
	if (why) throw new EventShortcutMismatch(`event ${eventName}: the shortcut's handlers differ from Showdown's: ${why}`);
	checked++;
	return got;
}

function setSpecies(rawSpecies, ...rest) {
	const names = byDex.get(this.battle.dex);
	if (names) names.keys(rawSpecies);
	const species = ORIGINAL_SET_SPECIES.call(this, rawSpecies, ...rest);
	if (names && species) names.keys(species);
	return species;
}

// ------------------------------------------------------------------ the switch
function install(want = 'on') {
	if (!MODES.includes(want)) throw new Error(`the event shortcut must be one of ${MODES.join(', ')}; got ${JSON.stringify(want)}`);
	if (![ORIGINAL, shortcut, checkedShortcut].includes(P.findEventHandlers)) {
		throw new Error('something else has replaced Battle.prototype.findEventHandlers');
	}
	mode = want;
	checked = 0;
	fallbacks = 0;
	byBattle = new WeakMap();
	lastBattle = null;
	lastNames = null;
	P.findEventHandlers = want === 'on' ? shortcut : want === 'check' ? checkedShortcut : ORIGINAL;
	Pokemon.prototype.setSpecies = want === 'off' ? ORIGINAL_SET_SPECIES : setSpecies;
	return mode;
}

function stats() {
	const names = runDex && byDex.get(runDex);
	return {mode, checked, fallbacks, names: names ? names.set.size : 0};
}

/** The Names of the run's dex (tests only); null before the first battle. */
function namesOfRun() {
	return (runDex && byDex.get(runDex)) || null;
}

module.exports = {install, stats, MODES, EventShortcutMismatch, namesOfRun, difference, STOOD_IN};
