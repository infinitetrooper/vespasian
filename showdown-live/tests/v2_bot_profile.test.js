'use strict';
// MD V2 package W10, the bot's side (docs/v2-plan.md, W10; written before the code): the client asks the brain which
// inputs its model reads, and gives every BotPlayer that model's spread odds and, for a model that plays closed sheets
// by its guesses, the set odds. The brain's side is tests/v2/test_benchmark.py. Closed games are flagged off-training only
// for a model that did not train on them, in every record: the game folder, results.jsonl and ladder.jsonl.

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const net = require('node:net');
const os = require('node:os');
const path = require('node:path');
require('../../engine/test/helpers/tmp'); // os.tmpdir() is in the repo's tmp/
const pipeline = require('../../engine/src/bot/pipeline');
const made = [];
const real = pipeline.BotPlayer;
pipeline.BotPlayer = class extends real {
	constructor(options) {
		super(options);
		made.push(options);
	}
};
const {BotClient, tcpBrain, withProfile} = require('../src/client');
pipeline.BotPlayer = real;
const {setup, wait} = require('./ladder_setup');
const {loadTable, TABLE_PATH} = require('../../engine/src/calc/odds');
const {factPath, loadCalc, loadEncoder} = require('../../engine/src/bot/factpath');
const protocol = require('../../engine/src/protocol');

const ROOT = path.resolve(__dirname, '../..');
const TINY = path.join(ROOT, 'tests/v2/fixtures/tiny-pack');
const V1 = {name: 'md-v1', buckets: TABLE_PATH, sets: null, closed: 'neutral'};
const V2 = {name: 'md-v2', buckets: path.join(TINY, 'buckets.json.gz'), sets: path.join(TINY, 'sets.json.gz'), closed: 'believed'};
const TEAM = require('../../engine/test/fixtures/bot-teams/legal.json')[0].team;
const base = ({team, rules}) => new real({team, rules, calc: loadCalc('verify'), encoder: loadEncoder(), factPath: factPath(), table: loadTable()});

test('the BotPlayers get the model\'s own odds; everything else is as the factory made it', () => {
	const asked = [];
	const odds = {species: {}};
	made.length = 0;
	const player = withProfile(base, V2, file => { asked.push(file); return odds; })({team: TEAM, rules: 'open'});
	assert.ok(player instanceof real);
	assert.deepEqual(asked, [V2.sets]);
	const o = made[0];
	assert.equal(o.table, loadTable(V2.buckets));
	assert.equal(o.beliefs.odds, odds);
	assert.deepEqual([o.team, o.rules, o.calc, o.encoder], [TEAM, 'open', loadCalc('verify'), loadEncoder()]);
	assert.equal(typeof o.factPath.factsText, 'function');
});

test('V1\'s profile is the table the bot always used, without beliefs', () => {
	made.length = 0;
	withProfile(base, V1, () => assert.fail('no set odds to load'))({team: TEAM, rules: 'open'});
	assert.equal(made[0].table, loadTable());
	assert.ok(!('beliefs' in made[0]));
});

test('no profile and stand-in pipelines stay as they are; a missing odds file stops the bot at the start', () => {
	assert.equal(withProfile(base, null), base);
	const standin = {feed() {}};
	assert.equal(withProfile(() => standin, V1)({team: TEAM, rules: 'open'}), standin);
	assert.throws(() => withProfile(base, {...V1, buckets: '/none/buckets.json.gz'}), /none/);
});

async function brainServer(answer) {
	const server = net.createServer(sock => {
		const dec = new protocol.FrameDecoder();
		sock.on('data', chunk => { for (const m of dec.push(chunk)) sock.write(protocol.encode(answer(m))); });
	});
	await new Promise(r => server.listen(0, '127.0.0.1', r));
	return server;
}

test('the client asks the brain for the profile before anything else', async () => {
	const asked = [];
	const server = await brainServer(m => {
		asked.push(m.t);
		return m.t === 'profile' ? {t: 'profile', profile: V1} : {t: 'act', g: m.g, q: m.q, i: 1};
	});
	const brain = await tcpBrain({port: server.address().port});
	assert.deepEqual(brain.profile, V1);
	assert.equal((await brain({head: {t: 'decide', g: 'x', q: 0}, block: Buffer.from('b')})).i, 1);
	assert.deepEqual(asked, ['profile', 'decide']);
	brain.close();
	server.close();
});

