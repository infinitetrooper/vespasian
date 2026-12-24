'use strict';
// Rated games and challenges in one session, one game at a time, against a scripted fake server inside the test
// (written before the code). The real (local) server runs in test_ladder10.py.
//
//   new BotClient({..., ladder: {format, maxGames, rated, searchDelayMs}})     showdown-live/src/ladder.js
//     .ladder.stop() first stop signal      .ladder.force(reason) second one, or the grace time is over
//     .ladder.dropped() the connection is gone      .onLadderGame(line)      .onLadderEnd({code, error, games})
//     .onUnit(unit) every finished game or set, challenges too      .onEvent(name, data) mode, searching, challenge, battle
//   parseRating(line) -> {name, before, after} | null
//   checkTeam(packed, format) -> [problem, ...]      showdown-live/src/team.js

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');

const BO1 = 'gen9championsvgc2026regmd';
const BO3 = 'gen9championsvgc2026regmdbo3';
const wait = (ms = 15) => new Promise(r => setTimeout(r, ms));

function fakePipeline() {
	return {
		feed() {}, setRules() {},
		decide: () => ({kind: 'turn', legal: [{choice: 'move 1 1, move 1 1'}], n: 1, block: null, facts: null, obs4: {}, opts4: []}),
		stats: {},
	};
}

/** A client in ladder mode with everything it sends in `sent`; `srv` says what the server says. */
function setup(t, ladder = {}, extra = {}) {
	const {BotClient} = require('../src/client');
	const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'p10ladder-'));
	t.after(() => fs.rmSync(dir, {recursive: true, force: true}));
	const sent = [];
	const ends = [], units = [], events = [];
	const format = ladder.format || BO1;
	const c = new BotClient({url: 'ws://127.0.0.1:1/showdown/websocket', name: 'Vespasian', brain: async () => ({i: 0}),
		pipelineFactory: () => fakePipeline(), teams: () => 'packedteam', gamesDir: dir, sheetWaitMs: 50,
		ladder: {format, maxGames: 2, searchDelayMs: 0, settleMs: 5, replyMs: 60, ratingWaitMs: 40, ...ladder}, ...extra});
	c.send = x => sent.push(x);
	c.onLadderEnd = e => ends.push(e);
	c.onUnit = u => units.push(u);
	c.onEvent = (event, data) => events.push({event, ...data});
	t.after(() => c.close());
	const srv = {
		login: () => c.handle('|updateuser| Vespasian|1|1|{}'),
		update: (searching, rooms) => c.handle(`|updatesearch|${JSON.stringify({searching,
			games: rooms && rooms.length ? Object.fromEntries(rooms.map(r => [r, 'x'])) : null})}`),
		start: (room, opp = 'foe') => {
			srv.update([], []);
			srv.update([], [room]);
			c.handle(`>${room}\n|init|battle\n|player|p1|Vespasian|1|\n|player|p2|${opp}|1|\n|rated|\n|clearpoke`);
		},
		friendly: (room, opp = 'someone') => c.handle(`>${room}\n|init|battle\n|player|p1|Vespasian|1|\n|player|p2|${opp}|1|\n|clearpoke`),
		challenge: (from, format = BO1) => c.handle(`|pm| ${from}| Vespasian|/challenge ${format}|${format}|||`),
		withdraw: from => c.handle(`|pm| ${from}| Vespasian|/challenge`),
		taken: from => c.handle(`|pm| Vespasian| ${from}|/challenge`),       // what the server says to both at an accept
		rating: (room, before, after, name = 'Vespasian') => c.handle(`>${room}\n|raw|${name}'s rating: ${before} &rarr; <strong>${after}</strong><br />(${after >= before ? '+' : ''}${after - before} for x)`),
		win: (room, who, note = '') => { srv.update([], []); c.handle(`>${room}\n${note}|\n|win|${who}`); },
	};
	const lines = () => {
		const f = path.join(dir, 'ladder.jsonl');
		return fs.existsSync(f) ? fs.readFileSync(f, 'utf8').trim().split('\n').map(x => JSON.parse(x)) : [];
	};
	const searches = () => sent.filter(x => x.startsWith('|/search'));
	const accepts = () => sent.filter(x => x.startsWith('|/accept'));
	const rejects = () => sent.filter(x => x.startsWith('|/reject'));
	return {c, sent, ends, units, events, srv, lines, searches, accepts, rejects, dir, room: n => `battle-${format}-${n}`};
}

test('searches once logged in, team first; exactly N games, never two at once; the lines carry the ratings', async t => {
	const {srv, sent, ends, lines, searches, room} = setup(t);
	await wait();
	assert.deepEqual(sent, [], 'searched before the login');
	srv.login();
	await wait();
	assert.deepEqual(sent, ['|/utm packedteam', `|/search ${BO1}`]);
	srv.update([BO1], []);
	srv.login();                       // Showdown sends updateuser again at any settings change
	await wait();
	assert.equal(searches().length, 1);
	srv.start(room(1));
	await wait();
	assert.equal(searches().length, 1, 'searched while a game is open');
	assert.ok(sent.includes(`${room(1)}|/timer on`), 'without the timer an absent opponent holds the game forever');
	srv.win(room(1), 'Vespasian');
	await wait(5);
	assert.equal(searches().length, 1, 'searched before the rating arrived');
	srv.rating(room(1), 1000, 1040);
	srv.rating(room(1), 1010, 1000, 'foe');
	await wait();
	assert.equal(searches().length, 2);
	srv.update([BO1], []);
	srv.start(room(2));
	srv.rating(room(2), 1010, 1000, 'foe');
	srv.win(room(2), 'foe');
	srv.rating(room(2), 1040, 1020);
	await wait(80);
	assert.equal(searches().length, 2, 'more than N games');
	assert.deepEqual(ends, [{code: 0, error: null, games: 2}]);
	const got = lines().map(({t: _, ...x}) => x);
	assert.deepEqual(got.map(x => [x.format, x.set, x.won, x.ended, x.rating_before, x.rating_after]),
		[[BO1, false, true, 'win', 1000, 1040], [BO1, false, false, 'win', 1040, 1020]]);
	assert.deepEqual(got[0].rooms, [room(1)]);
});

