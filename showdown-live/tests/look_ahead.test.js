'use strict';
// The bot client's side of the look-ahead (docs/think-ahead-plan.md, LA5): whatever the brain does or does not answer, the
// move comes in time and is a legal one. Whole games: test_look_ahead.py.

const test = require('node:test');
const assert = require('node:assert/strict');
const path = require('node:path');
const {spawnSync} = require('node:child_process');
const {LookAhead} = require('../src/look_ahead');
const {fakeModel} = require('../../engine/src/harness/lookahead_leak');
const {Teams} = require('pokemon-showdown');
const {Seat, setup} = require('../../engine/src/harness/closed_play');
const {teams: TEAMS} = require('../../engine/test/fixtures/lookahead-teams.json'); // (fixed: the tiny pack changes with V2)
const {Game} = require('../../engine/src/game');

/** A real player at its first turn with a choice. */
function atTurn(rules = 'open') {
	const kit = setup();
	const game = new Game({gameId: 'la', seed: 11, teams: {p1: Teams.unpack(TEAMS[0]), p2: Teams.unpack(TEAMS[1])}});
	const two = {p1: new Seat(kit, game, 'p1', {rules}), p2: new Seat(kit, game, 'p2', {rules})};
	for (;;) {
		const out = Object.fromEntries(game.waiting().map(s => [s, two[s].look()]));
		if (out.p1 && out.p1.kind === 'move' && out.p1.n > 6) return {pipe: two.p1.bot, request: two.p1.request, refused: [], out: out.p1};
		for (const s of game.waiting()) two[s].choose(out[s].legal[0]);
	}
}

/** A real player at team preview. */
function atPreview(rules = 'open') {
	const kit = setup();
	const game = new Game({gameId: 'la', seed: 11, teams: {p1: Teams.unpack(TEAMS[0]), p2: Teams.unpack(TEAMS[1])}});
	const seat = new Seat(kit, game, 'p1', {rules});
	const out = seat.look();
	assert.equal(out.kind, 'preview');
	return {pipe: seat.bot, request: seat.request, refused: [], out};
}

/** A brain that answers rows with the engine's fake model; `on` changes what it does with a frame. */
function brainOf(on = {}) {
	const model = fakeModel(1);
	const told = [], asked = [];
	const never = new Promise(() => {});
	const brain = async ({head}) => (on.decide ? on.decide(head) : {t: head.look === true ? 'la' : 'act', g: head.g, q: head.q, i: 2, value: 0.6,
		chat: 'I think I win 60%', cand: [0, 1, 2, 3, 4, 5], seed: 'abc'});
	brain.ask = async (m, block) => {
		asked.push(m);
		if (on[m.t]) return on[m.t](m) || never;
		if (m.t === 'la_done') return {t: 'act', g: m.g, q: m.q, i: m.skipped ? 2 : 4};
		const [a] = await model.evaluate([{...m, block}]);
		return a;
	};
	brain.tell = m => told.push(m);
	brain.forget = () => {};
	return {brain, told, asked};
}
const SETTINGS = {depth: 1, opp_width: 2, worlds: 1, opp_model: 'seat', max_leaves: 150, budget_ms: 5000};

async function play(on, settings = {}, rules = 'open') {
	const b = brainOf(on);
	const la = new LookAhead({brain: b.brain, settings: {...SETTINGS, ...settings}});
	const at = atTurn(rules);
	const t0 = Date.now();
	const r = la.decide({...at, head: {t: 'decide', g: 'g', q: 3, n: at.out.n, kind: 'turn'}, t0});
	return {...b, la, r, t0, at};
}

test('the move comes from the table; the win chance and the chat stay the raw model\'s', async () => {
	for (const rules of ['open', 'closed']) {
		const {r, told, asked} = await play({}, {}, rules);
		const {reply, look} = await r;
		assert.deepEqual(reply, {t: 'act', g: 'g', q: 3, i: 4, value: 0.6, chat: 'I think I win 60%'});
		assert.deepEqual([look.reason, look.raw, look.rows > 6], [null, 2, true]);
		assert.deepEqual(told, [{t: 'la_played', g: 'g', q: 3, i: 4}]);
		const done = asked.find(m => m.t === 'la_done');
		assert.equal(done.worlds[0].table.length, 6);
	}
});

