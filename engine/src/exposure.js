'use strict';
// The training-exposure table (check 4.27 [C24]): how often each dictionary entry (species, move, item, ability)
// appears in the formal 100,000 generated teams, for the test page. Written by engine/tools/exposure_build.js;
// this module builds the table from counts and loads it (the checksum is checked on every load).
//
//   build({teams, exposure, dictionary, seed, source}) -> table
//       exposure = {species|moves|items|abilities: {<Showdown id>: count}} (the counts of
//       engine/src/harness/teamgen.js batch, summed over shards); every id must resolve to a dictionary key
//       (cosmetic forms through the dictionary's aliases), else build throws
//   load(file = data/exposure-table.json) -> table   refuses a missing or mismatched checksum
//   write(table, file) -> {file, sha256}               writes the file and its .sha256 ("<hex>  <name>")
//
// Table: {kind: 'vespasian-exposure', version, teams, team_slots (= 6 x teams), rare_below (1 / 10,000),
//   dictionary_sha256, seed, source, categories: {species|moves|items|abilities: {<dictionary key>:
//   {count, share, never, rare}}}}. share = count / team_slots, for every category (a move's share is the share of
//   team slots that carry it); never = count 0; rare = 0 < share < rare_below. Retired dictionary entries are left
//   out. Species that exist only in battle (Mega forms and other battle-only forms) also carry battle_only: true:
//   a team sheet never names them, so they always read never here (decisions.md, "Phase 4 exposure table").

const crypto = require('node:crypto');
const fs = require('node:fs');
const path = require('node:path');

const ROOT = path.resolve(__dirname, '..', '..');
const TABLE_FILE = path.join(ROOT, 'data', 'exposure-table.json');
const DICTIONARY_FILE = path.join(ROOT, 'data', 'dictionary.json');
const VERSION = 1;
const RARE_BELOW = 1 / 10000;
const CATEGORIES = ['species', 'moves', 'items', 'abilities'];

const sha256 = buf => crypto.createHash('sha256').update(buf).digest('hex');

function build({teams, exposure, dictionary = null, seed = null, source = null}) {
	if (!Number.isInteger(teams) || teams < 1) throw new Error(`exposure: bad team count ${teams}`);
	const raw = dictionary ? null : fs.readFileSync(DICTIONARY_FILE);
	const dict = dictionary || JSON.parse(raw);
	const slots = 6 * teams;
	const out = {kind: 'vespasian-exposure', version: VERSION, teams, team_slots: slots, rare_below: RARE_BELOW,
		dictionary_sha256: raw ? sha256(raw) : null, seed, source, categories: {}};
	for (const cat of CATEGORIES) {
		const c = dict.categories[cat];
		const live = c.entries.filter(e => !e.retired);
		const keys = new Set(live.map(e => e.key));
		const aliases = c.aliases || {};
		const counts = Object.fromEntries(live.map(e => [e.key, 0]));
		for (const [id, n] of Object.entries((exposure && exposure[cat]) || {})) {
			const key = keys.has(id) ? id : aliases[id];
			if (!key || !keys.has(key)) throw new Error(`exposure: ${cat} '${id}' (${n} slots) is not a dictionary entry`);
			counts[key] += n;
		}
		const rows = {};
		for (const e of live.slice().sort((a, b) => (a.key < b.key ? -1 : a.key > b.key ? 1 : 0))) {
			const count = counts[e.key];
			const share = count / slots;
			rows[e.key] = {count, share, never: count === 0, rare: count > 0 && share < RARE_BELOW};
			if (cat === 'species' && (e.battleOnly || e.isMega)) rows[e.key].battle_only = true;
		}
		out.categories[cat] = rows;
	}
	return out;
}

function write(table, file = TABLE_FILE) {
	const text = JSON.stringify(table, null, 1) + '\n';
	fs.writeFileSync(file, text);
	const hex = sha256(Buffer.from(text));
	fs.writeFileSync(`${file}.sha256`, `${hex}  ${path.basename(file)}\n`);
	return {file, sha256: hex};
}

function load(file = TABLE_FILE) {
	const raw = fs.readFileSync(file);
	let line;
	try {
		line = fs.readFileSync(`${file}.sha256`, 'utf8').trim();
	} catch (e) {
		throw new Error(`exposure: no checksum file for ${path.basename(file)}`);
	}
	if (line !== `${sha256(raw)}  ${path.basename(file)}`) throw new Error(`exposure: checksum mismatch for ${path.basename(file)}`);
	const t = JSON.parse(raw);
	if (t.kind !== 'vespasian-exposure') throw new Error(`exposure: ${path.basename(file)} is not an exposure table`);
	return t;
}

/** Summary for reports: never / rare counts per category. */
function summary(table) {
	const s = {};
	for (const cat of CATEGORIES) {
		const rows = Object.values(table.categories[cat]);
		s[cat] = {entries: rows.length, never: rows.filter(r => r.never).length, rare: rows.filter(r => r.rare).length,
			never_on_sheets: rows.filter(r => r.never && !r.battle_only).length};
	}
	return s;
}

module.exports = {build, write, load, summary, TABLE_FILE, RARE_BELOW, CATEGORIES, VERSION};
