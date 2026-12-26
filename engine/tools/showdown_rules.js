'use strict';
// Does another Showdown commit play Regulation M-D by the same rules? The digest of everything the format reads from the
// installed Showdown's data: every species, move, item, ability, type, nature and condition the Champions data allows, with
// their handlers' code, every learnset, the mod's scripts and the format's rule table.
//
//   node engine/tools/showdown_rules.js            prints {commit, digest, parts: {name: {n, sha256}}} of the installed one
//   node engine/tools/showdown_rules.js --record   and writes the commit and its digest to data/showdown-rules.json
//
// data/showdown-rules.json maps a commit to its digest. Commits with the pinned one's digest count as the same Showdown
// (engine/src/config.js sameRules, vespasian/config.py same_rules): a model file, a team pack or the archetype teams made
// on one of them are accepted. The digest covers data/, not the simulator's own code (sim/*.ts). So before a commit is
// recorded, compare the two on real games as well: docs/setup.md, "Updating Showdown".
//
// Left out on purpose, because Reg M-D reads none of it: entries the Champions data marks as not available (isNonstandard),
// the other formats' tiers, activePerSide (a field derived from the game type, added 2026-12) and sprite numbers.

const crypto = require('node:crypto');
const fs = require('node:fs');
const path = require('node:path');
const {Dex} = require('pokemon-showdown');
const {FORMAT_ID, SHOWDOWN_COMMIT} = require('../src/config');
const {installedShowdownCommit} = require('../src/format');

const FILE = path.join(__dirname, '../../data/showdown-rules.json');
const LEFT_OUT = new Set(['natDexTier', 'activePerSide', 'spritenum']);

/** One text for any value of the data: sorted keys, code as its source. */
function text(v) {
	return JSON.stringify(v, (k, x) => {
		if (LEFT_OUT.has(k)) return undefined;
		if (typeof x === 'function') return `code:${x}`;
		if (x instanceof Map) return ['map', ...x];
		if (x instanceof Set) return ['set', ...x];
		if (x && typeof x === 'object' && !Array.isArray(x)) return Object.fromEntries(Object.keys(x).sort().map(key => [key, x[key]]));
		return x;
	});
}

function parts() {
	const format = Dex.formats.get(FORMAT_ID, true);
	const dex = Dex.forFormat(format);
	const rules = Dex.formats.getRuleTable(format);
	const out = {};
	const put = (name, rows) => { out[name] = new Map(rows.map(([k, v]) => [k, text(v)])); };
	for (const kind of ['species', 'moves', 'items', 'abilities', 'types', 'natures']) {
		put(kind, dex[kind].all().filter(x => x.exists && !x.isNonstandard).map(x => [x.id, {...x}]));
	}
	put('learnsets', [...out.species.keys()].map(id => [id, dex.species.getLearnsetData(id).learnset || null]));
	put('conditions', Object.keys(dex.data.Conditions).map(id => [id, {...dex.conditions.getByID(id)}]));
	put('scripts', [['scripts', dex.data.Scripts]]);
	put('format', Object.entries(format).filter(([k]) => k !== 'ruleTable' && !LEFT_OUT.has(k)));
	put('rule table', [...[...rules].map(([k, v]) => [`rule ${k}`, v]), ...Object.keys(rules).map(k => [`limit ${k}`, rules[k]])]);
	put('rules', [...rules.keys()].filter(k => Dex.formats.get(k).exists).map(k => [k, {...Dex.formats.get(k)}]));
	return out;
}

function digest(p = parts()) {
	const sha = s => crypto.createHash('sha256').update(s).digest('hex');
	const sums = Object.fromEntries(Object.entries(p).map(([k, rows]) =>
		[k, {n: rows.size, sha256: sha([...rows].map(([id, t]) => `${id}\0${t}\n`).sort().join(''))}]));
	return {commit: installedShowdownCommit(), digest: sha(JSON.stringify(sums)), parts: sums};
}

module.exports = {parts, digest, FILE};

if (require.main === module) {
	const d = digest();
	process.stdout.write(`${JSON.stringify(d, null, 1)}\n`);
	if (process.argv[2] === '--record') {
		if (d.commit !== SHOWDOWN_COMMIT) throw new Error(`the installed Showdown ${d.commit} is not the pin ${SHOWDOWN_COMMIT}`);
		const known = fs.existsSync(FILE) ? JSON.parse(fs.readFileSync(FILE, 'utf8')) : {};
		fs.writeFileSync(FILE, `${JSON.stringify({...known, [d.commit]: d.digest}, null, 1)}\n`);
	}
}
