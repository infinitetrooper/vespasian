'use strict';
// MD V2's teams: drawn from a frozen team pack (docs/v2-plan.md 1.3 to 1.5, 2.2 and 2.4; written by
// vespasian/teambuilder/pack.py). The pack holds only checked teams, in three sections: top (the builder's teams),
// mutant (one change to a top team) and legal (random legal teams). A team is a pure function of its 32-bit seed:
// bit 31 clear (every training seed) draws from the pack's train split, bit 31 set (every schedule seed) from its
// held-out split, so gates, yardsticks and ratings are always on teams that were never trained on.
//
//   loadSource('pack:<path>', {mix, spreads, buckets} = {}) -> source        cached
//       paths are taken from the project folder. mix {top, mutant, legal} and spreads {own, species, unusual} are
//       shares that sum to 1 (left out: MIX and SPREADS); buckets is the odds file made from this very pack (left out:
//       buckets.json.gz beside it). Both files must be the ones their .sha256 files name.
//   sourceFrom(spec, settingsFile = null) -> source      the same with the shares, the odds and the sha256 values of a
//       model settings file (models/<name>.json)
//   source: {pool: [every form's name], table, info: what it was made from, pick(rng, split), speciesSpread(row, rng)}
//   teamFromPack(seed, source) -> {team, source: 'top' | 'mutant' | 'legal', seed, packId, split, tier,
//       mons: [{species, pool, row, spread: 'own' | 'species' | 'unusual', spreadText, attack, itemFrom: null}],
//       draws: {teams, spreadRedraws, teamRedraws, reasons}}
//   addTeams(source, folders)       the teams that were added to the run too (added.js); an empty list takes them away
//   metaOf(team) -> {section, split, tier, packId}
//
// The draw, whose order is part of the contract (another order would give every seed another team):
//   rng = new Rng(seed); one float picks the section by its share (the held-out split has no mutants: their share goes
//   to top); one float picks the team by weight (where teams were added, which is top of the train split: one float before
//   it picks the pack, each as often as it has teams); then for each Pokemon in sheet order one float picks the kind of its
//   spread and one u32 seeds a generator of its own:
//     own      the spread the pack's team has. A random legal team has no habit to keep, and its spreads are in no row of
//              the odds: there this share draws a species spread too, so the odds stay the true prior of what is played
//     species  a spread of the form's row in the odds: the bucket by its weight, then a member by how much the train
//              teams run it (a member that none runs, which the odds added to a short row, counts as the least run one)
//     unusual  spreads.js unusual() [C17]
//   A spread the validator refuses is drawn again from that Pokemon's own generator, and a team it refuses is drawn
//   again whole from `rng`. Both are counted, with the validator's first reason. Nothing is changed silently.

const {createHash} = require('node:crypto');
const fs = require('node:fs');
const path = require('node:path');
const zlib = require('node:zlib');
const {TeamValidator, Teams} = require('pokemon-showdown');
const {FORMAT_ID, sameRules} = require('../config');
const odds = require('../calc/odds');
const {Rng} = require('../rng');
const {parseSpread} = require('../spreads');
const {validateTeam} = require('../teams');
const spreads = require('./spreads');
const {AddedTeams} = require('./added');
const {indexAbove} = require('./weighted');

const ROOT = path.resolve(__dirname, '../../..');
const PREFIX = 'pack:';
const FORMAT = 'vespasian-team-pack/1';
const {mix: MIX, spreads: SPREADS} = require('./shares.json'); // the one place of these shares: vespasian/models reads it too
const MAX_TEAM_DRAWS = 1000;
const MAX_SPREAD_DRAWS = 50;
const SPREAD_PROBLEM = /Stat Point|[Nn]ature/;       // as index.js build() tells them

/** A weighted list: draw(rng) takes one float. Entries of weight 0 are never drawn. */
class Weighted {
	constructor(items, weightOf) {
		this.items = items.filter(x => weightOf(x) > 0);
		this.total = 0;
		this.cum = this.items.map(x => (this.total += weightOf(x)));
	}

