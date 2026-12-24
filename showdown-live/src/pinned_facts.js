'use strict';
// node showdown-live/src/pinned_facts.js
// Prints the pinned Showdown's facts as one JSON line, for the version guard (8.12):
//   {"version", "commit", "formats": {id: {"name", "rules": [...], "bans"?, "unbans"?, "restricted"?}}}
// It connects to nothing.

const {Dex} = require('pokemon-showdown');
const {SHOWDOWN_COMMIT} = require('../../engine/src/config');

const formats = {};
for (const id of ['gen9championsvgc2026regmd', 'gen9championsvgc2026regmdbo3']) {
	const f = Dex.formats.get(id);
	formats[id] = {name: f.name, rules: [...(f.ruleset || [])]};
	for (const [k, v] of [['bans', f.banlist], ['unbans', f.unbanlist], ['restricted', f.restricted]]) if (v && v.length) formats[id][k] = [...v];
}
process.stdout.write(JSON.stringify({version: require('pokemon-showdown/package.json').version, commit: SHOWDOWN_COMMIT, formats}) + '\n');
