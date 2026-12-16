'use strict';
// TEST ONLY. The handler table's coverage checks (3.1b, U3 / U8) and the input-completeness check 3.15c.
//
// fieldsMissing({rows?, table?}) -> [{row: 'kind:id', field}]   (3.15c)
//   Every field a *ported* row of the handler table reads (row.reads) must be something the calculator receives
//   from the state reader (engine/src/calc/state.js). A read is provided when it is
//     - an input field path (INPUT_FIELDS, e.g. 'mon.boosts.atk', 'side.conditions', 'field.weather'), or the
//       start of one ('mon.boosts' is provided by 'mon.boosts.atk'), or
//     - the Showdown field an input field is read from (FIELD_SOURCES, e.g. 'pokemon.item', 'side.sideConditions'),
//       or the start of one,
//     - or, for a list of ids (volatiles, side conditions, pseudo-weathers), one id in it: 'mon.volatiles:flashfire',
//       'side.conditions:reflect', 'field.pseudoWeather:trickroom' (every id is in the input, so the presence
//       of any one is provided; data inside an entry must be named as a field, e.g. 'mon.volatiles.layers').
//   rows default to calc/data/handler-table.json (generated in U3); a row's missing `reads` list is reported as
//   {row, field: '(no reads list)'}.
// inputProvides(read) -> boolean   the rule above for one read
//
// coverage({rows?, table?, scenarios?, scenarioDir?}) -> {required: [{kind, id, from}], missing: [{kind, id, from, status,
//       why}], covered: {'kind:id': scenario count}}   (3.1b)
//   required: every item, ability and move from four sources, with or without a handler:
//     'stats-table'       everything the stats list for the 100 pool Pokémon and their Mega rows (Phase 1's kept
//                         table, data/stats-table.json.gz: items, abilities, moves) [C13]
//     'random-sets'       the moves and abilities of Showdown's Champions random-doubles sets for pool species
//                         (Showdown chooses their items in code, so items come from the other sources)
//     'regmd-only-items'  every item Reg M-D allows and Reg M-C bans (engine/src/format.js, 1.1d) [C15]
//     'regmd-legal'       every other item, ability and move legal in Reg M-D (in the Champions data, not banned
//                         by the format's rule table)
//   An entry is listed once per source. missing: required entries whose handler-table row is neither
//   'not_computed' nor 'not_affecting' and is not covered by a scenario (an entry with no row has no damage- or
//   speed-affecting handler and is never missing). A row with no status is missing (why: 'no status').
//   A scenario covers a row when the reference reported the row's handler ran in it (the scenario file's
//   `handlers`, from engine/src/reference/damage.js; an embedded condition's tag 'condition:reflect' counts for
//   its owner's row 'move:reflect', rowKeyOf, added in U4) or, for a row whose events are only 'code:' / 'data:'
//   entries (no handler function ever runs: e.g. Levitate, Foul Play), when the entity is present in the
//   scenario (presentEntities of its `input` and `request`).
// presentEntities(input, request) -> Set('kind:id')   the attacker's and the target's ability, item, status and
//   volatiles, the move, both sides' side conditions, weather, terrain and pseudo-weathers; a condition id
//   resolves to its owner as the handler table does (data/conditions.ts, else the move, ability or item whose
//   embedded condition it is).
// reviewProblems({table?, review?}) -> string[]   (3.1c) the independent review record calc/data/handler-review.json:
//   {tableSha256: sha256 of the committed handler-table.json, reviewer: who reviewed (an agent that did not write
//    the code or the table), reviewedAt, rows: {'kind:id': {confirmed: true | false, note}}}
//   Problems: no record; a record for another table (sha256 differs); a not_affecting row not confirmed; a
//   record row that is not a not_affecting row of the table.
// reviewRequest({table?}) -> [{key, events, reason}]   the not_affecting rows the reviewer must confirm

const crypto = require('node:crypto');
const fs = require('node:fs');
const path = require('node:path');
const {Dex} = require('pokemon-showdown');
const {INPUT_FIELDS, FIELD_SOURCES} = require('../calc/state');
const {FORMAT_ID} = require('../config');

const ROOT = path.resolve(__dirname, '..', '..', '..');
const TABLE = path.join(ROOT, 'calc/data/handler-table.json');
const REVIEW = path.join(ROOT, 'calc/data/handler-review.json');
const SCENARIOS = path.join(ROOT, 'calc/scenarios');
const ID_LISTS = new Set(['mon.volatiles', 'side.conditions', 'field.pseudoWeather', 'mon.moves', 'mon.types']);

const PROVIDED = new Set();
for (const f of INPUT_FIELDS) {
	PROVIDED.add(f);
	if (FIELD_SOURCES[f]) PROVIDED.add(FIELD_SOURCES[f]);
}

