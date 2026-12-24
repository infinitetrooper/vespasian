'use strict';
// Rated ladder games, against a scripted fake server inside the test (written before the code; phase 10, part D).
// The real (local) server runs in tests/phase10/test_ladder10.py.
//
//   new BotClient({..., ladder: {format, maxGames, searchDelayMs}})     engine/src/bot/ladder.js
//     .ladder.stop() first stop signal      .ladder.force(reason) second one, or the grace time is over
//     .ladder.dropped() the connection is gone      .onLadderGame(line)      .onLadderEnd({code, error, games})
//   parseRating(line) -> {name, before, after} | null
//   checkTeam(packed, format) -> [problem, ...]      engine/src/bot/team.js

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
	const {BotClient} = require('../src/bot/client');
	const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'p10ladder-'));
	t.after(() => fs.rmSync(dir, {recursive: true, force: true}));
	const sent = [];
	const ends = [];
	const format = ladder.format || BO1;
	const c = new BotClient({url: 'ws://127.0.0.1:1/showdown/websocket', name: 'Vespasian', brain: async () => ({i: 0}),
		pipelineFactory: () => fakePipeline(), teams: () => 'packedteam', gamesDir: dir, sheetWaitMs: 50,
		ladder: {format, maxGames: 2, searchDelayMs: 0, settleMs: 5, replyMs: 60, ratingWaitMs: 40, ...ladder}, ...extra});
	c.send = x => sent.push(x);
	c.onLadderEnd = e => ends.push(e);
	t.after(() => c.close());
	const srv = {
		login: () => c.handle('|updateuser| Vespasian|1|1|{}'),
		update: (searching, rooms) => c.handle(`|updatesearch|${JSON.stringify({searching,
			games: rooms && rooms.length ? Object.fromEntries(rooms.map(r => [r, 'x'])) : null})}`),
		start: (room, opp = 'foe') => {
			srv.update([], []);
			srv.update([], [room]);
			c.handle(`>${room}\n|init|battle\n|player|p1|Vespasian|1|\n|player|p2|${opp}|1|\n|rated|Rated battle`);
		},
		rating: (room, before, after, name = 'Vespasian') => c.handle(`>${room}\n|raw|${name}'s rating: ${before} &rarr; <strong>${after}</strong><br />(${after >= before ? '+' : ''}${after - before} for x)`),
		win: (room, who, note = '') => { srv.update([], []); c.handle(`>${room}\n${note}|\n|win|${who}`); },
	};
	const lines = () => {
		const f = path.join(dir, 'ladder.jsonl');
		return fs.existsSync(f) ? fs.readFileSync(f, 'utf8').trim().split('\n').map(x => JSON.parse(x)) : [];
	};
	const searches = () => sent.filter(x => x.startsWith('|/search'));
	return {c, sent, ends, srv, lines, searches, dir, room: n => `battle-${format}-${n}`};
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

test('challenges are declined while laddering, in every format', async t => {
	const {c, srv, sent} = setup(t);
	srv.login();
	c.handle(`|pm| someone| Vespasian|/challenge ${BO1}|${BO1}|||`);
	assert.ok(sent.includes('|/reject someone'));
	assert.ok(!sent.some(x => x.startsWith('|/accept')));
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

test('a popup during a game, or once the search is running, is not a refusal; the server restarting is', async t => {
	const {c, srv, ends, room} = setup(t);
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
	await wait(60);
	assert.equal(ends.length, 1);
	assert.equal(ends[0].code, 1);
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
		c.handle(`>${room(n)}\n|init|battle\n|player|p1|Vespasian|1|\n|player|p2|foe|1|\n|rated|Rated battle\n|showteam|p2|x`);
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
	c.handle(`>${room(2)}\n|init|battle\n|player|p1|Vespasian|1|\n|player|p2|foe|1|\n|win|foe`);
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
	const {parseRating} = require('../src/bot/ladder');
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

test('the ladder option is refused without a format the bot plays or a number of games', () => {
	const {BotClient} = require('../src/bot/client');
	for (const ladder of [{format: 'gen9ou', maxGames: 1}, {format: BO1}, {format: BO1, maxGames: 0}, {format: BO1, maxGames: 1.5}]) {
		assert.throws(() => new BotClient({url: 'x', name: 'V', ladder}), /ladder/);
	}
});

test('checkTeam: the pinned validator\'s own words, per format', () => {
	const {checkTeam, readTeamFile} = require('../src/bot/team');
	const FX = path.join(__dirname, 'fixtures', 'bot-teams');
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
	const {readTeamFile, checkTeam} = require('../src/bot/team');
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

test('rated games only from an account Showdown knows as a bot; anything else never searches', async t => {
	const login = settings => `|updateuser| Vespasian|1|1|${settings}`;
	const real = {url: 'wss://sim3.psim.us/showdown/websocket'};         // only a name here: nothing connects
	for (const settings of ['{"allowLadderBots":false}', '{}', 'not json', '{"allowLadderBots":"yes"}']) {
		const {c, sent, ends} = setup(t, {}, real);
		c.handle(login(settings));
		await wait();
		assert.deepEqual(sent, [], settings);
		assert.equal(ends.length, 1);
		assert.equal(ends[0].code, 1);
		assert.match(ends[0].error, /not registered as a bot/);
		c.handle(login('{"allowLadderBots":true}'));
		await wait();
		assert.deepEqual(sent, [], 'searched after the refusal');
	}
	const {c, searches} = setup(t, {}, real);
	c.handle(login('{"allowLadderBots":true}'));
	await wait();
	assert.equal(searches().length, 1);
});
