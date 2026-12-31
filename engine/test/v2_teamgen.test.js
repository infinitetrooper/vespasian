'use strict';
// MD V2 package W4: the pack as a team source (docs/v2-plan.md 1.4, 1.5 and 2.4). Written before the code.
// The tiny pack is tests/v2/fixtures/tiny-pack; its spread odds here are the stand-in tests/v2/fixtures/w4-odds.

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const zlib = require('node:zlib');
const {createHash} = require('node:crypto');
require('./helpers/tmp'); // os.tmpdir() is in the repo's tmp/
const {spawnSync} = require('node:child_process');
const {Teams, TeamValidator} = require('pokemon-showdown');
const {FORMAT_ID} = require('../src/config');
const teamgen = require('../src/teamgen');
const {loadSource, sourceFrom, teamFromPack} = require('../src/teamgen/pack');
const {validateTeam} = require('../src/teams');
const spreads = require('../src/teamgen/spreads');
const odds = require('../src/calc/odds');
const {Game} = require('../src/game');
const {RandomBot} = require('../src/bots/random');
const {decide} = require('../src/decide');
const {Rng} = require('../src/rng');

const ROOT = path.resolve(__dirname, '../..');
const PACK = 'tests/v2/fixtures/tiny-pack/pack.json.gz';
const BUCKETS = 'tests/v2/fixtures/w4-odds/buckets.json.gz';
const MIX = {top: 0.7, mutant: 0.2, legal: 0.1};
const SPREADS = {own: 0.7, species: 0.2, unusual: 0.1};
const TEAMSEEDS = path.join(ROOT, 'engine/src/harness/teamseeds.js');
const TEAMS5 = path.join(ROOT, 'engine/tools/teams5.js');
const BIT31 = 0x80000000;

const gunzip = file => JSON.parse(zlib.gunzipSync(fs.readFileSync(path.join(ROOT, file))));
const pack = gunzip(PACK);
const byId = new Map(pack.teams.map(t => [t.id, t]));
const source = loadSource(`pack:${PACK}`, {mix: MIX, spreads: SPREADS, buckets: BUCKETS});
const trainSeed = i => teamgen.derive('w4-train', i) & 0x7fffffff;
const heldoutSeed = i => (teamgen.derive('w4-heldout', i) | BIT31) >>> 0;
const spreadOf = s => spreads.spreadText(s.nature, s.evs);
const inGroup = (section, split) => pack.teams.filter(t => t.section === section && t.split === split);

function temp(t) {
	const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'v2-teamgen-'));
	t.after(() => fs.rmSync(dir, {recursive: true}));
	return dir;
}

/** Writes `obj` as gzip JSON with its .sha256 file, the way the pack and the odds are written. */
function write(dir, name, obj) {
	const data = zlib.gzipSync(JSON.stringify(obj));
	const sha = createHash('sha256').update(data).digest('hex');
	fs.writeFileSync(path.join(dir, name), data);
	fs.writeFileSync(path.join(dir, `${name}.sha256`), `${sha}  ${name}\n`);
	return {file: path.join(dir, name), sha};
}

/** A source made of a changed pack, with buckets that name it. */
function changed(dir, change, options = {}) {
	const p = structuredClone(pack);
	const b = gunzip(BUCKETS);
	change(p, b);
	const made = write(dir, 'pack.json.gz', p);
	if (b.stats_table_sha256.startsWith('pack:') && !options.otherPack) b.stats_table_sha256 = `pack:${made.sha}`;
	write(dir, 'buckets.json.gz', b);
	return loadSource(`pack:${made.file}`, {mix: MIX, spreads: SPREADS, ...options.load});
}

function run(...args) {
	const r = spawnSync(process.execPath, args, {cwd: os.tmpdir(), encoding: 'utf8', maxBuffer: 256 << 20});
	return {...r, lines: r.status === 0 ? r.stdout.trim().split('\n').map(l => JSON.parse(l)) : null};
}

test('without a source the teams are the ones from before W4, byte for byte', () => {
	const {record} = require('./fixtures/v2-teamgen/record');
	const before = require('./fixtures/v2-teamgen/before.json');
	assert.equal(before.full.length, 2000);
	assert.deepEqual(record(), before);
	assert.deepEqual(record({source: null}).full, before.full);
});

