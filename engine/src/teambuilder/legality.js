'use strict';
// The team builder's legal list (docs/team-builder-plan.md 3.3): every battle form, move, ability, item and nature a
// Reg M-D team may use, read from the pinned Showdown itself.
//
//   node engine/src/teambuilder/legality.js [OUT]    writes universe.json (default runs/teambuilder/universe.json)
//                                                    and prints its sha256 and counts
//   buildUniverse() -> the list; serialise(universe) -> its file text (byte-stable: every list is sorted)
//
// A form is listed when the validator accepts a bare set of it, it is not a Mega, battle-only or cosmetic, and it has
// a dictionary entry of its own. Forms no rule of the game tells apart are merged to the first in dex order
// (`aliases`: merged id -> listed id). Two differences the plan's rule 4 does not name do matter in battle, so they
// keep forms apart: weight (Maushold-Four), and the forms of Tatsugiri (Order Up raises a different stat for each,
// and each has its own Mega).

const fs = require('node:fs');
const path = require('node:path');
const {createHash} = require('node:crypto');
const {TeamValidator} = require('pokemon-showdown');
const {FORMAT_ID, SHOWDOWN_COMMIT} = require('../config');
const {seedString} = require('../teams');
const {randomDoubles} = require('../teamgen/showdown_sets');
const {poolEntry} = require('../teamgen/spreads');

const ROOT = path.resolve(__dirname, '../../..');
const DEFAULT_OUT = path.join(ROOT, 'runs/teambuilder/universe.json');
const SP_TOTAL = 66;
const SP_MAX = 32;

function buildUniverse() {
	const v = TeamValidator.get(FORMAT_ID);
	const dex = v.dex;
	const dictionary = JSON.parse(fs.readFileSync(path.join(ROOT, 'data/dictionary.json'), 'utf8')).categories;
	const live = new Set(dictionary.species.entries.map(e => e.key));
	const generatorSets = randomDoubles(seedString(0)).randomDoublesSets;
	const ids = list => list.map(x => x.id).sort();

	const legalItems = dex.items.all().filter(i => i.exists && !i.isNonstandard && !v.ruleTable.isBanned(`item:${i.id}`));
	const stones = legalItems.filter(i => i.megaStone);
	const moves = dex.moves.all().filter(m => m.exists && !m.isNonstandard);
	/** The validator passes a bare set and leaves its form alone (it turns a Battle Bond Greninja into Greninja-Bond). */
	const accepts = (species, ability, move) => {
		const set = {name: '', species, item: '', ability, moves: [move], nature: 'Serious', level: 50,
			evs: {hp: SP_MAX, atk: SP_MAX, def: SP_TOTAL - 2 * SP_MAX, spa: 0, spd: 0, spe: 0},
			ivs: {hp: 31, atk: 31, def: 31, spa: 31, spd: 31, spe: 31}};
		return !v.validateSet(set, {}) && set.species === species;
	};

	const species = [];
	const aliases = {};
	const seen = new Map();
	for (const sp of dex.species.all()) {
		if (!sp.exists || sp.isNonstandard || sp.isMega || sp.battleOnly || sp.isCosmeticForme || !live.has(sp.id)) continue;
		const sources = v.allSources(sp);
		if (!sources.size()) continue;
		const learnable = ids(moves.filter(m => !v.checkCanLearn(m, sp, sources, {species: sp.name, moves: []})));
		if (!learnable.length) continue;
		const abilities = Object.values(sp.abilities).filter(ability => accepts(sp.name, ability, learnable[0]));
		if (!abilities.length) continue;
		const own = ids(stones.filter(i => i.megaStone[sp.name]));
		const megas = own.map(i => dex.items.get(i).megaStone[sp.name]);
		// what the game can tell apart; Tatsugiri's forms differ in the forms they Mega Evolve into
		const identity = JSON.stringify([sp.baseSpecies, sp.types, sp.baseStats, sp.weighthg, sp.gender, abilities,
			learnable, megas]);
		if (seen.has(identity)) {
			aliases[sp.id] = seen.get(identity);
			continue;
		}
		seen.set(identity, sp.id);
		species.push({
			id: sp.id, name: sp.name, base: dex.species.get(sp.baseSpecies).id,
			abilities: abilities.map(a => dex.abilities.get(a).id).sort(), moves: learnable, stones: own,
			in_default_judge_pool: poolEntry(sp.name) !== null,
			has_generator_sets: !!generatorSets[sp.id],
		});
	}
	species.sort((a, b) => (a.id < b.id ? -1 : 1));
	const items = ids(legalItems.filter(i => !i.megaStone));
	const rest = {
		format: FORMAT_ID, showdown_commit: SHOWDOWN_COMMIT, sp_total: SP_TOTAL, sp_max: SP_MAX,
		counts: {species: species.length, aliases: Object.keys(aliases).length, items: items.length, stones: stones.length},
		species, items, stones: ids(stones), natures: ids(dex.natures.all()),
		aliases: Object.fromEntries(Object.entries(aliases).sort()),
	};
	return {...rest, sha256: createHash('sha256').update(JSON.stringify(rest)).digest('hex')};
}

function serialise(universe) {
	return JSON.stringify(universe) + '\n';
}

if (require.main === module) {
	const out = path.resolve(process.argv[2] || DEFAULT_OUT);
	const u = buildUniverse();
	fs.mkdirSync(path.dirname(out), {recursive: true});
	fs.writeFileSync(`${out}.tmp`, serialise(u));
	fs.renameSync(`${out}.tmp`, out);
	console.log(JSON.stringify({out, sha256: u.sha256, ...u.counts}));
}

module.exports = {buildUniverse, serialise, DEFAULT_OUT};
