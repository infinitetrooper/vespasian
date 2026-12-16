'use strict';
// Phase 4.17: the brief the archetype writers get, built from the pinned Showdown and data/stats-table.json.gz.
// Usage: node engine/tools/archetype_brief.js   (writes runs/phase-4-early/archetypes/brief.md and brief.json)

const fs = require('node:fs');
const path = require('node:path');
const zlib = require('node:zlib');
const {Dex, TeamValidator, toID} = require('pokemon-showdown');
const {FORMAT_ID} = require('../src/config');
const A = require('../src/archetypes');

const top = (obj, n) => Object.entries(obj || {}).filter(([k]) => k).sort((a, b) => b[1] - a[1]).slice(0, n)
	.map(([k, w]) => ({id: k, weight: Math.round(w * 1000) / 1000}));

function buildBrief() {
	const stats = JSON.parse(zlib.gunzipSync(fs.readFileSync(A.STATS_TABLE)));
	const dex = Dex.forFormat(FORMAT_ID);
	const v = TeamValidator.get(FORMAT_ID);
	const allMoves = dex.moves.all().filter(m => m.exists && !m.isNonstandard);
	const megaOf = new Map();
	for (const item of dex.items.all()) {
		if (!item.exists || !item.megaStone) continue;
		for (const [from, to] of Object.entries(item.megaStone)) {
			if (!megaOf.has(from)) megaOf.set(from, []);
			const m = dex.species.get(to);
			megaOf.get(from).push({stone: item.name, mega: m.name, types: m.types, baseStats: m.baseStats, ability: m.abilities['0']});
		}
	}
	const entries = A.poolNames().map(name => {
		const sp = dex.species.get(name);
		const sources = v.allSources(sp);
		const moves = allMoves.filter(m => !v.checkCanLearn(m, sp, sources, {species: sp.name, moves: []})).map(m => m.name);
		const u = stats.entries[name];
		const megaNames = new Set((megaOf.get(sp.name) || []).map(m => m.mega));
		return {
			species: name, types: sp.types, baseStats: sp.baseStats, abilities: Object.values(sp.abilities),
			moves, megas: megaOf.get(sp.name) || [],
			usage: {
				moves: top(u.moves, 12), items: top(u.items, 8), abilities: top(u.abilities, 3), teammates: top(u.teammates, 10),
				megaRows: Object.entries(stats.members[name] || {}).length ? stats.members[name].filter(n => megaNames.has(n)) : [],
			},
		};
	});
	const rules = [
		`Format ${FORMAT_ID} (Reg M-D): 6 Pokémon per team, bring 4, level 50, doubles.`,
		'Species Clause and Item Clause. At most one Mega Evolution per battle; Mega Evolution is the only mechanic. Open Team Sheets.',
		'Write the base form of a species and give it its Mega Stone; never write a Mega as the species.',
		'Spreads are ignored (replaced by a placeholder and re-drawn at use). Moves, items and abilities stay as written.',
	].join('\n');
	const items = dex.items.all().filter(i => i.exists && !i.isNonstandard).map(i => i.name);
	return {rules, entries, items};
}

if (require.main === module) {
	const dir = path.join(__dirname, '..', '..', 'runs', 'phase-4-early', 'archetypes');
	fs.mkdirSync(dir, {recursive: true});
	const b = buildBrief();
	fs.writeFileSync(path.join(dir, 'brief.json'), `${JSON.stringify(b)}\n`);
	const md = [`# Archetype team brief\n\n${b.rules}\n\n## Legal items\n${b.items.join(', ')}\n\n## Pool (usage-rank order)\n`];
	for (const e of b.entries) {
		md.push(`### ${e.species}\nTypes ${e.types.join('/')}; stats ${Object.values(e.baseStats).join('/')}; abilities ${e.abilities.join(', ')}`);
		if (e.megas.length) md.push(`Mega: ${e.megas.map(m => `${m.stone} -> ${m.mega} (${m.types.join('/')}, ${m.ability})`).join('; ')}`);
		md.push(`Usage moves: ${e.usage.moves.map(x => x.id).join(', ')}\nUsage items: ${e.usage.items.map(x => x.id).join(', ')}\nTeammates: ${e.usage.teammates.map(x => x.id).join(', ')}\nLegal moves: ${e.moves.join(', ')}\n`);
	}
	fs.writeFileSync(path.join(dir, 'brief.md'), `${md.join('\n')}\n`);
	console.log('wrote brief.md and brief.json');
}

module.exports = {buildBrief};