test('the same seed gives the same team, here and in another process', t => {
	const seeds = Array.from({length: 200}, (_, i) => (i % 2 ? heldoutSeed(i) : trainSeed(i)));
	const here = seeds.map(s => teamgen.teamFromSeed(s, {source}));
	assert.deepEqual(seeds.map(s => teamFromPack(s, source)).reverse(), here.slice().reverse());
	const r = run(TEAMSEEDS, '--seeds', [...seeds].reverse().join(','), '--source', `pack:${PACK}`,
		'--settings', settingsFile(temp(t)));
	assert.equal(r.status, 0, r.stderr);
	for (const [i, s] of seeds.entries()) assert.equal(r.lines[0].teams[s], Teams.pack(here[i].team));
});

function settingsFile(dir, change = () => {}) {
	const s = JSON.parse(fs.readFileSync(path.join(ROOT, 'models/md-v2.json')));
	Object.assign(s.teams, {pack: PACK, pack_sha256: null, mix: MIX});
	Object.assign(s.odds, {buckets: BUCKETS, buckets_sha256: null});
	change(s);
	const file = path.join(dir, 'settings.json');
	fs.writeFileSync(file, JSON.stringify(s));
	return file;
}

test('a seed with bit 31 set never gives a train team: 20,000 seeds', () => {
	for (let i = 0; i < 20000; i++) {
		const t = teamFromPack(heldoutSeed(i), source);
		assert.equal(t.split, 'heldout');
		assert.equal(byId.get(t.packId).split, 'heldout');
		assert.equal(byId.get(t.packId).section, t.source);
	}
});

test('50,000 train seeds: never a held-out team; section shares, team frequencies and spread kinds', () => {
	const n = 50000;
	const sections = {top: 0, mutant: 0, legal: 0};
	const kinds = {own: 0, species: 0, unusual: 0}, legal = {own: 0, species: 0, unusual: 0};
	const teams = new Map();
	for (let i = 0; i < n; i++) {
		const t = teamFromPack(trainSeed(i), source);
		assert.equal(t.split, 'train');
		assert.equal(byId.get(t.packId).split, 'train');
		assert.deepEqual([t.draws.teams, t.draws.spreadRedraws, t.draws.teamRedraws], [1, 0, 0]);
		sections[t.source]++;
		teams.set(t.packId, (teams.get(t.packId) || 0) + 1);
		for (const m of t.mons) (t.source === 'legal' ? legal : kinds)[m.spread]++;
	}
	for (const s of Object.keys(MIX)) assert.ok(Math.abs(sections[s] / n - MIX[s]) < 0.01, `${s} ${sections[s] / n}`);
	const share = (of, k) => of[k] / Object.values(of).reduce((a, b) => a + b);
	for (const k of Object.keys(SPREADS)) assert.ok(Math.abs(share(kinds, k) - SPREADS[k]) < 0.01, `${k} ${share(kinds, k)}`);
	// a random legal team has no own habit: that share goes to the row of the odds, the unusual share stays
	assert.equal(legal.own, 0);
	assert.ok(Math.abs(share(legal, 'unusual') - SPREADS.unusual) < 0.01, `unusual ${share(legal, 'unusual')}`);
	for (const t of pack.teams) {
		const p = t.split === 'train' ? MIX[t.section] * t.weight : 0;
		const seen = (teams.get(t.id) || 0) / n;
		assert.ok(Math.abs(seen - p) <= 5 * Math.sqrt(p * (1 - p) / n), `${t.id}: drawn ${seen}, weight ${p}`);
	}
});

test('the row of the odds holds the true spread as often for rare forms as for common ones', () => {
	const {rows} = gunzip(BUCKETS);
	const members = new Map(Object.entries(rows).map(([k, r]) => [k, new Set(r.flatMap(b => b.members))]));
	const weight = new Map();
	for (const t of inGroup('top', 'train')) for (const f of t.forms) weight.set(f, (weight.get(f) || 0) + t.weight);
	const order = [...weight.keys()].sort((a, b) => weight.get(a) - weight.get(b));
	const quarter = new Map(order.map((f, i) => [f, Math.floor(4 * i / order.length)]));
	for (const seedOf of [trainSeed, heldoutSeed]) {
		const drawn = [0, 0, 0, 0], inRow = [0, 0, 0, 0];
		for (let i = 0; i < 20000; i++) {
			const t = teamFromPack(seedOf(i), source);
			if (t.split === 'heldout' && t.source !== 'legal') continue;  // its own spreads are in no row on purpose
			t.mons.forEach((m, k) => {
				const q = quarter.get(byId.get(t.packId).forms[k]);
				drawn[q]++;
				inRow[q] += members.get(m.row).has(m.spreadText);
			});
		}
		for (let q = 0; q < 4; q++) assert.ok(inRow[q] / drawn[q] >= 0.85, `quarter ${q}: ${inRow[q] / drawn[q]}`);
	}
});