	draw(rng) {
		return this.items[indexAbove(this.cum, rng.float() * this.total)];
	}
}

function shares(name, given, wanted) {
	const keys = Object.keys(wanted);
	const ok = given && typeof given === 'object' && Object.keys(given).sort().join() === keys.slice().sort().join() &&
		keys.every(k => typeof given[k] === 'number' && given[k] >= 0 && given[k] <= 1);
	if (!ok) throw new Error(`${name} must give a share from 0 to 1 for each of ${keys.join(', ')}; got ${JSON.stringify(given)}`);
	const sum = keys.reduce((a, k) => a + given[k], 0);
	if (Math.abs(sum - 1) > 1e-9) throw new Error(`${name}: the shares sum to ${sum}, not 1`);
	return Object.fromEntries(keys.map(k => [k, given[k]]));
}

/** The file's bytes, once they are the ones that <file>.sha256 names. */
function readChecked(file) {
	const side = `${file}.sha256`;
	for (const f of [file, side]) if (!fs.existsSync(f)) throw new Error(`team source: ${f} is missing`);
	const data = fs.readFileSync(file);
	const sha256 = createHash('sha256').update(data).digest('hex');
	const want = fs.readFileSync(side, 'utf8').trim().split(/\s+/)[0];
	if (want !== sha256) throw new Error(`team source: ${file} has sha256 ${sha256}, but ${side} says ${want || 'nothing'}`);
	return {data, sha256};
}

/** The spread of the k-th Pokemon of a packed team, in the odds' form 'Nature:hp/atk/def/spa/spd/spe'. */
function packedSpread(packed, k) {
	const f = packed.split(']')[k].split('|');
	const points = f[6].split(',');
	return `${f[5]}:${spreads.STATS.map((_, i) => Number(points[i]) || 0).join('/')}`;
}

/** Showdown makes a rule's object anew each time a set is checked against it, a third of the validator's time. They are only
 * read, so each is made once here. */
function keepRules(validator) {
	const {formats} = validator.dex;
	for (const rule of validator.ruleTable.keys()) {
		const made = formats.get(rule);
		if (made.exists && !formats.rulesetCache.has(made.id)) formats.rulesetCache.set(made.id, made);
	}
	return validator;
}

class PackSource {
	constructor(file, bucketsFile, mix, kinds) {
		const raw = readChecked(file);
		const pack = JSON.parse(zlib.gunzipSync(raw.data));
		for (const [k, want] of [['format', FORMAT], ['format_id', FORMAT_ID]]) {
			if (pack[k] !== want) throw new Error(`team source: ${file}: ${k} is ${pack[k]}, not ${want}`);
		}
		if (!sameRules(pack.showdown_commit)) {
			throw new Error(`team source: ${file}: showdown_commit is ${pack.showdown_commit}, a Showdown with other rules`);
		}
		const rawOdds = readChecked(bucketsFile);
		this.table = odds.loadTable(bucketsFile);
		if (this.table.stats_table_sha256 !== `pack:${raw.sha256}`) {
			throw new Error(`team source: ${bucketsFile} was made from another pack: ${this.table.stats_table_sha256}, not pack:${raw.sha256}`);
		}
		const short = f => (f.startsWith(ROOT + path.sep) ? path.relative(ROOT, f) : f);
		this.info = {pack: short(file), pack_sha256: raw.sha256, buckets: short(bucketsFile), buckets_sha256: rawOdds.sha256,
			mix, spreads: kinds};
		this.mix = mix;
		this.kinds = new Weighted(Object.keys(SPREADS), k => kinds[k]);
		this.validator = keepRules(TeamValidator.get(FORMAT_ID));

		const group = (section, split) => {
			const teams = pack.teams.filter(t => t.section === section && t.split === split);
			const w = new Weighted(teams, t => t.weight);
			if (!w.items.length) throw new Error(`team source: ${file} has no ${split} team in section ${section}`);
			if (Math.abs(w.total - 1) > 1e-6) throw new Error(`team source: ${file}: the weights of ${section} ${split} sum to ${w.total}, not 1`);
			return w;
		};
		const sections = (split, list) => new Weighted(
			list.filter(([, share]) => share > 0).map(([section, share]) => ({section, share, teams: group(section, split)})), x => x.share);
		this.sections = {
			train: sections('train', [['top', mix.top], ['mutant', mix.mutant], ['legal', mix.legal]]),
			heldout: sections('heldout', [['top', mix.top + mix.mutant], ['legal', mix.legal]]),
		};

		this.rows = new Map();                         // form id -> its row in the odds
		for (const id of new Set(pack.teams.flatMap(t => t.forms))) {
			const row = odds.rowOf(id, this.table);
			if (!row || !this.table.rows[row] || !this.table.rows[row].length) throw new Error(`team source: ${bucketsFile} has no row for ${id}`);
			this.rows.set(id, row);
		}
		this.pool = this.table.pool.slice();
		this.runs = new Map([...this.rows.values()].map(row => [row, []]));      // row -> where the train teams run it
		for (const team of pack.teams) {
			if (team.split !== 'train' || team.section === 'legal') continue;
			team.forms.forEach((id, k) => this.runs.get(this.rows.get(id)).push({team, k}));
		}
		this.rowSpreads = new Map();
		this.added = null;
	}