test('team preview is looked ahead when `preview` is above 0, with open sheets', async () => {
	const off = new LookAhead({brain: brainOf().brain, settings: SETTINGS});
	const on = {...SETTINGS, preview: 2, preview_worlds: 2};
	assert.equal(off.wants(atPreview().out), false);
	for (const [rules, reason, i] of [['open', null, 4], ['closed', 'unsupported:preview-closed', 2]]) {
		const b = brainOf();
		const la = new LookAhead({brain: b.brain, settings: on});
		const at = atPreview(rules);
		assert.equal(la.wants(at.out), true);
		const {reply, look} = await la.decide({...at, head: {t: 'decide', g: 'g', q: 1, n: at.out.n, kind: 'preview'}, t0: Date.now()});
		assert.deepEqual([reply.i, look.reason, look.raw], [i, reason, 2]);
		const done = b.asked.find(m => m.t === 'la_done');
		if (reason) continue;
		assert.equal(done.worlds.length, 2);
		assert.ok(done.worlds.every(w => w.opp.every(c => c.startsWith('team ')) && w.table.length === 6 && w.table.every(row => row.every(v => v !== null))));
	}
});

test('a brain that never answers a row, or never the table, costs the time and no more', async () => {
	for (const [frame, why] of [['la_eval', /budget|late/], ['la_done', /late/]]) {
		const {r, t0, told} = await play({[frame]: () => null}, {budget_ms: 900});
		const {reply, look} = await r;
		assert.ok(Date.now() - t0 < 900, `${Date.now() - t0} ms`);
		assert.equal(reply.i, 2);
		assert.match(look.reason, why);
		assert.equal(told.at(-1).i, 2);
	}
});

test('no time, a failing row, an engine error, a nonsense move: the raw policy\'s move, with the reason', async () => {
	const none = await play({}, {budget_ms: 1});
	assert.deepEqual([await none.r, none.asked.length], [{reply: {t: 'act', g: 'g', q: 3, i: 2, value: 0.6, chat: 'I think I win 60%', cand: [0, 1, 2, 3, 4, 5],
		seed: 'abc'}, look: {reason: 'budget', raw: 2}}, 0]);
	for (const [on, why] of [[{la_eval: () => { throw new Error('gone'); }}, /error:gone/], [{la_eval: () => ({v: 7, top: null})}, /error/],
		[{la_done: () => ({i: 99999})}, /error/], [{la_done: () => { throw new Error('gone'); }}, /error:gone/]]) {
		const {reply, look} = await (await play(on)).r;
		assert.equal(reply.i, 2);
		assert.match(look.reason, why);
	}
});

test('a game that ends drops its look-ahead at once', async () => {
	const {r, la, told} = await play({la_eval: () => null});
	setTimeout(() => la.end('g'), 50);
	const t = Date.now();
	assert.equal((await r).look.reason, 'ended');
	assert.ok(Date.now() - t < 1000);
	assert.deepEqual(told.map(m => m.t).sort(), ['la_end', 'la_played']);
	assert.equal(la.runs.size, 0);
});

test('an error of the brain is passed on, as without a look-ahead', async () => {
	const {r} = await play({decide: () => ({t: 'error', error: 'x'})});
	assert.deepEqual(await r, {reply: {t: 'error', error: 'x'}, look: null});
});

test('off: the client does not load a look-ahead module', () => {
	const code = `const {BotClient} = require(${JSON.stringify(path.resolve(__dirname, '../src/client.js'))});
		new BotClient({url: 'ws://127.0.0.1:1', name: 'x', brain: async () => null, pipelineFactory: () => null, teams: () => ''});
		console.log(Object.keys(require.cache).filter(f => /look_?ahead/.test(f)).length);`;
	const r = spawnSync(process.execPath, ['-e', code], {encoding: 'utf8'});
	assert.equal(r.stdout.trim(), '0', r.stderr);
});
