'use strict';
// 4.21 (dictionary covers all Champions data, spare slots, forms) and 4.22 (properties straight from Showdown).
// The expected values here are read from the pinned Showdown directly, not through dict_build.js.

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const crypto = require('node:crypto');
const {Dex} = require('pokemon-showdown');
const {FORMAT_ID, sameRules} = require('../src/config');
const DB = require('../tools/dict_build');

const DATA = path.resolve(__dirname, '../../data');
const DICT_PATH = path.join(DATA, 'dictionary.json');
const D = Dex.forFormat(FORMAT_ID);
const CH = Dex.mod('champions');
const TEXT = D.loadTextData();
const live = list => list.filter(x => x.exists && !x.isNonstandard);
const dict = JSON.parse(fs.readFileSync(DICT_PATH, 'utf8'));
const norm = v => (v === undefined ? undefined : JSON.parse(JSON.stringify(v))); // JSON-safe: functions drop out

const SHOWDOWN = {
	species: live(D.species.all()), moves: live(D.moves.all()), items: live(D.items.all()),
	abilities: live(D.abilities.all()), types: live(D.types.all()),
};
const cosmetic = new Set();
for (const s of D.species.all()) for (const c of s.cosmeticFormes || []) cosmetic.add(Dex.toID(c));

test('4.21 checksum file matches, header names the pin and format', () => {
	const sum = fs.readFileSync(path.join(DATA, 'dictionary.json.sha256'), 'utf8');
	const hex = crypto.createHash('sha256').update(fs.readFileSync(DICT_PATH)).digest('hex');
	assert.equal(sum, `${hex}  dictionary.json\n`);
	assert.ok(sameRules(dict.showdown_commit), 'made from a Showdown with other rules');
	assert.equal(dict.format, FORMAT_ID);
	assert.deepEqual(dict.reserved, {none: 0, unknown: 1, hidden: 2});
});

test('4.21 rebuilding from the pinned Showdown gives the same bytes', () => {
	// the commit it was first made from stays while the content does (engine/tools/dict_build.js)
	assert.equal(DB.serialize(DB.build({previous: dict})), fs.readFileSync(DICT_PATH, 'utf8'));
	assert.equal(DB.serialize({...DB.build(), showdown_commit: dict.showdown_commit}), fs.readFileSync(DICT_PATH, 'utf8'));
});

test('4.21 the format dex list equals the champions mod list', () => {
	for (const cat of ['species', 'moves', 'items', 'abilities']) {
		const a = live(D[cat].all()).map(x => x.id).sort();
		const b = live(CH[cat].all()).map(x => x.id).sort();
		assert.deepEqual(a, b, cat);
	}
});

test('4.21 exhaustive coverage: Showdown keys equal dictionary keys plus aliases, 0 missing, 0 extra', () => {
	for (const cat of ['species', 'moves', 'items', 'abilities', 'types']) {
		const want = new Set(SHOWDOWN[cat].map(x => x.id));
		const have = new Set(dict.categories[cat].entries.map(e => e.key));
		for (const a of Object.keys(dict.categories[cat].aliases || {})) have.add(a);
		const missing = [...want].filter(k => !have.has(k));
		const extra = [...have].filter(k => !want.has(k));
		assert.deepEqual(missing, [], `${cat} missing`);
		assert.deepEqual(extra, [], `${cat} extra`);
	}
	assert.ok(SHOWDOWN.species.length > 400 && SHOWDOWN.moves.length > 500, 'the lists are not empty');
});

test('4.21 aliases are exactly the cosmetic forms; every other form has its own ID', () => {
	const aliases = dict.categories.species.aliases;
	const want = SHOWDOWN.species.filter(s => cosmetic.has(s.id)).map(s => s.id).sort();
	assert.deepEqual(Object.keys(aliases).sort(), want);
	assert.equal(want.length, 24);
	for (const [a, base] of Object.entries(aliases)) {
		assert.equal(base, Dex.toID(D.species.get(a).baseSpecies), a);
		assert.ok(dict.categories.species.entries.some(e => e.key === base), `${a} base present`);
	}
	const idOf = k => dict.categories.species.entries.find(e => e.key === k).n;
	const groups = [
		['rotomwash', 'rotomheat'], ['arcanine', 'arcaninehisui'],
		['charizard', 'charizardmegax', 'charizardmegay'], ['aegislash', 'aegislashblade'],
	];
	for (const g of groups) assert.equal(new Set(g.map(idOf)).size, g.length, g.join());
	// every Mega and battle-only form has its own entry
	for (const s of SHOWDOWN.species.filter(s => s.isMega || s.battleOnly)) {
		assert.ok(!(s.id in aliases) && idOf(s.id) >= 3, s.id);
	}
});

