'use strict';
// The bot client's protocol handling, against a scripted fake server inside the test (written before the code;
// docs/verification/phase-8.md, Part B; checks 8.2, 8.5, 8.10). The real server runs in tests/phase8.
//
//   engine/src/bot/client.js
//     new BotClient({url, name, password = null, loginServer = null, brain, pipelineFactory, teams, chat = true,
//                    gamesDir, formats = ['gen9championsvgc2026regmd', 'gen9championsvgc2026regmdbo3'],
//                    sheetWaitMs = 60000})
//       brain: async ({head, block}) -> {i, value, chat}; pipelineFactory({team, rules}) -> a BotPlayer-like object
//       .handle(text)     one websocket message from the server (tests call this directly); replies go to .send
//       .send(text)       overridable; the real one writes to the websocket
//       .stats -> {games, errors, invalid, refusedUnavailable, timeouts, chatLines, sheetsDenied}
//     parseMessage(text) -> {room, lines}

const test = require('node:test');
const assert = require('node:assert/strict');

function fakeBrain() {
	const calls = [];
	return {calls, fn: async ({head}) => { calls.push(head); return {i: 0, value: 0.625, chat: head.kind === 'preview' ? 'I think I win 63%' : null}; }};
}

function fakePipeline() {
	const fed = [];
	let rules = 'open';
	return {
		fed,
		feed(lines) { fed.push(...lines); },
		setRules(r) { rules = r; },
		get rules() { return rules; },
		decide(request, {refused = []} = {}) {
			const choices = request.teamPreview ? ['team 1234', 'team 1243'] : ['move 1 1, move 1 1', 'move 2 1, move 1 1'];
			const legal = choices.filter(c => !refused.includes(c));
			return {kind: request.teamPreview ? 'preview' : 'turn', legal: legal.map(choice => ({choice})), n: legal.length,
				block: Buffer.from('x'), facts: null, obs4: {}, opts4: [], natureFiltered: null};
		},
		stats: {decisions: 0, natureFiltered: 0, notComputedFacts: 0, narrowingErrors: 0},
	};
}

function client(extra = {}) {
	const {BotClient} = require('../src/bot/client');
	const sent = [];
	const brain = fakeBrain();
	const pipes = [];
	const c = new BotClient({url: 'ws://127.0.0.1:1/showdown/websocket', name: 'Vespasian', brain: brain.fn,
		pipelineFactory: () => { const p = fakePipeline(); pipes.push(p); return p; },
		teams: () => 'packedteam', gamesDir: null, sheetWaitMs: 50, ...extra});
	c.send = t => sent.push(t);
	return {c, sent, brain, pipes};
}

const ROOM = 'battle-gen9championsvgc2026regmd-1';
const tick = () => new Promise(r => setTimeout(r, 0));

test('parseMessage splits the room and its lines', () => {
	const {parseMessage} = require('../src/bot/client');
	assert.deepEqual(parseMessage(`>${ROOM}\n|init|battle\n|turn|1`), {room: ROOM, lines: ['|init|battle', '|turn|1']});
	assert.deepEqual(parseMessage('|challstr|4|abc'), {room: '', lines: ['|challstr|4|abc']});
});

test('local login, then accepts a challenge in the right format only, uploading its team first', async () => {
	const {c, sent} = client();
	c.handle('|challstr|4|abc');
	await tick();
	assert.ok(sent.some(s => s === '|/trn Vespasian,0,'), sent.join('\n'));
	c.handle(`|pm|~localhuman|~Vespasian|/challenge gen9championsvgc2026regmd|gen9championsvgc2026regmd|||`);
	await tick();
	const utm = sent.findIndex(s => s.startsWith('|/utm '));
	const acc = sent.findIndex(s => s.startsWith('|/accept localhuman'));
	assert.ok(utm >= 0 && acc > utm, sent.join('\n'));
	sent.length = 0;
	c.handle(`|pm|~other|~Vespasian|/challenge gen9ou|gen9ou|||`);
	await tick();
	assert.ok(sent.some(s => s.startsWith('|/reject other')), sent.join('\n'));
});

test('the request is answered only after its battle lines arrived; unavailable choices are refused and re-asked', async () => {
	const {c, sent, brain} = client();
	const req = {teamPreview: false, active: [{moves: []}, {moves: []}], side: {id: 'p1', pokemon: []}, rqid: 3};
	c.handle(`>${ROOM}\n|init|battle\n|player|p1|Vespasian|1|`);
	c.handle(`>${ROOM}\n|request|${JSON.stringify(req)}`);
	await tick();
	assert.equal(brain.calls.length, 0, 'answered before the turn lines');
	c.handle(`>${ROOM}\n|\n|turn|1`);
	await tick();
	assert.equal(brain.calls.length, 1);
	assert.ok(sent.some(s => s === `${ROOM}|/choose move 1 1, move 1 1|3`), sent.join('\n'));
	c.handle(`>${ROOM}\n|error|[Unavailable choice] Can't move: Pikachu's Fake Out is disabled`);
	c.handle(`>${ROOM}\n|request|${JSON.stringify(req)}`);
	await tick();
	assert.equal(c.stats.refusedUnavailable, 1);
	assert.ok(sent.some(s => s === `${ROOM}|/choose move 2 1, move 1 1|3`), sent.join('\n'));
});

test('open sheets: accepts, waits for the answer, plays closed and flags the game when denied or no answer', async () => {
	const {c, sent, pipes} = client();
	const req = {teamPreview: true, side: {id: 'p1', pokemon: []}, rqid: 1};
	c.handle(`>${ROOM}\n|init|battle\n|player|p1|Vespasian|1|\n|uhtml|otsrequest|<button name="send" value="/acceptopenteamsheets">Accept</button>`);
	await tick();
	assert.ok(sent.some(s => s === `${ROOM}|/acceptopenteamsheets`), sent.join('\n'));
	c.handle(`>${ROOM}\n|request|${JSON.stringify(req)}\n|teampreview|4`);
	await tick();
	assert.ok(!sent.some(s => s.includes('/choose team')), 'chose before the sheets answer');
	c.handle(`>${ROOM}\n|uhtmlchange|otsrequest|\n|raw|<div class="infobox">localhuman rejected open team sheets.</div>`);
	await new Promise(r => setTimeout(r, 120));
	assert.ok(sent.some(s => s.startsWith(`${ROOM}|/choose team`)), sent.join('\n'));
	assert.equal(pipes[0].rules, 'closed');
	assert.equal(c.stats.sheetsDenied, 1);
});

test('win-chance line posted when the brain gives one and chat is on; never with chat off', async () => {
	for (const chat of [true, false]) {
		const {c, sent} = client({chat});
		const req = {teamPreview: true, side: {id: 'p1', pokemon: []}, rqid: 1};
		c.handle(`>${ROOM}\n|init|battle\n|player|p1|Vespasian|1|\n|showteam|p2|x\n|request|${JSON.stringify(req)}\n|teampreview|4`);
		await new Promise(r => setTimeout(r, 80));
		assert.equal(sent.includes(`${ROOM}|I think I win 63%`), chat, sent.join('\n'));
	}
});

test('Bo3: a fresh pipeline for every game of the set', async () => {
	const {c, pipes} = client();
	for (const n of [1, 2]) {
		const room = `battle-gen9championsvgc2026regmdbo3-${n}`;
		c.handle(`>${room}\n|init|battle\n|player|p1|Vespasian|1|`);
		await tick();
	}
	assert.equal(pipes.length, 2);
	assert.notEqual(pipes[0], pipes[1]);
});
