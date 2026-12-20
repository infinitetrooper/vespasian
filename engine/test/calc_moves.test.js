'use strict';
// U8: the lists the move ports keep by hand in calc/core/src/handlers/moves.rs, checked against the pinned
// Showdown data (Champions mod), so a list that misses an entry fails here rather than giving a wrong value:
//   MEGA_RULE_B       the Mega Stones whose onTakeItem compares the base species' name with the megaStone map's
//                     keys and values (every other stone compares its base species' base species with the keys)
//   BOOST_REACTORS    abilities and items with a handler that reacts to a stat change (King's Shield's -1 Attack)
//   STATUS_REACTORS   ... to a status being set (Baneful Bunker's poison)
//   DAMAGE_REACTORS   ... to damage (Spiky Shield's 1/8)
// A reactor present on the field makes the protection's effect 'not computed'; a list may hold more than
// Showdown's (that only costs 'not computed' share) but never fewer.

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const {Dex} = require('pokemon-showdown');

const ROOT = path.resolve(__dirname, '..', '..');
const SRC = fs.readFileSync(path.join(ROOT, 'calc/core/src/handlers/moves.rs'), 'utf8');
const DEX = Dex.mod('champions');
const inData = x => x && x.exists && !x.isNonstandard;

function rustList(name) {
	const m = new RegExp(`pub static ${name}: &\\[&str\\] = &\\[([^\\]]*)\\]`).exec(SRC);
	assert.ok(m, `${name} is in moves.rs`);
	return [...m[1].matchAll(/"([a-z0-9]+)"/g)].map(x => x[1]).sort();
}

function holders(re) {
	const out = [];
	for (const table of ['abilities', 'items']) {
		for (const x of DEX[table].all()) {
			if (!inData(x)) continue;
			if (Object.keys(x).some(h => re.test(h) && typeof x[h] === 'function')) out.push(x.id);
		}
	}
	return [...new Set(out)].sort();
}

test('U8 the Mega Stones that compare names (rule B) are exactly those in the pinned data', () => {
	const want = DEX.items.all().filter(i => inData(i) && i.megaStone && typeof i.onTakeItem === 'function' &&
		/Object\.values\(item\.megaStone\)/.test(i.onTakeItem.toString())).map(i => i.id).sort();
	assert.ok(want.length > 0);
	assert.deepEqual(rustList('MEGA_RULE_B'), want);
	// every other Mega Stone uses rule A, `!item.megaStone?.[source.baseSpecies.baseSpecies]`
	for (const i of DEX.items.all().filter(x => inData(x) && x.megaStone && !want.includes(x.id))) {
		assert.match(i.onTakeItem.toString(), /item\.megaStone\?\.\[source\.baseSpecies\.baseSpecies\]/, i.id);
	}
	// and only Mega Stones have a TakeItem handler among items (Knock Off and Fling ask nothing else)
	const others = DEX.items.all().filter(x => inData(x) && !x.megaStone && typeof x.onTakeItem === 'function').map(x => x.id);
	assert.deepEqual(others, []);
});

test('U8 the reactor lists hold every ability and item that reacts to a protection\'s effect', () => {
	const cases = [
		['BOOST_REACTORS', /^on(Any|Ally|Foe|Source)?(ChangeBoost|TryBoost|AfterEachBoost|AfterBoost)$/],
		['STATUS_REACTORS', /^on(Any|Ally|Foe|Source)?(SetStatus|AfterSetStatus|Immunity)$/],
		['DAMAGE_REACTORS', /^on(Any|Ally|Foe|Source)?Damage$/],
	];
	for (const [name, re] of cases) {
		const have = new Set(rustList(name));
		const missing = holders(re).filter(id => !have.has(id));
		assert.deepEqual(missing, [], `${name} misses Showdown's reactors`);
	}
});

test('U8 the hand-written lists name only abilities and items that exist', () => {
	for (const name of ['BOOST_REACTORS', 'STATUS_REACTORS', 'DAMAGE_REACTORS']) {
		for (const id of rustList(name)) assert.ok(inData(DEX.abilities.get(id)) || inData(DEX.items.get(id)), `${name}: ${id}`);
	}
});