test('a popup that refuses the search stops the session with the reason and no second search', async t => {
	const {c, srv, ends, searches} = setup(t);
	srv.login();
	await wait();
	c.handle('|popup|Your team was rejected for the following reasons:||||- Koraidon is banned.');
	await wait(100);
	assert.equal(searches().length, 1);
	assert.equal(ends.length, 1);
	assert.equal(ends[0].code, 1);
	assert.match(ends[0].error, /Koraidon is banned/);
});

test('a popup during a game, or once the search is running, is not a refusal; a restarting server is asked again later', async t => {
	const {c, srv, ends, searches, room} = setup(t, {restartWaitMs: 60});
	srv.login();
	await wait();
	srv.update([BO1], []);
	c.handle('|popup|Someone sent you a message');
	await wait();
	assert.deepEqual(ends, []);
	srv.start(room(1));
	c.handle('|popup|The server is restarting. Battles will be available again in a few minutes.');
	await wait();
	assert.deepEqual(ends, [], 'the open game goes on');
	srv.win(room(1), 'foe');
	srv.rating(room(1), 1000, 1000);
	await wait();
	srv.update([BO1], []);
	c.handle('|popup|The server is restarting. Battles will be available again in a few minutes.');
	srv.update([], []);
	await wait(30);
	assert.equal(searches().length, 2, 'asked again at once');
	await wait(60);
	assert.equal(searches().length, 3);
	assert.deepEqual(ends, []);
});

test('an opponent who went offline before the start only means one more search', async t => {
	const {c, srv, ends, searches} = setup(t);
	srv.login();
	await wait();
	srv.update([BO1], []);
	c.handle('|popup|Sorry, your opponent foe went offline before your battle could start.');
	await wait(30);
	assert.equal(searches().length, 2);
	assert.deepEqual(ends, []);
});

test('no answer to a search, or a search that vanishes, stops the session', async t => {
	for (const vanish of [false, true]) {
		const {srv, ends, searches} = setup(t);
		srv.login();
		await wait();
		if (vanish) { srv.update([BO1], []); srv.update([], []); }
		await wait(130);
		assert.equal(searches().length, 1);
		assert.equal(ends.length, 1);
		assert.equal(ends[0].code, 1);
	}
});

test('Bo3: the set is the unit, however many games it has; the set\'s rating comes in its last game', async t => {
	const {c, srv, ends, lines, searches, sent, room} = setup(t, {format: BO3, maxGames: 1});
	const set = `game-bestof3-${BO3}-1`;
	srv.login();
	await wait();
	srv.update([BO3], []);
	srv.update([], [set]);
	c.handle(`>${set}\n|init|chat\n|title|x`);
	for (const [n, who] of [[2, 'Vespasian'], [3, 'foe'], [4, 'Vespasian']]) {
		c.handle(`>${room(n)}\n|init|battle\n|player|p1|Vespasian|1|\n|player|p2|foe|1|\n|rated|\n|showteam|p2|x`);
		if (n === 4) c.handle(`>${set}\n|win|Vespasian`);
		c.handle(`>${room(n)}\n|\n|win|${who}`);
		if (n < 4) c.handle(`>${set}\n|c|~|/uhtml controls,Are you ready for game ${n}?<button name="send" value="/msgroom ${set},/confirmready">x</button>`);
		await wait();
		assert.equal(searches().length, 1);
		assert.equal(lines().length, 0);
	}
	srv.update([], [room(4)]);           // the server still lists the set's last game for a moment
	srv.rating(room(4), 1000, 1050);
	await wait();
	assert.equal(sent.filter(x => x.includes('/confirmready')).length, 2);
	assert.deepEqual(ends, [{code: 0, error: null, games: 1}]);
	const [x] = lines();
	assert.deepEqual([x.set, x.won, x.ended, x.sheets, x.off_training, x.rating_before, x.rating_after, x.room, x.rooms],
		[true, true, 'win', 'open', false, 1000, 1050, set, [room(2), room(3), room(4)]]);
	assert.equal(lines().length, 1);
});

test('forfeits and timeouts are named; words in the chat are not read as either', async t => {
	const {srv, lines, room} = setup(t, {maxGames: 4});
	srv.login();
	const notes = ['|-message|foe forfeited.\n', '|-message|foe lost due to inactivity.\n', '|c|foe|Vespasian forfeited.\n', '|-message|foe forfeited by changing their name.\n'];
	for (const [i, note] of notes.entries()) {
		await wait();
		srv.update([BO1], []);
		srv.start(room(i));
		srv.win(room(i), 'Vespasian', note);
		srv.rating(room(i), 1000, 1040);
	}
	await wait();
	assert.deepEqual(lines().map(x => x.ended), ['forfeit', 'timeout', 'win', 'forfeit']);
});

