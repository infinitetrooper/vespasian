'use strict';
// Look-ahead, package LA5: closed sheets by V2's guesses, and one bucket table per seat. The full counts are run by
// engine/tools/lookahead_leak.js (docs/verification/look-ahead/LA5.md).

const assert = require('node:assert/strict');
const leak = require('../src/harness/lookahead_leak');
const closed = require('../src/harness/lookahead_closed');
const {loadCalc, loadEncoder} = require('../src/harness/bot_inputs');
const {Seat, breathe} = require('../src/harness/closed_play');
const {Game} = require('../src/game');
const {Rng} = require('../src/rng');
const {derive} = require('../src/teamgen');
const {fromPlayer} = require('../src/lookahead/root');
const {drawSets, sampleHidden, HiddenError} = require('../src/lookahead/world');
const {buildWorld, closedInput} = require('../src/lookahead/build');
const {seats} = require('../src/lookahead/closed');
const lookahead = require('../src/lookahead');
const calcOdds = require('../src/calc/odds');
const {believeTeam} = require('../src/belief');

const kit = leak.forClosed();
const encoder = loadEncoder();
const plain = r => JSON.stringify({...r, ms: 0});
const cfgOf = (text, over = {}) => ({...leak.runCfg(text, {depth: 1}), ...over});
const open = (o = {}) => lookahead.open({calc: loadCalc(), encoder, evaluate: leak.fakeModel(1).evaluate, table: kit.table, odds: kit.odds, ...o});

/** Turn decisions of closed players: [{text, player, request}]. */
async function decisions(n, seed) {
	const out = [];
	for (let gi = 0; out.length < n; gi++) {
		const rng = new Rng(derive(seed, gi));
		const game = new Game({gameId: `la5t-${seed}-${gi}`, seed: derive(seed, 1000 + gi), teams: {p1: kit.team(rng), p2: kit.team(rng)}});
		const two = {p1: new Seat(kit, game, 'p1'), p2: new Seat(kit, game, 'p2')};
		while (!game.ended && out.length < n) {
			for (const s of game.waiting()) {
				const d = two[s].look();
				if (d.kind === 'move' && d.n > 1 && rng.int(3) === 0) {
					const text = fromPlayer(two[s].bot, two[s].request, {refused: game._refused[s].slice()});
					out.push({text, root: JSON.parse(text), game, me: s});
				}
			}
			for (const s of game.waiting()) if (!game.ended) while (!two[s].choose(rng.pick(game.legal(s).actions).choice).ok);
			await breathe();
		}
	}
	return out;
}
let some;
const test = process.env.LA5_TABLES ? () => {} : require('node:test');
if (process.env.LA5_TABLES) child(process.env.LA5_TABLES);

test('a closed player with beliefs writes a root text; its worlds are looked at at every depth', async () => {
	some = await decisions(40, 5);
	const la = open();
	const causes = {};
	let ran = 0;
	for (const [i, {text}] of some.entries()) {
		const r = await la.run(text, cfgOf(text, {depth: 1 + i % 3, worlds: 1 + i % 2}));
		if (r.skipped) causes[r.skipped] = (causes[r.skipped] || 0) + 1;
		else {
			ran++;
			assert.ok(r.worlds[0].table.flat().every(v => v === null || (v >= 0 && v <= 1)));
			assert.equal(plain(await la.run(text, cfgOf(text, {depth: 1 + i % 3, worlds: 1 + i % 2}))), plain(r), 'the same twice');
		}
	}
	assert.ok(ran >= 20, JSON.stringify(causes));
	assert.ok(Object.keys(causes).every(c => c.startsWith('unsupported:') && !/no-beliefs|no-odds/.test(c)), JSON.stringify(causes));
});

test('closed sheets need the set odds, and beliefs belong to closed sheets', async () => {
	const {text, root} = some[0];
	assert.equal((await open({odds: null}).run(text, cfgOf(text))).skipped, 'unsupported:closed-sheets:no-odds');
	assert.equal(root.rules, 'closed');
	assert.equal(root.beliefs.sets.length, 6);
	assert.deepEqual(root.beliefs.sets, believeTeam(kit.odds, root.beliefs.shown, {gasSeen: root.beliefs.gasSeen})
		.map(b => ({item: b.item, ability: b.ability, moves: b.moves.map(m => m.id)})));
});

