'use strict';
// U11 checks of the hidden-spread pieces that the plan's test files (calc_narrowing, test_buckets, test_probcheck)
// lean on, added during the build (decisions.md "Made during build", U11 rows):
//   - the calculator's spread → stats (calc.spreadStats, hidden.rs spread_stats) equals Showdown's own spreadModify
//     for every listed spread of every bucket row, for the row's species and each Mega form that uses the row;
//   - odds.rowOf (the fact path's usage row of a species) equals teams3.poolEntry (the phase's team source) for
//     every species of the format's dex;
//   - equal stats give equal reference values: the reference narrowing computes each distinct case once
//     (harness/calc_narrow.js RefCases), so spreads that differ but give the same six stats must give the same
//     Showdown values; checked on real situations with spread pairs that collide (neutral natures; a lowered
//     stat's rounding);
//   - every read of a Pokémon's stored stats or spread in calc/core/src goes through the read tracking
//     (calc/core/src/track.rs READ_SITES): the guaranteed range and the narrowing cache are sound only then;
//   - the guaranteed range is tight and contains every legal spread's values where one stat is read: equal to the
//     minimum and maximum of Showdown's values over every legal value of that stat;
//   - the view-pair check (3.11e) catches a planted leak, and the independent recompute (probcheck.py) agrees
//     with a small run's dump (3.16b).

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
require('./helpers/tmp'); // os.tmpdir() is in the repo's tmp/
const {spawnSync} = require('node:child_process');
const {Dex} = require('pokemon-showdown');

const ROOT = path.resolve(__dirname, '..', '..');
const DEX = Dex.mod('champions');
const STATS = ['hp', 'atk', 'def', 'spa', 'spd', 'spe'];
const odds = () => require('../src/calc/odds');
const calc = (() => {
	let c = null;
	return () => c || (c = odds().attach(require('../src/calc/binding').load({mode: 'verify'}), odds().loadTable()));
})();

function parse(text) {
	const [nature, rest] = text.split(':');
	const v = rest.split('/').map(Number);
	return {nature, sp: v, evs: Object.fromEntries(STATS.map((s, i) => [s, v[i]]))};
}

function showdownStats(species, nature, evs) {
	const {Battle} = require('pokemon-showdown');
	const sp = DEX.species.get(species);
	const b = showdownStats.battle || (showdownStats.battle = new Battle({formatid: require('../src/config').FORMAT_ID}));
	const st = b.spreadModify(sp.baseStats, {nature, evs: {...evs}, ivs: {hp: 31, atk: 31, def: 31, spa: 31, spd: 31, spe: 31}, level: 50});
	if (sp.maxHP) st.hp = sp.maxHP;
	return STATS.map(s => st[s]);
}

test('spread stats: the calculator equals Showdown\'s spreadModify for every listed spread of every row', () => {
	const t = odds().loadTable();
	const c = calc();
	const formsOf = {};
	for (const row of Object.keys(t.rows)) formsOf[row] = [row];
	for (const [mega, row] of Object.entries(t.megas)) if (formsOf[row]) formsOf[row].push(mega);
	let compared = 0;
	const bad = [];
	for (const [row, buckets] of Object.entries(t.rows)) {
		for (const b of buckets) {
			for (const text of b.members) {
				const s = parse(text);
				for (const species of formsOf[row]) {
					const mine = c.spreadStats(DEX.species.get(species).id, s.nature, s.sp);
					const ref = showdownStats(species, s.nature, s.evs);
					compared++;
					if (JSON.stringify(mine) !== JSON.stringify(ref) && bad.length < 10) bad.push({species, text, mine, ref});
				}
			}
		}
	}
	assert.ok(compared > 600000, `${compared} compared`);
	assert.deepEqual(bad, []);
});

test('usage rows: odds.rowOf equals teams3.poolEntry for every species of the dex', () => {
	const {poolEntry} = require('../src/calc/teams3');
	const t = odds().loadTable();
	let n = 0, withRow = 0;
	const bad = [];
	for (const sp of DEX.species.all()) {
		const a = odds().rowOf(sp.name, t), b = poolEntry(sp.name);
		n++;
		if (a) withRow++;
		if (a !== b) bad.push({species: sp.name, rowOf: a, poolEntry: b});
	}
	assert.ok(n > 1000 && withRow >= Object.keys(t.rows).length);
	assert.deepEqual(bad.slice(0, 10), []);
});

