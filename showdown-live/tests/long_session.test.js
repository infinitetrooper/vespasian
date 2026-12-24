'use strict';
// A session that runs for weeks: connections that die without a word, a login server in trouble, the password's many
// written forms, memory, a game finished by another model. The websocket is a fake one inside the test.

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const http = require('node:http');
const path = require('node:path');
const {BO1, BO3, wait, setup} = require('./ladder_setup');

/** A client on a fake websocket; `ws.answers` false: the server says nothing any more. */
function online(t, ladder = {}, extra = {}) {
	const real = globalThis.WebSocket;
	let ws = null;
	globalThis.WebSocket = class {
		constructor() { ws = this; this.readyState = 1; this.got = []; this.answers = true; }
		send(x) {
			this.got.push(x);
			if (this.answers && x.startsWith('|/cmd userdetails ')) setTimeout(() => this.onmessage({data: '|queryresponse|userdetails|{}'}), 1);
		}
		close() { this.readyState = 3; }
	};
	t.after(() => { globalThis.WebSocket = real; });
	const s = setup(t, {rated: false, ...ladder}, {quietMs: 100, probeWaitMs: 400, ...extra});
	delete s.c.send;                    // the real one
	const ready = s.c.connect();
	const probes = () => ws.got.filter(x => x === '|/cmd userdetails vespasian').length;
	return {...s, ws, ready, probes, lost: () => s.ends.filter(e => e.lost).length};
}

test('nothing heard for a while: the server is asked; with an answer it goes on, without one the connection is lost', async t => {
	const {c, ws, ends, probes, srv, lines, room} = online(t);
	ws.onmessage({data: '|updateuser| Vespasian|1|1|{}'});
	await wait(800);
	assert.ok(probes() >= 3 && probes() <= 8, `${probes()} questions`);
	assert.deepEqual(ends, []);
	assert.ok(!fs.existsSync(path.join(c.gamesDir, 'messages.jsonl')) || !fs.readFileSync(path.join(c.gamesDir, 'messages.jsonl'), 'utf8').includes('userdetails'));
	srv.start(room(1));                 // and in a game
	ws.answers = false;
	await wait(900);
	assert.deepEqual(ends.map(e => [e.lost, e.unanswered, e.error]), [[true, false, 'the connection to the server was lost (it stopped answering)']]);
	assert.deepEqual(lines().map(x => x.ended), ['dropped']);
	const n = probes();
	await wait(250);
	assert.equal(probes(), n, 'asked on after the end');
});

test('a silent connection is noticed three times as fast in a game: a turn lasts at most 55 seconds', async t => {
	const {ws, ends, srv, room} = online(t, {}, {quietMs: 1200, probeWaitMs: 600});
	ws.onmessage({data: '|updateuser| Vespasian|1|1|{}'});
	ws.answers = false;
	srv.start(room(1));
	await wait(1100);                   // 400 + 200 in a game, 1200 + 600 outside one
	assert.deepEqual(ends.map(e => e.lost), [true]);
});

test('a server that talks is not asked', async t => {
	const {ws, probes, ends} = online(t);
	ws.onmessage({data: '|updateuser| Vespasian|1|1|{}'});
	for (let i = 0; i < 12; i++) { await wait(25); ws.onmessage({data: '|pm| a| b|x'}); }
	assert.deepEqual([probes(), ends], [0, []]);
});

test('a clock that jumped (the computer slept): the server is asked at once', async t => {
	const now = Date.now;
	t.after(() => { Date.now = now; });
	const {ws, probes, ends} = online(t, {}, {quietMs: 100000, probeWaitMs: 60});
	ws.onmessage({data: '|updateuser| Vespasian|1|1|{}'});
	await wait(60);
	assert.equal(probes(), 0);
	ws.answers = false;
	Date.now = () => now() + 60000;
	await wait(40);
	assert.equal(probes(), 1);
	assert.deepEqual(ends, []);
	await wait(120);
	assert.deepEqual(ends.map(e => e.lost), [true]);
});

test('a search that vanishes while nothing at all is heard is a lost connection, not an error', async t => {
	const {ws, ends, srv} = online(t, {rated: true, replyMs: 60}, {quietMs: 5000});
	ws.onmessage({data: '|updateuser| Vespasian|1|1|{}'});
	await wait(30);
	srv.update([BO1], []);
	srv.update([], []);
	await wait(120);
	assert.deepEqual(ends.map(e => [e.lost, e.error]), [[true, 'the connection to the server was lost (it stopped answering)']]);
});

