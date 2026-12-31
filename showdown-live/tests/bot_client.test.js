'use strict';
// The bot client's protocol handling, against a scripted fake server inside the test (written before the code;
// docs/verification/phase-8.md, Part B; checks 8.2, 8.5, 8.10). The real server runs in test_standin8.py.
//
//   showdown-live/src/client.js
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
require('../../engine/test/helpers/tmp'); // os.tmpdir() is in the repo's tmp/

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
	const {BotClient} = require('../src/client');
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
	const {parseMessage} = require('../src/client');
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
	c.handle(`>${ROOM}\n|init|battle\n|player|p1|Vespasian|1|\n|player|p2|localhuman|1|\n|uhtml|otsrequest|<button name="send" value="/acceptopenteamsheets">Accept</button>`);
	await tick();
	assert.ok(sent.some(s => s === `${ROOM}|/acceptopenteamsheets`), sent.join('\n'));
	c.handle(`>${ROOM}\n|request|${JSON.stringify(req)}\n|teampreview|4`);
	await tick();
	assert.ok(!sent.some(s => s.includes('/choose team')), 'chose before the sheets answer');
	c.handle(`>${ROOM}\n|uhtmlchange|otsrequest|\nlocalhuman rejected open team sheets.`);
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

// ---- the join step (Phase 8 after-step): the client with the real pipeline's interface
test('the bot is told its own choice once it is accepted, never a refused one', async () => {
	const told = [];
	const {c, sent} = client({pipelineFactory: () => Object.assign(fakePipeline(), {chose: (choice, request) => told.push([choice, request.rqid])})});
	const req = {teamPreview: false, active: [{moves: []}, {moves: []}], side: {id: 'p1', pokemon: []}, rqid: 3};
	c.handle(`>${ROOM}\n|init|battle\n|player|p1|Vespasian|1|`);
	c.handle(`>${ROOM}\n|\n|turn|1\n|request|${JSON.stringify(req)}`);
	await tick();
	assert.ok(sent.some(s => s === `${ROOM}|/choose move 1 1, move 1 1|3`));
	assert.deepEqual(told, [], 'told before it was known to be accepted');
	c.handle(`>${ROOM}\n|error|[Unavailable choice] Can't move`);
	c.handle(`>${ROOM}\n|request|${JSON.stringify(req)}`);
	await tick();
	assert.ok(sent.some(s => s === `${ROOM}|/choose move 2 1, move 1 1|3`));
	assert.deepEqual(told, [], 'the refused choice was told');
	c.handle(`>${ROOM}\n|\n|move|p1a: X|Tackle|p2a: Y\n|turn|2`);
	assert.deepEqual(told, [['move 2 1, move 1 1', 3]]);
});

test('a brain error is counted and answered with the default choice, never a silent option 0', async () => {
	const {c, sent} = client({brain: async () => ({t: 'error', error: 'bad block'})});
	const req = {teamPreview: false, active: [{moves: []}, {moves: []}], side: {id: 'p1', pokemon: []}, rqid: 4};
	c.handle(`>${ROOM}\n|init|battle\n|player|p1|Vespasian|1|`);
	c.handle(`>${ROOM}\n|\n|turn|1\n|request|${JSON.stringify(req)}`);
	await new Promise(r => setTimeout(r, 20));
	assert.equal(c.stats.errors, 1);
	assert.ok(sent.some(s => s === `${ROOM}|/choose default|4`), sent.join('\n'));
	assert.ok(!sent.some(s => s.includes('/choose move 1 1')), sent.join('\n'));
});