test('held-out teams: the mutants share goes to top, and every team follows its weight', () => {
	const n = 50000;
	const teams = new Map();
	for (let i = 0; i < n; i++) {
		const t = source.pick(new Rng(heldoutSeed(i)), 'heldout');
		teams.set(t.id, (teams.get(t.id) || 0) + 1);
	}
	const share = {top: MIX.top + MIX.mutant, legal: MIX.legal};
	for (const t of pack.teams) {
		const p = t.split === 'heldout' ? share[t.section] * t.weight : 0;
		const seen = (teams.get(t.id) || 0) / n;
		assert.ok(Math.abs(seen - p) <= 5 * Math.sqrt(p * (1 - p) / n), `${t.id}: drawn ${seen}, weight ${p}`);
	}
});

test('every team is legal, and only its spreads can differ from the pack', () => {
	const validator = TeamValidator.get(FORMAT_ID);
	let ownOnly = 0;
	for (let i = 0; i < 3000; i++) {
		const t = teamFromPack(i % 2 ? heldoutSeed(i) : trainSeed(i), source);
		const v = validateTeam(t.team, validator);
		assert.ok(v.ok, v.problems);
		assert.deepEqual(v.team, t.team);
		const from = byId.get(t.packId);
		if (t.mons.every(m => m.spread === 'own')) {
			ownOnly++;
			assert.equal(Teams.pack(t.team), from.packed);
		}
		const now = Teams.pack(t.team).split(']').map(s => s.split('|'));
		for (const [k, was] of from.packed.split(']').map(s => s.split('|')).entries()) {
			if (t.mons[k].spread !== 'own') { was[5] = now[k][5]; was[6] = now[k][6]; }
			assert.deepEqual(now[k], was);
		}
	}
	assert.ok(ownOnly > 200);
});

test('each Pokemon says what it is and where its spread comes from', () => {
	const {rows, pool} = gunzip(BUCKETS);
	assert.deepEqual(source.pool, pool);
	const dex = TeamValidator.get(FORMAT_ID).dex;
	const seen = {own: 0, species: 0, unusual: 0};
	for (let i = 0; i < 1000; i++) {
		const t = teamFromPack(trainSeed(i), source);
		const from = Teams.unpack(byId.get(t.packId).packed);
		assert.deepEqual(Object.keys(t).sort(), ['draws', 'mons', 'packId', 'seed', 'source', 'split', 'team', 'tier']);
		assert.equal(t.tier, byId.get(t.packId).tier);
		assert.equal(t.seed, trainSeed(i));
		t.mons.forEach((m, k) => {
			seen[m.spread]++;
			assert.deepEqual(Object.keys(m), ['species', 'pool', 'row', 'spread', 'spreadText', 'attack', 'itemFrom']);
			assert.equal(m.species, t.team[k].species);
			assert.equal(dex.toID(m.pool), byId.get(t.packId).forms[k]);
			assert.equal(m.row, odds.rowOf(m.species, source.table));
			assert.equal(m.pool, m.row);
			assert.equal(m.itemFrom, null);
			assert.equal(m.spreadText, spreadOf(t.team[k]));
			if (m.spread === 'own') assert.equal(m.spreadText, spreadOf(from[k]));
			if (m.spread === 'species') assert.ok(rows[m.row].some(b => b.members.includes(m.spreadText)), m.spreadText);
			if (m.spread === 'unusual') assert.deepEqual(spreads.checkUnusual(t.team[k], m.attack), []);
			else assert.equal(m.attack, null);
		});
	}
	assert.ok(Math.min(...Object.values(seen)) > 100);
});