test('a brain that does not know its model\'s inputs is refused', async () => {
	const server = await brainServer(() => ({t: 'error', error: 'expected a decide frame'}));
	await assert.rejects(tcpBrain({port: server.address().port}), /did not say what the model reads/);
	server.close();
});

const brainOf = profile => Object.assign(async () => ({i: 0, value: 0.5, chat: null}), {profile});
const CASES = [['V1', V1, true], ['a model that trained on closed sheets', V2, false], ['a model whose inputs are not known', null, true]];
for (const [name, profile, off] of CASES) {
	test(`closed sheets are ${off ? '' : 'not '}off-training for ${name}`, async () => {
		const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'w10client-'));
		const pipe = {feed() {}, setRules() {}, decide: () => ({kind: 'preview', legal: ['team 1234', 'team 1243'], n: 2, block: Buffer.from('x'), facts: null,
			obs4: {}, opts4: []})};
		const c = new BotClient({url: 'ws://127.0.0.1:1/', name: 'Vespasian', brain: brainOf(profile), pipelineFactory: () => pipe, teams: 'x', gamesDir: dir});
		c.send = () => {};
		const room = 'battle-gen9championsvgc2026regmd-1';
		try {
			c.handle(`>${room}\n|init|battle\n|player|p1|Vespasian|1|\n|player|p2|human|1|\n|uhtml|otsrequest|<button>Accept</button>`);
			c.handle(`>${room}\n|request|${JSON.stringify({teamPreview: true, side: {id: 'p1', pokemon: []}, rqid: 1})}\n|teampreview|4`);
			c.handle(`>${room}\nhuman rejected open team sheets.`);       // the server's own line (chat-commands/core)
			await new Promise(r => setTimeout(r, 30));
			c.handle(`>${room}\n|\n|win|Vespasian`);
			const read = f => JSON.parse(fs.readFileSync(path.join(dir, f), 'utf8').trim());
			for (const f of [`${room}/decisions.jsonl`, `${room}/result.json`, 'results.jsonl']) assert.equal(read(f).off_training, off, f);
			assert.equal(read('results.jsonl').sheets, 'closed');
		} finally {
			fs.rmSync(dir, {recursive: true, force: true});
		}
	});

	test(`a rated closed game is ${off ? '' : 'not '}off-training for ${name}`, async t => {
		const {c, srv, lines, units, room, dir} = setup(t, {maxGames: 2}, {brain: brainOf(profile)});
		srv.login();
		await wait();
		for (const [n, deny] of [[1, true], [2, false]]) {
			srv.start(room(n));
			c.handle(`>${room(n)}\n|uhtml|otsrequest|<button>Accept</button>`);
			c.handle(`>${room(n)}\n${deny ? 'foe rejected open team sheets.' : '|showteam|p2|x'}`);
			srv.win(room(n), 'foe');
			srv.rating(room(n), 1000, 1000);
			await wait();
		}
		const want = [['closed', off], ['open', false]], flags = x => [x.sheets, x.off_training];
		assert.deepEqual(lines().map(flags), want);
		assert.deepEqual(units.map(flags), want);
		assert.deepEqual(fs.readFileSync(path.join(dir, 'results.jsonl'), 'utf8').trim().split('\n').map(x => flags(JSON.parse(x))), want);
	});
}

test('a closed game that two models played is off-training when either did not train on closed sheets', async t => {
	const A = {model: 'V1', modelSha: 'a'}, B = {model: 'V2', modelSha: 'b'};
	for (const [first, second, off] of [[V1, V2, true], [V2, V1, true], [V2, V2, false]]) {
		const one = setup(t, {}, {...A, brain: brainOf(first)});
		one.srv.login();
		await wait();
		one.srv.start(one.room(1));
		const two = setup(t, {maxGames: null}, {...B, brain: brainOf(second), gamesDir: one.dir});
		two.srv.login();
		two.srv.start(two.room(1));
		two.c.handle(`>${two.room(1)}\n|uhtml|otsrequest|<button>Accept</button>`);
		two.c.handle(`>${two.room(1)}\nfoe rejected open team sheets.`);
		two.srv.win(two.room(1), 'foe');
		two.srv.rating(two.room(1), 1000, 1000);
		await wait();
		for (const f of ['ladder.jsonl', 'results.jsonl']) {
			const x = JSON.parse(fs.readFileSync(path.join(one.dir, f), 'utf8').trim());
			assert.deepEqual([x.sheets, x.model, x.off_training], ['closed', 'V1', off], f);
		}
	}
});
