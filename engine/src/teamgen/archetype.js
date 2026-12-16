'use strict';
// Phase 4 team generator: the archetype part [C15] (docs/verification/phase-4.md, "Code layout", reading 3).
//
// The 100 archetype teams of data/archetype-teams.json (check 4.17), read through engine/src/archetypes.js, which
// refuses the file if its checksum does not match. A team is used with exactly the species, item, ability and
// moves written in the file; only its spreads are drawn again at each use (spreads.js).
//
//   teams()            the file's 100 teams (loaded and checksum-checked once)
//   fits(list)         indices of the teams made entirely of listed pool entries (all 100 for the frozen pool)
//   setsOf(index)      deep copies of that team's six sets, as written (placeholder spreads)

const archetypes = require('../archetypes');
const {poolEntry} = require('./spreads');

let fileCache = null;
function teams() {
	if (!fileCache) {
		const f = archetypes.load();
		if (!Array.isArray(f.teams) || f.teams.length !== 100) throw new Error('archetype file must hold exactly 100 teams');
		fileCache = f.teams;
	}
	return fileCache;
}

const fitCache = new Map();
function fits(list) {
	const key = list.join('\n');
	let f = fitCache.get(key);
	if (f) return f;
	const listed = new Set(list);
	f = [];
	teams().forEach((t, i) => {
		if (t.sets.every(s => listed.has(poolEntry(s.species)))) f.push(i);
	});
	fitCache.set(key, f);
	return f;
}

function setsOf(index) {
	return JSON.parse(JSON.stringify(teams()[index].sets));
}

module.exports = {teams, fits, setsOf};