	/** A team: one float for the section, one for the pack if teams were added to it, one for the team. */
	pick(rng, split) {
		const {section, teams} = this.sections[split].draw(rng);
		if (this.added && split === 'train' && section === 'top') {
			const from = this.added.draw(rng);
			if (from) return from.draw(rng);
		}
		return teams.draw(rng);
	}

	/** A spread of the row: one float for the bucket, one for the member. */
	speciesSpread(row, rng) {
		let w = this.rowSpreads.get(row);
		if (!w) this.rowSpreads.set(row, w = this._rowSpreads(row));
		const d = w.draw(rng).members.draw(rng);
		return {nature: d.nature, evs: {...d.evs}};
	}

	_rowSpreads(row) {
		const mass = new Map();
		for (const {team, k} of this.runs.get(row)) {
			const text = packedSpread(team.packed, k);
			mass.set(text, (mass.get(text) || 0) + this.mix[team.section] * team.weight);
		}
		const buckets = this.table.rows[row];
		const run = buckets.flatMap(b => b.members).map(m => mass.get(m)).filter(x => x > 0);
		const least = run.reduce((a, b) => Math.min(a, b), Infinity);
		const members = b => new Weighted(b.members.map(text => ({text, ...parseSpread(text)})),
			m => mass.get(m.text) || (run.length ? least : 1));
		return new Weighted(buckets.map(b => ({weight: b.weight, members: members(b)})), b => b.weight);
	}
}

const sources = new Map();
function loadSource(spec, {mix = MIX, spreads: kinds = SPREADS, buckets = null} = {}) {
	if (typeof spec !== 'string' || !spec.startsWith(PREFIX) || spec === PREFIX) throw new Error(`a team source is 'pack:<path>', got ${JSON.stringify(spec)}`);
	const file = path.resolve(ROOT, spec.slice(PREFIX.length));
	const bucketsFile = buckets ? path.resolve(ROOT, buckets) : path.join(path.dirname(file), 'buckets.json.gz');
	mix = shares('mix', mix, MIX);
	kinds = shares('spreads', kinds, SPREADS);
	const key = JSON.stringify([file, bucketsFile, mix, kinds]);
	if (!sources.has(key)) sources.set(key, new PackSource(file, bucketsFile, mix, kinds));
	return sources.get(key);
}

function addTeams(source, folders) {
	const names = folders.join('\n');               // (a folder's files never change)
	if (source.addedFrom === names) return;
	source.addedFrom = names;
	const own = source.sections.train.items.find(x => x.section === 'top');
	source.added = own && folders.length ?
		new Weighted([null, ...folders.map(f => new AddedTeams(f))], a => (a ? a.size : own.teams.items.length)) : null;
}

