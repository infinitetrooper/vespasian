'use strict';
// Phase 0 / investigation 0.2 (throwaway): count the Pokemon legal in each Champions doubles format,
// read from the pinned Showdown's own data (Dex.forFormat + TeamValidator.checkSpecies).
//
// Counts:
//   team_species : species/formes that may appear on a team sheet (battle-only formes such as Megas
//                  excluded), for which checkSpecies() reports no problem;
//   mega_formes  : Mega formes reachable in battle: base species legal AND its required stone legal
//                  in the format (item not banned / not nonstandard under the format's rules).
// Also writes the full legal lists so 0.2's analysis can map usage-stat names onto Showdown's.
//
// Usage (from the project root):
//   node tools/phase0/legal_pool.js runs/phase-0/results/0.2-legal-pool.json [formatid ...]

const path = require('path');
const fs = require('fs');
const PS = path.resolve(__dirname, '../../node_modules/pokemon-showdown/dist/sim');
const {Dex} = require(path.join(PS, 'dex.js'));
const {TeamValidator} = require(path.join(PS, 'team-validator.js'));

const out = process.argv[2];
const formats = process.argv.length > 3 ? process.argv.slice(3) : [
	'gen9championsvgc2026regmc', 'gen9championsvgc2026regmcbo3',
	'gen9championsvgc2026regmd', 'gen9championsvgc2026regmdbo3',
	'gen9championsvgc2026regmb', 'gen9championsvgc2026regmbbo3',
];

function itemLegal(validator, dex, itemName, speciesName) {
	const item = dex.items.get(itemName);
	if (!item.exists) return false;
	const set = {name: speciesName, species: speciesName, item: item.name, ability: '', moves: []};
	return !validator.checkItem(set, item, {});
}

const result = {showdown_commit: '24c80eefdadc02bbcac1d3a3e69c9f89dad244f7', formats: {}};
for (const fid of formats) {
	const format = Dex.formats.get(fid);
	if (!format.exists) { result.formats[fid] = {exists: false}; continue; }
	const dex = Dex.forFormat(format);
	const validator = TeamValidator.get(fid);
	const team = [];
	const megas = [];
	for (const species of dex.species.all()) {
		if (species.battleOnly) continue; // Megas, Primals, in-battle formes
		const set = {
			name: species.name, species: species.name, item: '', ability: species.abilities['0'],
			moves: [], nature: 'Hardy', gender: '', evs: {}, ivs: {}, level: 50,
		};
		let problem;
		try {
			problem = validator.checkSpecies(set, species, species, {});
		} catch (e) {
			problem = 'error: ' + e.message;
		}
		if (problem) continue;
		team.push(species.name);
	}
	// Mega formes: battle-only forme whose base (battleOnly / changesFrom) is team-legal and whose
	// required stone passes the validator's item check. (Iterating all species catches cases like
	// Floette-Mega, whose base Floette-Eternal is itself an alternate forme.)
	const teamSet = new Set(team);
	for (const forme of dex.species.all()) {
		if (!forme.isMega || !forme.requiredItem) continue;
		const base = typeof forme.battleOnly === 'string' ? forme.battleOnly : (forme.changesFrom || forme.baseSpecies);
		if (!teamSet.has(base)) continue;
		if (itemLegal(validator, dex, forme.requiredItem, base)) megas.push(forme.name);
	}
	result.formats[fid] = {
		exists: true, name: format.name, gameType: format.gameType, mod: format.mod,
		team_species_count: team.length, mega_formes_count: megas.length,
		team_species: team.sort(), mega_formes: megas.sort(),
	};
	console.log(`${fid}: ${team.length} team-legal species/formes, ${megas.length} reachable Mega formes`);
}
fs.mkdirSync(path.dirname(out), {recursive: true});
fs.writeFileSync(out, JSON.stringify(result, null, 1));
