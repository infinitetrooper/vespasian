'use strict';
// V2, package W8 (docs/v2-plan.md 2.7): input profiles in a real game worker, the combined bucket table, and the closed
// path in games. The worker runs as its own process; tests/v2/worker_drive.js plays the Python end.
//
// The teams come from version 1's generator and from the tiny pack; the profile md-v1 has version 1's table and takes the
// old closed path, tiny has the tiny pack's odds and beliefs.

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const zlib = require('node:zlib');
require('./helpers/tmp'); // os.tmpdir() is in the repo's tmp/
const {Teams} = require('pokemon-showdown');
const {Game} = require('../src/game');
const {Rng} = require('../src/rng');
const {gameShuffle} = require('../src/shuffle');
const odds = require('../src/calc/odds');
const {factsText} = require('../src/calc/index');
const {FactSession} = require('../src/calc/session');
const P = require('../src/harness/closed_play');
const D = require('../../tests/v2/worker_drive');

const V1 = 'data/bucket-table.json.gz', PACK = 'tests/v2/fixtures/tiny-pack';
const PROFILES = {'md-v1': {buckets: V1, sets: null, closed: 'neutral'},
	tiny: {buckets: `${PACK}/buckets.json.gz`, sets: `${PACK}/sets.json.gz`, closed: 'believed'}};
const config = ({echo = true, purpose = 'evaluation', ...more} = {}) => ({facts: D.FACTS, encoder: {rules: 'open', purpose, echo},
	profiles: PROFILES, defaultProfile: 'tiny', ...more});
const TINY_TEAMS = P.packTeams().map(t => Teams.pack(t));
const foeOf = s => (s === 'p1' ? 'p2' : 'p1');

function* packGames({count, seed, rules, inputs = null, players = {p1: 'py', p2: 'py'}, name = 'k'}) {
	const rng = new Rng(seed);
	for (let i = 0; i < count; i++) {
		const m = {g: `${name}${i}`, seed: rng.u32(), teams: {p1: TINY_TEAMS[rng.int(TINY_TEAMS.length)], p2: TINY_TEAMS[rng.int(TINY_TEAMS.length)]},
			players, botSeeds: {p1: i, p2: i + 1}, shuffle: true, rules: Array.isArray(rules) ? rules[i % rules.length] : rules};
		if (inputs) m.inputs = inputs;
		yield m;
	}
}

/** The same answer for a decision whatever the inputs are: by game, player, round and how often it was asked. */
function sameChoices() {
	const asked = new Map();
	return m => {
		const key = `${m.g.replace(/^[a-z]+/, '')}|${m.s}|${m.rq}`;
		asked.set(key, (asked.get(key) || 0) + 1);
		return D.number(`${key}|${asked.get(key)}`) % m.n;
	};
}
const ended = r => {
	assert.equal(r.code, 0, r.stderr);
	for (const e of r.ends) assert.ok(['win', 'tie', 'turncap'].includes(e.reason), `${e.g}: ${e.reason} ${r.stderr.slice(0, 600)}`);
	return r;
};
const decides = (r, g, s = null) => r.frames.filter(m => m.t === 'decide' && m.g === g && (s === null || m.s === s));

test('without profiles every frame is the one recorded before W8', async () => {
	assert.deepEqual(await D.recordedRuns(), JSON.parse(fs.readFileSync(D.FIXTURE, 'utf8')));
});

test('a combined table gives each view the facts of its own table', () => {
	const kit = P.setup(), calc = kit.calc;
	const views = odds.loadTables(Object.entries(PROFILES).map(([name, p]) => ({name, file: p.buckets})));
	const plain = Object.fromEntries(Object.entries(PROFILES).map(([name, p]) => [name, odds.loadTable(path.resolve(__dirname, '../..', p.buckets))]));
	assert.equal(views['md-v1'].shared, views.tiny.shared);
	assert.equal(odds.rowOf('Garchomp', views.tiny), 'tiny/Garchomp');
	assert.deepEqual(odds.weightsOf(views.tiny, 'tiny/Garchomp'), odds.weightsOf(plain.tiny, 'Garchomp'));
	const texts = {};
	const tables = {combined: views, plain};
	for (const [kind, of] of Object.entries(tables)) {
		texts[kind] = [];
		for (const name of Object.keys(PROFILES)) {
			const session = new FactSession({calc, table: of[name], costCounters: false});
			for (const m of D.seededGames({count: 24, seed: 8101})) {
				const game = new Game({gameId: m.g, seed: m.seed, teams: m.teams}), rng = new Rng(m.seed);
				const n = session.startGame(game);
				while (!game.ended) {
					const side = game.waiting()[0], list = game.legal(side).actions;
					if (list.length > 1) texts[kind].push(session.decide(game, side).text + JSON.stringify(n.narrowing(side).snapshot()));
					game.choose(side, list[rng.int(list.length)].choice);
				}
				assert.equal(n.errors, 0, n.lastError);
			}
		}
	}
	const positions = texts.plain.length / 2;
	assert.ok(positions >= 500, `${positions} positions for each table`);
	assert.equal(texts.combined.length, texts.plain.length);
	assert.equal(texts.plain.filter((t, i) => t !== texts.combined[i]).length, 0);
	assert.ok(texts.plain.slice(0, positions).some((t, i) => t !== texts.plain[positions + i]), 'the two tables give different facts');
});