test('a species spread: the bucket by its weight, the spread inside it as often as train teams run it', () => {
	const {rows} = gunzip(BUCKETS);
	// the own spreads of the train teams, counted here from the pack itself
	const run = new Map();
	for (const t of pack.teams) {
		if (t.split !== 'train' || t.section === 'legal') continue;
		Teams.unpack(t.packed).forEach(s => {
			const key = `${s.species}|${spreadOf(s)}`;
			run.set(key, (run.get(key) || 0) + MIX[t.section] * t.weight);
		});
	}
	const rng = new Rng(77);
	const n = 20000;
	const most = Object.keys(rows).sort((a, b) => rows[b].reduce((x, y) => x + y.members.length, 0) -
		rows[a].reduce((x, y) => x + y.members.length, 0)).slice(0, 8);
	for (const row of most) {
		const drawn = new Map();
		for (let i = 0; i < n; i++) {
			const d = source.speciesSpread(row, rng);
			const text = spreads.spreadText(d.nature, d.evs);
			drawn.set(text, (drawn.get(text) || 0) + 1);
		}
		const mass = rows[row].flatMap(b => b.members).map(m => run.get(`${row}|${m}`)).filter(Boolean);
		for (const b of rows[row]) {
			const weigh = b.members.map(m => run.get(`${row}|${m}`) || Math.min(...mass));
			const total = weigh.reduce((x, y) => x + y);
			b.members.forEach((m, k) => {
				const p = b.weight * weigh[k] / total;
				assert.ok(Math.abs((drawn.get(m) || 0) / n - p) <= 5 * Math.sqrt(p * (1 - p) / n) + 1e-9, `${row} ${m}`);
			});
		}
	}
});

test('the shares of the settings are the ones used', () => {
	const only = loadSource(`pack:${PACK}`, {mix: {top: 0, mutant: 1, legal: 0}, spreads: {own: 0, species: 0, unusual: 1}, buckets: BUCKETS});
	for (let i = 0; i < 100; i++) {
		const t = teamFromPack(trainSeed(i), only);
		assert.equal(t.source, 'mutant');
		assert.ok(t.mons.every(m => m.spread === 'unusual'));
		assert.equal(teamFromPack(heldoutSeed(i), only).source, 'top');
	}
	assert.equal(loadSource(`pack:${PACK}`, {mix: MIX, spreads: SPREADS, buckets: BUCKETS}), source);        // cached
	assert.equal(loadSource(`pack:${path.join(ROOT, PACK)}`, {mix: MIX, spreads: SPREADS, buckets: BUCKETS}), source);
});

test('a refused spread is drawn again and a refused team is drawn again whole, both counted', t => {
	const bad = changed(temp(t), (p, b) => {
		// every row gets a spread over the limit, and the three heaviest teams of the pack are not legal
		for (const row of Object.values(b.rows)) {
			for (const x of row) x.weight /= 2;
			row.push({members: ['Jolly:32/32/32/0/0/32'], weight: 0.5, rep: 'Jolly:32/32/32/0/0/32'});
		}
		const heaviest = p.teams.filter(x => x.section === 'top' && x.split === 'train').sort((x, y) => y.weight - x.weight).slice(0, 3);
		for (const heavy of heaviest) {
			const sets = heavy.packed.split(']');
			sets[1] = sets[1].replace(/^([^|]*\|[^|]*\|)[^|]*/, `$1${sets[0].split('|')[2]}`);       // the same item twice
			heavy.packed = sets.join(']');
		}
	});
	const validator = TeamValidator.get(FORMAT_ID);
	const total = {spreadRedraws: 0, teamRedraws: 0, species: 0};
	for (let i = 0; i < 600; i++) {
		const x = teamFromPack(trainSeed(i), bad);
		assert.ok(validateTeam(x.team, validator).ok);
		assert.equal(x.draws.teams, 1 + x.draws.teamRedraws);
		assert.equal(Object.values(x.draws.reasons).reduce((a, b) => a + b, 0), x.draws.teamRedraws);
		total.spreadRedraws += x.draws.spreadRedraws;
		total.teamRedraws += x.draws.teamRedraws;
		total.species += x.mons.filter(m => m.spread === 'species').length;
	}
	assert.ok(total.teamRedraws > 5, JSON.stringify(total));
	assert.ok(total.spreadRedraws > total.species / 2, JSON.stringify(total));      // about one more draw for each
});