test('a set given up between its games', async t => {
	const {c, srv, lines, room} = setup(t, {format: BO3, maxGames: 1});
	const set = `game-bestof3-${BO3}-1`;
	srv.login();
	await wait();
	c.handle(`>${set}\n|init|chat`);
	c.handle(`>${room(2)}\n|init|battle\n|player|p1|Vespasian|1|\n|player|p2|foe|1|\n|rated|\n|win|foe`);
	c.handle(`>${set}\n||foe forfeited the series.\n|win|Vespasian`);
	srv.rating(room(2), 1000, 1040);
	await wait();
	assert.deepEqual(lines().map(x => [x.won, x.ended]), [[true, 'forfeit']]);
});

test('closed sheets are flagged off-training in the ladder file', async t => {
	const {c, srv, lines, room} = setup(t, {maxGames: 1});
	srv.login();
	await wait();
	srv.start(room(1));
	c.handle(`>${room(1)}\n|uhtml|otsrequest|<button>Accept</button>`);
	c.handle(`>${room(1)}\n|raw|<div>foe rejected open team sheets.</div>`);
	srv.win(room(1), 'foe');
	srv.rating(room(1), 1000, 1000);
	await wait();
	assert.deepEqual(lines().map(x => [x.sheets, x.off_training]), [['closed', true]]);
});

test('a rating that never comes: the line is written with none', async t => {
	const {srv, lines, ends, room} = setup(t, {maxGames: 1});
	srv.login();
	await wait();
	srv.start(room(1));
	srv.win(room(1), 'Vespasian');
	await wait(90);
	assert.deepEqual(lines().map(x => [x.won, x.rating_before, x.rating_after]), [[true, null, null]]);
	assert.equal(ends[0].code, 0);
});

test('parseRating reads Showdown\'s line, names with special characters too', () => {
	const {parseRating} = require('../src/ladder');
	assert.deepEqual(parseRating('|raw|a&apos;s b&amp;c&apos;s rating: 1234 &rarr; <strong>1201</strong><br />(-33 for losing)'.replace("c&apos;s", "c's")),
		{name: "a's b&c", before: 1234, after: 1201});
	assert.equal(parseRating('|c|foe|Vespasian\'s rating: 1 &rarr; <strong>2</strong><br />(+1 for winning)'), null);
	assert.equal(parseRating('|raw|Ratings not updated. The ladders are currently disabled.'), null);
});

test('first stop: the search is cancelled and nothing more is searched', async t => {
	const {c, srv, sent, ends, searches} = setup(t);
	srv.login();
	await wait();
	srv.update([BO1], []);
	c.ladder.stop();
	assert.ok(sent.includes('|/cancelsearch'));
	srv.update([], []);
	await wait(60);
	assert.equal(searches().length, 1);
	assert.deepEqual(ends, [{code: 0, error: null, games: 0}]);
});

test('first stop while the server is still checking the search: cancelled again once it is running', async t => {
	const {c, srv, sent, ends} = setup(t);
	srv.login();
	await wait();
	c.ladder.stop();
	srv.update([], []);                  // the answer to a cancel that came too early
	await wait(20);
	assert.deepEqual(ends, [], 'left with a search on its way');
	srv.update([BO1], []);
	assert.equal(sent.filter(x => x === '|/cancelsearch').length, 2);
	srv.update([], []);
	await wait(30);
	assert.equal(ends.length, 1);
});

test('first stop with a game open, or one that starts at that moment: it is finished, then the end', async t => {
	for (const race of [false, true]) {
		const {c, srv, sent, ends, lines, searches, room} = setup(t);
		srv.login();
		await wait();
		srv.update([BO1], []);
		if (race) c.ladder.stop();
		srv.start(room(1));
		if (!race) c.ladder.stop();
		await wait(100);
		assert.deepEqual(ends, []);
		const req = {active: [{moves: []}, {moves: []}], side: {id: 'p1', pokemon: []}, rqid: 3};
		c.handle(`>${room(1)}\n|\n|turn|1\n|request|${JSON.stringify(req)}`);
		await wait();
		assert.ok(sent.some(x => x.startsWith(`${room(1)}|/choose`)), 'stopped playing');
		srv.win(room(1), 'Vespasian');
		srv.rating(room(1), 1000, 1040);
		await wait();
		assert.equal(searches().length, 1);
		assert.equal(lines().length, 1);
		assert.deepEqual(ends, [{code: 0, error: null, games: 1}]);
	}
});

test('second stop, or a lost connection: at once, and the open game is still written down', async t => {
	for (const [call, ended] of [['force', 'stopped'], ['dropped', 'dropped']]) {
		const {c, srv, ends, lines, room} = setup(t);
		srv.login();
		await wait();
		srv.start(room(1));
		c.ladder[call]();
		assert.equal(ends.length, 1);
		assert.equal(ends[0].code, 1);
		assert.deepEqual(lines().map(x => [x.ended, x.won]), [[ended, null]]);
	}
	const {c, srv, ends} = setup(t);
	srv.login();
	await wait();
	c.ladder.dropped();
	assert.equal(ends[0].code, 1);
});

test('an opponent who disconnects may come back: the bot plays on', async t => {
	const {c, srv, sent, lines, room} = setup(t);
	srv.login();
	await wait();
	srv.start(room(1));
	c.handle(`>${room(1)}\n|player|p2|`);
	c.handle(`>${room(1)}\n|player|p2|foe|1|`);
	const req = {active: [{moves: []}, {moves: []}], side: {id: 'p1', pokemon: []}, rqid: 3};
	c.handle(`>${room(1)}\n|\n|turn|1\n|request|${JSON.stringify(req)}`);
	await wait();
	assert.ok(sent.some(x => x.startsWith(`${room(1)}|/choose`)));
	assert.equal(lines().length, 0);
});