test('going from view to view loads nothing', () => {
	const kit = P.setup();
	const views = odds.loadTables(Object.entries(PROFILES).map(([name, p]) => ({name, file: p.buckets})));
	const game = new Game({gameId: 'v', seed: 5, teams: {p1: TINY_TEAMS[0], p2: TINY_TEAMS[1]}});
	const input = game.factInput('p1');
	let loads = 0;
	const calc = {...kit.calc, loadBuckets: x => { loads++; return kit.calc.loadBuckets(x); }, loadFactData: (...x) => { loads++; return kit.calc.loadFactData(...x); }};
	factsText(calc, input, {table: views.tiny});
	loads = 0;
	const seen = new Set();
	for (let i = 0; i < 10000; i++) {
		const table = i % 2 ? views.tiny : views['md-v1'];
		odds.attach(calc, table);
		if (i % 100 < 2) seen.add(factsText(calc, input, {table}).text);
	}
	assert.equal(loads, 0);
	assert.ok(seen.size <= 2);
});

test('loadTables: one file is the plain table, a file twice is one view, and bad names are refused', () => {
	const file = PROFILES.tiny.buckets;
	const one = odds.loadTables([{name: 'a', file}, {name: 'b', file}]);
	assert.equal(one.a, odds.loadTable(path.resolve(__dirname, '../..', file)));
	assert.equal(one.a, one.b);
	const three = odds.loadTables([{name: 'a', file}, {name: 'b', file: V1}, {name: 'c', file}]);
	assert.equal(three.a, three.c);
	assert.equal(three.a.prefix, 'a/');
	assert.throws(() => odds.loadTables([{name: 'a/b', file}]), /bad name/);
	assert.throws(() => odds.loadTables([{name: 'a', file}, {name: 'a', file: V1}]), /two tables/);
	assert.throws(() => odds.loadTables([]), /no table/);
});

test('two tables of one pack with different weights do not clash', () => {
	const calc = P.setup().calc;
	const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'w8-'));
	const first = path.resolve(__dirname, '../..', PROFILES.tiny.buckets), second = path.join(dir, 'buckets.json.gz');
	const other = JSON.parse(zlib.gunzipSync(fs.readFileSync(first)).toString('utf8'));
	// the same pack and names, the buckets of every row the other way round and one form gone
	for (const buckets of Object.values(other.rows)) buckets.reverse();
	other.pool = other.pool.filter(n => n !== 'Pikachu');
	delete other.rows.Pikachu;
	fs.writeFileSync(second, zlib.gzipSync(JSON.stringify(other)));
	const a = odds.loadTable(first), b = odds.loadTable(second);
	assert.equal(a.stats_table_sha256, b.stats_table_sha256);
	assert.deepEqual([odds.rowOf('Pikachu', a), odds.rowOf('Pikachu', b)], ['Pikachu', null]);
	const row = 'Garchomp';
	assert.ok(b.rows[row].length > 5);
	const reps = table => odds.memberStats(odds.attach(calc, table), row, 'garchomp').map(x => JSON.stringify(x));
	const one = reps(a);
	assert.deepEqual(reps(b), one.slice().reverse());
	assert.deepEqual(reps(a), one);
	const v = odds.loadTables([{name: 'x', file: first}, {name: 'y', file: second}]);
	odds.attach(calc, v.x);
	assert.deepEqual(odds.memberStats(calc, `y/${row}`, 'garchomp').map(x => JSON.stringify(x)), one.slice().reverse());
	fs.rmSync(dir, {recursive: true});
});