function inputProvides(read) {
	if (typeof read !== 'string' || !read) return false;
	const colon = read.indexOf(':');
	if (colon >= 0) {
		const list = read.slice(0, colon);
		return ID_LISTS.has(list) && /^[a-z0-9]+$/.test(read.slice(colon + 1));
	}
	if (PROVIDED.has(read)) return true;
	for (const p of PROVIDED) if (p.startsWith(read + '.')) return true;
	return false;
}

function loadRows(table) {
	const file = table || TABLE;
	if (!fs.existsSync(file)) {
		throw new Error(`calc_coverage: ${path.relative(ROOT, file)} does not exist yet (the handler table is generated in U3)`);
	}
	return JSON.parse(fs.readFileSync(file, 'utf8')).rows;
}

function fieldsMissing({rows = null, table = null} = {}) {
	const out = [];
	for (const r of rows || loadRows(table)) {
		if (r.status !== 'ported') continue;
		const key = `${r.kind}:${r.id}`;
		if (!Array.isArray(r.reads)) {
			out.push({row: key, field: '(no reads list)'});
			continue;
		}
		for (const f of r.reads) if (!inputProvides(f)) out.push({row: key, field: f});
	}
	return out;
}

// ---------------------------------------------------------------------------------------------------------
// 3.1b coverage

const DEX = Dex.mod('champions');
const toID = t => String(t || '').toLowerCase().replace(/[^a-z0-9]+/g, '');
const KIND_LIST = {item: 'items', ability: 'abilities', move: 'moves'};
const KIND_PERMISSION = {item: 'item', ability: 'ability', move: 'move'};

function conditionOwner(id) {
	if (DEX.data.Conditions[id]) return `condition:${id}`;
	for (const [kind, table] of [['move', 'Moves'], ['ability', 'Abilities'], ['item', 'Items']]) {
		if (DEX.data[table][id] && DEX.data[table][id].condition) return `${kind}:${id}`;
	}
	return `condition:${id}`;
}

/** The handler-table row a reference tag belongs to: the reference tags an embedded condition by its effect type
 * ('condition:reflect'); the table files it under its owner ('move:reflect'). Other tags are already row keys. */
function rowKeyOf(tag) {
	const t = String(tag);
	return t.startsWith('condition:') ? conditionOwner(t.slice('condition:'.length)) : t;
}

function requiredEntries() {
	const out = [];
	const seen = new Set();
	const add = (kind, rawId, from) => {
		const id = toID(rawId);
		if (!id) return;
		const x = DEX[KIND_LIST[kind]].get(id);
		if (!x.exists) return;
		const key = `${from}|${kind}:${x.id}`;
		if (seen.has(key)) return;
		seen.add(key);
		out.push({kind, id: x.id, from});
	};
	// stats-table: the 100 pool Pokémon and their Mega rows
	const {loadTable} = require('../spreads');
	const t = loadTable();
	const pool = new Set(t.pool);
	for (const [name, e] of Object.entries(t.entries).sort()) {
		if (!pool.has(name) && !pool.has(t.megas[name])) continue;
		for (const id of Object.keys(e.items || {})) add('item', id, 'stats-table');
		for (const id of Object.keys(e.abilities || {})) add('ability', id, 'stats-table');
		for (const id of Object.keys(e.moves || {})) add('move', id, 'stats-table');
	}
	// random-sets: Showdown's Champions random-doubles sets for pool species
	const {Teams} = require('pokemon-showdown');
	const {GENERATOR_FORMAT} = require('../teams');
	const {poolSets} = require('../calc/teams3');
	const sets = poolSets(Teams.getGenerator(GENERATOR_FORMAT, [1, 2, 3, 4]).randomDoublesSets, t);
	for (const key of Object.keys(sets).sort()) {
		for (const set of sets[key].sets || []) {
			for (const m of set.movepool || []) add('move', m, 'random-sets');
			for (const a of set.abilities || []) add('ability', a, 'random-sets');
			for (const i of [].concat(set.item || [], set.items || [])) add('item', i, 'random-sets');
		}
	}
	// regmd-only-items
	for (const {id} of require('../format').regmdOnlyItems()) add('item', id, 'regmd-only-items');
	// regmd-legal
	const format = Dex.formats.get(FORMAT_ID, true);
	const rules = Dex.formats.getRuleTable(format);
	const fdex = Dex.forFormat(format);
	for (const kind of ['item', 'ability', 'move']) {
		for (const x of fdex[KIND_LIST[kind]].all()) {
			if (!x.exists || x.isNonstandard || rules.isBanned(`${KIND_PERMISSION[kind]}:${x.id}`)) continue;
			add(kind, x.id, 'regmd-legal');
		}
	}
	return out;
}