test('4.21 IDs: live IDs run 3.. contiguous in id order; capacity and spare rule', () => {
	for (const cat of ['species', 'moves', 'items', 'abilities', 'types']) {
		const c = dict.categories[cat];
		const keys = c.entries.map(e => e.key);
		assert.deepEqual(keys, [...keys].sort(), `${cat} sorted`);
		c.entries.forEach((e, i) => assert.equal(e.n, 3 + i, `${cat} ${e.key}`));
		assert.equal(c.capacity % 64, 0);
		const spare = c.capacity - 3 - c.entries.length;
		assert.ok(spare / (c.live + spare) >= 0.2, `${cat} spare ${spare}/${c.live}`);
		assert.ok(spare >= Math.ceil(c.live / 4));
	}
	for (const cat of ['regulation', 'mechanic']) {
		assert.equal(dict.categories[cat].capacity, 8);
		assert.equal(dict.categories[cat].entries.length, 1);
	}
	assert.deepEqual(dict.categories.regulation.entries, [{n: 3, key: FORMAT_ID}]);
	assert.deepEqual(dict.categories.mechanic.entries, [{n: 3, key: 'mega'}]);
});

// ---- versioning (assignIds on synthetic inputs) ----

test('4.21 versioning: first build, then a rebuild with --previous keeps every ID', () => {
	const keys = ['a', 'b', 'c', 'd', 'e', 'f', 'g', 'h'];
	const v1 = DB.assignIds({keys});
	assert.deepEqual(v1.entries.map(e => e.n), [3, 4, 5, 6, 7, 8, 9, 10]);
	assert.equal(v1.capacity, 64);
	const v2 = DB.assignIds({keys: [...keys, 'aa', 'zz'], previous: v1});
	for (const e of v1.entries) assert.equal(v2.entries.find(x => x.key === e.key).n, e.n);
	// new keys take the first spare slots, in sorted order
	assert.equal(v2.entries.find(x => x.key === 'aa').n, 11);
	assert.equal(v2.entries.find(x => x.key === 'zz').n, 12);
	assert.equal(v2.capacity, 64);
});

test('4.21 versioning: growth past the spare rule appends 64-blocks; IDs never move', () => {
	const keys = Array.from({length: 40}, (_, i) => `k${String(i).padStart(3, '0')}`);
	const v1 = DB.assignIds({keys});
	assert.equal(v1.capacity, 64); // 3 + 40 + 10 = 53
	const more = [...keys, ...Array.from({length: 20}, (_, i) => `m${i}`)];
	const v2 = DB.assignIds({keys: more, previous: v1});
	assert.equal(v2.capacity, 128);
	for (const e of v1.entries) assert.equal(v2.entries.find(x => x.key === e.key).n, e.n);
	const spare = v2.capacity - 3 - v2.entries.length;
	assert.ok(spare >= Math.ceil(more.length / 4));
	const all = v2.entries.map(e => e.n);
	assert.equal(new Set(all).size, all.length);
});

test('4.21 versioning: a key that is gone stays, retired, and its ID is never reused', () => {
	const v1 = DB.assignIds({keys: ['a', 'b', 'c']});
	const v2 = DB.assignIds({keys: ['a', 'c', 'd'], previous: v1});
	const b = v2.entries.find(e => e.key === 'b');
	assert.equal(b.n, 4);
	assert.equal(b.retired, true);
	assert.equal(v2.entries.find(e => e.key === 'd').n, 6);
	const v3 = DB.assignIds({keys: ['a', 'b', 'c', 'd'], previous: v2}); // it comes back: same ID, live again
	assert.equal(v3.entries.find(e => e.key === 'b').n, 4);
	assert.equal(v3.entries.find(e => e.key === 'b').retired, undefined);
});

// ---- 4.22 properties ----

const SPECIES_PROPS = ['types', 'baseStats', 'abilities', 'weightkg', 'baseSpecies', 'forme', 'isMega', 'battleOnly', 'requiredItem'];
const MOVE_PROPS = ['type', 'category', 'basePower', 'accuracy', 'priority', 'target', 'pp', 'flags', 'critRatio', 'multihit',
	'drain', 'recoil', 'heal', 'selfSwitch', 'status', 'volatileStatus', 'sideCondition', 'weather', 'terrain', 'pseudoWeather',
	'boosts', 'self', 'secondaries', 'forceSwitch', 'breaksProtect', 'ohko', 'willCrit', 'ignoreAbility', 'ignoreDefensive',
	'overrideOffensiveStat', 'overrideDefensiveStat', 'overrideOffensivePokemon'];
const ITEM_PROPS = ['megaStone', 'mega_forms', 'isChoice', 'isBerry', 'isGem', 'fling', 'onPlate'];
const ABILITY_PROPS = ['flags'];

function megaForms(item) {
	const ms = item.megaStone;
	if (!ms) return undefined;
	const pairs = typeof ms === 'string' ? [[item.megaEvolves, ms]] : Object.entries(ms);
	return pairs.map(([from, to]) => {
		const sp = D.species.get(to);
		return {from, species: sp.name, types: [...sp.types], baseStats: {...sp.baseStats}, ability: sp.abilities['0'], weightkg: sp.weightkg};
	});
}