test('further worlds: every drawn set agrees with what was shown, no item twice, stones only with their species, many different', () => {
	let other = 0, n = 0, choice = 0;
	for (const {root} of some) {
		const opp = root.side === 'p1' ? 'p2' : 'p1';
		const all = new Set();
		for (let i = 0; i < 25; i++) {
			const sets = drawSets(root, new Rng(i), kit.odds);
			const held = sets.map(s => s.item).filter(Boolean);
			assert.equal(new Set(held).size, held.length, 'Item Clause');
			sets.forEach((set, k) => {
				const s = root.beliefs.shown[k];
				if (s.item !== null) assert.equal(set.item, s.item);
				if (s.ability) assert.equal(set.ability, s.ability);
				else assert.ok(!s.ruledOut.includes(set.ability));
				assert.deepEqual(set.moves.slice(0, s.moves.length), s.moves);
				assert.ok(new Set(set.moves).size === set.moves.length && set.moves.length <= 4);
				const row = kit.odds.species[s.species];
				if (row && s.item === null && set.item) assert.ok(row.items.some(([id]) => id === set.item) || row.sets.some(x => x.item === set.item));
				if (s.item === null && /^choice(band|scarf|specs)$/.test(set.item)) {
					choice++;
					const t = root.timers.mons[opp][k];
					assert.ok(!t || t.used.length < 2, 'a Choice item on one that used two moves in this stay');
				}
			});
			all.add(JSON.stringify(sets));
			n++;
		}
		if (all.size > 5) other++;
		assert.deepEqual(drawSets(root, new Rng(3), kit.odds), drawSets(root, new Rng(3), kit.odds));
	}
	assert.ok(other > some.length / 2 && n === some.length * 25 && choice > 0, `${other} of ${some.length}, ${choice}`);
});

test('a guessed Choice item on one that used a move this turn locks it in the world', () => {
	let locks = 0;
	for (const {root} of some) {
		const opp = root.side === 'p1' ? 'p2' : 'p1';
		const k = root.input.sides[opp].active.find(i => i !== null && !root.input.sides[opp].mons[i].fainted &&
			root.timers.mons[opp][i] && root.timers.mons[opp][i].used.length === 1);
		if (k === undefined || root.input.sides[opp].mons[k].item !== null) continue;
		const sets = root.beliefs.sets.map((s, i) => (i === k ? {...s, item: 'choicescarf'} : s));
		const lock = closedInput(root, sets).sides[opp].mons[k].volatiles.find(v => v.id === 'choicelock');
		const [used] = root.timers.mons[opp][k].used;
		if (!lock) continue;
		assert.equal(lock.move, used);
		locks++;
	}
	assert.ok(locks > 0);
});

test('a guess without a move is refused by name', () => {
	const root = {...some[0].root, beliefs: {...some[0].root.beliefs, sets: some[0].root.beliefs.sets.map(s => ({...s, moves: []}))}};
	assert.throws(() => sampleHidden(root, new Rng(1), {table: kit.table}), e => e instanceof HiddenError && e.message === 'closed-sheets:no-moves');
});

test('stats mixed by a move: no world (when they are, and for how long: lookahead_build.test.js)', async () => {
	assert.equal(some[0].root.timers.statsMixed, false);
	const root = {...some[0].root, timers: {...some[0].root.timers, statsMixed: true}}, text = JSON.stringify(root);
	assert.equal((await open().run(text, cfgOf(some[0].text))).skipped, 'unsupported:stats');
});

test('worlds (small): as the player sees them, legal teams, no crash', async () => {
	const r = await closed.worlds({decisions: 60, seed: 4});
	assert.deepEqual([r.different, r.illegalSets, r.crashes.length], [0, 0, 0], JSON.stringify(r.examples));
	assert.ok(r.worlds > 60 && r.drawn.other > 50);
});

test('leaves (small): in the true world the player\'s seat stands where the real player stands', async () => {
	const r = await closed.leaves({decisions: 40, seed: 2});
	assert.equal(r.different, 0, JSON.stringify(r.examples));
});

test('a seat is copied, never shared: playing one copy on leaves the other as it was', () => {
	const env = {calc: loadCalc(), encoder, table: kit.table, hideNames: false, clock: (_, f) => f()};
	let n = 0;
	for (const {root} of some) {
		const hidden = sampleHidden(root, new Rng(1), {table: kit.table, odds: kit.odds});
		const w = buildWorld(root, hidden, 7);
		if (w.unsupported) continue;
		const s = seats(root, w.battle, hidden, new Rng(2), {table: kit.table, odds: kit.odds});
		for (const [seat, side] of [[s.mine, root.side], [s.theirs, root.side === 'p1' ? 'p2' : 'p1']]) {
			const before = seat.copy().position(env, w.battle, null).block;
			const other = seat.copy();
			other.update([`|move|${side === 'p1' ? 'p2a' : 'p1a'}: ${w.battle[side === 'p1' ? 'p2' : 'p1'].active[0].name}|Protect|`, '|', '|upkeep', `|turn|${root.input.turn + 1}`]);
			assert.ok(seat.copy().position(env, w.battle, null).block.equals(before));
			n++;
		}
	}
	assert.ok(n > 20);
});

test('LA2.6 (small): twins of guessed sheets, text and result, and planted leaks', async () => {
	const run = leak.runCompare({rules: 'closed'});
	const compare = [{name: 'root', of: x => x}, run];
	const r = await leak.twins({decisions: 60, seed: 9, rules: 'closed', compare});
	assert.deepEqual([r.different, r.revealedLeaks], [0, 0], JSON.stringify(r.examples));
	for (const plant of ['believedMoves', 'inputItem']) {
		const p = await leak.twins({decisions: 40, seed: 9, rules: 'closed', plant, compare, kinds: ['sheet']});
		assert.ok(p.differentBy.root > 0 && p.revealedLeaks > 0, `${plant}: ${JSON.stringify([p.differentBy, p.revealedLeaks])}`);
	}
});