test('a battle the opponent hides is renamed by the server: the same game goes on under its new name', async t => {
	const {c, srv, sent, lines, room} = setup(t, {maxGames: 1});
	srv.login();
	await wait();
	srv.start(room(1));
	const hidden = `${room(1)}-abc123pw`;
	const req = {active: [{moves: []}, {moves: []}], side: {id: 'p1', pokemon: []}, rqid: 3};
	c.handle(`>${room(1)}\n|\n|turn|1\n|request|${JSON.stringify(req)}`);
	await wait();
	c.handle(`>${room(1)}\n|noinit|rename|${hidden}|x`);
	srv.update([], [hidden]);
	// the first answer may have gone to the old name and been lost: it is sent again, and a late copy is no error
	assert.deepEqual(sent.filter(x => x.includes('/choose')), [`${room(1)}|/choose move 1 1, move 1 1|3`, `${hidden}|/choose move 1 1, move 1 1|3`]);
	c.handle(`>${hidden}\n|error|[Invalid choice] Sorry, too late to make a different move; the next turn has already started`);
	c.handle(`>${hidden}\n|\n|turn|2\n|request|${JSON.stringify({...req, rqid: 5})}`);
	await wait();
	assert.ok(sent.some(x => x === `${hidden}|/choose move 1 1, move 1 1|5`), sent.join('\n'));
	assert.equal(c.stats.invalid, 0);
	srv.win(hidden, 'Vespasian');
	srv.rating(hidden, 1000, 1040);
	await wait();
	assert.equal(c.stats.games, 1);
	assert.deepEqual(lines().map(x => [x.format, x.won, x.rating_after]), [[BO1, true, 1040]]);
});

test('a game of an earlier session is finished and counted, never a second one beside it', async t => {
	const {srv, searches, lines, ends, room} = setup(t, {maxGames: 1});
	srv.login();
	srv.start(room(7));
	await wait(30);
	assert.equal(searches().length, 0);
	srv.win(room(7), 'foe');
	srv.rating(room(7), 1000, 1000);
	await wait();
	assert.equal(searches().length, 0);
	assert.deepEqual(lines().map(x => x.resumed), [true]);
	assert.equal(ends.length, 1);
});

test('without the ladder option nothing about the messages changes', async t => {
	const {c, sent, srv, room, dir} = setup(t, {}, {ladder: null});
	c.handle('|challstr|4|abc');
	await wait();
	srv.login();
	srv.update([], []);
	c.handle('|popup|hello');
	c.handle(`|pm| someone| Vespasian|/challenge ${BO1}|${BO1}|||`);
	srv.start(room(1));
	srv.win(room(1), 'Vespasian');
	srv.rating(room(1), 1000, 1040);
	await wait(60);
	assert.deepEqual(sent, ['|/trn Vespasian,0,', '|/utm packedteam', '|/accept someone']);
	assert.ok(!fs.existsSync(path.join(dir, 'ladder.jsonl')));
});

test('the ladder option is refused without a format the bot plays, and with a number of games that is none', () => {
	const {BotClient} = require('../src/client');
	for (const ladder of [{format: 'gen9ou', maxGames: 1}, {maxGames: 1}, {format: BO1, maxGames: 0}, {format: BO1, maxGames: 1.5}, {format: BO1, maxGames: -1}]) {
		assert.throws(() => new BotClient({url: 'x', name: 'V', ladder}), /ladder/);
	}
	assert.equal(new BotClient({url: 'x', name: 'V', ladder: {format: BO1}}).ladder.maxGames, null);      // no limit
});

test('checkTeam: the pinned validator\'s own words, per format', () => {
	const {checkTeam, readTeamFile} = require('../src/team');
	const FX = path.join(__dirname, '../../engine/test/fixtures/bot-teams');
	for (const f of [BO1, BO3]) {
		assert.deepEqual(checkTeam(readTeamFile(path.join(FX, 'legal.json')), f), []);
		for (const x of require(path.join(FX, 'illegal.json'))) assert.equal(checkTeam(x.team, f)[0], x.message);
		assert.ok(checkTeam('', f).length);
		assert.ok(checkTeam('Pikachu @ Light Ball', f).length);
	}
});

test('chat cannot pass for the server: typed "forfeited." and "rejected open team sheets" change nothing', async t => {
	for (const chat of ['|c|foe|', '|c:|1766500000|foe|', '|chat|foe|']) {
		const {c, srv, room} = setup(t);
		srv.login();
		srv.start(room(1));
		const game = c.games.get(room(1));
		const sheets = game.sheets;
		c.handle(`>${room(1)}\n${chat}foe rejected open team sheets.\n${chat}Vespasian forfeited.\n${chat}Vespasian lost due to inactivity.`);
		assert.equal(game.sheets, sheets, chat);
		assert.ok(!game.forfeitBy, chat);
		assert.equal(game.timeouts, 0, chat);
		c.handle(`>${room(1)}\n|-message|foe forfeited.`);
		assert.equal(game.forfeitBy, 'foe');
	}
});