test('each player gets the inputs of its own profile, and the choices are the same', async () => {
	const games = [...D.seededGames({count: 8, seed: 8201, rules: ['open', 'open', 'closed']})];
	const play = async inputs => ended(await D.drive({config: config(), answer: sameChoices(), games: games.map(m => ({...m, inputs}))}));
	const [mixed, v1, tiny] = [await play({p1: 'md-v1', p2: 'tiny'}), await play({p1: 'md-v1', p2: 'md-v1'}), await play({p1: 'tiny', p2: 'tiny'})];
	let compared = 0, different = 0;
	for (const e of mixed.ends) {
		const trace = r => r.ends.find(x => x.g === e.g).trace.map(t => [t.s, t.rq, t.choice, t.outcome]);
		assert.deepEqual(trace(mixed), trace(v1));
		assert.deepEqual(trace(mixed), trace(tiny));
		for (const [s, own, other] of [['p1', v1, tiny], ['p2', tiny, v1]]) {
			const a = decides(mixed, e.g, s), b = decides(own, e.g, s), c = decides(other, e.g, s);
			assert.equal(a.length, b.length);
			a.forEach((m, i) => {
				assert.deepEqual(m.facts, b[i].facts);
				assert.deepEqual(m.obs4, b[i].obs4);
				assert.equal(Buffer.compare(m.enc, b[i].enc), 0);
				compared++;
				if (JSON.stringify(m.facts) !== JSON.stringify(c[i].facts)) different++;
			});
		}
	}
	assert.ok(compared > 150 && different > compared / 4, `${compared} compared, ${different} with other facts under the other profile`);
});

test('a closed game through the worker: the inputs are BotPlayer\'s own on the same lines', async () => {
	const kit = P.setup();
	const games = [...packGames({count: 8, seed: 8301, rules: 'closed'})];
	const r = ended(await D.drive({config: config({purpose: 'training'}), games}));
	let blocks = 0, hidden = 0;
	for (const m of games) {
		const game = new Game({gameId: m.g, seed: m.seed, teams: gameShuffle(m.teams, m.seed)});
		const seats = {p1: new P.Seat(kit, game, 'p1'), p2: new P.Seat(kit, game, 'p2')};
		const frames = decides(r, m.g);
		for (const step of r.ends.find(e => e.g === m.g).trace) {
			const d = seats[step.s].look();
			assert.deepEqual(d.legal, game.legal(step.s).actions.map(a => a.choice));
			if (d.n > 1) {
				const f = frames.find(x => x.q === step.q);
				assert.deepEqual([f.n, f.kind, f.tk], [d.n, d.kind, d.tk]);
				assert.deepEqual(f.obs4, JSON.parse(JSON.stringify(d.obs4)));
				assert.deepEqual(f.facts, JSON.parse(d.facts));
				assert.deepEqual(f.opts4, d.opts4);
				const want = f.hidden ? kit.encoder.encodeText(JSON.stringify(d.obs4), JSON.stringify(d.opts4), d.facts, true) : d.block;
				assert.equal(Buffer.compare(f.enc, want), 0);
				blocks++;
				if (f.hidden) hidden++;
			}
			seats[step.s].choose(step.choice);
		}
	}
	assert.ok(blocks > 150 && hidden > 0 && hidden < blocks, `${blocks} blocks, ${hidden} with hidden names`);
	assert.equal(r.stats.closed.decisions, blocks);
	assert.equal(r.stats.closed.narrowingErrors, 0);
});

test('nothing the opponent has not shown is in a closed frame: a planted item, and the sheet line', async () => {
	// Two stones of Pokemon that are not in these teams: no list of the set odds has them, so no belief can name them.
	// A line can show one (Thief, Knock Off, Frisk): from then on the player knows it.
	const [canary, other] = ['Abomasite', 'Absolite'], id = 'abomasite';
	const sets = JSON.parse(zlib.gunzipSync(fs.readFileSync(P.FILES.sets)).toString('utf8'));
	assert.ok(!Object.values(sets.species).some(s => s.items.some(x => x[0] === id) || s.sets.some(x => x.item === id)));
	const plant = (packed, item) => Teams.pack(Teams.unpack(packed).map((s, i) => ({...s, item: i ? '' : item})));
	const games = [...packGames({count: 10, seed: 8401, rules: 'closed'})];
	const says = m => JSON.stringify({...m, enc: null}).toLowerCase().replace(/[^a-z0-9]+/g, '').includes(id);
	const run = async item => ended(await D.drive({config: config(), answer: sameChoices(),
		games: games.map(m => ({...m, teams: {p1: m.teams.p1, p2: plant(m.teams.p2, item)}}))}));
	const r = await run(canary), frames = r.frames.filter(m => m.t === 'decide'), p1 = frames.filter(m => m.s === 'p1');
	const shownFrom = new Map(); // game -> the first decision (its q) by which a line had shown p1 the item
	for (const m of games) {
		const game = new Game({gameId: m.g, seed: m.seed, teams: gameShuffle({p1: m.teams.p1, p2: plant(m.teams.p2, canary)}, m.seed)});
		for (const step of r.ends.find(e => e.g === m.g).trace) {
			const shown = game.viewLines('p1').some(l => l.includes(canary) && !l.startsWith('|showteam|'));
			if (shown && !shownFrom.has(m.g) && step.q) shownFrom.set(m.g, step.q);
			game.choose(step.s, step.choice);
		}
	}
	const before = m => !(m.q >= shownFrom.get(m.g)), unseen = p1.filter(before); // (a shown one may be gone: Fling, Knock Off)
	assert.ok(unseen.length > 80 && shownFrom.size < 4, `${unseen.length} decisions, shown in ${shownFrom.size} games`);
	assert.equal(unseen.filter(says).length, 0);
	assert.ok(frames.filter(m => m.s === 'p2' && before(m)).every(says), 'its owner sees it');
	assert.ok(p1.every(m => m.obs4.opp.every(o => o.belief)));
	// with another stone in its place, nothing that p1 is given changes
	const again = (await run(other)).frames.filter(m => m.t === 'decide' && m.s === 'p1');
	const same = list => D.frameHash(list.filter(m => !shownFrom.has(m.g)).map(m => ({...m, q: 0, f: 0})));
	assert.equal(same(again), same(p1));
});