test('closed sheets: the game is flagged off-training in its decisions, result, meta and the results file', async () => {
	const fs = require('node:fs');
	const os = require('node:os');
	const path = require('node:path');
	const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'p8client-'));
	try {
		const {c} = client({gamesDir: dir});
		const req = {teamPreview: true, side: {id: 'p1', pokemon: []}, rqid: 1};
		c.handle(`>${ROOM}\n|init|battle\n|player|p1|Vespasian|1|\n|player|p2|human|1|\n|uhtml|otsrequest|<button>Accept</button>`);
		c.handle(`>${ROOM}\n|request|${JSON.stringify(req)}\n|teampreview|4`);
		c.handle(`>${ROOM}\nhuman rejected open team sheets.`);
		await new Promise(r => setTimeout(r, 30));
		c.handle(`>${ROOM}\n|\n|win|Vespasian`);
		await new Promise(r => setTimeout(r, 10));
		const g = path.join(dir, ROOM);
		const dec = fs.readFileSync(path.join(g, 'decisions.jsonl'), 'utf8').trim().split('\n').map(JSON.parse);
		assert.ok(dec.length > 0 && dec.every(d => d.rules === 'closed' && d.off_training === true && d.side === 'p1'));
		const res = JSON.parse(fs.readFileSync(path.join(g, 'result.json'), 'utf8'));
		assert.equal(res.sheets, 'closed');
		assert.equal(res.off_training, true);
		assert.deepEqual(JSON.parse(fs.readFileSync(path.join(g, 'meta.json'), 'utf8')), {side: 'p1', closed: true});
		const line = JSON.parse(fs.readFileSync(path.join(dir, 'results.jsonl'), 'utf8').trim());
		assert.equal(line.sheets, 'closed');
		assert.equal(line.off_training, true);
		assert.equal(line.won, true);
	} finally {
		fs.rmSync(dir, {recursive: true, force: true});
	}
});

test('a decision record carries the 8.4a fields of pipeline.js decisionRecord', async () => {
	const fs = require('node:fs');
	const os = require('node:os');
	const path = require('node:path');
	const {decisionRecord} = require('../../engine/src/bot/pipeline');
	const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'p8client-'));
	try {
		const {c} = client({gamesDir: dir});
		const req = {teamPreview: false, active: [{moves: []}, {moves: []}], side: {id: 'p1', pokemon: []}, rqid: 5};
		c.handle(`>${ROOM}\n|init|battle\n|player|p1|Vespasian|1|`);
		c.handle(`>${ROOM}\n|\n|turn|1\n|request|${JSON.stringify(req)}`);
		await new Promise(r => setTimeout(r, 20));
		const rec = JSON.parse(fs.readFileSync(path.join(dir, ROOM, 'decisions.jsonl'), 'utf8').trim());
		const want = decisionRecord(fakePipeline().decide(req));
		for (const [k, v] of Object.entries(want)) assert.deepEqual(rec[k], v, k);
		assert.equal(rec.side, 'p1');
	} finally {
		fs.rmSync(dir, {recursive: true, force: true});
	}
});

test('a live login\'s signed assertion is sent but never written down', () => {
	const fs = require('node:fs');
	const os = require('node:os');
	const path = require('node:path');
	const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'p8client-'));
	try {
		const {BotClient} = require('../src/client');
		const c = new BotClient({url: 'x', name: 'V', brain: null, pipelineFactory: null, teams: 'x', gamesDir: dir});
		c.send('|/trn V,0,secret-assertion;signed');
		const text = fs.readFileSync(path.join(dir, 'messages.jsonl'), 'utf8');
		assert.ok(!text.includes('secret-assertion'), text);
		assert.match(text, /\/trn V,0,<assertion not recorded>/);
	} finally {
		fs.rmSync(dir, {recursive: true, force: true});
	}
});

test('the real pipeline\'s legal list (choice strings) is answered with the chosen string', async () => {
	const {c, sent} = client({pipelineFactory: () => Object.assign(fakePipeline(), {
		decide: () => ({kind: 'move', legal: ['move 1 1, move 1 1', 'move 2 2, move 1 1'], n: 2, block: Buffer.from('x'),
			facts: '{}', obs4: {}, opts4: [], natureFiltered: true}),
	}), brain: async () => ({t: 'act', i: 1, value: 0.5, chat: null})});
	const req = {teamPreview: false, active: [{moves: []}, {moves: []}], side: {id: 'p1', pokemon: []}, rqid: 9};
	c.handle(`>${ROOM}\n|init|battle\n|player|p1|Vespasian|1|`);
	c.handle(`>${ROOM}\n|\n|turn|1\n|request|${JSON.stringify(req)}`);
	await new Promise(r => setTimeout(r, 20));
	assert.ok(sent.includes(`${ROOM}|/choose move 2 2, move 1 1|9`), sent.join('\n'));
	assert.equal(c.stats.errors, 0);
});
