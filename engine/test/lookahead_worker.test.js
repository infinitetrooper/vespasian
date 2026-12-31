'use strict';
// Look-ahead LA4 (docs/think-ahead-plan.md 4.5): the look-ahead inside a real worker. This test plays the Python side over a
// TCP socket with a fake model (values from a hash of each block).

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
require('./helpers/tmp'); // os.tmpdir() is in the repo's tmp/
const {spawnSync} = require('node:child_process');
const {Teams} = require('pokemon-showdown');
const W = require('../src/harness/lookahead_worker');
const {teamFromSeed} = require('../src/teamgen');

const {run, model, CFG} = W;

const hasIllusion = t => t.team.some(m => /illusion/i.test(m.ability));
function game(g, seed, la, more = {}) {
	const pick = k => {
		for (let s = k; ; s += 1000) {
			const t = teamFromSeed(s >>> 0);
			if (more.illusion ? k !== seed || hasIllusion(t) : !hasIllusion(t)) return Teams.pack(t.team);
		}
	};
	const {illusion, ...rest} = more;
	return {g, seed, teams: {p1: pick(seed), p2: pick(seed + 500)}, players: {p1: 'py', p2: 'py'}, botSeeds: {p1: 0, p2: 0}, shuffle: true,
		record: true, purpose: 'evaluation', ...(la ? {la} : {}), ...rest};
}

const of = (frames, t) => frames.filter(m => m.t === t);

test('games with one seat looking ahead: every look-ahead reports, the battle is untouched, steps are the replay\'s', async () => {
	const games = [game('a', 11, {p1: CFG, p2: null}), game('b', 12, {p1: null, p2: {...CFG, depth: 2, worlds: 2}})];
	const seat = {a: 'p1', b: 'p2'};
	const {frames, err} = await run(games, {look: m => (m.kind === 'move' && seat[m.g] === m.s ? 4 : 0),
		config: {countSteps: true, games: 1}, env: {NODE_OPTIONS: `--require ${path.resolve(__dirname, '../src/harness/lookahead_probe.js')}`}});
	const ends = of(frames, 'end'), dones = of(frames, 'la_done');
	assert.deepEqual(ends.map(e => e.reason).filter(r => !['win', 'tie', 'turncap'].includes(r)), [], err);
	const asked = of(frames, 'decide').filter(m => m.kind === 'move' && seat[m.g] === m.s);
	assert.ok(asked.length > 8);
	assert.deepEqual(dones.map(d => d.q).sort((x, y) => x - y), asked.map(m => m.q));
	assert.ok(dones.filter(d => !d.skipped).length > 0.9 * dones.length, JSON.stringify(dones.map(d => d.skipped)));
	for (const d of dones) {
		const n = asked.find(m => m.q === d.q).n;
		assert.deepEqual(d.cand, Array.from({length: Math.min(4, n)}, (_, i) => i));
		const rows = of(frames, 'la_eval').filter(m => m.q === d.q);
		assert.equal(rows.length, d.rows);
		assert.ok(rows.every(m => m.enc.length > 100 && m.id > 0));
		assert.ok(d.check.text && d.check.run !== false, JSON.stringify(d.check));
	}
	assert.ok(dones.filter(d => d.check.run === true).length > 0.5 * dones.length);
	const replay = spawnSync(process.execPath, [path.resolve(__dirname, '../tools/steps5.js')],
		{input: ends.map(e => JSON.stringify(e.record)).join('\n') + '\n', encoding: 'utf8'});
	const again = replay.stdout.trim().split('\n').map(l => JSON.parse(l));
	ends.forEach((e, i) => {
		assert.ok(again[i].outcomesMatch);
		assert.equal(e.steps, again[i].steps, 'the real battle takes the replay\'s steps'); // 5.12f
		assert.equal(e.copies, 0);
		assert.ok(e.la.steps > 0 && e.la.battles > 0, JSON.stringify(e.la));
	});
});

test('without a look-ahead seat no frame has a new field and the modules are never loaded (5.12e)', async () => {
	const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'la-readback-'));
	const {frames} = await run([game('a', 21)], {env: {VESPASIAN_READBACK_DIR: dir}, config: {countSteps: true, games: 1}});
	assert.equal(of(frames, 'end').length, 1);
	assert.deepEqual([...new Set(frames.map(m => m.t))].sort(), ['begin', 'decide', 'end', 'hello', 'ready', 'stats']);
	assert.ok(!('la' in of(frames, 'end')[0]));
	const s = JSON.parse(fs.readFileSync(path.join(dir, fs.readdirSync(dir)[0]), 'utf8'));
	assert.equal(s.lookahead_loaded, false);
	const dir2 = fs.mkdtempSync(path.join(os.tmpdir(), 'la-readback-'));
	await run([game('a', 21, {p1: CFG, p2: null})], {env: {VESPASIAN_READBACK_DIR: dir2}}); // (the readback is not blind)
	assert.equal(JSON.parse(fs.readFileSync(path.join(dir2, fs.readdirSync(dir2)[0]), 'utf8')).lookahead_loaded, true);
});

