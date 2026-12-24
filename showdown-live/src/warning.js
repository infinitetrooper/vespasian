'use strict';
// The off-pool / rarely-seen warning (check 8.3b [C24]): at team preview the bot posts one chat line naming what in
// the human's team lies outside its training. Read from the training-exposure table (4.27) and the frozen species
// pool; nothing is guessed.
//
//   WARNING_PREFIX = 'Outside my training or rarely seen in it: '   (the same text as showdown_live/chat.py)
//   warningEntries(team, {table, pool}) -> [display name, ...]   species outside the pool, then any species, item,
//       ability or move the table marks never or rare; team order, each once
//   warningLine(team, opts) -> WARNING_PREFIX + entries.join(', ') | null

const {Teams, Dex} = require('pokemon-showdown');
const exposure = require('../../engine/src/exposure');
const teamgen = require('../../engine/src/teamgen');

const WARNING_PREFIX = 'Outside my training or rarely seen in it: ';
const toID = s => String(s || '').toLowerCase().replace(/[^a-z0-9]+/g, '');

let DEX = null;
let POOL = null;
let TABLE = null;

function defaults() {
	if (!DEX) DEX = Dex.mod('champions');
	if (!POOL) POOL = new Set(teamgen.context(null).list.map(toID));
	if (!TABLE) TABLE = exposure.load();
}

function setsOf(team) {
	return typeof team === 'string' ? Teams.unpack(team) : team;
}

function warningEntries(team, {table = null, pool = null} = {}) {
	defaults();
	table = table || TABLE;
	pool = pool || POOL;
	const out = [];
	const add = name => { if (!out.includes(name)) out.push(name); };
	const look = (cat, name) => {
		const e = table.categories[cat][toID(name)] || table.categories[cat][name];
		return !!e && (e.never || e.rare);
	};
	for (const s of setsOf(team) || []) {
		// a set that names no real species gives no entry (a garbage team gets no line, never a made-up name)
		if (!s || !s.species || !DEX.species.get(s.species).exists) continue;
		if (!pool.has(toID(s.species)) || look('species', s.species)) add(DEX.species.get(s.species).name);
		if (s.item && look('items', s.item)) add(DEX.items.get(s.item).name);
		if (look('abilities', s.ability)) add(DEX.abilities.get(s.ability).name);
		for (const m of s.moves || []) if (look('moves', m)) add(DEX.moves.get(m).name);
	}
	return out;
}

function warningLine(team, opts = {}) {
	const entries = warningEntries(team, opts);
	return entries.length ? WARNING_PREFIX + entries.join(', ') : null;
}

module.exports = {WARNING_PREFIX, warningEntries, warningLine};