test('the connection closes: said once', async t => {
	const {c, ws, ends} = online(t);
	let n = 0;
	c.onLost = () => n++;
	ws.onmessage({data: '|updateuser| Vespasian|1|1|{}'});
	ws.onclose();
	ws.onclose();
	c.lost();
	assert.deepEqual([n, ends.map(e => [e.code, e.lost, e.error])], [1, [[1, true, 'the connection to the server was lost']]]);
});

const PASSWORD = 'p&ss "wörd" <1>\'+%~*!(é)';

async function login(t, answer) {
	const srv = http.createServer((req, res) => {
		let body = '';
		req.on('data', d => { body += d; });
		req.on('end', () => answer(res, body));
	});
	await new Promise(r => srv.listen(0, '127.0.0.1', r));
	t.after(() => srv.close());
	const said = [];
	const {c, ws, ready} = online(t, {}, {password: PASSWORD, loginServer: `http://127.0.0.1:${srv.address().port}/action.php`, log: x => said.push(x)});
	ws.onmessage({data: '|challstr|4|abc'});
	const error = await ready.then(() => null, e => e);
	return {c, error, said: said.join('\n') + '\n' + error.message, port: srv.address().port};
}

const leaks = text => {
	const forms = [PASSWORD, new URLSearchParams({x: PASSWORD}).toString().slice(2), encodeURIComponent(PASSWORD), 'w%C3%B6rd', 'wörd', 'ss "', 'ss &quot;'];
	return forms.filter(f => text.toLowerCase().includes(f.toLowerCase()));
};

test('a login server in trouble is named, may be tried again, and the password is in none of the words', async t => {
	for (const [status, text] of [[200, b => `<html>down ${b}</html>`], [502, () => '<html>Bad gateway'], [200, () => ''], [503, b => b], [200, () => 'null']]) {
		const {error, said, port} = await login(t, (res, body) => { res.writeHead(status); res.end(text(body)); });
		assert.equal(error.message, `the login server (127.0.0.1:${port}) gave no proper answer (HTTP ${status}); it may be down`);
		assert.ok(!error.refused);
		assert.deepEqual(leaks(said), []);
	}
	const {error} = await login(t, res => res.destroy());
	assert.match(error.message, /^cannot reach the login server \(127\.0\.0\.1:\d+\): /);
	assert.ok(!error.refused);
});

test('a refusal is a refusal, and a login server that echoes the password in any form does not get it into the output', async t => {
	const html = PASSWORD.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
	for (const echo of [b => b, () => PASSWORD, () => encodeURIComponent(PASSWORD), () => html, b => b.toLowerCase().replace(/act=login.*pass=/, '')]) {
		const {error, said} = await login(t, (res, body) => res.end(']' + JSON.stringify({assertion: `;;no: ${echo(body)}`})));
		assert.ok(error.refused);
		assert.match(error.message, /^the login server refused the login: no: /);
		assert.deepEqual(leaks(said), [], said);
		assert.ok(said.includes('***'), said);
	}
	const {error} = await login(t, res => res.end(']{"actionsuccess":false}'));
	assert.ok(error.refused);
});

test('weeks of games: a finished game keeps nothing big, old ones are left, and late lines still do no harm', async t => {
	const {c, sent, srv, units, room, ends} = setup(t, {maxGames: null, ratingWaitMs: 5});
	srv.login();
	await wait(20);
	const N = 230;
	for (let n = 1; n <= N; n++) {
		srv.update([BO1], []);
		srv.start(room(n));
		srv.win(room(n), 'foe');
		srv.rating(room(n), 1000, 990);
		if (n % 20 === 0) await wait(3);
		else c.ladder._next();
	}
	assert.equal(units.length, N);
	assert.ok(units.every(u => u.rating_after === 990));
	assert.ok(c.games.size <= 21, `${c.games.size} games kept`);
	assert.ok(c.ladder.over.size <= 200);
	assert.ok([...c.games.values()].every(g => !g.finished || (!g.pipeline && !g.lastChoice && !g.team)));
	assert.equal(sent.filter(x => x.endsWith('|/leave')).length, N - c.games.size);
	assert.ok(!sent.includes(`${room(N)}|/leave`));
	for (const n of [1, 2, N]) {                       // a room left long ago, and one that has just ended
		for (const x of ['|deinit', `|c|foe|gg\n|raw|Vespasian's rating: 1 &rarr; <strong>2</strong><br />(+1 for winning)`, '|\n|win|foe', '|expire|']) c.handle(`>${room(n)}\n${x}`);
	}
	assert.equal(units.length, N);
	assert.equal(c.stats.games, N);
	assert.deepEqual(ends, []);
	for (let n = 2; n < 300; n++) {
		c.handle(`>game-bestof3-${BO3}-1\n|c|~|/uhtml controls,Are you ready for game ${n}, V?<button name="send" value="/msgroom game-bestof3-${BO3}-1,/confirmready">x</button>`);
	}
	assert.ok(c.confirmed.size <= 100);
});

