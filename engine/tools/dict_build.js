'use strict';
// Phase 4 dictionary (4.21, 4.22): an ID for every Pokemon form, move, item, ability and type in the pinned
// Showdown's Champions data, with spare slots, plus the properties copied straight from Showdown.
//
//   node engine/tools/dict_build.js [--previous <dictionary.json>] [--out <dir>]
//
// writes data/dictionary.json and data/dictionary.json.sha256 (sha256sum line format). Layout and rules:
// docs/verification/phase-4-early.md section 2. Cosmetic forms (Showdown's cosmeticFormes) are aliases of
// their base's ID; every other form has its own ID. IDs are permanent: a later version only appends.
// showdown_commit is the commit the content was first made from; a rebuild on another one that gives the same content
// changes nothing.

const fs = require('node:fs');
const path = require('node:path');
const crypto = require('node:crypto');
const {Dex} = require('pokemon-showdown');
const {FORMAT_ID, SHOWDOWN_COMMIT} = require('../src/config');

const LAYOUT_VERSION = 1;
const RESERVED = {none: 0, unknown: 1, hidden: 2};
const FIRST_ID = 3;

const PROPERTIES = {
	species: ['types', 'baseStats', 'abilities', 'weightkg', 'baseSpecies', 'forme', 'isMega', 'battleOnly', 'requiredItem'],
	moves: ['type', 'category', 'basePower', 'accuracy', 'priority', 'target', 'pp', 'flags', 'critRatio', 'multihit',
		'drain', 'recoil', 'heal', 'selfSwitch', 'status', 'volatileStatus', 'sideCondition', 'weather', 'terrain', 'pseudoWeather',
		'boosts', 'self', 'secondaries', 'forceSwitch', 'breaksProtect', 'ohko', 'willCrit', 'ignoreAbility', 'ignoreDefensive',
		'overrideOffensiveStat', 'overrideDefensiveStat', 'overrideOffensivePokemon'],
	items: ['megaStone', 'mega_forms', 'isChoice', 'isBerry', 'isGem', 'fling', 'onPlate'],
	abilities: ['flags'],
	types: [],
};
const TEXT_KEY = {moves: 'Moves', items: 'Items', abilities: 'Abilities'};

/**
 * IDs for one category. `keys`: the live keys. `previous`: {capacity, entries} of the version before (or null).
 * Without `previous`, keys get FIRST_ID.. in sorted order. With it, every old key keeps its ID (a key that is gone
 * stays, `retired: true`; one that comes back is live again at the same ID), new keys take the first free slots in
 * sorted order, and capacity grows by whole `block`s only when the spare rule `spare >= ceil(live / 4)` needs it.
 */
function assignIds({keys, previous = null, block = 64}) {
	const live = new Set(keys);
	const entries = [];
	let next = FIRST_ID;
	if (previous) {
		for (const e of previous.entries) {
			const {retired, ...rest} = e;
			entries.push(live.has(e.key) ? rest : {...rest, retired: true});
			next = Math.max(next, e.n + 1);
		}
	}
	const have = new Set(entries.map(e => e.key));
	for (const k of [...live].filter(k => !have.has(k)).sort()) entries.push({n: next++, key: k});
	let capacity = previous ? previous.capacity : 0;
	const need = () => FIRST_ID + entries.length + Math.ceil(live.size / 4);
	if (!previous) capacity = Math.ceil(need() / block) * block;
	while (capacity < need()) capacity += block;
	return {capacity, entries};
}

const jsonSafe = v => (v === undefined ? undefined : JSON.parse(JSON.stringify(v)));

function withProps(cat, obj, base) {
	const out = base;
	for (const p of PROPERTIES[cat]) {
		const v = p === 'mega_forms' ? undefined : jsonSafe(obj[p]);
		if (v !== undefined) out[p] = v;
	}
	return out;
}

function megaForms(dex, item) {
	const ms = item.megaStone;
	if (!ms) return undefined;
	const pairs = typeof ms === 'string' ? [[item.megaEvolves, ms]] : Object.entries(ms);
	return pairs.map(([from, to]) => {
		const sp = dex.species.get(to);
		return {from, species: sp.name, types: [...sp.types], baseStats: {...sp.baseStats}, ability: sp.abilities['0'], weightkg: sp.weightkg};
	});
}

function showdownLists() {
	const dex = Dex.forFormat(FORMAT_ID);
	const text = dex.loadTextData();
	const ok = l => l.filter(x => x.exists && !x.isNonstandard);
	const species = ok(dex.species.all());
	const cosmetic = new Set();
	for (const s of dex.species.all()) for (const c of s.cosmeticFormes || []) cosmetic.add(Dex.toID(c));
	return {
		dex, text, cosmetic,
		species: species.filter(s => !cosmetic.has(s.id)),
		aliases: species.filter(s => cosmetic.has(s.id)),
		moves: ok(dex.moves.all()), items: ok(dex.items.all()), abilities: ok(dex.abilities.all()), types: ok(dex.types.all()),
	};
}