test('a believed player is never handed the opponent\'s sheet line', () => {
	const {load, BelievedSeat} = require('../src/profiles');
	const kit = P.setup();
	const p = load({profiles: PROFILES, defaultProfile: 'tiny'}, kit);
	const game = new Game({gameId: 's', seed: 9, teams: {p1: TINY_TEAMS[2], p2: TINY_TEAMS[3]}});
	const seat = new BelievedSeat({profile: p.byName.tiny, calc: kit.calc, encoder: kit.encoder, game, side: 'p2', hidden: false});
	const fed = [];
	const feed = seat.bot.feed.bind(seat.bot);
	seat.bot.feed = lines => { fed.push(...lines); feed(lines); };
	seat.look();
	assert.ok(game.viewLines('p2').some(l => l.startsWith('|showteam|p1|')));
	assert.ok(fed.length > 5 && !fed.some(l => l.startsWith('|showteam|p1|')));
});

test('a closed game with a neutral profile takes the old path', async () => {
	const games = [...D.seededGames({count: 4, seed: 8501, rules: 'closed'})];
	const old = ended(await D.drive({config: {facts: D.FACTS, encoder: {rules: 'open', purpose: 'evaluation', echo: true}}, games}));
	const now = ended(await D.drive({config: config({defaultProfile: 'md-v1'}), games}));
	assert.equal(D.frameHash(now.frames), D.frameHash(old.frames));
	assert.ok(old.frames.filter(m => m.t === 'decide').every(m => m.obs4.opp.every(o => o.belief === undefined)));
	assert.equal(now.stats.closed.decisions, 0);
});

test('wrong profiles stop the worker, and a game with a wrong name does not start', async () => {
	const none = [];
	const refused = async (more, why) => {
		const r = await D.drive({config: {...config(), ...more}, games: none});
		assert.equal(r.code, 4, r.stderr);
		assert.match(r.stderr, why);
	};
	await refused({defaultProfile: 'md-v9'}, /md-v9/);
	await refused({profiles: {x: {buckets: V1, sets: null, closed: 'believed'}}, defaultProfile: 'x'}, /no sets file/);
	await refused({profiles: {x: {buckets: V1, sets: null, closed: 'hidden'}}, defaultProfile: 'x'}, /neutral.*believed/);
	await refused({profiles: {x: {buckets: V1, buckets_sha256: '0'.repeat(64), sets: null, closed: 'neutral'}}, defaultProfile: 'x'}, /sha256/);
	await refused({facts: undefined}, /calculator/);
	const [game] = packGames({count: 1, seed: 1, rules: 'open'});
	const r = await D.drive({config: config(), games: [{...game, inputs: {p1: 'md-v9', p2: 'tiny'}}]});
	assert.deepEqual([r.ends[0].reason, /no profile md-v9/.test(r.stderr)], ['crash', true]);
	const r2 = await D.drive({config: {facts: D.FACTS, encoder: {}}, games: [{...game, inputs: {p1: 'tiny', p2: 'tiny'}}]});
	assert.deepEqual([r2.ends[0].reason, /no profiles/.test(r2.stderr)], ['crash', true]);
});

test('200 mixed games, half of them closed, end without an error', async () => {
	const r = ended(await D.drive({config: config({echo: false}), inFlight: 16, games: packGames({count: 200, seed: 8601, rules: ['open', 'closed']}),
		onFrame: () => {}}));
	const {c, closed, facts} = r.stats;
	assert.equal(r.ends.length, 200);
	assert.deepEqual([c.crashes, c.hangs, c.lost, c.factErrors, c.encodeErrors, closed.narrowingErrors, facts.narrowingErrors], [0, 0, 0, 0, 0, 0, 0]);
	// the encoder's blocks (18 KB each, more than 100 MiB in all) are let go while the worker plays
	assert.ok(r.stats.external < 80 * 1024 * 1024, `${r.stats.external} bytes outside the heap`);
	assert.ok(closed.decisions > 2000 && c.factDecisions > 1.5 * closed.decisions, JSON.stringify([c.factDecisions, closed]));
});