test('both attach points go by the content of the table the views share: another reading of the files loads nothing', () => {
	const {FILES} = require('../src/harness/closed_play');
	const factdata = require('../src/calc/factdata');
	let loads = 0;
	const calc = {...loadCalc(), addonPath: 'a stand-in', loadBuckets: () => { loads++; }, loadFactData: () => { loads++; }};
	const names = (...x) => calcOdds.loadTables(x.map(([name, file]) => ({name, file})));
	const v = names(['a', FILES.table], ['b', calcOdds.TABLE_PATH]);
	assert.equal(calcOdds.identity(v.a), calcOdds.identity(v.b));
	assert.notEqual(calcOdds.identity(v.a), calcOdds.identity(calcOdds.loadTable()));
	factdata.attach(calc, v.a);
	assert.equal(loads, 2);
	const copy = {...calcOdds.loadTable(FILES.table)}; // (as if the file had been read under another path)
	Object.defineProperty(copy, 'id', {value: calcOdds.loadTable(FILES.table).id, enumerable: false});
	for (const t of [v.b, v.a, v.a.shared, {...v.b, shared: v.b.shared}]) factdata.attach(calcOdds.attach(calc, t), t);
	assert.equal(loads, 2);
	factdata.attach(calc, calcOdds.loadTable(FILES.table));
	assert.equal(loads, 4);
	factdata.attach(calcOdds.attach(calc, copy), copy);
	assert.equal(loads, 4);
	assert.deepEqual([calcOdds.rowOf('Garchomp', v.a), calcOdds.rowOf('Garchomp', v.b)], ['a/Garchomp', 'b/Garchomp']); // one species, a row for each view
});

test('open() takes the seat\'s own bucket table: two seats with two tables in one process, each with its own spreads and facts', () => {
	assert.throws(() => open({table: calcOdds.loadTable()}), /another bucket table/);
	assert.throws(() => open({table: calcOdds.loadTable(), calc: require('../src/calc/binding').load({mode: 'verify'})}), /another bucket table/);
	const {spawnSync} = require('node:child_process'); // (one process, one table: the plain tables need a process each)
	const run = which => {
		const p = spawnSync(process.execPath, [__filename], {encoding: 'utf8', maxBuffer: 1 << 28, env: {...process.env, NODE_TEST_CONTEXT: '',
			LA5_TABLES: which}, input: JSON.stringify(some.slice(0, 6).map(x => x.text))});
		assert.equal(p.status, 0, p.stderr);
		return JSON.parse(p.stdout);
	};
	const alone = {a: run('a').a, b: run('b').b}, both = run('ab');
	assert.ok(alone.a.filter(r => !r.result.includes('"skipped":"')).length >= 2);
	assert.deepEqual(both.a, alone.a, 'seat a: the same model rows and results as alone with its plain table');
	assert.deepEqual(both.b, alone.b, 'seat b too');
	alone.a.forEach((r, i) => { if (!r.result.includes('"skipped":"')) assert.notEqual(r.rows, alone.b[i].rows, 'the table matters'); });
});

/** The child of the test above: seats a (tiny pack's table) and b (the shipped one), alone or as two views, runs interleaved. */
async function child(which) {
	const files = {a: require('../src/harness/closed_play').FILES.table, b: calcOdds.TABLE_PATH};
	const {a, b} = which === 'ab' ? calcOdds.loadTables(Object.entries(files).map(([name, file]) => ({name, file}))) :
		{a: calcOdds.loadTable(files.a), b: calcOdds.loadTable(files.b)};
	const texts = JSON.parse(require('node:fs').readFileSync(0, 'utf8'));
	const out = {};
	await Promise.all(Object.entries({a, b}).filter(([name]) => which.includes(name)).flatMap(([name, table]) => {
		out[name] = [];
		return texts.map(async (text, i) => {
			const model = leak.fakeModel(1), hash = require('node:crypto').createHash('sha256');
			const la = open({table, evaluate: rows => {
				for (const r of rows) hash.update(r.block);
				return model.evaluate(rows);
			}});
			const root = JSON.parse(text); // (the remaining buckets are positions in a table: each seat starts from its own)
			root.input.sides[root.side === 'p1' ? 'p2' : 'p1'].mons.forEach((m, k) => {
				const row = calcOdds.rowOf(m.sheetSpecies, table);
				root.remaining[k] = row ? table.rows[row].map((_, j) => j) : null;
			});
			const result = plain(await la.run(JSON.stringify(root), cfgOf(text, {opp_width: 1, cand: [0]})));
			out[name][i] = {rows: hash.digest('hex'), result};
		});
	}));
	process.stdout.write(JSON.stringify(out));
}