test('a team file may hold Showdown\'s export text or a packed team; both read the same', t => {
	const {Teams} = require('pokemon-showdown');
	const {readTeamFile, checkTeam} = require('../src/team');
	const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'p10team-'));
	t.after(() => fs.rmSync(dir, {recursive: true, force: true}));
	const file = JSON.parse(fs.readFileSync(path.join(__dirname, '../../data/archetype-teams.json'), 'utf8'));
	const team = Teams.pack(file.teams[0].sets);
	fs.writeFileSync(path.join(dir, 'packed.txt'), team + '\n');
	fs.writeFileSync(path.join(dir, 'export.txt'), Teams.export(Teams.unpack(team)));
	fs.writeFileSync(path.join(dir, 'junk.txt'), '\n');
	const names = x => Teams.unpack(x).map(p => [p.species || p.name, p.item, p.ability, p.nature, p.moves.map(m => m.toLowerCase().replace(/[^a-z0-9]/g, ''))]);
	const a = readTeamFile(path.join(dir, 'packed.txt')), b = readTeamFile(path.join(dir, 'export.txt'));
	assert.equal(a, team);
	assert.deepEqual(JSON.stringify(names(b)).toLowerCase().replace(/[^a-z0-9[\],"]/g, ''), JSON.stringify(names(a)).toLowerCase().replace(/[^a-z0-9[\],"]/g, ''));
	assert.deepEqual(checkTeam(b, BO1), checkTeam(a, BO1));
	assert.ok(checkTeam(readTeamFile(path.join(dir, 'junk.txt')), BO1).length);
});

test('a brain or a pipeline that fails: the open game is finished, then no more rated games, and it is an error', async t => {
	const broken = {
		brain: {brain: async () => ({t: 'error'}), pipelineFactory: () => ({...fakePipeline(), decide: () => ({kind: 'turn',
			legal: [{choice: 'move 1 1'}, {choice: 'move 2 1'}], n: 2, block: null, facts: null, obs4: {}, opts4: []})})},
		pipeline: {pipelineFactory: () => ({...fakePipeline(), decide() { throw new Error('broken'); }})},
		'no legal choice': {pipelineFactory: () => ({...fakePipeline(), decide: () => ({kind: 'turn', legal: [], n: 0})})},
	};
	for (const [what, extra] of Object.entries(broken)) {
		const {c, srv, sent, ends, lines, searches, room} = setup(t, {maxGames: 5}, extra);
		srv.login();
		await wait();
		srv.update([BO1], []);
		srv.start(room(1));
		const game = c.games.get(room(1));
		Object.assign(game, {request: {rqid: 3, active: [{}], side: {id: 'p1', pokemon: []}}, positionSeen: true});
		c._maybeDecide(game);
		await wait();
		assert.ok(sent.some(x => x.startsWith(`${room(1)}|/choose default`)), what);
		assert.deepEqual(ends, [], `${what}: the open game was left`);
		srv.win(room(1), 'foe');
		srv.rating(room(1), 1000, 980);
		await wait(60);
		assert.equal(searches().length, 1, what);
		assert.equal(lines().length, 1);
		assert.equal(ends.length, 1);
		assert.equal(ends[0].code, 1);
		assert.match(ends[0].error, /could not choose a move/);
	}
});

test('first stop as a match is made: the bot waits for the server, not for a second, and plays the game', async t => {
	const {c, srv, ends, lines, room} = setup(t, {replyMs: 500, settleMs: 10});
	srv.login();
	await wait(30);
	srv.update([BO1], []);
	c.ladder.stop();
	await wait(100);                   // a slow connection: the server has not answered yet
	assert.deepEqual(ends, []);
	srv.start(room(1));
	await wait(60);
	assert.deepEqual(ends, [], 'left a game that had just started');
	srv.win(room(1), 'Vespasian');
	srv.rating(room(1), 1000, 1020);
	await wait(40);
	assert.equal(lines().length, 1);
	assert.deepEqual(ends, [{code: 0, error: null, games: 1}]);
});

test('rated games only from an account Showdown knows as a bot; any other plays challenges only and says so', async t => {
	const login = settings => `|updateuser| Vespasian|1|1|${settings}`;
	const real = {url: 'wss://sim3.psim.us/showdown/websocket'};         // only a name here: nothing connects
	for (const settings of ['{"allowLadderBots":false}', '{}', 'not json', '{"allowLadderBots":"yes"}']) {
		const {c, sent, ends, events, srv, searches, accepts} = setup(t, {}, real);
		c.handle(login(settings));
		await wait();
		assert.deepEqual(sent, [], settings);
		assert.deepEqual(events.map(x => [x.event, x.rated]), [['mode', false]]);
		assert.match(events[0].reason, /not registered as a bot/);
		c.handle(login('{"allowLadderBots":true}'));
		await wait();
		assert.deepEqual(sent, [], 'searched after all: the first login decides');
		srv.challenge('someone');
		assert.deepEqual(accepts(), ['|/accept someone']);
		assert.equal(searches().length, 0);
		assert.deepEqual(ends, []);
	}
	const {c, searches, events} = setup(t, {}, real);
	c.handle(login('{"allowLadderBots":true}'));
	await wait();
	assert.equal(searches().length, 1);
	assert.deepEqual(events[0], {event: 'mode', rated: true, reason: null});
});

// ---- challenges beside the rated search -----------------------------------------------------------------------