test('a look-ahead that cannot be made or fails is reported, and the game goes on', async () => {
	const look = m => (m.kind === 'move' && m.s === 'p1' ? 3 : 0);
	const la = {p1: CFG, p2: null};
	const closed = await run([game('c', 31, la, {rules: 'closed'})], {look});
	assert.ok(of(closed.frames, 'la_done').every(d => d.skipped === 'unsupported:closed' && d.rows === 0));
	assert.equal(of(closed.frames, 'end')[0].reason, 'win');
	const illusion = await run([game('i', 41, la, {illusion: true})], {look});
	assert.ok(of(illusion.frames, 'la_done').length && of(illusion.frames, 'la_done').every(d => d.skipped === 'unsupported:illusion'));
	assert.equal(of(illusion.frames, 'end')[0].reason, 'win');
	let k = 0;
	const bad = await run([game('b', 31, la)], {look, val: m => (++k % 5 ? model(m) : {...model(m), v: null, top: null})});
	const errors = of(bad.frames, 'la_done').filter(d => d.skipped);
	assert.ok(errors.length && errors.every(d => /^error:.*model's answer/.test(d.skipped)), JSON.stringify(errors.map(d => d.skipped)));
	assert.equal(of(bad.frames, 'end')[0].reason, 'win');
});

test('advice: the act goes on at once, and the game\'s end waits for the reports', async () => {
	let slow = [];
	const val = m => model(m);
	const {frames} = await run([game('a', 51, {p1: CFG, p2: CFG})], {look: m => (m.kind === 'move' ? 3 : 0), advice: true, val,
		onDone: m => slow.push(m.q)});
	const asked = of(frames, 'decide').filter(m => m.kind === 'move').map(m => m.q);
	assert.deepEqual([...slow].sort((a, b) => a - b), asked);
	assert.equal(frames.filter(m => m.t !== 'stats').at(-1).t, 'end');
	assert.ok(['win', 'tie', 'turncap'].includes(of(frames, 'end')[0].reason));
	const firstDone = frames.findIndex(m => m.t === 'la_done');
	assert.ok(frames.slice(0, firstDone).filter(m => m.t === 'decide' && m.kind === 'move').length >= 2);
	const plain = await run([game('a', 51)]); // the same choices without advice: the same game
	assert.deepEqual(of(plain.frames, 'end')[0].record.choices, of(frames, 'end')[0].record.choices);
});

test('a game discarded in the middle of a look-ahead sends nothing after its end', async () => {
	const {frames} = await run([game('a', 61, {p1: CFG, p2: null})], {look: m => (m.kind === 'move' && m.s === 'p1' ? 3 : 0), val: () => null,
		config: {lostMs: 1500}});
	assert.equal(of(frames, 'end')[0].reason, 'lost');
	assert.ok(of(frames, 'la_eval').length > 0);
	assert.ok(!frames.slice(frames.findIndex(m => m.t === 'end') + 1).some(m => /^la/.test(m.t)));
});

// ------------------------------------------------------------------------------------------------ LA7: V2's input profiles
const moves = (...sides) => m => (m.kind === 'move' && sides.includes(m.s) ? 4 : 0);
const both = {p1: CFG, p2: CFG};
const good = frames => assert.deepEqual(of(frames, 'end').map(e => e.reason).filter(r => !['win', 'tie', 'turncap'].includes(r)), []);

test('closed sheets by guesses: both seats look ahead in the worker as a battle-free player with the same lines does', async () => {
	const games = [W.packGame('k1', 71, {rules: 'closed', la: both}), W.packGame('k2', 72, {rules: 'closed', la: {p1: {...CFG, worlds: 2}, p2: {...CFG, depth: 2}}})];
	const {frames, err} = await run(games, {look: moves('p1', 'p2'), config: W.withProfiles});
	good(frames);
	let looked = 0;
	for (const e of of(frames, 'end')) {
		const got = W.results(frames, e.g);
		const cfg = games.find(g => g.g === e.g).la;
		for (const s of ['p1', 'p2']) {
			const mine = got.filter(x => x.s === s);
			const again = (await W.alone(e.record, mine, {rules: 'closed', inputs: {p1: 'tiny', p2: 'tiny'}, cfg: cfg[s]}));
			assert.deepEqual(again.map(({result, rows, rq}) => ({result, rows, rq})), mine.map(({result, rows, rq}) => ({result, rows, rq})), err);
			looked += mine.filter(x => !x.skipped).length;
			assert.ok(mine.every(x => !x.skipped || /^unsupported:(?!closed$|closed-sheets:no-)/.test(x.skipped)), JSON.stringify(mine.map(x => x.skipped)));
		}
	}
	assert.ok(looked >= 10, `${looked} looked ahead`);
});

test('open sheets with two input profiles in one game: each seat has its own spreads and facts', async () => {
	const mix = {p1: 'md-v1', p2: 'tiny'};
	const game = (g, inputs) => W.packGame(g, 81, {rules: 'open', la: both, inputs});
	const {frames, err} = await run([game('m#mix', mix), game('m#v1', {p1: 'md-v1', p2: 'md-v1'}), game('m#tiny', {p1: 'tiny', p2: 'tiny'})],
		{look: moves('p1', 'p2'), advice: true, config: W.withProfiles});
	good(frames);
	const got = Object.fromEntries(['mix', 'v1', 'tiny'].map(x => [x, W.results(frames, `m#${x}`)]));
	const of1 = (x, s) => got[x].filter(r => r.s === s).map(({result, rows}) => ({result, rows}));
	assert.ok(got.mix.filter(x => !x.skipped).length >= 8, JSON.stringify(got.mix.map(x => x.skipped)));
	assert.deepEqual(of1('mix', 'p1'), of1('v1', 'p1'), err); // the other seat's inputs change nothing
	assert.deepEqual(of1('mix', 'p2'), of1('tiny', 'p2'));
	assert.notDeepEqual(of1('mix', 'p1'), of1('tiny', 'p1'));
	assert.notDeepEqual(of1('mix', 'p2'), of1('v1', 'p2'));
	const end = of(frames, 'end').find(e => e.g === 'm#mix');
	const again = await W.alone(end.record, got.mix, {rules: 'open', inputs: mix, name: 'm'});
	const flat = list => list.map(({s, rq, result, rows}) => ({s, rq, result, rows})).sort((a, b) => a.rq - b.rq || a.s.localeCompare(b.s));
	assert.deepEqual(flat(again), flat(got.mix));
});

test('a closed game with one neutral seat: that seat is unsupported, the other looks ahead', async () => {
	const {frames} = await run([W.packGame('n', 91, {rules: 'closed', la: both, inputs: {p1: 'md-v1', p2: 'tiny'}})],
		{look: moves('p1', 'p2'), config: W.withProfiles});
	good(frames);
	const got = W.results(frames, 'n');
	assert.ok(got.filter(x => x.s === 'p1').length && got.filter(x => x.s === 'p1').every(x => x.skipped === 'unsupported:closed'));
	assert.ok(got.some(x => x.s === 'p2' && !x.skipped), JSON.stringify(got.map(x => x.skipped)));
});

test('closed sheets, advice: the text is of the position the decision was made in, and the game is the one without advice', async () => {
	const g = la => W.packGame('a', 71, {rules: 'closed', ...(la && {la})});
	const {frames} = await run([g(both)], {look: moves('p1', 'p2'), advice: true, config: W.withProfiles});
	const plain = await run([g(null)], {config: W.withProfiles});
	const [end] = of(frames, 'end');
	assert.deepEqual(of(plain.frames, 'end')[0].record.choices, end.record.choices);
	const blocks = x => of(x.frames, 'decide').map(m => m.enc.toString('base64'));
	assert.deepEqual(blocks({frames}), blocks(plain), 'the player reads on as without a look-ahead');
	const got = W.results(frames, 'a');
	const key = list => list.map(({s, rq, result, rows}) => ({s, rq, result, rows})).sort((a, b) => a.rq - b.rq || a.s.localeCompare(b.s));
	assert.deepEqual(key(await W.alone(end.record, got, {rules: 'closed', inputs: {p1: 'tiny', p2: 'tiny'}})), key(got));
	assert.ok(got.filter(x => !x.skipped).length >= 5);
});

test('the worker sees nothing hidden (small): twin games agree, and a planted guess that knows is caught', async () => {
	for (const rules of ['closed', 'open']) {
		const r = await W.twins({pairs: 7, seed: 5, rules});
		assert.deepEqual([r.different, r.crashed], [0, 0], JSON.stringify(r));
		assert.ok(r.looked >= 7, JSON.stringify(r));
	}
	const p = await W.twins({pairs: 5, seed: 5, plant: 'believedItem'});
	assert.ok(p.different > 0, JSON.stringify(p));
});
