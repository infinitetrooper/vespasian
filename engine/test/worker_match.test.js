'use strict';
// The worker's 'match' mode and the Game's decision rounds (Phase 2, U4). This test plays the Python side
// itself over a TCP socket (engine/src/protocol.js frames).
//
// Contract (engine/src/worker.js, mode 'match'):
//   Python -> worker {t:'game', g, seed, teams: {p1, p2} (packed), players: {p1, p2} ('py' | 'random' |
//     'maxdamage'), botSeeds: {p1, p2}, shuffle}; the worker starts the game at once.
//   worker -> Python {t:'begin', w, g}; {t:'decide', w, g, s, q, f, kind, rq, obs, opts, actions, request}
//     for 'py' sides with more than one option (opts[i] is the structured form of actions[i]);
//     {t:'end', w, g, reason, result, decisions, trace: [{s, rq, choice, outcome, forced, q}]}.
//   With shuffle: true the team order and each Pokémon's move order are shuffled from the game seed.
// Contract (engine/src/game.js): g.roundOf(side) -> the round of the side's current request; both sides'
//   requests made together share a round; a later request has a higher round.

const test = require('node:test');
const assert = require('node:assert/strict');
const net = require('net');
const path = require('path');
const {spawn} = require('child_process');

test('Game.roundOf: both sides share the preview round; rounds increase', () => {
	const {Game} = require('../src/game');
	const {TeamSource} = require('../src/teams');
	const {RandomBot} = require('../src/bots/random');
	const {decide} = require('../src/decide');
	const src = new TeamSource({seed: 3});
	const g = new Game({gameId: 'r', seed: 3, teams: {p1: src.next(), p2: src.next()}});
	assert.equal(g.roundOf('p1'), g.roundOf('p2'));
	const bots = {p1: new RandomBot({seed: 1}), p2: new RandomBot({seed: 2})};
	let last = g.roundOf('p1');
	let singles = 0;
	while (!g.ended) {
		const w = g.waiting();
		const r = w.map(s => g.roundOf(s));
		assert.ok(r.every(x => x === r[0]), 'sides waiting together share a round');
		assert.ok(r[0] >= last);
		if (r[0] > last) last = r[0];
		if (w.length === 1) singles++;
		for (const s of w) decide(g, s, bots[s]);
	}
	assert.ok(last > 2);
	assert.ok(singles >= 0);
});

function runWorker(games, answer) {
	const {encode, FrameDecoder} = require('../src/protocol');
	return new Promise((resolve, reject) => {
		const frames = [];
		const server = net.createServer(sock => {
			const dec = new FrameDecoder();
			let ended = 0;
			sock.on('data', chunk => {
				for (const m of dec.push(chunk)) {
					frames.push(m);
					if (m.t === 'ready') {
						sock.write(encode({t: 'go'}));
						for (const g of games) sock.write(encode({t: 'game', ...g}));
					} else if (m.t === 'decide') {
						sock.write(encode({t: 'act', w: m.w, g: m.g, s: m.s, q: m.q, a: answer(m)}));
					} else if (m.t === 'end' && ++ended === games.length) {
						sock.write(encode({t: 'stop'}));
					}
				}
			});
		});
		server.listen(0, '127.0.0.1', () => {
			const cfg = {mode: 'match', worker: 0, gen: 0, host: '127.0.0.1', port: server.address().port, seed: 1};
			const child = spawn(process.execPath, [path.resolve(__dirname, '../src/worker.js'), JSON.stringify(cfg)],
				{stdio: ['ignore', 'ignore', 'pipe']});
			let err = '';
			child.stderr.on('data', d => { err += d; });
			const timer = setTimeout(() => { child.kill('SIGKILL'); reject(new Error(`timeout; stderr: ${err}`)); }, 120000);
			child.on('exit', () => { clearTimeout(timer); server.close(); resolve({frames, err}); });
		});
	});
}

test('match mode plays the games Python schedules and reports every choice in the trace', async () => {
	const {TeamSource} = require('../src/teams');
	const {Teams} = require('pokemon-showdown');
	const src = new TeamSource({seed: 9});
	const team = () => Teams.pack(src.next());
	const games = [
		{g: 'a', seed: 1, teams: {p1: team(), p2: team()}, players: {p1: 'py', p2: 'py'}, botSeeds: {p1: 1, p2: 2}, shuffle: true},
		{g: 'b', seed: 2, teams: {p1: team(), p2: team()}, players: {p1: 'py', p2: 'random'}, botSeeds: {p1: 1, p2: 2}, shuffle: false},
		{g: 'c', seed: 3, teams: {p1: team(), p2: team()}, players: {p1: 'random', p2: 'py'}, botSeeds: {p1: 3, p2: 4}, shuffle: true},
	];
	let k = 0;
	const answered = new Map();
	const {frames} = await runWorker(games, m => {
		const a = (k++ * 7) % m.actions.length;
		answered.set(`${m.g}:${m.q}`, m.actions[a]);
		return a;
	});
	const ends = frames.filter(m => m.t === 'end');
	assert.equal(ends.length, 3);
	const decides = frames.filter(m => m.t === 'decide');
	for (const d of decides) {
		const spec = games.find(x => x.g === d.g);
		assert.equal(spec.players[d.s], 'py');
		assert.ok(Number.isInteger(d.rq) && d.obs && d.request);
		assert.equal(d.opts.length, d.actions.length);
		assert.ok(d.actions.length >= 2);
	}
	for (const e of ends) {
		assert.ok(['win', 'tie', 'turncap'].includes(e.reason), e.reason);
		const spec = games.find(x => x.g === e.g);
		for (const t of e.trace) {
			assert.ok(Number.isInteger(t.rq));
			if (t.q !== null && t.q !== undefined) {
				assert.equal(spec.players[t.s], 'py');
				assert.equal(t.choice, answered.get(`${e.g}:${t.q}`));
			}
		}
		const accepted = e.trace.filter(t => t.outcome === 'accepted').length;
		assert.ok(accepted >= 2);
	}
	const pre = decides.filter(d => d.g === 'a' && d.kind === 'preview');
	assert.equal(pre.length, 2);
	assert.equal(pre[0].rq, pre[1].rq);
});