function build({previous = null} = {}) {
	const installed = require('../src/format').installedShowdownCommit();
	if (installed !== SHOWDOWN_COMMIT) throw new Error(`installed Showdown ${installed} is not the pin ${SHOWDOWN_COMMIT}`);
	const sd = showdownLists();
	const prevCat = c => (previous ? previous.categories[c] : null);
	const categories = {};
	for (const cat of ['species', 'moves', 'items', 'abilities', 'types']) {
		const objs = new Map(sd[cat].map(o => [o.id, o]));
		const ids = assignIds({keys: [...objs.keys()], previous: prevCat(cat)});
		const entries = ids.entries.map(e => {
			const o = objs.get(e.key);
			if (!o) return e; // retired: keeps only its ID and key
			const base = {...e, name: o.name};
			withProps(cat, o, base);
			if (cat === 'items') {
				const mf = megaForms(sd.dex, o);
				if (mf) base.mega_forms = mf;
			}
			if (TEXT_KEY[cat]) {
				const t = sd.text[TEXT_KEY[cat]][e.key];
				if (!t || !(t.desc || t.shortDesc)) throw new Error(`no text for ${cat}/${e.key}`);
				base.desc = t.desc || t.shortDesc;
			}
			return base;
		});
		categories[cat] = {capacity: ids.capacity, live: objs.size, entries};
	}
	const aliases = {};
	for (const s of sd.aliases) aliases[s.id] = Dex.toID(s.baseSpecies);
	for (const [a, base] of Object.entries(aliases)) {
		if (!categories.species.entries.some(e => e.key === base)) throw new Error(`alias ${a}: base ${base} missing`);
	}
	categories.species.aliases = aliases;
	for (const [cat, key] of [['regulation', FORMAT_ID], ['mechanic', 'mega']]) {
		const ids = assignIds({keys: [key], previous: prevCat(cat), block: 8});
		categories[cat] = {capacity: ids.capacity, live: 1, entries: ids.entries};
	}
	const dict = {
		kind: 'vespasian-dictionary', dictionary_version: 1, layout_version: LAYOUT_VERSION,
		showdown_commit: SHOWDOWN_COMMIT, format: FORMAT_ID, mod: 'champions',
		reserved: RESERVED, properties: PROPERTIES, categories,
	};
	if (previous) {
		if (previous.layout_version !== LAYOUT_VERSION) throw new Error('layout_version changed: not a plain upgrade');
		const content = d => JSON.stringify(sorted({...d, dictionary_version: 0, showdown_commit: null}));
		// another Showdown commit with the same content: the file stays as it is, commit included, because its checksum is
		// in every model file and in the description vectors
		if (content(dict) === content(previous)) return previous;
		dict.dictionary_version = previous.dictionary_version + 1;
	}
	return dict;
}

function sorted(v) {
	if (Array.isArray(v)) return v.map(sorted);
	if (v && typeof v === 'object') return Object.fromEntries(Object.keys(v).sort().map(k => [k, sorted(v[k])]));
	return v;
}

/** Same content, same bytes: sorted object keys, no whitespace, one trailing newline. */
const serialize = dict => `${JSON.stringify(sorted(dict))}\n`;

function main(argv) {
	const args = {previous: null, out: path.resolve(__dirname, '../../data')};
	for (let i = 0; i < argv.length; i++) {
		if (argv[i] === '--previous') args.previous = JSON.parse(fs.readFileSync(argv[++i], 'utf8'));
		else if (argv[i] === '--out') args.out = path.resolve(argv[++i]);
		else throw new Error(`unknown argument ${argv[i]}`);
	}
	const dict = build({previous: args.previous});
	const body = serialize(dict);
	fs.mkdirSync(args.out, {recursive: true});
	fs.writeFileSync(path.join(args.out, 'dictionary.json'), body);
	const hex = crypto.createHash('sha256').update(body).digest('hex');
	fs.writeFileSync(path.join(args.out, 'dictionary.json.sha256'), `${hex}  dictionary.json\n`);
	const sizes = Object.entries(dict.categories).map(([c, v]) => `${c} ${v.live}/${v.capacity}`).join(', ');
	process.stdout.write(`dictionary v${dict.dictionary_version}: ${sizes}; sha256 ${hex}\n`);
}

module.exports = {assignIds, build, serialize, PROPERTIES, LAYOUT_VERSION};

if (require.main === module) main(process.argv.slice(2));