function sourceFrom(spec, settingsFile = null) {
	if (!settingsFile) return loadSource(spec);
	const {teams, odds: files} = JSON.parse(fs.readFileSync(settingsFile, 'utf8'));
	if (teams.source !== 'pack') throw new Error(`${settingsFile}: its teams come from the ${teams.source}, not from a pack`);
	const source = loadSource(spec, {mix: teams.mix, spreads: teams.spreads, buckets: files.buckets});
	if (path.resolve(ROOT, teams.pack) !== path.resolve(ROOT, source.info.pack)) {
		throw new Error(`${settingsFile} names the pack ${teams.pack}, but the team source is ${spec}`);
	}
	for (const [key, want, got] of [['teams.pack_sha256', teams.pack_sha256, source.info.pack_sha256],
		['odds.buckets_sha256', files.buckets_sha256, source.info.buckets_sha256]]) {
		if (want && want !== got) throw new Error(`${settingsFile}: ${key} is ${want}, but the file has ${got}`);
	}
	return source;
}

/** The set with its spread, or null when the validator refuses every spread drawn for it. */
function withSpread(set, row, source, rng, counts, section) {
	const drawn = source.kinds.draw(rng);
	const kind = drawn === 'own' && section === 'legal' ? 'species' : drawn;
	const own = new Rng(rng.u32());
	if (kind === 'own') return {set, kind, attack: null};
	for (let k = 0; k < MAX_SPREAD_DRAWS; k++) {
		const d = kind === 'species' ? source.speciesSpread(row, own) : spreads.unusual(set, own);
		const made = {...set, nature: d.nature, evs: d.evs};
		const alone = validateTeam([made], source.validator);          // never ok: one Pokemon is not a whole team
		if (alone.ok || !alone.problems.some(p => SPREAD_PROBLEM.test(p))) return {set: made, kind, attack: d.attack || null};
		counts.spreadRedraws++;
	}
	return null;
}

function draw(rng, split, source, counts) {
	const picked = source.pick(rng, split);
	const sets = Teams.unpack(picked.packed);
	const rows = picked.forms.map(id => source.rows.get(id));
	const drawn = [];
	for (const [k, set] of sets.entries()) {
		const d = withSpread(set, rows[k], source, rng, counts, picked.section);
		if (!d) return {reason: `no spread the validator accepts for ${set.species}`};
		drawn.push(d);
	}
	const v = validateTeam(drawn.map(d => d.set), source.validator);
	if (!v.ok) return {reason: v.problems[0]};
	const mons = v.team.map((s, k) => ({species: s.species, pool: rows[k], row: rows[k], spread: drawn[k].kind,
		spreadText: spreads.spreadText(s.nature, s.evs), attack: drawn[k].attack, itemFrom: null}));
	return {team: v.team, picked, mons};
}

function teamFromPack(seed, source) {
	if (!Number.isInteger(seed) || seed < 0 || seed > 0xffffffff) throw new Error(`team seed must be a 32-bit unsigned integer, got ${seed}`);
	const rng = new Rng(seed);
	const split = seed >>> 31 ? 'heldout' : 'train';
	const counts = {teams: 0, spreadRedraws: 0, teamRedraws: 0, reasons: {}};
	while (counts.teams < MAX_TEAM_DRAWS) {
		counts.teams++;
		const d = draw(rng, split, source, counts);
		if (d.team) {
			return {team: d.team, source: d.picked.section, seed, packId: d.picked.id, split, tier: d.picked.tier, mons: d.mons,
				draws: counts};
		}
		counts.teamRedraws++;
		const reason = String(d.reason).replace(/\d+/g, 'N').slice(0, 80);
		counts.reasons[reason] = (counts.reasons[reason] || 0) + 1;
	}
	throw new Error(`teamgen: no valid team in ${MAX_TEAM_DRAWS} draws from ${source.info.pack} (team seed ${seed})`);
}

function metaOf(t) {
	return {section: t.source, split: t.split, tier: t.tier, packId: t.packId};
}

module.exports = {loadSource, sourceFrom, addTeams, teamFromPack, metaOf, PREFIX, MIX, SPREADS};