test('challenges only: never a search; a challenge is played, written as one and not in the ladder file', async t => {
	const {c, srv, sent, events, units, lines, searches, ends, room, dir} = setup(t, {rated: false});
	srv.login();
	await wait(80);
	assert.deepEqual(sent, []);
	assert.equal(events[0].rated, false);
	srv.challenge('someone');
	assert.deepEqual(sent, ['|/utm packedteam', '|/accept someone']);
	srv.taken('someone');
	srv.update([], [room(1)]);
	srv.friendly(room(1));
	srv.win(room(1), 'Vespasian');
	await wait();
	assert.deepEqual(units.map(u => [u.kind, u.format, u.room, u.won, u.ended, u.opponent, u.resumed]),
		[['challenge', BO1, room(1), true, 'win', 'someone', false]]);
	assert.deepEqual(lines(), []);
	const saved = JSON.parse(fs.readFileSync(path.join(dir, 'results.jsonl'), 'utf8'));
	assert.equal(saved.rated, false);
	assert.deepEqual(events.filter(x => x.event === 'battle'), [{event: 'battle', room: room(1), kind: 'challenge', opponent: 'someone', resumed: false}]);
	srv.challenge('other', BO3);
	assert.ok(sent.includes('|/accept other'), 'the next one is taken too');
	assert.equal(searches().length, 0);
	assert.deepEqual(ends, []);
	c.ladder.stop();
	await wait(30);
});

test('a challenge between two searches is taken at once; the search follows after the game', async t => {
	const {srv, sent, searches, accepts, room} = setup(t, {searchDelayMs: 30, maxGames: null});
	srv.login();
	srv.challenge('someone');
	assert.deepEqual(sent, ['|/utm packedteam', '|/accept someone']);
	srv.friendly(room(1));
	await wait(60);
	assert.equal(searches().length, 0, 'searched during the challenge game');
	srv.win(room(1), 'someone');
	await wait(15);
	assert.equal(searches().length, 0, 'no pause after the game');
	await wait(40);
	assert.equal(searches().length, 1);
	assert.equal(accepts().length, 1);
});

test('a challenge during the search: the search is cancelled first, then the challenge is accepted', async t => {
	for (const confirmed of [true, false]) {
		const {c, srv, sent, accepts, searches, room} = setup(t, {settleMs: 20, replyMs: 300});
		srv.login();
		await wait(35);
		if (confirmed) srv.update([BO1], []);
		srv.challenge('someone', BO3);                        // the queue is Bo1; both formats are played
		assert.equal(sent.at(-1), '|/cancelsearch');
		srv.update([], []);
		assert.deepEqual(accepts(), [], 'accepted before a match could show itself');
		await wait(40);
		assert.deepEqual(sent.slice(-2), ['|/utm packedteam', '|/accept someone']);
		srv.taken('someone');
		c.handle(`>game-bestof3-${BO3}-9\n|init|chat`);
		c.handle(`>battle-${BO3}-10\n|init|battle\n|player|p1|Vespasian|1|\n|player|p2|someone|1|\n|clearpoke`);
		await wait(60);
		assert.equal(searches().length, 1);
		assert.equal(c.ladder.unit.kind, 'challenge');
		assert.equal(c.ladder.unit.room, `game-bestof3-${BO3}-9`);
		void room;
	}
});

test('the race: a match made just before the cancel is played and the challenge turned down', async t => {
	const {srv, accepts, rejects, units, room} = setup(t, {settleMs: 20, replyMs: 300});
	srv.login();
	await wait(35);
	srv.update([BO1], []);
	srv.challenge('someone');
	srv.start(room(1));
	assert.deepEqual(rejects(), ['|/reject someone']);
	await wait(50);
	assert.deepEqual(accepts(), []);
	srv.win(room(1), 'foe');
	srv.rating(room(1), 1000, 990);
	await wait();
	assert.deepEqual(units.map(u => [u.kind, u.rating_after]), [['rated', 990]]);
});

test('the race: the server lists the match before its room: the challenge waits no longer and is turned down', async t => {
	const {srv, accepts, rejects, room, units} = setup(t, {settleMs: 15, replyMs: 300});
	srv.login();
	await wait(30);
	srv.update([BO1], []);
	srv.challenge('someone');
	srv.update([], [room(1)]);
	await wait(40);
	assert.deepEqual([accepts(), rejects()], [[], ['|/reject someone']]);
	srv.start(room(1));
	srv.win(room(1), 'foe');
	srv.rating(room(1), 1000, 990);
	await wait();
	assert.equal(units.length, 1);
});

test('the race: a search the server was still checking starts after the cancel: it is cancelled again', async t => {
	const {srv, sent, accepts} = setup(t, {settleMs: 20, replyMs: 300});
	srv.login();
	await wait(35);
	srv.challenge('someone');
	srv.update([], []);                            // nothing to cancel yet
	await wait(5);
	srv.update([BO1], []);
	assert.equal(sent.filter(x => x === '|/cancelsearch').length, 2);
	await wait(40);
	assert.deepEqual(accepts(), [], 'accepted with a search running');
	srv.update([], []);
	await wait(40);
	assert.deepEqual(accepts(), ['|/accept someone']);
	srv.update([BO1], []);                         // and never one beside an accepted challenge
	assert.equal(sent.filter(x => x === '|/cancelsearch').length, 3);
});

test('a cancel the server does not answer: the challenge is turned down and the search goes on', async t => {
	const {srv, rejects, accepts, ends, searches, room} = setup(t, {replyMs: 60});
	srv.login();
	await wait();
	srv.update([BO1], []);
	srv.challenge('someone');
	await wait(90);
	assert.deepEqual([rejects(), accepts(), ends], [['|/reject someone'], [], []]);
	srv.update([], []);                            // the late answer: the search is over, so there is a new one
	await wait(30);
	assert.equal(searches().length, 2);
	assert.deepEqual(ends, []);
	srv.update([BO1], []);
	srv.start(room(1));
});

