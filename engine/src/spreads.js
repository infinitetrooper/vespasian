'use strict';
// The max-damage bot's production spread provider (docs/verification/phase-1.md, "Max-damage bot:
// tie-breaks and readings", point 6). It reads the compact stats table (data/stats-table.json.gz,
// written by vespasian/pool/table.py) and answers, for a species name, that row's most common spread:
// the spread with the highest blended usage weight; equal weights go to the spread text that sorts
// first. A name with no row (or a row without spreads) gets null, so the bot asks again with the base
// species and then falls back to its fixed default (Serious, 0 Stat Points), which it counts.
//
//   spreads(species) -> {nature, evs: {hp, atk, def, spa, spd, spe}} | null   (table loaded on first use)
//   makeSpreads(table) -> spreads function over an already-loaded table
//   loadTable(path = data/stats-table.json.gz) -> table
//   parseSpread('Adamant:2/32/0/0/0/32') -> {nature: 'Adamant', evs: {hp: 2, atk: 32, ...}}
//
// games.js loads it with --spreadsModule engine/src/spreads.js (the module exports `spreads`).
// The evs object holds Champions Stat Points, as Smogon's stats write them.

const fs = require('fs');
const path = require('path');
const zlib = require('zlib');

const TABLE = path.resolve(__dirname, '../../data/stats-table.json.gz');
const STATS = ['hp', 'atk', 'def', 'spa', 'spd', 'spe'];

function loadTable(file = TABLE) {
	return JSON.parse(zlib.gunzipSync(fs.readFileSync(file)).toString('utf8'));
}

function parseSpread(text) {
	const m = /^([A-Za-z]+):(\d+)\/(\d+)\/(\d+)\/(\d+)\/(\d+)\/(\d+)$/.exec(text);
	if (!m) return null;
	const evs = {};
	STATS.forEach((s, i) => { evs[s] = Number(m[i + 2]); });
	return {nature: m[1], evs};
}

/** Most common readable spread of each row, computed once. */
function mostCommon(table) {
	const out = new Map();
	for (const [row, cats] of Object.entries(table.entries || {})) {
		let best = null;
		let bestW = -Infinity;
		for (const [text, w] of Object.entries(cats.spreads || {})) {
			if (!parseSpread(text)) continue;
			if (w > bestW || (w === bestW && text < best)) { best = text; bestW = w; }
		}
		if (best !== null) out.set(row, best);
	}
	return out;
}

function makeSpreads(table) {
	const best = mostCommon(table);
	return species => {
		const text = best.get(species);
		return text ? parseSpread(text) : null;
	};
}

let lazy = null;
function spreads(species) {
	if (!lazy) lazy = makeSpreads(loadTable());
	return lazy(species);
}

module.exports = {spreads, makeSpreads, loadTable, parseSpread, TABLE};
