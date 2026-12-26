'use strict';
// What the odds need from the pinned Showdown about the forms of a legal list (universe.json).
//
//   node vespasian/odds/dex.js UNIVERSE    prints one JSON line:
//     species  {listed id: {attack: ['atk'], ['spa'] or both}}   the attacking stats worth training: the higher base
//              stat of the form itself, of each Mega it can become and of each form it takes in battle (Aegislash,
//              Palafin), so a Pokémon whose Mega attacks from the other side gets both. An equal pair counts as both.
//              Huge Power and Pure Power count Attack twice.
//     megas    {Mega name: name of the listed form that holds its stone}   Tatsugiri's three and Meowstic's two forms
//              each have their own. Greninja and Greninja-Bond share one Mega: it leads to Greninja, the form that
//              Showdown names (a Greninja-Bond is still found by the form on its team sheet)
//     aliases  {id of any other form a set or a battle can show: listed id}   the legal list's merged forms, cosmetic
//              forms, Megas and forms taken in battle

const fs = require('node:fs');
const {Dex} = require('pokemon-showdown');

const DEX = Dex.mod('champions');
const DOUBLES_ATTACK = new Set(['hugepower', 'purepower']);

function attack(sp, abilities) {
	const atk = sp.baseStats.atk * (abilities.some(a => DOUBLES_ATTACK.has(a)) ? 2 : 1);
	const spa = sp.baseStats.spa;
	return [...(atk >= spa ? ['atk'] : []), ...(spa >= atk ? ['spa'] : [])];
}

function read(universe) {
	const listed = new Map(universe.species.map(s => [s.id, s]));
	const best = new Map(universe.species.map(s => [s.id, new Set(attack(DEX.species.get(s.id), s.abilities))]));
	const megas = {};
	const aliases = {...universe.aliases};
	const forms = DEX.species.all().flatMap(sp => [sp, ...(sp.cosmeticFormes || []).map(c => DEX.species.get(c))]);
	const reaches = (sp, base) => {
		for (const a of attack(sp, Object.values(sp.abilities).map(x => DEX.abilities.get(x).id))) best.get(base).add(a);
	};
	for (const s of universe.species) {
		for (const stone of s.stones) {
			const mega = DEX.species.get(DEX.items.get(stone).megaStone[s.name]);
			reaches(mega, s.id);
			if (megas[mega.name] && mega.battleOnly !== s.name) continue;
			megas[mega.name] = s.name;
			aliases[mega.id] = s.id;
		}
	}
	for (const sp of forms) {
		if (!sp.exists || sp.isNonstandard || sp.isMega || listed.has(sp.id) || aliases[sp.id]) continue;
		const base = DEX.species.get(sp.isCosmeticForme ? sp.baseSpecies : sp.battleOnly).id;
		if (!listed.has(base)) continue;
		aliases[sp.id] = base;
		if (!sp.isCosmeticForme) reaches(sp, base);
	}
	return {species: Object.fromEntries([...best].map(([id, a]) => [id, {attack: [...a].sort()}])), megas, aliases};
}

if (require.main === module) console.log(JSON.stringify(read(JSON.parse(fs.readFileSync(process.argv[2], 'utf8')))));

module.exports = {read};