test('a source is refused when it is not what it says', t => {
	const load = (spec, o) => () => loadSource(spec, {mix: MIX, spreads: SPREADS, buckets: BUCKETS, ...o});
	const same = () => {};
	const dir = () => temp(t);
	assert.throws(load(PACK), /pack:/);
	assert.throws(load('pack:no/such/pack.json.gz'), /no\/such/);
	assert.throws(load(`pack:${PACK}`, {mix: {top: 0.7, mutant: 0.2, legal: 0.2}}), /mix.*sum/);
	assert.throws(load(`pack:${PACK}`, {mix: {top: 0.7, mutant: 0.3}}), /mix/);
	assert.throws(load(`pack:${PACK}`, {spreads: {own: 1.5, species: -0.5, unusual: 0}}), /spreads/);
	assert.throws(load(`pack:${PACK}`, {buckets: 'data/bucket-table.json.gz'}), /bucket-table.json.gz.sha256/);
	assert.throws(() => changed(dir(), same, {otherPack: true}), /another pack/);
	assert.throws(() => changed(dir(), p => { p.showdown_commit = 'x'; }), /showdown_commit/);
	assert.throws(() => changed(dir(), p => { p.format = 'x'; }), /format/);
	assert.throws(() => changed(dir(), (p, b) => { p.name = 'no-absol'; b.pool = b.pool.filter(x => x !== 'Absol'); }), /absol/i);
	assert.throws(() => changed(dir(), p => { p.teams = p.teams.filter(x => x.section !== 'mutant'); }), /mutant/);
	assert.throws(() => changed(dir(), p => { p.teams[0].weight += 0.5; }), /sum to/);
	const d = dir();
	const good = changed(d, same);
	assert.equal(good.pool.length, 289);                      // the odds beside the pack are found
	fs.appendFileSync(path.join(d, 'pack.json.gz'), 'x');
	assert.throws(load(`pack:${d}/pack.json.gz`), /sha256/);
	fs.rmSync(path.join(d, 'pack.json.gz.sha256'));
	assert.throws(load(`pack:${d}/pack.json.gz`), /sha256/);
	assert.throws(() => teamgen.teamFromSeed(1, {source, pool: ['Absol']}), /pool/);
	assert.throws(() => teamgen.teamFromSeed(-1, {source}), /32-bit/);
	assert.throws(() => teamgen.teamFromSeed(2 ** 32, {source}), /32-bit/);
});

test('settings: the pack, the shares and the odds of a model settings file', t => {
	const dir = temp(t);
	const sha = file => createHash('sha256').update(fs.readFileSync(path.join(ROOT, file))).digest('hex');
	const from = change => sourceFrom(`pack:${PACK}`, settingsFile(dir, change));
	assert.equal(from(), source);
	const other = from(s => { s.teams.mix = {top: 1, mutant: 0, legal: 0}; });
	assert.equal(teamFromPack(trainSeed(1), other).source, 'top');
	assert.equal(from(s => { s.teams.pack_sha256 = sha(PACK); s.odds.buckets_sha256 = sha(BUCKETS); }), source);
	assert.throws(() => from(s => { s.teams.pack_sha256 = '0'.repeat(64); }), /pack_sha256/);
	assert.throws(() => from(s => { s.odds.buckets_sha256 = '0'.repeat(64); }), /buckets_sha256/);
	assert.throws(() => from(s => { s.teams.pack = 'data/packs/other/pack.json.gz'; }), /other/);
	assert.throws(() => sourceFrom(`pack:${PACK}`, path.join(ROOT, 'models/md-v1.json')), /generator/);
});

test('teamseeds.js --source: teams, sections and meta', t => {
	const settings = settingsFile(temp(t));
	const seeds = [trainSeed(1), trainSeed(2), heldoutSeed(1), heldoutSeed(2)];
	const r = run(TEAMSEEDS, '--seeds', seeds.join(','), '--source', `pack:${PACK}`, '--settings', settings);
	assert.equal(r.status, 0, r.stderr);
	const out = r.lines[0];
	for (const s of seeds) {
		const x = teamFromPack(s, source);
		assert.equal(out.teams[s], Teams.pack(x.team));
		assert.equal(out.sources[s], x.source);
		assert.deepEqual(out.meta[s], {section: x.source, split: x.split, tier: x.tier, packId: x.packId});
	}
	assert.equal(out.pool, `pack:${PACK}`);
	assert.deepEqual(out.source, source.info);
	assert.deepEqual(out.draws, {teams: 4, spreadRedraws: 0, teamRedraws: 0, reasons: {}});
	const refused = (...args) => assert.notEqual(run(TEAMSEEDS, '--seeds', '1', ...args).status, 0);
	refused('--source', `pack:${PACK}`, '--settings', settings, '--pool', 'top25');
	refused('--settings', settings);
	refused('--source');
	refused('--source', 'pack:no/such.json.gz');
});

