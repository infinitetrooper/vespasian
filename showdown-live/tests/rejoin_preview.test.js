'use strict';
// A game taken up again at team preview after a lost connection (31 December 2026, battle ...2736702704). The bot had said
// yes to open sheets before the connection went. After the new login it waited a whole minute for the opponent's answer, with
// 24 seconds of its own time left: Showdown chose its team, and the bot then answered the old team preview request in the
// middle of turn 1's position ("fact reference "p2a" names no Pokémon in the observation"), which ended the session.
// The messages are a real battle's from the pinned Showdown, and the inputs are the real ones (closed sheets, by guesses).

const test = require('node:test');
const assert = require('node:assert/strict');
const path = require('node:path');
const {setup, wait} = require('./ladder_setup');
const {BotPlayer} = require('../../engine/src/bot/pipeline');
const {factPath, loadCalc, loadEncoder} = require('../../engine/src/bot/factpath');
const {loadTable} = require('../../engine/src/calc/odds');
const {Game} = require('../../engine/src/game');

const TINY = path.join(__dirname, '../../tests/v2/fixtures/tiny-pack');
const V2 = {name: 'md-v2', buckets: path.join(TINY, 'buckets.json.gz'), sets: path.join(TINY, 'sets.json.gz'), closed: 'believed'};
const [FOE, OWN] = require('../../engine/test/fixtures/bot-teams/legal.json').map(x => x.team);
const OTS = '|uhtml|otsrequest|<button name="send" value="/acceptopenteamsheets">Accept Open Team Sheets</button>';
const SHEETS = [`|showteam|p1|${FOE}`, `|showteam|p2|${OWN}`];

/** The bot (p2) logs in again while its game is at team preview; `log`: lines the room had after the sheets question. */
async function rejoin(t, log, extra = {}) {
	const pipelineFactory = ({team, rules}) => new BotPlayer({team, rules, calc: loadCalc('verify'), encoder: loadEncoder(),
		factPath: factPath(), table: loadTable()});
	const asked = [];
	const brain = Object.assign(async ({head}) => { asked.push(head); return {i: 0, value: 0.5, chat: null}; }, {profile: V2});
	const s = setup(t, {replyMs: 5000}, {log: x => t.diagnostic(x), pipelineFactory, brain, teams: () => OWN, sheetWaitMs: 60000, ...extra});
	const g = new Game({gameId: 'rejoin', seed: 7, teams: {p1: FOE, p2: OWN}});
	let from = 0, rqid = 1;
	const news = () => {
		const lines = g.viewLines('p2', from);
		from += lines.length;
		return lines.filter(l => !l.startsWith('|showteam|')).map(l => l.replace(/^\|player\|p1\|[^|]*/, '|player|p1|foe')
			.replace(/^\|player\|p2\|[^|]*/, '|player|p2|Vespasian'));
	};
	const request = () => `|request|${JSON.stringify({...g.request('p2'), rqid: rqid += 2})}`;
	const say = (...lines) => s.c.handle([`>${s.room(1)}`, ...lines].join('\n'));
	s.srv.login();
	s.srv.update([], [s.room(1)]);
	say('|init|battle', ...news(), OTS, ...log);
	say(request());
	await wait(50);
	const choices = () => s.sent.filter(x => x.includes('|/choose '));
	/** Showdown's answer to both teams chosen: turn 1. */
	const begin = async () => {
		for (const side of ['p1', 'p2']) g.choose(side, 'team 1234');
		say('|', ...news());
		say(request());
		await wait(50);
	};
	return {...s, g, say, begin, choices, asked, game: s.c.games.get(s.room(1))};
}

test('little time left at the new login: the team is chosen at once, without the opponent\'s answer', async t => {
	const r = await rejoin(t, ['|inactive|foe has 60 seconds left.', '|inactive|Vespasian has 60 seconds left.', '|inactive|Vespasian has 30 seconds left.']);
	assert.match(r.choices().join(), /^[^,]*\/choose team \d{4}\|3$/);
	assert.deepEqual([r.game.sheets, r.game.sheetsReason], ['closed', 'no_answer']);
	await r.begin();
	assert.match(r.choices()[1], /\|5$/);
	assert.deepEqual(r.asked.map(x => x.kind), ['preview', 'turn']);
	assert.deepEqual([r.c.stats.errors, r.c.stats.defaults, r.c.ladder.stopping], [0, 0, false]);
});

test('time left at the new login: the bot waits for the answer until its own time runs short', async t => {
	const r = await rejoin(t, ['|inactive|foe has 30 seconds left.', '|inactive|Vespasian reconnected and has 45 seconds left.']);
	assert.deepEqual(r.choices(), []);
	r.say('|c|foe|/me |inactive|Vespasian has 5 seconds left.');       // a chat line is not the server's word
	await wait();
	assert.deepEqual(r.choices(), []);
	r.say('|inactive|Vespasian has 30 seconds left.');
	await wait(50);
	assert.equal(r.choices().length, 1);
});

test('sheets that the opponent agreed to while the bot was away are read, however little time is left', async t => {
	const r = await rejoin(t, ['|inactive|Vespasian has 30 seconds left.', ...SHEETS]);
	assert.equal(r.game.sheets, 'open');
	assert.equal(r.choices().length, 1);
	assert.equal(r.c.stats.errors, 0);
});

test('Showdown chose the team: the old request is not answered, the first turn is, and the session goes on', async t => {
	const r = await rejoin(t, []);
	assert.deepEqual(r.choices(), []);
	await r.begin();
	assert.equal(r.choices().length, 1);
	assert.match(r.choices()[0], /\/choose (?!default).*\|5$/);
	assert.deepEqual([r.c.stats.errors, r.c.stats.defaults, r.c.ladder.stopping], [0, 0, false]);
	r.srv.win(r.room(1), 'foe');
	r.srv.rating(r.room(1), 1000, 990);
	await wait(60);
	assert.deepEqual(r.ends, []);
	assert.equal(r.searches().length, 1);
});

test('Showdown chose the team while the bot was choosing: its late team is not sent', async t => {
	let answer;
	const brain = Object.assign(({head}) => (head.kind === 'preview' ? new Promise(done => { answer = done; })
		: Promise.resolve({i: 0, value: 0.5, chat: null})), {profile: V2});
	const r = await rejoin(t, ['|inactive|Vespasian has 30 seconds left.'], {brain});
	await r.begin();
	answer({i: 0, value: 0.5, chat: null});
	await wait(50);
	assert.equal(r.choices().length, 1);
	assert.match(r.choices()[0], /\|5$/);
	assert.deepEqual([r.c.stats.errors, r.c.stats.defaults], [0, 0]);
});