test('a challenge taken back while the search is being cancelled: a new search', async t => {
	const {srv, accepts, searches, ends} = setup(t, {replyMs: 300});
	srv.login();
	await wait();
	srv.update([BO1], []);
	srv.challenge('someone');
	srv.withdraw('someone');
	srv.update([], []);
	await wait(40);
	assert.deepEqual(accepts(), []);
	assert.equal(searches().length, 2);
	assert.deepEqual(ends, []);
});

test('an accepted challenge that never becomes a game: a popup, or no room in time; then the search', async t => {
	for (const how of ['popup', 'withdrawn', 'silence']) {
		const {c, srv, searches, accepts, ends, units} = setup(t, {acceptWaitMs: 40, searchDelayMs: 20});
		srv.login();
		srv.challenge('someone');
		if (how === 'popup') c.handle('|popup|someone is not challenging you. Maybe they cancelled before you accepted?');
		if (how === 'withdrawn') srv.withdraw('someone');
		if (how !== 'silence') { await wait(30); assert.equal(searches().length, 1, how); }
		await wait(80);
		assert.equal(searches().length, 1, how);
		assert.equal(accepts().length, 1);
		assert.deepEqual([ends, units], [[], []]);
	}
});

test('the room of an accepted challenge comes after the word that it was taken: no search in between', async t => {
	const {srv, searches, room, units} = setup(t, {searchDelayMs: 40, settleMs: 5});
	srv.login();
	srv.challenge('someone');
	srv.taken('someone');
	await wait(20);
	srv.friendly(room(1));
	await wait(60);
	assert.equal(searches().length, 0);
	srv.win(room(1), 'Vespasian');
	await wait();
	assert.equal(units.length, 1);
});

test('answers to a /reject are no refusal of the search, nor of the challenge being taken', async t => {
	const {c, srv, ends, searches, accepts, room} = setup(t, {replyMs: 300, searchDelayMs: 10});
	srv.login();
	await wait();
	c.handle('|popup|x is not challenging you. Maybe they cancelled before you rejected?');
	c.handle('|popup|User "x" not found.');
	assert.deepEqual(ends, []);
	srv.update([BO1], []);
	srv.challenge('someone');
	srv.update([], []);
	await wait();
	assert.equal(accepts().length, 1);
	c.handle('|popup|x is not challenging you. Maybe they cancelled before you rejected?');
	c.handle('|popup|User "x" not found.');
	await wait(40);
	assert.equal(searches().length, 1, 'took it for the end of the accepted challenge');
	srv.friendly(room(1));
});

test('turned down at once: in a game, a second challenger, another format, custom rules, while stopping', async t => {
	const {c, srv, rejects, accepts, events, sent, room} = setup(t, {settleMs: 20, replyMs: 300});
	srv.login();
	await wait(35);
	srv.update([BO1], []);
	srv.challenge('a', 'gen9ou');
	c.handle(`|pm| b| Vespasian|/challenge ${BO1}@@@Item Clause = 2|${BO1}|||`);
	assert.ok(!sent.includes('|/cancelsearch'));
	srv.challenge('first');
	srv.challenge('first');                       // the server may say it again
	srv.challenge('second');
	assert.deepEqual(rejects(), ['|/reject a', '|/reject b', '|/reject second']);
	srv.update([], []);
	await wait(35);
	srv.challenge('third');
	srv.friendly(room(1), 'first');
	srv.challenge('fourth');
	assert.deepEqual(accepts(), ['|/accept first']);
	assert.deepEqual(rejects().slice(3), ['|/reject third', '|/reject fourth']);
	c.ladder.stop();
	srv.challenge('fifth');
	assert.equal(rejects().at(-1), '|/reject fifth');
	const said = events.filter(x => x.event === 'challenge').map(x => [x.from, x.action]);
	assert.deepEqual(said, [['a', 'declined'], ['b', 'declined'], ['second', 'declined'], ['first', 'accepted'],
		['third', 'declined'], ['fourth', 'declined'], ['fifth', 'declined']]);
	assert.ok(events.filter(x => x.action === 'declined').every(x => x.reason));
});

test('a stop with a challenge waiting or being accepted: the first is turned down, the second is played', async t => {
	{
		const {c, srv, rejects, accepts, ends} = setup(t, {settleMs: 10, replyMs: 200});
		srv.login();
		await wait(25);
		srv.update([BO1], []);
		srv.challenge('someone');
		c.ladder.stop();
		assert.deepEqual(rejects(), ['|/reject someone']);
		srv.update([], []);
		await wait(40);
		assert.deepEqual(accepts(), []);
		assert.deepEqual(ends, [{code: 0, error: null, games: 0}]);
	}
	const {c, srv, ends, units, room} = setup(t, {settleMs: 10});
	srv.login();
	srv.challenge('someone');
	c.ladder.stop();
	await wait(20);
	assert.deepEqual(ends, [], 'left a game that was about to start');
	srv.friendly(room(1));
	srv.win(room(1), 'someone');
	await wait();
	assert.equal(units.length, 1);
	assert.deepEqual(ends, [{code: 0, error: null, games: 1}]);
});

test('games of both kinds count towards the number of games', async t => {
	const {srv, ends, room, units, rejects} = setup(t, {maxGames: 2});
	srv.login();
	srv.challenge('someone');
	srv.friendly(room(1));
	srv.win(room(1), 'someone');
	await wait();
	srv.update([BO1], []);
	srv.start(room(2));
	srv.win(room(2), 'foe');
	srv.challenge('late');
	srv.rating(room(2), 1000, 990);
	await wait();
	assert.deepEqual(units.map(u => u.kind), ['challenge', 'rated']);
	assert.deepEqual(rejects(), ['|/reject late']);
	assert.deepEqual(ends, [{code: 0, error: null, games: 2}]);
});

