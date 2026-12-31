'use strict';
// Rated games only from an account Showdown itself knows as a bot, with the pinned server's own words: this local server
// is treated as one with strangers on it, which it is not, so the check that a server on this computer skips is on.

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
require('../../engine/test/helpers/tmp'); // os.tmpdir() is in the repo's tmp/
const {LoginStub} = require('../livetest/loginstub');
const {startServer} = require('../src/local_server');
const {loadTeams, runStandin, runLadderStandin, randomBrain, standinPipelineFactory} = require('../livetest/standin');

const TEAMS = loadTeams(path.join(__dirname, '../../engine/test/fixtures/bot-teams/legal.json'));
const BO1 = 'gen9championsvgc2026regmd';

for (const registered of [false, true]) {
	test(`an account ${registered ? 'in' : 'outside'} the bot registry: ${registered ? 'rated games' : 'never a search, challenges only'}`, {timeout: 240000}, async t => {
		const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'botaccount-'));
		const stub = new LoginStub({userType: registered ? 10 : 2});
		const {url, keyId, publicKey} = await stub.start();
		const srv = await startServer({runtime: dir, loginUrl: url, loginKeyId: keyId, loginPublicKey: publicKey});
		t.after(async () => { await srv.stop(); await stub.close(); fs.rmSync(dir, {recursive: true, force: true}); });
		const {BotClient} = require('../src/client');
		const c = new BotClient({url: `ws://127.0.0.1:${srv.port}/showdown/websocket`, name: 'vguard', password: 'x', loginServer: url,
			brain: randomBrain(1), pipelineFactory: standinPipelineFactory(), teams: TEAMS[0].team, chat: false,
			ladder: {format: BO1, maxGames: 1, searchDelayMs: 200, strangers: true}});
		t.after(() => c.close());
		const sent = [], events = [], units = [];
		const send = c.send.bind(c);
		c.send = x => { sent.push(x); send(x); };
		c.onEvent = (event, data) => events.push({event, ...data});
		c.onUnit = u => units.push(u);
		const ended = new Promise(r => { c.onLadderEnd = r; });
		await c.connect();
		await new Promise(r => setTimeout(r, 2500));              // time enough for a search
		const run = registered ? runLadderStandin : runStandin;
		const games = await run({port: srv.port, bot: 'vguard', games: 1, seed: 5, teams: TEAMS, name: 'someone'});
		const end = await ended;
		assert.deepEqual([end.code, games.length, units.map(u => u.kind)], [0, 1, [registered ? 'rated' : 'challenge']]);
		assert.equal(sent.filter(x => x.includes('/search')).length, registered ? 1 : 0);
		assert.equal(events[0].rated, registered);
		if (!registered) assert.match(events[0].reason, /not registered as a bot/);
	});
}