test('cosmetic formes: a guess on a cosmetic forme uses its base species\' stats, as Showdown does', () => {
	const c = calc();
	let formes = 0;
	const bad = [];
	// every species entry of the pinned data (calc/data/dex.json), cosmetic formes included; a species outside it
	// travels as an extra string and its facts are 'not computed'
	const pinned = JSON.parse(fs.readFileSync(path.join(ROOT, 'calc/data/dex.json'), 'utf8')).species;
	for (const [id, entry] of Object.entries(pinned)) {
		{
			const x = DEX.species.get(id);
			assert.ok(x.exists, id);
			if (entry.isCosmeticForme) formes++;
			for (const [nature, spv] of [['Adamant', [2, 32, 0, 0, 0, 32]], ['Bold', [32, 0, 32, 2, 0, 0]]]) {
				const mine = c.spreadStats(x.id, nature, spv);
				const ref = showdownStats(x.name, nature, Object.fromEntries(STATS.map((k, i) => [k, spv[i]])));
				if (JSON.stringify(mine) !== JSON.stringify(ref) && bad.length < 10) bad.push({species: x.name, mine, ref});
			}
		}
	}
	assert.ok(formes > 0, 'cosmetic formes exist in the format');
	assert.deepEqual(bad, []);
});

/** Spread pairs with different text but the same six stats for `species`: neutral natures, a lowered stat. */
function collidingPairs(species, base) {
	const out = [];
	const sp = base.sp.slice();
	out.push([{nature: 'Hardy', sp}, {nature: 'Serious', sp}]);
	out.push([{nature: 'Docile', sp}, {nature: 'Quirky', sp}]);
	// a lowered stat: two Stat Point values the 0.9 rounding maps to one value
	for (const [nature, i] of [['Adamant', 3], ['Modest', 1], ['Bold', 1], ['Timid', 1], ['Brave', 5], ['Calm', 1]]) {
		for (let v = 0; v < 32; v++) {
			const a = sp.slice(), b = sp.slice();
			a[i] = v; b[i] = v + 1;
			if (a.reduce((x, y) => x + y) > 66 || b.reduce((x, y) => x + y) > 66) continue;
			const ea = Object.fromEntries(STATS.map((s, j) => [s, a[j]])), eb = Object.fromEntries(STATS.map((s, j) => [s, b[j]]));
			if (JSON.stringify(showdownStats(species, nature, ea)) === JSON.stringify(showdownStats(species, nature, eb))) {
				out.push([{nature, sp: a}, {nature, sp: b}]);
				break;
			}
		}
	}
	return out;
}

test('equal stats give equal reference values (the reference narrowing computes each distinct case once)', () => {
	const {SpreadReference} = require('../src/reference/spread');
	const diff = require('../src/calc/gen/differential');
	let compared = 0, situations = 0;
	const bad = [];
	for (let index = 0; situations < 25 && index < 200; index++) {
		const sit = diff.makeSituation({seed: 31, index});
		const input = sit.game.factInput(sit.viewer);
		const request = {attacker: sit.attacker, target: sit.target, move: sit.move, hit: sit.hit};
		const probe = calc().hiddenPair(input, request, {row: null, range: false});
		if (!probe.hidden) continue;
		const slot = probe.hidden.role === 'attacker' ? sit.attacker : sit.target;
		const p = sit.battle.sides[Number(slot[1]) - 1].active['ab'.indexOf(slot[2])];
		if (!p || p.transformed || p.volatiles.powertrick || p.volatiles.powershift) continue;
		if (p.speed !== p.getActionSpeed() && p.speed !== p.storedStats.spe) continue; // out of date (setSpread)
		situations++;
		const base = {sp: STATS.map(s => p.set.evs[s] || 0)};
		for (const [x, y] of collidingPairs(p.species.name, base)) {
			const ev = s => Object.fromEntries(STATS.map((k, j) => [k, s.sp[j]]));
			let ra, rb;
			try {
				ra = new SpreadReference(sit.battle, {slot}, {nature: x.nature, evs: ev(x)}).damage(request);
				rb = new SpreadReference(sit.battle, {slot}, {nature: y.nature, evs: ev(y)}).damage(request);
			} catch (e) {
				if (/random|transformed/.test(String(e.message))) continue;
				throw e;
			}
			const pick = r => JSON.stringify({kind: r.kind, rolls: r.rolls, critRolls: r.critRolls, dealt: r.dealt,
				critDealt: r.critDealt, typeMod: r.typeMod, accuracy: r.accuracy});
			compared++;
			if (pick(ra) !== pick(rb) && bad.length < 5) bad.push({index, slot, x, y, a: pick(ra), b: pick(rb)});
		}
	}
	assert.ok(situations >= 25, `${situations} situations`);
	assert.ok(compared >= 25 * 2, `${compared} pairs compared`);
	assert.deepEqual(bad, []);
});