test('a game taken up again by another model counts for the one that began it, and says who finished it', async t => {
	const V5 = {model: 'V5', modelSha: 'aaaaaaaaaaaa'}, V6 = {model: 'V6', modelSha: 'bbbbbbbbbbbb'};
	const by = {model: 'V6', model_sha: V6.modelSha};
	const read = (dir, f) => fs.readFileSync(path.join(dir, f), 'utf8').trim().split('\n').map(x => JSON.parse(x));
	const first = setup(t, {}, V5);
	first.srv.login();
	await wait();
	first.srv.start(first.room(7));
	first.srv.start(first.room(8));
	const next = setup(t, {maxGames: null}, {...V6, gamesDir: first.dir});
	next.srv.login();
	next.srv.start(next.room(7));
	next.srv.win(next.room(7), 'Vespasian');
	next.srv.rating(next.room(7), 1000, 1040);
	await wait();
	next.srv.update([BO1], []);
	next.srv.start(next.room(9));                      // its own
	next.srv.win(next.room(9), 'Vespasian');
	next.srv.rating(next.room(9), 1040, 1060);
	const who = x => [x.room, x.model, x.model_sha, x.resumed_by];
	const want = [[next.room(7), 'V5', V5.modelSha, by], [next.room(9), 'V6', V6.modelSha, undefined]];
	assert.deepEqual(read(first.dir, 'ladder.jsonl').map(who), want);
	assert.deepEqual(read(first.dir, 'results.jsonl').map(who), want);
	assert.deepEqual(next.units.map(who), want);
	assert.deepEqual(who(JSON.parse(fs.readFileSync(path.join(first.dir, `${next.room(7)}-r2`, 'result.json'), 'utf8'))), want[0]);
	const same = setup(t, {}, {...V5, gamesDir: first.dir});
	same.srv.login();
	same.srv.start(same.room(8));
	same.srv.win(same.room(8), 'foe');
	assert.deepEqual(who(read(first.dir, 'results.jsonl').at(-1)), [same.room(8), 'V5', V5.modelSha, undefined]);
});

test('a set taken up again between two games counts for the model that began the set; its new game for the one that plays it', async t => {
	const set = `game-bestof3-${BO3}-1`, game = n => `battle-${BO3}-${n}`;
	const first = setup(t, {format: BO3}, {model: 'V5', modelSha: 'a'});
	first.srv.login();
	first.c.handle(`>${set}\n|init|chat`);
	first.srv.start(game(2));
	const {c, srv, units, dir} = setup(t, {format: BO3}, {model: 'V6', modelSha: 'b', gamesDir: first.dir});
	void dir;
	srv.login();
	c.handle(`>${set}\n|init|chat\n|title|x\n|html|<h2>Game 1</h2>\n|uhtml|game1|<a href="/${game(2)}">x</a>`);
	srv.start(game(3));
	c.handle(`>${set}\n|win|Vespasian`);
	srv.win(game(3), 'Vespasian');
	srv.rating(game(3), 1000, 1040);
	assert.deepEqual(units.map(u => [u.room, u.model, u.resumed_by]), [[set, 'V5', {model: 'V6', model_sha: 'b'}]]);
	const line = JSON.parse(fs.readFileSync(path.join(first.dir, 'results.jsonl'), 'utf8'));
	assert.deepEqual([line.room, line.model, line.resumed_by], [game(3), 'V6', undefined]);
});
