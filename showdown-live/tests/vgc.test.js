'use strict';
// vgc.bot (src/vgc.js): the client against a stand-in of the site that runs real battles on this computer (livetest/arena.js).
// How it is checked, written before the code:
//   1. it logs in with its token and sends its team, and never searches, accepts, chats, or asks for a timer
//   2. it plays all four ladders to the end, with the right team sheets, no refused choice and no default choice; with a team
//      it was handed, it plays exactly that team
//   3. paused, it stays online and plays nothing; stopping, it asks for nothing new, finishes its set, and only then ends
//   4. a dropped connection counts as lost, and the next client takes the battle up; another login (4001) is never tried again;
//      "too many logins" is tried again, a wrong token is not
//   5. several battles at once are kept apart
//   6. every battle is one line in ladder.jsonl; the token is in no file

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
require('../../engine/test/helpers/tmp'); // os.tmpdir() is in the repo's tmp/
const {Teams} = require('pokemon-showdown');
const {Arena} = require('../livetest/arena');
const {randomBrain} = require('../livetest/standin');
const {BotClient} = require('../src/client');
const {VGC_LADDERS, teamInBox} = require('../src/vgc');
const {productionFactory} = require('../../engine/src/bot/factpath');

const [OTS, OTS_RANDOM, CTS, CTS_RANDOM] = VGC_LADDERS;
const TOKEN = 'pka_planted-token-0123456789';
const TEAM = require('../../engine/test/fixtures/bot-teams/legal.json')[0].team;
const until = async (what, test, ms = 60000) => {
	for (const end = Date.now() + ms; !test();) {
		assert.ok(Date.now() < end, `timed out: ${what}`);
		await new Promise(r => setTimeout(r, 10));
	}
};
const pause = ms => new Promise(r => setTimeout(r, ms));

async function site(t, options = {}) {
	const a = new Arena({name: 'Vespasian', token: TOKEN, ladders: [CTS], ...options});
	await a.start();
	t.after(() => a.close());
	const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'vgcbot-'));
	t.after(() => fs.rmSync(dir, {recursive: true, force: true}));
	/** A client of its own, as each connection has one. */
	const connect = async (vgc = {}, more = {}) => {
		const c = new BotClient({url: a.url, name: 'Vespasian', password: TOKEN, brain: randomBrain(1),
			pipelineFactory: productionFactory({calcMode: 'verify'}), teams: TEAM, chat: false, gamesDir: dir, model: 'M', modelSha: 's',
			vgc: {replyMs: 500, teamWaitMs: 100, setWaitMs: 400, ...vgc}, ...more});
		t.after(() => c.close());
		c.events = [];
		c.units = [];
		c.said = [];
		c.log = x => c.said.push(x);
		c.onEvent = (event, data) => c.events.push({event, ...data});
		c.onUnit = u => c.units.push(u);
		c.ended = new Promise(r => { c.onLadderEnd = r; });
		await c.connect();
		return c;
	};
	const lines = () => fs.readFileSync(path.join(dir, 'ladder.jsonl'), 'utf8').trim().split('\n').map(x => JSON.parse(x));
	return {a, dir, connect, lines};
}
const clean = (a, c) => assert.deepEqual([a.refused, c.stats.errors, c.stats.defaults, c.stats.invalid, c.stats.timeouts], [[], 0, 0, 0, 0], c.said.join('\n'));

for (const ladder of VGC_LADDERS) {
	test(`${ladder}: played to the end, with the ladder's team sheets and the right team`, {timeout: 120000}, async t => {
		const {a, dir, connect, lines} = await site(t, {ladders: [ladder], seed: 3});
		const c = await connect({maxGames: 1});
		const end = await c.ended;
		assert.deepEqual([end.code, end.error], [0, null], c.said.join('\n'));
		clean(a, c);
		// a best-of set is played out: leaving it would lose it
		assert.ok(ladder === CTS ? a.battles.length === 1 : a.battles[0].set.over && a.battles.length >= 2);
		assert.ok(a.battles.every(b => b.over));
		assert.deepEqual(lines().map(x => [x.format, x.room, x.won, x.sheets, x.ended, x.model]),
			a.battles.map(b => [ladder, b.room, b.winner === 'Vespasian', ladder.includes('ots') ? 'open' : 'closed', 'win', 'M']));
		for (const b of a.battles) {
			const played = Teams.unpack(fs.readFileSync(path.join(dir, b.room, 'team.txt'), 'utf8').trim());
			const dealt = Teams.unpack(b.bot);
			const facts = team => team.map(s => [s.species || s.name, s.item, s.ability, s.moves.map(m => m.toLowerCase().replace(/[^a-z0-9]/g, '')), s.nature, s.evs]);
			assert.deepEqual(facts(played), facts(dealt));
		}
		const sent = a.got.map(x => x.slice(x.indexOf('|') + 1).split(' ')[0]);
		assert.deepEqual([...new Set(sent)].sort(), ['/cancelsearch', '/choose', ...(ladder.endsWith('random') ? ['/showteam'] : []), '/trn', '/utm']);
	});
}

test('paused it stays online and plays nothing; resumed it plays', {timeout: 60000}, async t => {
	const {a, connect} = await site(t, {paused: true});
	const c = await connect({maxGames: 1});
	await pause(400);
	assert.equal(a.battles.length, 0);
	assert.deepEqual(c.events, [{event: 'vgc', paused: true}]);
	a.resume();
	assert.equal((await c.ended).code, 0);
	assert.deepEqual(c.events.slice(1).map(e => e.event), ['vgc', 'battle']);
	assert.equal(c.units.length, 1);
});

