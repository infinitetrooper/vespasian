'use strict';
// Usage-weighted odds against an opponent's hidden spread [C11] (U11; decisions.md, "Made during build", rows
// "Phase 3 bucket statements and ruling out" and "Phase 3 hidden spreads: the guesses, the guaranteed range and
// narrowing (U11)"). Part of the fact path: it never loads the reference or anything under engine/src/reference.
//
// The bucket table (data/bucket-table.json.gz, written by vespasian/calc/buckets.py) groups each pool Pokémon's
// listed spreads into 10-20 buckets with a usage weight and a representative (its most-used member). The
// calculator (calc/core/src/hidden.rs) computes, for a pair with an opponent's Pokémon whose spread is hidden:
// the guaranteed range over every legal spread, and each bucket representative's values. This module turns
// them into the C10 per-pair odds:
//   certain KO / possible KO statements per bucket, computed on the representative:
//     - the hidden Pokémon attacks one of mine (its exact HP known): certain when the lowest value after
//       Showdown's damage step reaches the HP, possible when the highest does;
//     - mine attacks the hidden Pokémon (its HP known only as the percentage shown): the values after the damage
//       step at every HP the percentage allows for the representative's max HP; certain when the lowest value
//       reaches the HP for every such HP, possible when the highest does for some;
//   faster / slower statements per bucket (speedOdds): strictly faster (strictly slower under Trick Room); an
//     exact tie is neither;
//   probability = the weight of the remaining buckets for which the statement holds / the weight of the
//     remaining buckets (narrowing, engine/src/calc/narrow.js, keeps the remaining set; none left resets it to
//     the prior: every bucket).
// A probability is 'not computed' when any remaining bucket's representative is not computed, and when the
// Pokémon has no row (no usage statistics for its species).
//
//   TABLE_PATH
//   loadTable(file = TABLE_PATH) -> table (cached by file)
//   loadTables([{name, file}]) -> {name: view}   one table per input profile (docs/v2-plan.md 2.7). The calculator holds
//       one table, so several files become one: the row R of the profile P is there under the name 'P/R'. A view is used
//       like a table (pool, megas and rows are its own; rowOf gives the name with the prefix); its `shared` is the table
//       the calculator holds, the same for every view, so going from one view to another loads nothing. Names of the
//       same file have the same view, and a single file is the plain table
//   attach(calc, table = loadTable()) -> calc        loads the table into the calculator unless it holds it already
//   identity(table) -> what names the table the calculator holds for it: the same for every view of a combined table and for
//       every reading of one file
//   holder(calc) -> the key for what a calculator holds: handles of one add-on share one table
//   memberStatsFlat(calc, row, species) -> the same members as calc.narrowOrderPacked takes them
//   memberStats(calc, row, species) -> calc.bucketMemberStats(row, species), read once per calculator handle (fixed
//       table data; U12)
//   rowOf(species, table = loadTable()) -> row | null    the pool row of a sheet species (a Mega as its base
//       species' row, as the provisional teams draw it; engine/src/calc/teams3.js poolEntry, same rule)
//   prior(table, row) -> [bucket index]   every bucket
//   weightsOf(table, row) -> [weight]
//   probability(weights, remaining, holds) -> number   (throws on an empty or zero-weight remaining set)
//   koStatements(pair, input) -> [{certain, possible} | null] per listed bucket (null: not computed)
//   pairOdds(calc, input, request, {table, remaining?, packed?}) -> {hidden, row, range, buckets, remaining,
//       certainKO, possibleKO, statements, rangeSays: {certain, impossible}, notComputed}
//   speedOdds(speedSource, input, {mine, theirs, row, remaining, table, packed?}) -> {faster, slower, statements, notComputed}

const crypto = require('node:crypto');
const fs = require('node:fs');
const path = require('node:path');
const zlib = require('node:zlib');
const {Dex} = require('pokemon-showdown/dist/sim/dex');
const pack = require('./pack');

const ROOT = path.resolve(__dirname, '..', '..', '..');
const TABLE_PATH = path.join(ROOT, 'data/bucket-table.json.gz');
const DEX = Dex.mod('champions');
const STATS = ['hp', 'atk', 'def', 'spa', 'spd', 'spe'];

const sha256 = text => crypto.createHash('sha256').update(text).digest('hex');
const own = (object, name, value) => Object.defineProperty(object, name, {value, enumerable: false});