test('source scan: every read of a Pokémon\'s stored stats or spread is in a tracked place (track.rs READ_SITES)', () => {
	const src = path.join(ROOT, 'calc/core/src');
	const track = fs.readFileSync(path.join(src, 'track.rs'), 'utf8');
	const block = /pub const READ_SITES[^=]*=\s*&\[([\s\S]*?)\];/.exec(track);
	assert.ok(block, 'READ_SITES in track.rs');
	const sites = [...block[1].matchAll(/\("([^"]+)",\s*"([^"]+)"\)/g)].map(m => [m[1], m[2]]);
	assert.ok(sites.length >= 4);
	const allowed = (file, fn) => sites.some(([f, g]) => f === file && (g === '*' || g === fn));
	const walk = d => fs.readdirSync(d, {withFileTypes: true}).flatMap(e =>
		e.isDirectory() ? walk(path.join(d, e.name)) : e.name.endsWith('.rs') ? [path.join(d, e.name)] : []);
	const outside = [];
	let reads = 0;
	for (const file of walk(src)) {
		const rel = path.relative(src, file).split(path.sep).join('/');
		let fn = null;
		fs.readFileSync(file, 'utf8').split('\n').forEach((line, i) => {
			const m = /^\s*(?:pub(?:\([^)]*\))?\s+)?(?:const\s+)?(?:unsafe\s+)?fn\s+(\w+)/.exec(line);
			if (m) fn = m[1];
			const code = line.replace(/"(?:[^"\\]|\\.)*"/g, '""').replace(/\/\/.*$/, '');
			// a field read (`.stats` / `.spread`, not an assignment to it) or a pattern binding the field
			const read = /\.(stats|spread)\b(?!\s*=[^=])/.test(code) || /\b(stats|spread)\s*:\s*(Some\s*\(|ref\b)/.test(code) ||
				/\{[^}]*\b(stats|spread)\s*[,}][^}]*\.\./.test(code);
			if (!read) return;
			reads++;
			if (!allowed(rel, fn)) outside.push(`${rel}:${i + 1} (fn ${fn}): ${code.trim()}`);
		});
	}
	assert.ok(reads >= 5, `${reads} reads found`);
	assert.deepEqual(outside, []);
});

/** Every legal value of stat i (0..5) of a species: Stat Points 0..32 with a lowering, neutral or raising nature. */
function legalValues(species, i) {
	const natures = {1: ['Modest', 'Serious', 'Adamant'], 2: ['Lonely', 'Serious', 'Bold'], 3: ['Adamant', 'Serious', 'Modest'],
		4: ['Naughty', 'Serious', 'Calm'], 5: ['Brave', 'Serious', 'Timid']}[i];
	const out = new Set();
	for (const nature of natures) {
		for (let v = 0; v <= 32; v++) {
			const evs = {hp: 0, atk: 0, def: 0, spa: 0, spd: 0, spe: 0};
			evs[STATS[i]] = v;
			out.add(showdownStats(species, nature, evs)[i]);
		}
	}
	return [...out].sort((a, b) => a - b);
}

