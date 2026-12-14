'use strict';
// Phase 0 / 0.2 rebuild (throwaway): dump the pinned Showdown's form data for every species name
// that appears in the Reg M-C usage tables, so c13_pool.py can apply the C13 folding rule.
//
// For each name: Showdown's canonical name, base species, forme, whether it is a Mega, which
// forme it Mega-evolves from (battleOnly / changesFrom), base stats, types, and whether it is a
// cosmetic forme of its base. Read from the format's own dex (Dex.forFormat), nothing from the web.
//
// Usage (from the project root):
//   node tools/phase0/c13_species.js <names.json> <out.json> [formatid]

const path = require('path');
const fs = require('fs');
const PS = path.resolve(__dirname, '../../node_modules/pokemon-showdown/dist/sim');
const {Dex} = require(path.join(PS, 'dex.js'));

const [namesFile, outFile, formatid = 'gen9championsvgc2026regmc'] = process.argv.slice(2);
const names = JSON.parse(fs.readFileSync(namesFile, 'utf8'));
const dex = Dex.forFormat(Dex.formats.get(formatid));

function info(sp) {
	return {
		name: sp.name, exists: sp.exists, baseSpecies: sp.baseSpecies, forme: sp.forme || '',
		isMega: !!sp.isMega, battleOnly: sp.battleOnly || null, changesFrom: sp.changesFrom || null,
		requiredItem: sp.requiredItem || null, baseStats: sp.baseStats, types: sp.types,
		gender: sp.gender || '', num: sp.num,
	};
}

const out = {format: formatid, showdownDex: dex.currentMod, species: {}};
for (const n of names) {
	const sp = dex.species.get(n);
	const rec = info(sp);
	// the forme a Mega evolves from (Showdown: battleOnly for Megas)
	if (sp.isMega) {
		const from = dex.species.get(sp.battleOnly || sp.changesFrom || sp.baseSpecies);
		rec.megaFrom = info(from);
	}
	const base = dex.species.get(sp.baseSpecies);
	rec.base = info(base);
	rec.isCosmeticOfBase = (base.cosmeticFormes || []).includes(sp.name);
	out.species[n] = rec;
}
fs.writeFileSync(outFile, JSON.stringify(out, null, 1));
console.log(`wrote ${Object.keys(out.species).length} species to ${outFile}`);
