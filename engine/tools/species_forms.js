'use strict';
// Showdown's own form data for a list of species names (check 1.9; used by vespasian/pool/forms.py).
//
// For each name, the same record shape as Phase 0's tools/phase0/c13_species.js: Showdown's canonical
// name, whether it exists, base species, forme, whether it is a Mega, which forme it Mega Evolves from
// (battleOnly / changesFrom), required item, base stats, types, gender and dex number; for a Mega also
// `megaFrom` (the record of the forme it evolves from); for every name `base` (the record of its base
// species) and `isCosmeticOfBase` (Showdown lists it among its base's cosmetic formes). Everything is
// read from the format's own dex (Dex.forFormat), nothing from the web.
//
// Usage (from the project root):
//   node engine/tools/species_forms.js [formatid] < names.json > out.json
//   node engine/tools/species_forms.js [formatid] names.json [out.json]
// names.json is a JSON array of names. Output: {"format", "showdownDex", "species": {name: record}}.

const path = require('path');
const fs = require('fs');
const PS = path.resolve(__dirname, '../../node_modules/pokemon-showdown/dist/sim');
const {Dex} = require(path.join(PS, 'dex.js'));

function info(sp) {
	return {
		name: sp.name, exists: !!sp.exists, baseSpecies: sp.baseSpecies, forme: sp.forme || '',
		isMega: !!sp.isMega, battleOnly: sp.battleOnly || null, changesFrom: sp.changesFrom || null,
		requiredItem: sp.requiredItem || null, baseStats: {...sp.baseStats}, types: [...sp.types],
		gender: sp.gender || '', num: sp.num,
	};
}

function speciesForms(names, formatid) {
	const format = Dex.formats.get(formatid);
	if (!format.exists) throw new Error(`unknown format ${formatid}`);
	const dex = Dex.forFormat(format);
	const out = {format: format.id, showdownDex: dex.currentMod, species: {}};
	for (const n of names) {
		const sp = dex.species.get(n);
		const rec = info(sp);
		if (sp.isMega) {
			// battleOnly can be a list for some battle-only formes; a Mega has one
			const fromName = Array.isArray(sp.battleOnly) ? sp.battleOnly[0] : (sp.battleOnly || sp.changesFrom || sp.baseSpecies);
			rec.megaFrom = info(dex.species.get(fromName));
		}
		const base = dex.species.get(sp.baseSpecies || sp.name);
		rec.base = info(base);
		rec.isCosmeticOfBase = (base.cosmeticFormes || []).includes(sp.name);
		out.species[n] = rec;
	}
	return out;
}

if (require.main === module) {
	const args = process.argv.slice(2);
	const formatid = args[0] || 'gen9championsvgc2026regmd';
	const input = args[1] ? fs.readFileSync(args[1], 'utf8') : fs.readFileSync(0, 'utf8');
	const out = JSON.stringify(speciesForms(JSON.parse(input), formatid));
	if (args[2]) fs.writeFileSync(args[2], out);
	else process.stdout.write(out);
}

module.exports = {speciesForms};