function presentEntities(input, request) {
	const out = new Set();
	if (!input || !input.sides) return out;
	const slotMon = slot => {
		const m = /^p([12])([a-f])$/.exec(String(slot || ''));
		if (!m) return null;
		const side = input.sides[`p${m[1]}`];
		const idx = side && side.active[m[2].charCodeAt(0) - 97];
		return idx === null || idx === undefined ? null : side.mons[idx];
	};
	for (const mon of [slotMon(request && request.attacker), slotMon(request && request.target)]) {
		if (!mon) continue;
		if (mon.ability) out.add(`ability:${mon.ability}`);
		if (mon.item) out.add(`item:${mon.item}`);
		if (mon.status) out.add(conditionOwner(mon.status));
		for (const v of mon.volatiles || []) out.add(conditionOwner(v.id));
	}
	if (request && request.move) out.add(`move:${toID(request.move)}`);
	for (const s of ['p1', 'p2']) for (const c of input.sides[s].conditions || []) out.add(conditionOwner(c.id));
	if (input.field) {
		if (input.field.weather) out.add(conditionOwner(input.field.weather));
		if (input.field.terrain) out.add(conditionOwner(input.field.terrain));
		for (const p of input.field.pseudoWeather || []) out.add(conditionOwner(p.id));
	}
	return out;
}

function loadScenarios(dir = SCENARIOS) {
	const out = [];
	if (!fs.existsSync(dir)) return out;
	(function walk(d) {
		for (const name of fs.readdirSync(d).sort()) {
			const p = path.join(d, name);
			if (fs.statSync(p).isDirectory()) walk(p);
			else if (name.endsWith('.json')) out.push(JSON.parse(fs.readFileSync(p, 'utf8')));
		}
	})(dir);
	return out;
}

const HANDLERLESS = e => e.startsWith('code:') || e.startsWith('data:');

function coverage({rows = null, table = null, scenarios = null, scenarioDir = SCENARIOS} = {}) {
	const tableRows = rows || loadRows(table);
	const byKey = new Map(tableRows.map(r => [`${r.kind}:${r.id}`, r]));
	const scen = scenarios || loadScenarios(scenarioDir);
	const covered = {};
	for (const s of scen) {
		const ran = new Set([...(s.handlers || []), ...((s.expected && s.expected.handlers) || [])].map(rowKeyOf));
		const present = presentEntities(s.input, s.request);
		for (const [key, r] of byKey) {
			const onlyHandlerless = r.events.every(HANDLERLESS);
			if (ran.has(key) || (onlyHandlerless && present.has(key))) covered[key] = (covered[key] || 0) + 1;
		}
	}
	const required = requiredEntries();
	const missing = [];
	for (const e of required) {
		const key = `${e.kind}:${e.id}`;
		const r = byKey.get(key);
		if (!r) continue;
		if (r.status === 'not_computed' || r.status === 'not_affecting') continue;
		if (r.status === 'ported' && covered[key]) continue;
		missing.push({...e, status: r.status || null,
			why: !r.status ? 'no status' : r.status === 'ported' ? 'in no scenario' : `status ${r.status}`});
	}
	return {required, missing, covered};
}

// ---------------------------------------------------------------------------------------------------------
// 3.1c the independent review record

function reviewRequest({table = TABLE} = {}) {
	return JSON.parse(fs.readFileSync(table, 'utf8')).rows.filter(r => r.status === 'not_affecting')
		.map(r => ({key: `${r.kind}:${r.id}`, events: r.events, reason: r.reason}));
}

function reviewProblems({table = TABLE, review = REVIEW} = {}) {
	const problems = [];
	const rec = typeof review === 'string' ? (fs.existsSync(review) ? JSON.parse(fs.readFileSync(review, 'utf8')) : null) : review;
	if (!rec) return [`no review record ${path.relative(ROOT, String(review))}`];
	const sha = crypto.createHash('sha256').update(fs.readFileSync(table)).digest('hex');
	if (rec.tableSha256 !== sha) problems.push(`the review is of table ${rec.tableSha256}, not the current table ${sha}`);
	if (!rec.reviewer || typeof rec.reviewer !== 'string') problems.push('the review record names no reviewer');
	const rows = rec.rows || {};
	const want = new Set(reviewRequest({table}).map(x => x.key));
	for (const key of want) if (!(rows[key] && rows[key].confirmed === true)) problems.push(`${key} is not confirmed`);
	for (const key of Object.keys(rows)) if (!want.has(key)) problems.push(`${key} is in the review but is not a not_affecting row`);
	return problems;
}

module.exports = {fieldsMissing, inputProvides, coverage, requiredEntries, presentEntities, loadScenarios, rowKeyOf,
	reviewProblems, reviewRequest};