test('guaranteed range: equal to the minimum and maximum of Showdown\'s values over every legal value of the stat read', () => {
	const {SpreadReference} = require('../src/reference/spread');
	const diff = require('../src/calc/gen/differential');
	let checked = 0;
	const bad = [];
	for (let index = 0; checked < 15 && index < 400; index++) {
		const sit = diff.makeSituation({seed: 37, index});
		const input = sit.game.factInput(sit.viewer);
		const request = {attacker: sit.attacker, target: sit.target, move: sit.move, hit: sit.hit};
		const pair = calc().hiddenPair(input, request, {row: null, range: true});
		const r = pair.range;
		if (!pair.hidden || !r || r.notComputed || r.kind !== 'damage') continue;
		const m = /^(?:corners of|every value of) (\w+)$/.exec(r.method);
		if (!m) continue;
		const i = STATS.indexOf(m[1]);
		if (i < 1) continue;
		const slot = pair.hidden.role === 'attacker' ? sit.attacker : sit.target;
		const p = sit.battle.sides[Number(slot[1]) - 1].active['ab'.indexOf(slot[2])];
		if (p.speed !== p.getActionSpeed() && p.speed !== p.storedStats.spe) continue; // out of date (setSpread)
		const truth = STATS.map(s => p.storedStats[s] === undefined ? p.maxhp : p.storedStats[s]);
		truth[0] = p.maxhp;
		let lo = Infinity, hi = -Infinity, clo = Infinity, chi = -Infinity, otherKind = false, otherRandom = false;
		for (const v of legalValues(p.species.name, i)) {
			const stats = truth.slice();
			stats[i] = v;
			const ref = new SpreadReference(sit.battle, {slot}, {stats}).damage(request);
			if (ref.otherRandom) { otherRandom = true; break; }
			if (ref.kind !== 'damage') { otherKind = true; continue; }
			lo = Math.min(lo, ...ref.rolls); hi = Math.max(hi, ...ref.rolls);
			clo = Math.min(clo, ...ref.critRolls); chi = Math.max(chi, ...ref.critRolls);
		}
		if (otherRandom) continue;
		checked++;
		const ok = !otherKind && r.lo === lo && r.hi === hi && r.critLo === clo && r.critHi === chi;
		if (!ok && bad.length < 5) bad.push({index, method: r.method, range: r, ref: {lo, hi, clo, chi, otherKind}});
	}
	assert.ok(checked >= 15, `${checked} ranges checked`);
	assert.deepEqual(bad, []);
});

test('3.11e self-test: a planted leak of the opponent\'s true spreads is caught by the view pairs', () => {
	const r = require('../src/harness/calc_narrow').viewPairs({pairs: 5, seed: 10, plant: 'peek'});
	assert.equal(r.pairs, 5);
	assert.ok(r.differing > 0, 'the planted leak made pairs differ');
});

test('3.16b the independent recompute (vespasian/calc/probcheck.py) agrees with a small run\'s dump', async () => {
	const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'probcheck-'));
	const dump = path.join(dir, 'dump.jsonl');
	try {
		const r = await require('../src/harness/calc_narrow').run({games: 1, seed: 41, dumpPath: dump});
		assert.equal(r.passed, true);
		const py = path.join(ROOT, '.venv/bin/python');
		const out = spawnSync(fs.existsSync(py) ? py : 'python3', ['-m', 'vespasian.calc.probcheck', dump], {cwd: ROOT, encoding: 'utf8'});
		assert.equal(out.status, 0, out.stdout + out.stderr);
		const s = JSON.parse(out.stdout.trim().split('\n').pop());
		assert.equal(s.passed, true);
		assert.ok(s.records > 0, `${s.records} records`);
	} finally {
		fs.rmSync(dir, {recursive: true, force: true});
	}
});

test('reference narrowing: other random draws are answered with every outcome; a value that differs between them is undetermined', () => {
	const {SpreadReference, scriptedDraw} = require('../src/reference/spread');
	const make = valueOf => {
		const r = Object.create(SpreadReference.prototype);
		r.script = null;
		let runs = 0;
		r._one = function () {
			runs++;
			// two draws: a shuffle of two tied handlers (random(0, 2)) and a 1-in-3 chance (random(3))
			const a = scriptedDraw(this.script, 0, 2), b = scriptedDraw(this.script, 3);
			return {value: valueOf(a, b), dealt: valueOf(a, b), typeMod: 0};
		};
		return {r, runs: () => runs};
	};
	const same = make(() => 40);
	assert.deepEqual(same.r._every(null, {}, 0, false), {value: 40, dealt: 40, typeMod: 0});
	assert.equal(same.runs(), 6, 'every outcome (2 x 3) was tried');
	const differs = make((a, b) => (a === 1 && b === 2 ? 41 : 40));
	assert.ok(differs.r._every(null, {}, 0, false).undetermined);
});