/** Every listed property of every entry compared with Showdown. Returns the mismatches. */
function compare(d) {
	const bad = [];
	const cmp = (cat, key, prop, entry, want) => {
		try { assert.deepStrictEqual(entry[prop], norm(want)); } catch { bad.push(`${cat}/${key}/${prop}`); }
	};
	const get = {species: id => D.species.get(id), moves: id => D.moves.get(id), items: id => D.items.get(id), abilities: id => D.abilities.get(id)};
	const props = {species: SPECIES_PROPS, moves: MOVE_PROPS, items: ITEM_PROPS, abilities: ABILITY_PROPS};
	for (const cat of Object.keys(props)) {
		assert.deepEqual(d.properties[cat], props[cat], `${cat} property list in the header`);
		for (const e of d.categories[cat].entries) {
			const o = get[cat](e.key);
			for (const p of props[cat]) {
				const want = p === 'mega_forms' ? megaForms(o) : o[p];
				cmp(cat, e.key, p, e, want);
			}
		}
	}
	for (const e of d.categories.types.entries) {
		const t = D.types.get(e.key);
		if (e.name !== t.name) bad.push(`types/${e.key}/name`);
	}
	return bad;
}

test('4.22 every listed property of every entry equals Showdown (100%)', () => {
	assert.deepEqual(compare(dict), []);
});

test('4.22 the plan-named properties are present and right for known entries', () => {
	const e = k => dict.categories.species.entries.find(x => x.key === k);
	assert.deepEqual(e('charizard').types, ['Fire', 'Flying']);
	assert.equal(e('charizard').baseStats.hp, 78);
	const m = k => dict.categories.moves.entries.find(x => x.key === k);
	assert.equal(m('thunderbolt').type, 'Electric');
	assert.equal(m('thunderbolt').basePower, 90);
	assert.equal(m('thunderbolt').accuracy, 100);
	assert.equal(m('thunderbolt').category, 'Special');
	assert.equal(m('fakeout').priority, 3);
	assert.equal(m('earthquake').target, 'allAdjacent');
	for (const p of ['type', 'basePower', 'accuracy', 'category', 'priority', 'target']) assert.ok(MOVE_PROPS.includes(p), p);
	for (const p of ['types', 'baseStats']) assert.ok(SPECIES_PROPS.includes(p), p);
});

test('4.22 every Mega Stone carries the form(s) it gives: types, stats, ability (100%)', () => {
	const stones = SHOWDOWN.items.filter(i => i.megaStone);
	assert.equal(stones.length, 85);
	let forms = 0;
	for (const it of stones) {
		const e = dict.categories.items.entries.find(x => x.key === it.id);
		assert.ok(e && Array.isArray(e.mega_forms) && e.mega_forms.length === Object.keys(it.megaStone).length, it.id);
		for (const f of e.mega_forms) {
			const sp = D.species.get(f.species);
			assert.deepEqual(f.types, sp.types, it.id);
			assert.deepEqual(f.baseStats, sp.baseStats, it.id);
			assert.equal(f.ability, sp.abilities['0'], it.id);
			assert.ok(sp.isMega);
			forms++;
		}
	}
	assert.ok(forms >= 85);
	const grn = dict.categories.items.entries.find(x => x.key === 'greninjite');
	assert.equal(grn.mega_forms.length, 2);
	for (const id of ['leftovers', 'choiceband']) {
		assert.equal(dict.categories.items.entries.find(x => x.key === id).mega_forms, undefined);
	}
});

test('4.22 desc equals the Champions text from loadTextData()', () => {
	const pick = {moves: 'Moves', items: 'Items', abilities: 'Abilities'};
	for (const cat of Object.keys(pick)) {
		for (const e of dict.categories[cat].entries) {
			const t = TEXT[pick[cat]][e.key];
			assert.ok(t, `${cat}/${e.key} has text`);
			const want = t.desc || t.shortDesc;
			assert.ok(want && want.length > 0, `${cat}/${e.key} text non-empty`);
			assert.equal(e.desc, want, `${cat}/${e.key}`);
		}
	}
});

test('4.22 a planted mismatch is reported for exactly that entry and property', () => {
	const copy = JSON.parse(JSON.stringify(dict));
	const tb = copy.categories.moves.entries.find(x => x.key === 'thunderbolt');
	tb.basePower = 91;
	const cz = copy.categories.species.entries.find(x => x.key === 'charizard');
	cz.baseStats.spe = 1;
	const gr = copy.categories.items.entries.find(x => x.key === 'greninjite');
	gr.mega_forms[0].ability = 'Nope';
	assert.deepEqual(compare(copy).sort(), ['items/greninjite/mega_forms', 'moves/thunderbolt/basePower', 'species/charizard/baseStats']);
});