test('no number of games: it goes on until it is stopped', async t => {
	const {srv, ends, searches, room} = setup(t, {maxGames: null});
	srv.login();
	for (let n = 1; n <= 4; n++) {
		await wait();
		srv.update([BO1], []);
		srv.start(room(n));
		srv.win(room(n), 'foe');
		srv.rating(room(n), 1000, 990);
	}
	await wait();
	assert.equal(searches().length, 5);
	assert.deepEqual(ends, []);
});

test('a Bo3 challenge while the queue is Bo1: the set is the unit and is written once', async t => {
	const {c, srv, units, lines, searches} = setup(t);
	const set = `game-bestof3-${BO3}-1`;
	srv.login();
	srv.challenge('someone', BO3);
	c.handle(`>${set}\n|init|chat`);
	for (const n of [2, 3]) {
		c.handle(`>battle-${BO3}-${n}\n|init|battle\n|player|p1|Vespasian|1|\n|player|p2|someone|1|\n|clearpoke`);
		if (n === 3) c.handle(`>${set}\n|win|someone`);
		assert.equal(units.length, 0);
		c.handle(`>battle-${BO3}-${n}\n|\n|win|someone`);
	}
	await wait();
	assert.deepEqual(units.map(u => [u.kind, u.set, u.room, u.rooms.length, u.won]), [['challenge', true, set, 2, false]]);
	assert.deepEqual(lines(), []);
	assert.equal(searches().length, 1);
});

test('a second battle beside an open one is played and saved but not counted, and nothing is searched until it is over', async t => {
	const {c, srv, units, searches, room, dir} = setup(t, {maxGames: null});
	srv.login();
	srv.challenge('someone');
	srv.friendly(room(1));
	srv.friendly(room(2), 'other');
	srv.win(room(1), 'someone');
	srv.update([], [room(2)]);
	await wait(150);
	assert.equal(searches().length, 0, 'searched beside an open battle');
	assert.equal(units.length, 1);
	c.handle(`>${room(2)}\n|\n|win|other`);
	srv.update([], []);
	await wait(30);
	assert.ok(fs.existsSync(path.join(dir, room(2), 'result.json')));
	assert.equal(units.length, 1);
	assert.equal(searches().length, 1);
});

test('each saved game says whether it was rated and which model played', async t => {
	const {srv, dir, lines, units, room} = setup(t, {maxGames: 1}, {model: 'V6', modelSha: 'a1b2c3d4e5f6'});
	srv.login();
	await wait();
	srv.start(room(1));
	srv.win(room(1), 'Vespasian');
	srv.rating(room(1), 1000, 1040);
	await wait();
	const one = JSON.parse(fs.readFileSync(path.join(dir, room(1), 'result.json'), 'utf8'));
	const line = JSON.parse(fs.readFileSync(path.join(dir, 'results.jsonl'), 'utf8'));
	for (const x of [one, line]) assert.deepEqual([x.rated, x.model, x.model_sha], [true, 'V6', 'a1b2c3d4e5f6']);
	assert.deepEqual([lines()[0].model, lines()[0].model_sha], ['V6', 'a1b2c3d4e5f6']);
	assert.equal(units[0].model, 'V6');
});

test('a game taken up again after a new login gets a folder of its own; the first one stays as it was', async t => {
	const {c, srv, dir, room} = setup(t);
	const old = path.join(dir, room(7));
	fs.mkdirSync(old, {recursive: true});
	fs.writeFileSync(path.join(old, 'battle.log'), 'first part\n');
	srv.login();
	srv.start(room(7));
	const game = c.games.get(room(7));
	assert.equal(game.id, `${room(7)}-r2`);
	assert.equal(path.basename(game.dir), game.id);
	assert.equal(fs.readFileSync(path.join(old, 'battle.log'), 'utf8'), 'first part\n');
	assert.deepEqual(fs.readdirSync(old), ['battle.log']);
	srv.win(room(7), 'foe');
	await wait();
	const line = JSON.parse(fs.readFileSync(path.join(dir, 'results.jsonl'), 'utf8'));
	assert.deepEqual([line.room, line.folder], [room(7), `${room(7)}-r2`]);
});

test('a game taken up again: the sheets are what its log says, and the late /acceptopenteamsheets is no refused choice', async t => {
	for (const [log, sheets] of [['|showteam|p2|x\n', 'open'], ['', 'closed']]) {
		const {c, srv, sent, room} = setup(t);
		srv.login();
		c.handle(`>${room(7)}\n|init|battle\n|player|p1|Vespasian|1|\n|player|p2|foe|1|\n|rated|\n|clearpoke\n|teampreview|4\n` +
			`|uhtml|otsrequest|<button>Accept</button>\n${log}|start\n|turn|3`);
		assert.equal(c.games.get(room(7)).sheets, sheets);
		c.handle(`>${room(7)}\n|request|${JSON.stringify({active: [{moves: []}, {moves: []}], side: {id: 'p1', pokemon: []}, rqid: 9})}`);
		await wait();
		c.handle(`>${room(7)}\n|error|You cannot agree to open team sheets after Team Preview.`);
		await wait(350);
		assert.equal(sent.filter(x => x.includes('/choose')).length, 1, 'chose again');
		assert.equal(c.stats.invalid, 0);
	}
});