test('teams5.js stream --source: one split, train unless asked', t => {
	const settings = settingsFile(temp(t));
	const stream = (...args) => run(TEAMS5, 'stream', '--seed', '9', '--source', `pack:${PACK}`, '--settings', settings, ...args);
	for (const [args, split] of [[[], 'train'], [['--split', 'heldout'], 'heldout']]) {
		const r = stream('--count', '40', ...args);
		assert.equal(r.status, 0, r.stderr);
		const gen = new teamgen.TeamGenerator({seed: 9, source, split});
		for (const [i, line] of r.lines.entries()) {
			const x = gen.next();
			assert.deepEqual(line, {i, seed: x.seed, packed: Teams.pack(x.team), species: x.mons.map(m => m.pool),
				source: x.source, meta: {section: x.source, split, tier: x.tier, packId: x.packId}});
			assert.equal(line.packed, Teams.pack(teamFromPack(line.seed, source).team));
		}
	}
	const abs = stream('--count', '3', '--require-any', 'Absol,Rotom-Wash');
	assert.equal(abs.status, 0, abs.stderr);
	for (const l of abs.lines) assert.ok(l.species.includes('Absol') || l.species.includes('Rotom-Wash'));
	assert.notEqual(stream('--count', '1', '--pool', 'Absol').status, 0);
	assert.notEqual(stream('--count', '1', '--require-any', 'Mewtwo').status, 0);
	assert.notEqual(stream('--count', '1', '--split', 'both').status, 0);
	assert.notEqual(run(TEAMS5, 'stream', '--seed', '9', '--count', '1', '--split', 'train').status, 0);
	assert.notEqual(run(TEAMS5, 'stream', '--seed', '9', '--count', '1', '--settings', settings).status, 0);
});

test('TeamGenerator over a pack: names and counts', () => {
	const gen = new teamgen.TeamGenerator({seed: 5, source});
	const teams = Array.from({length: 100}, () => gen.next());
	assert.deepEqual(gen.pool, source.pool);
	assert.equal(gen.stats.teams, 100);
	assert.equal(gen.stats.draws, 100);
	for (const k of ['top', 'mutant', 'legal']) {
		const of = teams.filter(x => x.source === k);
		assert.equal(gen.stats.byPart[k], of.length);
		assert.equal(gen.stats.mons[k], 6 * of.length);
		assert.equal(gen.stats.unusual[k], of.flatMap(x => x.mons).filter(m => m.spread === 'unusual').length);
	}
	assert.throws(() => new teamgen.TeamGenerator({seed: 5, split: 'heldout'}), /split/);
	assert.throws(() => new teamgen.TeamGenerator({seed: 5, source, pool: ['Absol']}), /pool/);
});

test('games with pack teams end, and their records hold the teams that were given', () => {
	for (let i = 0; i < 20; i++) {
		const teams = {p1: Teams.pack(teamFromPack(trainSeed(2 * i), source).team),
			p2: Teams.pack(teamFromPack(heldoutSeed(2 * i + 1), source).team)};
		const g = new Game({gameId: `w4-${i}`, seed: i, teams});
		const bots = {p1: new RandomBot({seed: 2 * i}), p2: new RandomBot({seed: 2 * i + 1})};
		while (!g.ended) for (const side of g.waiting()) decide(g, side, bots[side]);
		assert.equal(g.refusals.invalid, 0);
		assert.deepEqual(g.record().teams, teams);
	}
});

test('the rules kept for the validator are the objects Showdown would make each time', () => {
	const {validator} = loadSource('pack:data/packs/md-v2/pack.json.gz');
	const {formats} = validator.dex;
	const kept = [...validator.ruleTable.keys()].map(r => formats.get(r)).filter(r => r.exists);
	assert.ok(kept.length > 5);
	const shown = r => JSON.stringify(r, (k, v) => (typeof v === 'function' ? String(v) : k === 'ruleTable' ? undefined : v));
	for (const rule of kept) {
		assert.equal(formats.get(rule.id), rule);
		formats.rulesetCache.delete(rule.id);
		const fresh = formats.get(rule.id);
		formats.rulesetCache.set(rule.id, rule);
		assert.notEqual(fresh, rule);
		assert.equal(shown(fresh), shown(rule));
	}
});
