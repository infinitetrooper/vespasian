'use strict';
// Writes inputs/data/dex.json: the fixed data of the pinned Showdown (Champions) that the Rust inputs builder reads, asked
// of Showdown's own Dex, name by name, with the calls engine/src/tracker.js, obs.js, obs4/ make.
//
//   node engine/tools/inputs_gen.js           writes the file
//   build() -> the file's text (engine/test/inputs_gen.test.js)
//
// The file: {ids, species, items, abilities, moves, conditions, illusionists}. ids: every id the builder can tell apart without a list
// of its own, sorted, '' first; an id's number is its place. The rest are rows that name ids by number:
//   species     [id asked, id, base species, types, base stats, first ability, flags]   flags: 1 Mega, 2 cosmetic form,
//               4 can have Illusion, 8 can have Klutz
//   items       [id asked, id, flags, Mega Stone: [[species, Mega form], ...]]   flags: 1 a berry, 2 a Mega Stone
//   abilities   [id asked, id]
//   moves       [id asked, id, target, flags]   flags: 1 stalling, 2 locks its user in (Outrage)
//   conditions  [ids that Baton Pass hands on]
//   illusionists  [base species, its name] of those that can have Illusion
// 'id asked' is what the lines or a sheet can write (an alias included), 'id' what Showdown's get gives for it.

const fs = require('node:fs');
const path = require('node:path');
const {Dex} = require('pokemon-showdown');

const DEX = Dex.mod('champions');
const FILE = path.resolve(__dirname, '..', '..', 'inputs/data/dex.json');
const STATS = ['hp', 'atk', 'def', 'spa', 'spd', 'spe'];
const toID = s => String(s || '').toLowerCase().replace(/[^a-z0-9]+/g, '');

function build() {
	const asked = new Set();
	const add = s => { if (toID(s)) asked.add(toID(s)); };
	for (const sp of DEX.species.all()) {
		for (const s of [sp.id, sp.name, sp.baseSpecies, ...sp.types, ...(sp.cosmeticFormes || [])]) add(s);
	}
	for (const kind of ['items', 'abilities', 'moves', 'types']) for (const x of DEX[kind].all()) { add(x.id); add(x.name); }
	for (const id of Object.keys(DEX.data.Conditions)) add(id);
	for (const id of DEX.loadAliases().keys()) add(id);
	for (let n = 0; n < 10; n++) add(`perish${n}`);
	for (const s of ['brn', 'par', 'slp', 'frz', 'psn', 'tox', 'recharge', 'typechange']) add(s);
	// what a name leads to is in the list too
	const kinds = ['species', 'items', 'abilities', 'moves'];
	for (const id of [...asked]) for (const kind of kinds) { const x = DEX[kind].get(id); if (x.exists) add(x.id); }
	const ids = ['', ...[...asked].sort()];
	const at = new Map(ids.map((id, i) => [id, i]));
	const n = s => {
		const i = at.get(toID(s));
		if (i === undefined) throw new Error(`inputs_gen: ${s} is not in the list`);
		return i;
	};
	const each = (kind, row) => ids.flatMap(id => {
		const x = id ? DEX[kind].get(id) : null;
		return x && x.exists ? [row(n(id), x)] : [];
	});
	const bits = list => list.reduce((x, on, i) => x | (on ? 1 << i : 0), 0);
	return JSON.stringify({
		ids,
		species: each('species', (a, x) => {
			const abilities = Object.values(x.abilities);
			return [a, n(x.id), n(x.baseSpecies), x.types.map(n), STATS.map(s => x.baseStats[s]), n(x.abilities['0']),
				bits([x.isMega || /^Mega/.test(x.forme || ''), x.isCosmeticForme, abilities.includes('Illusion'),
					abilities.some(y => toID(y) === 'klutz')])];
		}),
		items: each('items', (a, x) => [a, n(x.id), bits([x.isBerry, x.megaStone]),
			Object.entries(x.megaStone || {}).map(([from, to]) => [n(from), n(to)])]),
		abilities: each('abilities', (a, x) => [a, n(x.id)]),
		moves: each('moves', (a, x) => [a, n(x.id), x.target,
			bits([x.stallingMove, x.self && x.self.volatileStatus === 'lockedmove'])]),
		conditions: ids.filter(id => { const c = DEX.conditions.get(/^perish\d$/.test(id) ? 'perishsong' : id); return id && c.exists && !c.noCopy; }).map(n),
		illusionists: [...new Set(DEX.species.all().filter(x => Object.values(x.abilities).includes('Illusion')).map(x => x.baseSpecies))]
			.sort().map(name => [n(name), name]),
	}).replace(/\],\[(?=\d+,\d+,)/g, '],\n[') + '\n';
}

module.exports = {build, FILE};

if (require.main === module) {
	fs.mkdirSync(path.dirname(FILE), {recursive: true});
	fs.writeFileSync(FILE, build());
}
