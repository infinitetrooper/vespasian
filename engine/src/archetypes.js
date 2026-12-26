'use strict';
// Phase 4.17: the archetype teams file. Loader, team key, label normalisation, checks.
// Spreads in the file are placeholders; they are re-drawn at use [C15].

const fs = require('node:fs');
const path = require('node:path');
const zlib = require('node:zlib');
const crypto = require('node:crypto');
const {Dex, TeamValidator, toID} = require('pokemon-showdown');
const {FORMAT_ID, sameRules} = require('./config');
const {validateTeam} = require('./teams');

const DATA = path.join(__dirname, '..', '..', 'data');
const TEAMS_FILE = path.join(DATA, 'archetype-teams.json');
const STATS_TABLE = path.join(DATA, 'stats-table.json.gz');
// Hardy with 0 Stat Points: always legal (the validator refuses Serious with 0 Stat Points).
const PLACEHOLDER = Object.freeze({nature: 'Hardy', evs: Object.freeze({hp: 0, atk: 0, def: 0, spa: 0, spd: 0, spe: 0})});

let poolCache = null;
/** The 100 pool species names, in usage-rank order (data/stats-table.json.gz). */
function poolNames() {
	if (!poolCache) poolCache = JSON.parse(zlib.gunzipSync(fs.readFileSync(STATS_TABLE))).pool;
	return poolCache.slice();
}

/** Lower case, letters and digits only. */
function normalizeLabel(label) {
	return String(label).toLowerCase().replace(/[^a-z0-9]/g, '');
}

/** Sorted list of the six (species, item, ability, sorted moves) tuples, by ID. Spreads, order, level etc. ignored. */
function teamKey(sets) {
	return sets.map(s => [toID(s.species), toID(s.item), toID(s.ability), s.moves.map(toID).sort().join(',')].join('/')).sort().join('|');
}

function sha256(buf) {
	return crypto.createHash('sha256').update(buf).digest('hex');
}

function sortKeys(v) {
	if (Array.isArray(v)) return v.map(sortKeys);
	if (v && typeof v === 'object') return Object.fromEntries(Object.keys(v).sort().map(k => [k, sortKeys(v[k])]));
	return v;
}

/** Every problem with a teams file object (empty list when fine). Re-runs the validator on every team. */
function checkObject(f) {
	const problems = [];
	if (f.format !== FORMAT_ID) problems.push(`format is ${f.format}, expected ${FORMAT_ID}`);
	if (!sameRules(f.showdown_commit)) problems.push('showdown_commit is of a Showdown with other rules');
	if (!Array.isArray(f.teams) || f.teams.length !== 100) problems.push(`needs exactly 100 teams, has ${f.teams && f.teams.length}`);
	const pool = new Set(poolNames());
	const v = TeamValidator.get(FORMAT_ID);
	const labels = new Set();
	const keys = new Map();
	for (const [i, t] of (f.teams || []).entries()) {
		if (t.index !== i) problems.push(`team at position ${i} has index ${t.index}`);
		if (typeof t.archetype !== 'string' || !t.archetype.trim()) problems.push(`team ${i}: empty archetype label`);
		else if (labels.has(normalizeLabel(t.archetype))) problems.push(`team ${i}: label repeats after normalisation`);
		else labels.add(normalizeLabel(t.archetype));
		if (!Array.isArray(t.sets) || t.sets.length !== 6) { problems.push(`team ${i}: needs 6 sets`); continue; }
		for (const s of t.sets) {
			if (!pool.has(s.species)) problems.push(`team ${i}: ${s.species} is not a pool species`);
			if (/-Mega/.test(s.species)) problems.push(`team ${i}: Mega written as species ${s.species}`);
			if (s.nature !== PLACEHOLDER.nature || JSON.stringify(s.evs) !== JSON.stringify(PLACEHOLDER.evs)) problems.push(`team ${i}: ${s.species} lacks the placeholder spread`);
		}
		const r = validateTeam(t.sets.map(s => ({...s, level: 50})), v);
		if (!r.ok) problems.push(`team ${i}: validator: ${r.problems.join('; ')}`);
		const k = teamKey(t.sets);
		if (keys.has(k)) problems.push(`team ${i} has the same team key as team ${keys.get(k)}`);
		else keys.set(k, i);
	}
	const r = f.rewrites || {};
	for (const k of ['validator', 'pool', 'duplicate', 'parse', 'total']) {
		if (!Number.isInteger(r[k]) || r[k] < 0) problems.push(`rewrites.${k} is not an integer >= 0`);
	}
	if (r.validator + r.pool + r.duplicate + r.parse !== r.total) problems.push('rewrite counts do not add up to the total');
	return problems;
}

/** Every problem with a teams file on disk, including a checksum mismatch. */
function check(file = TEAMS_FILE) {
	try {
		return checkObject(load(file));
	} catch (e) {
		return [e.message];
	}
}

/** Reads the file and refuses a checksum mismatch. `skipChecks` is accepted for symmetry with writeWithChecksum. */
function load(file = TEAMS_FILE, {skipChecks = false} = {}) {
	void skipChecks;
	const raw = fs.readFileSync(file);
	const line = fs.readFileSync(`${file}.sha256`, 'utf8').trim();
	const want = `${sha256(raw)}  ${path.basename(file)}`;
	if (line !== want) throw new Error(`checksum mismatch for ${path.basename(file)}`);
	return JSON.parse(raw.toString('utf8'));
}

/** Writes sorted-key JSON plus its `shasum -a 256` line; runs the full checks first unless skipChecks. */
function writeWithChecksum(file, obj, {skipChecks = false} = {}) {
	if (!skipChecks) {
		const problems = checkObject(obj);
		if (problems.length) throw new Error(`archetype file refused:\n${problems.slice(0, 20).join('\n')}`);
	}
	const text = `${JSON.stringify(sortKeys(obj), null, 1)}\n`;
	fs.writeFileSync(file, text);
	fs.writeFileSync(`${file}.sha256`, `${sha256(Buffer.from(text))}  ${path.basename(file)}\n`);
}

module.exports = {TEAMS_FILE, STATS_TABLE, PLACEHOLDER, poolNames, normalizeLabel, teamKey, load, check, checkObject, writeWithChecksum, sha256};
