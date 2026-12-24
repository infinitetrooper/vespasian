'use strict';
// TEST ONLY. Everything legal in Reg M-D, from the pinned Showdown itself (its Champions data, the format's rule table and
// its TeamValidator): the list the speed re-check's oldnew-legal must reach.
//
//   legalSet() -> {species, abilities, items, moves: sorted ids, learners: {move: a species that may have it},
//                  forms: {species: {mega, battleOnly, item, abilities: [ids]}}}
//   canonical(kind, id) -> id   forms that differ in looks only are one species (data/dictionary.json, as the encoder)
//   canonicalSet() -> {species, abilities, items, moves}

const {Dex, TeamValidator} = require('pokemon-showdown');
const {FORMAT_ID} = require('../config');
const ALIASES = require('../../../data/dictionary.json').categories.species.aliases;

let kept = null;
function legalSet() {
	if (kept) return kept;
	const format = Dex.formats.get(FORMAT_ID, true), rules = Dex.formats.getRuleTable(format), dex = Dex.forFormat(format);
	const validator = TeamValidator.get(FORMAT_ID);
	const ok = x => x.exists && !x.isNonstandard;
	const species = dex.species.all().filter(s => ok(s) && !rules.isBannedSpecies(s) && s.tier !== 'Illegal');
	const abilities = new Set(), learners = {};
	for (const s of species) {
		for (const a of Object.values(s.abilities)) {
			const x = dex.abilities.get(a);
			if (ok(x) && !rules.isBanned(`ability:${x.id}`)) abilities.add(x.id);
		}
	}
	const moves = dex.moves.all().filter(m => ok(m) && !rules.isBanned(`move:${m.id}`) && !m.isZ && !m.isMax);
	for (const s of species) {
		if (s.isMega || s.battleOnly) continue;
		for (const m of moves) {
			if (!learners[m.id] && !validator.checkCanLearn(m, s, validator.allSources(s), {species: s.name, moves: [], level: 50})) learners[m.id] = s.id;
		}
	}
	kept = {
		species: species.map(s => s.id).sort(),
		abilities: [...abilities].sort(),
		items: dex.items.all().filter(i => ok(i) && !rules.isBanned(`item:${i.id}`)).map(i => i.id).sort(),
		moves: Object.keys(learners).sort(),
		learners,
		forms: Object.fromEntries(species.map(s => [s.id, {mega: !!s.isMega, battleOnly: s.battleOnly || null, item: s.requiredItem || null,
			abilities: Object.values(s.abilities).map(a => dex.abilities.get(a).id)}])),
	};
	return kept;
}

const canonical = (kind, id) => (kind === 'species' ? ALIASES[id] || id : id);
function canonicalSet() {
	const l = legalSet();
	return Object.fromEntries(['species', 'abilities', 'items', 'moves'].map(k => [k, [...new Set(l[k].map(x => canonical(k, x)))].sort()]));
}

module.exports = {legalSet, canonical, canonicalSet};
