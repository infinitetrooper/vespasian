'use strict';
// Phase 4 team generator: the random part [C15] (docs/verification/phase-4.md, "Code layout", reading 1).
//
// Showdown's own Champions random-doubles generator (gen9championsrandomdoublesbattle) builds the team, with two
// changes and nothing else:
//   1. its set list is cut to the pool (a new copy holding only set keys whose pool entry is listed; Showdown's
//      own list is not changed). In reduced-pool mode (4.19) the list is the given species list instead;
//   2. its species pick is one equal pick per pool entry: getPokemonPool returns the listed pool entries once
//      each (each with its own set keys, Mega keys included), instead of base species weighted by
//      min(ceil(keys / 3), 3). randomTeam itself runs as written: one form per base species (Species Clause),
//      the Mega rule (the first Mega-capable pick becomes a Mega, never a second), the type and weakness limits
//      and the compatibility rules; moves, items, abilities as written.
//
//   speciesPickPool(list = the frozen pool) -> the entries the species pick draws from, once each
//   makeGenerator(seed32, list = the frozen pool) -> a generator instance with both changes
//   unmodified(seed32) -> Showdown's generator exactly as it is (4.3g measures its Mega rule)
//   GENERATOR_FORMAT

const {Teams} = require('pokemon-showdown');
const {GENERATOR_FORMAT, seedString} = require('../teams');
const {table, poolEntry} = require('./spreads');

const cutCache = new Map();

/** The doubles set list cut to the listed entries, and the entries that have at least one set. */
function cut(list) {
	const key = list.join('\n');
	let c = cutCache.get(key);
	if (c) return c;
	const listed = new Set(list);
	const all = Teams.getGenerator(GENERATOR_FORMAT, seedString(0)).randomDoublesSets;
	const sets = {};
	const keysOf = new Map();
	for (const k of Object.keys(all)) {
		const entry = poolEntry(k);
		if (!entry || !listed.has(entry)) continue;
		sets[k] = all[k];
		if (!keysOf.has(entry)) keysOf.set(entry, []);
		keysOf.get(entry).push(k);
	}
	c = {sets, keysOf};
	cutCache.set(key, c);
	return c;
}

function equalPick(keysOf) {
	// Same signature and result shape as Showdown's RandomTeams.getPokemonPool; the pick list holds each entry once.
	return function getPokemonPool(type, pokemonToExclude = [], isMonotype = false, pokemonList = []) {
		if (isMonotype) throw new Error('teamgen: monotype is not used');
		const exclude = new Set(pokemonToExclude.map(p => this.dex.species.get(p.species).id));
		const inList = new Set(pokemonList);
		const pokemonPool = {};
		const pick = [];
		for (const [entry, keys] of keysOf) {
			const ks = keys.filter(k => inList.has(k) && !exclude.has(this.dex.species.get(k).id));
			if (!ks.length) continue;
			pokemonPool[entry] = ks;
			pick.push(entry);
		}
		return [pokemonPool, pick];
	};
}

function speciesPickPool(list = table().pool) {
	const {sets, keysOf} = cut(list);
	const g = Teams.getGenerator(GENERATOR_FORMAT, seedString(0));
	g.randomDoublesSets = sets;
	g.getPokemonPool = equalPick(keysOf);
	return g.getPokemonPool('', [], false, Object.keys(sets))[1];
}

function makeGenerator(seed32, list = table().pool) {
	const {sets, keysOf} = cut(list);
	const g = Teams.getGenerator(GENERATOR_FORMAT, seedString(seed32 >>> 0));
	g.randomDoublesSets = sets;
	g.getPokemonPool = equalPick(keysOf);
	return g;
}

function unmodified(seed32) {
	return Teams.getGenerator(GENERATOR_FORMAT, seedString(seed32 >>> 0));
}

module.exports = {speciesPickPool, makeGenerator, unmodified, GENERATOR_FORMAT};