const tables = new Map();
function loadTable(file = TABLE_PATH) {
	let t = tables.get(file);
	if (!t) {
		const text = zlib.gunzipSync(fs.readFileSync(file)).toString('utf8');
		t = JSON.parse(text);
		// The calculator takes a table with the name of the one it holds for the same table. Two tables of one pack have one
		// name (a pack read with two mixes), so the text it is given names the content too.
		const id = `${t.stats_table_sha256}#${sha256(text)}`;
		own(t, 'id', id);
		own(t, 'text', text.replace(/("stats_table_sha256":\s*)"[^"]*"/, (_, key) => key + JSON.stringify(id)));
		t.poolSet = new Set(t.pool);
		tables.set(file, t);
	}
	return t;
}

const combined = new Map(); // what was asked for -> its views
function loadTables(profiles) {
	const files = new Map(); // file -> the first name that uses it
	const names = new Set();
	for (const {name, file} of profiles) {
		if (!/^[\w.-]+$/.test(String(name))) throw new Error(`loadTables: bad name ${JSON.stringify(name)}`);
		if (names.has(name)) throw new Error(`loadTables: two tables are named ${name}`);
		names.add(name);
		const at = path.resolve(ROOT, file);
		if (!files.has(at)) files.set(at, name);
	}
	if (!files.size) throw new Error('loadTables: no table');
	const key = JSON.stringify([...files]);
	if (!combined.has(key)) {
		const views = new Map();
		if (files.size === 1) {
			const [at] = files.keys();
			views.set(at, loadTable(at));
		} else {
			const parts = [...files].map(([at, name]) => ({at, prefix: `${name}/`, table: loadTable(at)}));
			const shared = {stats_table_sha256: `views:${sha256(JSON.stringify(parts.map(p => [p.prefix, p.table.id])))}`, rows: {}};
			// (a getter: only the calculator reads the text, once, and it is as long as the files together)
			own(shared, 'id', shared.stats_table_sha256);
			Object.defineProperty(shared, 'text', {get: () => JSON.stringify(shared), enumerable: false});
			for (const {at, prefix, table} of parts) {
				const rows = {};
				for (const [row, buckets] of Object.entries(table.rows)) rows[prefix + row] = buckets;
				Object.assign(shared.rows, rows);
				views.set(at, own({...table, prefix, rows}, 'shared', shared));
			}
		}
		combined.set(key, views);
	}
	const views = combined.get(key);
	return Object.fromEntries(profiles.map(({name, file}) => [name, views.get(path.resolve(ROOT, file))]));
}

const addons = new Map(); // an add-on's file -> the key of all its handles
function holder(calc) {
	if (!calc.addonPath) return calc;
	if (!addons.has(calc.addonPath)) addons.set(calc.addonPath, {});
	return addons.get(calc.addonPath);
}

/** By content: two readings of one file, or two sets of views of the same files, are one table to the calculator. */
function identity(table) {
	const held = table.shared || table;
	return held.id || held;
}

const attached = new WeakMap();
function attach(calc, table = loadTable()) {
	const key = holder(calc), held = table.shared || table;
	if (attached.get(key) !== identity(held)) {
		calc.loadBuckets(held.text);
		attached.set(key, identity(held));
		memberTables.delete(key); // the rows' members were the other table's
	}
	return calc;
}

const rowCache = new WeakMap(); // table -> Map(species -> row)
function rowOf(species, table = loadTable()) {
	let rows = rowCache.get(table);
	if (!rows) rowCache.set(table, rows = new Map());
	if (rows.has(species)) return rows.get(species);
	let out = null;
	const sp = DEX.species.get(species);
	if (sp.exists) {
		if (table.megas[sp.name]) out = table.poolSet.has(table.megas[sp.name]) ? table.megas[sp.name] : null;
		else if (table.poolSet.has(sp.name)) out = sp.name;
		else {
			const base = DEX.species.get(sp.baseSpecies);
			if (base.exists && table.poolSet.has(base.name) && base.types.join('/') === sp.types.join('/') &&
				STATS.every(s => base.baseStats[s] === sp.baseStats[s])) out = base.name;
		}
	}
	if (out !== null && table.prefix) out = table.prefix + out;
	rows.set(species, out);
	return out;
}

function prior(table, row) {
	return table.rows[row].map((_, i) => i);
}

// The member stats of a row's buckets for a species (calc.bucketMemberStats) depend only on the loaded bucket table
// and the pinned dex, never on a battle: they are fixed table data, read once per loaded table and shared by the
// fact path (index.js) and narrowing (narrow.js). No battle state is kept (decisions.md, "Made during build", row
// "Phase 3 U12 speed work and what 'uncached' means").
const memberTables = new WeakMap();
function memberStats(calc, row, species) {
	const holds = holder(calc);
	let m = memberTables.get(holds);
	if (!m) {
		m = new Map();
		memberTables.set(holds, m);
	}
	const key = `${row}|${species}`;
	let v = m.get(key);
	if (!v) {
		v = calc.bucketMemberStats(row, species);
		m.set(key, v);
	}
	return v;
}

// memberStats' answer -> the same table data in two arrays, built once: {lens: the number of members of each bucket,
// stats: every member's six stats, one member after the other}
const flatMembers = new WeakMap();
function memberStatsFlat(calc, row, species) {
	const buckets = memberStats(calc, row, species);
	let v = flatMembers.get(buckets);
	if (!v) {
		v = {lens: Uint32Array.from(buckets, b => b.members.length), stats: Int32Array.from(buckets.flatMap(b => b.members.flat()))};
		flatMembers.set(buckets, v);
	}
	return v;
}

function weightsOf(table, row) {
	return table.rows[row].map(b => b.weight);
}

function fsum(xs) {
	// Neumaier summation (the recompute in vespasian/calc/probcheck.py uses math.fsum; both are within 1e-12 here)
	let s = 0, c = 0;
	for (const x of xs) {
		const t = s + x;
		c += Math.abs(s) >= Math.abs(x) ? (s - t) + x : (x - t) + s;
		s = t;
	}
	return s + c;
}

function probability(weights, remaining, holds) {
	if (!remaining.length) throw new Error('probability: no bucket remains (reset to the prior first)');
	const den = fsum(remaining.map(b => weights[b]));
	if (!(den > 0)) throw new Error('probability: the remaining buckets weigh 0');
	return fsum(remaining.filter(b => holds[b]).map(b => weights[b])) / den;
}

const sideIdx = s => (s === 'p1' ? 0 : 1);
function slotMonOf(input, slot) {
	const sd = input.sides[slot.slice(0, 2)];
	const i = sd.active['abcdef'.indexOf(slot[2])];
	return i === null || i === undefined ? null : sd.mons[i];
}

/** KO statements per listed bucket of a hiddenPair answer (see the header); null where not computed. */
function koStatements(pair, input, request) {
	const out = [];
	for (const b of pair.buckets || []) {
		const v = b.values;
		if (!v || v.notComputed) { out.push(null); continue; }
		if (v.kind !== 'damage') { out.push({certain: false, possible: false}); continue; }
		if (pair.hidden.role === 'attacker') {
			const t = slotMonOf(input, request.target);
			if (!v.dealt || !t || !Number.isInteger(t.hp)) { out.push(null); continue; }
			out.push({certain: Math.min(...v.dealt) >= t.hp, possible: Math.max(...v.dealt) >= t.hp});
		} else {
			const band = b.band || [];
			if (!band.length) { out.push(null); continue; }
			out.push({certain: band.every(x => Math.min(...x.dealt) >= x.hp), possible: band.some(x => Math.max(...x.dealt) >= x.hp)});
		}
	}
	return out;
}

/** What the guaranteed range alone says about a KO (3.10b: the probability must agree). */
function rangeSays(pair, input, request, table, row) {
	const r = pair.range;
	const none = {certain: false, impossible: false};
	if (!r || r.notComputed) return none;
	if (r.kind !== 'damage') return {certain: false, impossible: true};
	if (pair.hidden.role === 'attacker') {
		const t = slotMonOf(input, request.target);
		if (!r.dealt || !t || !Number.isInteger(t.hp)) return none;
		return {certain: r.dealt.lo >= t.hp, impossible: r.dealt.hi < t.hp};
	}
	// the hidden target: the values after the damage step never exceed getDamage's, so a highest value below every
	// HP the shown percentage allows for any legal max HP makes a KO impossible
	const t = slotMonOf(input, request.target);
	if (!t || !Number.isInteger(t.hpPercent) || t.hpPercent <= 0) return none;
	const sp = DEX.species.get(t.speciesId);
	if (!sp.exists) return none;
	let minHp = Infinity;
	for (let m = sp.baseStats.hp + 75; m <= sp.baseStats.hp + 107; m++) {
		for (const h of band(m, t.hpPercent, t.hpMark || '')) minHp = Math.min(minHp, h);
	}
	return {certain: false, impossible: Number.isFinite(minHp) && r.hi < minHp};
}

/** The HP Showdown shows the other player (floor, at least 1 while standing) and its mark at 20 and 50. */
function shown(hp, maxhp) {
	if (hp <= 0) return [0, ''];
	let pct = Math.floor(100 * hp / maxhp);
	if (pct === 0) pct = 1;
	let mark = '';
	if (pct === 20) mark = hp * 5 > maxhp ? 'y' : 'r';
	else if (pct === 50) mark = hp * 2 > maxhp ? 'g' : 'y';
	return [pct, mark];
}

function band(maxhp, pct, mark) {
	const out = [];
	if (!(pct > 0)) return out;
	const lo = Math.max(1, Math.floor(pct * maxhp / 100) - 1), hi = Math.min(maxhp, Math.ceil((pct + 1) * maxhp / 100) + 1);
	for (let h = lo; h <= hi; h++) {
		const [p, m] = shown(h, maxhp);
		if (p === pct && m === (mark || '')) out.push(h);
	}
	return out;
}

// The calculator's rule for which Pokémon of a request has a hidden spread (calc/core/src/hidden.rs find_hidden),
// mirrored here so pairOdds needs no separate native call to learn the row (U12). Of the request's attacker and
// target, those on the viewer's opponent's side whose active entry names a sheet entry without stats; two is 'not
// computed' with the calculator's own cause. Every pairOdds call checks it against the `hidden` the calculator
// returns and throws on a difference; engine/test/calc_bench.test.js compares it with the calculator's answer on
// real game states.
const CAUSE_BOTH_HIDDEN = 'both the attacker and the target have hidden spreads';
function findHidden(input, request) {
	const viewer = input.side === 'p2' ? 1 : 0;
	const found = [];
	for (const [role, slot] of [['attacker', request.attacker], ['target', request.target]]) {
		const m = /^p([12])([a-f])$/.exec(String(slot));
		if (!m) throw new Error(`findHidden: ${role} ${JSON.stringify(slot)} is not a slot such as 'p1a'`);
		const s = Number(m[1]) - 1;
		if (s === viewer) continue;
		const side = s === 0 ? 'p1' : 'p2';
		const k = input.sides[side].active[m[2].charCodeAt(0) - 97];
		if (!(Number.isInteger(k) && k >= 0)) continue;
		const mon = input.sides[side].mons[k];
		if (!mon) throw new Error(`findHidden: ${side} has no sheet entry ${k}`);
		if (mon.stats === null || mon.stats === undefined) found.push({side, index: k, role});
	}
	if (found.length === 0) return {hidden: null};
	if (found.length === 1) return {hidden: found[0]};
	return {hidden: null, notComputed: {cause: CAUSE_BOTH_HIDDEN}};
}

function sameHidden(a, b) {
	return !!a && !!b && a.side === b.side && a.index === b.index && a.role === b.role;
}

/** The odds of one pair against a hidden spread (see the header). */
function pairOdds(calc, input, request, {table = loadTable(), remaining = null, withBand = true, packed = null} = {}) {
	attach(calc, table);
	// (U12) the input is packed once (by the caller when it gives `packed`) and every call below reads it
	const P = packed || pack.packState(input);
	const R = pack.packRequest(request, P);
	const fh = findHidden(input, request);
	if (!fh.hidden) return {hidden: null, notComputed: fh.notComputed || false};
	const hiddenPair = (o) => {
		const r = calc.hiddenPairPacked(P, R, o);
		if (!sameHidden(r.hidden, fh.hidden)) {
			throw new Error(`pairOdds: the calculator's hidden Pokémon ${JSON.stringify(r.hidden)} differs from ` +
				`findHidden's ${JSON.stringify(fh.hidden)}`);
		}
		return r;
	};
	const sheet = input.sides[fh.hidden.side].mons[fh.hidden.index];
	const row = rowOf(sheet.sheetSpecies, table);
	if (!row) {
		const pair = hiddenPair({row: null, range: true});
		return {hidden: pair.hidden, row: null, range: pair.range, buckets: null, remaining: null, certainKO: null,
			possibleKO: null, statements: null, rangeSays: rangeSays(pair, input, request, table, null),
			notComputed: {cause: `no usage statistics row for ${sheet.sheetSpecies}`}};
	}
	const rem = remaining && remaining.length ? remaining : prior(table, row);
	const pair = hiddenPair({row, which: rem, range: true, band: withBand});
	const says = rangeSays(pair, input, request, table, row);
	const base = {hidden: pair.hidden, row, range: pair.range, buckets: pair.buckets, remaining: rem, rangeSays: says};
	if (pair.notComputed) return {...base, certainKO: null, possibleKO: null, statements: null, notComputed: pair.notComputed};
	if (!Array.isArray(pair.buckets)) {
		return {...base, certainKO: null, possibleKO: null, statements: null,
			notComputed: (pair.buckets && pair.buckets.notComputed) || {cause: 'no bucket values'}};
	}
	const st = koStatements(pair, input, request);
	const bad = st.findIndex(x => x === null);
	if (bad >= 0) {
		const v = pair.buckets[bad].values;
		return {...base, certainKO: null, possibleKO: null, statements: st,
			notComputed: (v && v.notComputed) || {cause: 'a bucket representative has no values after the damage step'}};
	}
	const w = weightsOf(table, row);
	const holdsC = [], holdsP = [];
	rem.forEach((b, i) => { holdsC[b] = st[i].certain; holdsP[b] = st[i].possible; });
	return {...base, certainKO: probability(w, rem, holdsC), possibleKO: probability(w, rem, holdsP), statements: st,
		notComputed: false};
}

/**
 * Faster / slower odds of my active Pokémon `mine` (a slot) against the hidden one `theirs` (a slot), from the
 * speed interface (engine/src/calc/speedsource.js): each remaining bucket's representative stats set on the hidden
 * Pokémon, its effective Speed compared with mine.
 */
function speedOdds(speedSource, input, {mine, theirs, row, remaining = null, table = loadTable(), memberStats, packed = null}) {
	const rem = remaining && remaining.length ? remaining : prior(table, row);
	const sheetIdx = input.sides[theirs.slice(0, 2)].active['abcdef'.indexOf(theirs[2])];
	const statements = [];
	let myRef = null;
	// (U12) every remaining bucket's answer from one call when the source can (the same answers as one call each)
	const many = typeof speedSource.speedsMany === 'function' ?
		speedSource.speedsMany(input, theirs.slice(0, 2), sheetIdx, rem.map(b => memberStats[b].rep), packed) : null;
	for (const [bi, b] of rem.entries()) {
		const s = many ? many[bi] : speedSource.speeds(input, {side: theirs.slice(0, 2), index: sheetIdx, slot: theirs,
			stats: memberStats[b].rep}, packed);
		if (!s || s.notComputed) return {faster: null, slower: null, statements: null, notComputed: (s && s.notComputed) || {cause: 'speed'}};
		const my = s.speeds[mine] && s.speeds[mine].stat, their = s.speeds[theirs] && s.speeds[theirs].stat;
		if (!Number.isInteger(my) || !Number.isInteger(their)) {
			// a slot the speed port marked 'not computed' [C12] carries its own cause
			const nc = (s.speeds[mine] && s.speeds[mine].notComputed) || (s.speeds[theirs] && s.speeds[theirs].notComputed);
			return {faster: null, slower: null, statements: null, notComputed: nc || {cause: 'speed: slot not read'}};
		}
		if (myRef === null) myRef = my;
		const tr = !!s.trickRoom;
		statements[b] = {mine: my, theirs: their, trickRoom: tr, faster: tr ? my < their : my > their, slower: tr ? my > their : my < their};
	}
	const w = weightsOf(table, row);
	return {
		faster: probability(w, rem, rem.reduce((h, b) => { h[b] = statements[b].faster; return h; }, [])),
		slower: probability(w, rem, rem.reduce((h, b) => { h[b] = statements[b].slower; return h; }, [])),
		statements, remaining: rem, notComputed: false,
	};
}

module.exports = {TABLE_PATH, loadTable, loadTables, attach, identity, holder, rowOf, prior, weightsOf, probability, koStatements, rangeSays, pairOdds,
	speedOdds, shown, band, fsum, slotMonOf, sideIdx, memberStats, memberStatsFlat, findHidden, CAUSE_BOTH_HIDDEN};