test('stopped while paused, or with nothing open, it ends at once', {timeout: 30000}, async t => {
	const {connect} = await site(t, {paused: true});
	const c = await connect();
	c.ladder.stop();
	const end = await c.ended;
	assert.deepEqual([end.code, end.error, end.games], [0, null, 0]);
});

test('stopped in a set, it plays the set out and nothing more', {timeout: 120000}, async t => {
	const {a, connect} = await site(t, {ladders: [OTS], seed: 9});
	const c = await connect();
	await until('a battle', () => c.events.some(e => e.event === 'battle'));
	c.ladder.stop();
	assert.equal((await c.ended).code, 0);
	assert.ok(a.battles[0].set.over && a.battles.every(b => b.set === a.battles[0].set && b.over));
	clean(a, c);
});

for (const ladder of [OTS, CTS_RANDOM]) {
	test(`${ladder}: a dropped connection is lost, and the next client finishes the battle`, {timeout: 120000}, async t => {
		const {a, connect, lines} = await site(t, {ladders: [ladder], seed: 5, thinkMs: 60});
		const c = await connect();
		await until('turn 2', () => a.battles[0] && a.battles[0].log.includes('|turn|2'));
		a.drop();
		const end = await c.ended;
		assert.deepEqual([end.lost, end.code], [true, 1]);
		const c2 = await connect({maxGames: 1});
		assert.equal((await c2.ended).code, 0, c2.said.join('\n'));
		assert.equal(a.battles[0].resent, 1);
		clean(a, c2);
		const mine = lines().filter(x => x.room === a.battles[0].room);
		assert.deepEqual(mine.map(x => [x.ended, x.resumed]), [['dropped', false], ['win', true]]);
		assert.equal(mine[0].won, null);
	});
}

test('another login as the bot ends it for good', {timeout: 30000}, async t => {
	const {a, connect} = await site(t, {paused: true});
	const c = await connect();
	a.kick();
	const end = await c.ended;
	assert.deepEqual([end.code, !!end.lost], [2, false]);
	assert.match(end.error, /another process logged in/);
});

test('too many logins is worth another try, a wrong token is not', async t => {
	const {a, connect} = await site(t);
	a.limited = true;
	await assert.rejects(connect(), e => /Too many login attempts/.test(e.message) && !e.refused);
	a.limited = false;
	await assert.rejects(connect({}, {password: 'pka_wrong'}), e => /invalid token/.test(e.message) && e.refused);
});

test('two battles at once, on two ladders, are kept apart', {timeout: 120000}, async t => {
	const {a, connect, lines} = await site(t, {ladders: [CTS_RANDOM, OTS], atOnce: 2, seed: 7, thinkMs: 20});
	const c = await connect({maxGames: 4});
	await until('two at once', () => a.battles.filter(b => !b.over).length === 2);
	assert.equal((await c.ended).code, 0, c.said.join('\n'));
	clean(a, c);
	assert.equal(lines().length, a.battles.length);
});

test('a team that is never said: the bot says so and stops', {timeout: 60000}, async t => {
	const {a, connect} = await site(t, {ladders: [CTS_RANDOM], dealing: false});
	const c = await connect({teamWaitMs: 20});
	await until('the trouble', () => c.ladder.error);
	assert.match(c.ladder.error, /did not say which team/);
	assert.equal(a.got.filter(x => x.endsWith('|/showteam')).length, 5);
	c.ladder.force();
	assert.equal((await c.ended).code, 1);
});

test('a silent connection is asked for a word the site answers', {timeout: 30000}, async t => {
	const {a, connect} = await site(t, {paused: true});
	const c = await connect({}, {quietMs: 120, probeWaitMs: 120});
	await until('a question', () => a.got.includes('|/search'));
	await pause(400);
	assert.equal(c.ladder.over, false);
	c.ladder.stop();
	assert.equal((await c.ended).code, 0);
});

test('the token is in no file, and in no word of the log', {timeout: 60000}, async t => {
	const {dir, connect} = await site(t);
	const c = await connect({maxGames: 1});
	await c.ended;
	const files = fs.readdirSync(dir, {recursive: true}).map(f => path.join(dir, f)).filter(f => fs.statSync(f).isFile());
	assert.ok(files.length > 5);
	for (const f of files) assert.ok(!fs.readFileSync(f, 'utf8').includes(TOKEN), f);
	assert.ok(!c.said.join('\n').includes(TOKEN));
});

test('the team in a /showteam box, however it is wrapped; anything else is no team', () => {
	const text = Teams.export(Teams.unpack(TEAM), {useStatPoints: true});
	const html = text.replace(/&/g, '&amp;').replace(/'/g, '&#39;');
	const same = x => assert.deepEqual(Teams.unpack(teamInBox(x)).map(s => [s.species || s.name, s.item, s.evs, s.nature]),
		Teams.unpack(TEAM).map(s => [s.species || s.name, s.item, s.evs, s.nature]));
	same(`|raw|<div class="infobox"><details><summary>View team</summary>${html.replace(/\n/g, '<br />')}</details></div>`);
	same(`|html|<div class="infobox">${html.replace(/\n/g, '<br>')}</div>`);
	same(`|raw|<div class="infobox"><pre>${html}</pre></div>`);
	assert.equal(teamInBox('|move|p1a: X|Protect'), null);
	assert.equal(teamInBox('|raw|<div>Ability: none</div>'), null);
});
