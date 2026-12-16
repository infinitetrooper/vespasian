'use strict';
// Phase 4 team generator: spreads [C15, C17] (docs/verification/phase-4.md, "Code layout", reading 2 and 4).
//
// Every Pokémon of a generated team, from either part, gets its spread (Stat Points and nature) here:
//   - with probability UNUSUAL_SHARE (0.1) an unusual spread [C17]: all 66 Stat Points spread at random, one at a
//     time, over HP, Defense, Sp. Def, Speed and the attacking stat its moves use (each stat at most 32), with a
//     nature drawn from those that do not lower that attacking stat;
//   - otherwise a spread drawn from its row of the pinned stats table, in proportion to the blended usage weight.
//     The row is the Mega form's row when the Pokémon holds the Mega Stone of its own species and the table has
//     that row; otherwise its pool entry's row (decisions.md, "Phase 4 Mega holder's spread row").
//
//   table()                         the stats table (data/stats-table.json.gz), loaded once
//   poolEntry(name)                 the pool entry a species belongs to (Phase 3's mapping, engine/src/calc/teams3.js)
//   rowFor(set)                     the stats-table row the set's usage spread comes from
//   usageSpreads(row)               {list: [{text, nature, evs, cum}], total}; texts sorted, weights > 0 only
//   drawUsage(row, rng)             one listed spread of the row, by weight (null if the row has none)
//   attackingStat(moves, rng)       'atk' | 'spa': the stat most of its damaging moves use (Body Press and Foul Play
//                                   not counted); a tie or no damaging move is a coin flip from rng
//   unusual(set, rng)               {nature, evs, attack}: an unusual spread [C17]
//   spreadText(nature, evs)         'Nature:hp/atk/def/spa/spd/spe', the stats table's form
//   isListedSpread(row, text)       the text is a spread of that row with weight > 0
//   checkUnusual(set, attack)       problems with an unusual spread ([] when it is one): 66 points, <= 32 each,
//                                   none in the other attacking stat, nature does not lower `attack`

const {Dex} = require('pokemon-showdown');
const {loadTable, parseSpread} = require('../spreads');
const {poolEntry: poolEntry3} = require('../calc/teams3');

const DEX = Dex.mod('champions');
const STATS = ['hp', 'atk', 'def', 'spa', 'spd', 'spe'];
const UNUSUAL_SHARE = 0.1; // [C17]
const UNUSUAL_POINTS = 66; // [C17]
const MAX_POINTS = 32; // Champions: at most 32 Stat Points in one stat

let tableCache = null;
function table() {
	if (!tableCache) tableCache = loadTable();
	return tableCache;
}

function poolEntry(name) {
	return poolEntry3(name, table());
}

/** The stats-table row a set's usage spread is drawn from (reading 2). */
function rowFor(set) {
	const t = table();
	const item = DEX.items.get(set.item);
	const sp = DEX.species.get(set.species);
	if (item.exists && item.megaStone && typeof item.megaStone === 'object' && sp.exists) {
		const mega = item.megaStone[sp.name];
		if (mega && t.entries[mega]) return mega;
	}
	return poolEntry(set.species);
}

const usageCache = new Map();
function usageSpreads(row) {
	let u = usageCache.get(row);
	if (u) return u;
	const e = table().entries[row];
	const list = [];
	let total = 0;
	for (const [text, w] of Object.entries((e && e.spreads) || {}).sort((a, b) => (a[0] < b[0] ? -1 : a[0] > b[0] ? 1 : 0))) {
		const s = parseSpread(text);
		if (!s || !(w > 0)) continue;
		total += w;
		list.push({text, nature: s.nature, evs: s.evs, cum: total});
	}
	u = {list, total};
	usageCache.set(row, u);
	return u;
}

function drawUsage(row, rng) {
	const {list, total} = usageSpreads(row);
	if (!list.length) return null;
	const x = rng.float() * total;
	let lo = 0, hi = list.length - 1;
	while (lo < hi) {
		const mid = (lo + hi) >> 1;
		if (list[mid].cum > x) hi = mid;
		else lo = mid + 1;
	}
	const d = list[lo];
	return {text: d.text, nature: d.nature, evs: {...d.evs}};
}

/** Counts of damaging moves by category, Body Press and Foul Play (and any stat-override move) not counted. */
function moveCategories(moves) {
	let phys = 0, spec = 0;
	for (const m of moves) {
		const mv = DEX.moves.get(m);
		if (!mv.exists || mv.category === 'Status') continue;
		if (mv.overrideOffensiveStat || mv.overrideOffensivePokemon) continue;
		if (mv.category === 'Physical') phys++;
		else spec++;
	}
	return {phys, spec};
}

function attackingStat(moves, rng) {
	const {phys, spec} = moveCategories(moves);
	if (phys > spec) return 'atk';
	if (spec > phys) return 'spa';
	return rng.int(2) ? 'spa' : 'atk';
}

const NATURES = DEX.natures.all().map(n => ({name: n.name, minus: n.minus || null})).sort((a, b) => (a.name < b.name ? -1 : 1));

function unusual(set, rng) {
	const attack = attackingStat(set.moves, rng);
	const allowed = ['hp', 'def', 'spd', 'spe', attack];
	const evs = {hp: 0, atk: 0, def: 0, spa: 0, spd: 0, spe: 0};
	for (let left = UNUSUAL_POINTS; left > 0; left--) {
		const open = allowed.filter(s => evs[s] < MAX_POINTS);
		evs[open[rng.int(open.length)]]++;
	}
	const natures = NATURES.filter(n => n.minus !== attack);
	return {nature: natures[rng.int(natures.length)].name, evs, attack};
}

function spreadText(nature, evs) {
	return `${nature}:${STATS.map(s => (evs && evs[s]) || 0).join('/')}`;
}

function isListedSpread(row, text) {
	const e = table().entries[row];
	const w = e && e.spreads ? e.spreads[text] : undefined;
	return typeof w === 'number' && w > 0;
}

function checkUnusual(set, attack) {
	const problems = [];
	if (attack !== 'atk' && attack !== 'spa') problems.push(`attacking stat ${attack}`);
	const e = set.evs || {};
	const total = STATS.reduce((a, s) => a + (e[s] || 0), 0);
	if (total !== UNUSUAL_POINTS) problems.push(`${total} Stat Points, not ${UNUSUAL_POINTS}`);
	for (const s of STATS) if ((e[s] || 0) > MAX_POINTS) problems.push(`${e[s]} points in ${s}`);
	const other = attack === 'atk' ? 'spa' : 'atk';
	if (e[other]) problems.push(`${e[other]} points in ${other}, which its moves do not use`);
	const nat = DEX.natures.get(set.nature);
	if (!nat.exists) problems.push(`unknown nature ${set.nature}`);
	else if (nat.minus === attack) problems.push(`${nat.name} lowers ${attack}`);
	const {phys, spec} = moveCategories(set.moves || []);
	if (phys > spec && attack !== 'atk') problems.push(`moves are mostly physical but the attacking stat is ${attack}`);
	if (spec > phys && attack !== 'spa') problems.push(`moves are mostly special but the attacking stat is ${attack}`);
	return problems;
}

module.exports = {
	table, poolEntry, rowFor, usageSpreads, drawUsage, attackingStat, unusual, spreadText, isListedSpread,
	checkUnusual, moveCategories, STATS, UNUSUAL_SHARE, UNUSUAL_POINTS, MAX_POINTS,
};
