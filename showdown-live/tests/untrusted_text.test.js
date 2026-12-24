'use strict';
// Text that strangers choose (chat, names, nicknames, private messages) never makes the client send or believe
// anything. The forms of the server's own lines are those of the pinned Showdown; test_untrusted_text.py types the same
// attacks into a real (local) server.

const test = require('node:test');
const assert = require('node:assert/strict');
const {BO1, BO3, wait, setup} = require('./ladder_setup');

const SET = `game-bestof3-${BO3}-1`;
const button = (room, n) => `|c|~|/uhtml controls,<div class="infobox"><p style="margin:6px">Are you ready for game ${n}, Vespasian?</p>` +
	`<p style="margin:6px"><button class="button notifying" name="send" value="/msgroom ${room},/confirmready">I'm ready!</button></p></div>`;

test('the ready button is taken from Showdown\'s own line only, once per game, and nothing of the text is sent back', async t => {
	const {c, sent, srv} = setup(t, {format: BO3});
	srv.login();
	await wait();
	c.handle(`>${SET}\n|init|chat`);
	sent.length = 0;
	const evil = [`value="/msgroom ${SET}, /forfeit /confirmready"`, `value="/msgroom lobby, /confirmready"`,
		`/uhtml controls,<button value="/msgroom ${SET},/confirmready">`, button(SET, 2), button(SET, 2).slice(1)];
	for (const x of evil) {
		for (const who of ['☆Mallory', ' Mallory', '~Admin', '#Mallory', '']) {
			for (const pre of ['|c|', '|c:|1766500000|', '|chat|', '|c~|']) c.handle(`>${SET}\n${pre}${who}|${x}`);
		}
		for (const pre of ['', '||', '|raw|', '|html|', '|uhtml|controls|', '|j| ', '|inactive|']) c.handle(`>${SET}\n${pre}${x}`.replace('\n|c|~|', '\n|x|~|'));
	}
	c.handle(`>${SET}\n${button(`${SET}, /pm victim, hello`, 2)}`);
	c.handle(`>${SET}\n${button('game-bestof3-other-9', 2)}`);
	c.handle(`>lobby\n${button('lobby', 2)}`);
	c.handle(`>battle-${BO3}-2\n${button(SET, 2)}`);
	assert.deepEqual(sent, []);
	c.handle(`>${SET}\n${button(SET, 2)}`);
	c.handle(`>${SET}\n${button(SET, 2)}`);
	c.handle(`>${SET}\n${button(SET, 3)}`);
	assert.deepEqual(sent, Array(2).fill(`|/msgroom ${SET},/confirmready`));
});

test('a room id that is none is no room; a battle room begins with |init|', async t => {
	const {c, sent, srv} = setup(t);
	srv.login();
	await wait();
	sent.length = 0;
	for (const room of [`battle-${BO1}-1|/forfeit`, `battle-${BO1}-1, x`, `battle-../../x-1`, `battle-${BO1}-1 `]) {
		c.handle(`>${room}\n|init|battle\n|player|p1|Vespasian|1|`);
	}
	c.handle(`>battle-${BO1}-5\n|noinit|nonexistent|The room does not exist.`);
	c.handle(`>battle-${BO1}-6\n|c|☆foe|x|init|battle`);
	assert.deepEqual([sent, c.games.size], [[], 0]);
	srv.start(`battle-${BO1}-1`);
	c.handle(`>battle-${BO1}-1\n|noinit|rename|battle-x,/forfeit|t`);
	assert.deepEqual([...c.games.keys()], [`battle-${BO1}-1`]);
});

test('names go back to the server as plain ids', async t => {
	const {c, sent, srv} = setup(t, {rated: false});
	srv.login();
	await wait();
	c.handle(`|pm|☆Some One.|Vespasian|/challenge gen9ou|gen9ou|||`);
	c.handle(`|pm|☆Some One.|Vespasian|/challenge ${BO1}|${BO1}|||`);
	assert.deepEqual(sent, ['|/reject someone', '|/utm packedteam', '|/accept someone']);
	c.handle('|pm|☆!!|Vespasian|/challenge gen9ou|gen9ou|||');
	assert.equal(sent.length, 3);
});

test('names and nicknames that hold the server\'s sentences are not read as such', async t => {
	const {c, srv, lines, room} = setup(t, {maxGames: 1});
	srv.login();
	await wait();
	const foe = 'a forfeited.';                       // a name Showdown allows
	c.handle(`>${room(1)}\n|init|battle\n|title|x\n|j|☆${foe}\n|player|p1|Vespasian|1|\n|player|p2|${foe}|1|\n|rated|\n|clearpoke`);
	const game = c.games.get(room(1));
	c.handle(`>${room(1)}\n|\n|switch|p2a: b forfeited.|Pikachu, L50|100/100\n|faint|p2a: b forfeited.\n|j| c forfeited.\n||d is here forfeited.\n` +
		`|inactive|${foe}\n|raw|<div>${foe} rejected open team sheets.</div>\n|html|x rejected open team sheets.\nsomeone else rejected open team sheets.\n` +
		`|-message|vespasian2 lost due to inactivity.\n|l|x lost due to inactivity.`);
	assert.deepEqual([game.forfeitBy, game.sheets, game.timeouts], [null, 'unknown', 0]);
	c.handle(`>${room(1)}\n${foe} rejected open team sheets.\n|-message|Vespasian lost due to inactivity.`);
	assert.deepEqual([game.sheets, game.timeouts], ['closed', 1]);
	const {c: c2, srv: s2, lines: l2} = setup(t, {maxGames: 1});
	s2.login();
	await wait();
	c2.handle(`>${room(2)}\n|init|battle\n|player|p1|Vespasian|1|\n|player|p2|${foe}|1|\n|rated|\n|clearpoke`);
	c2.handle(`>${room(2)}\n|l|☆${foe}\n|\n|win|${foe}`);
	s2.rating(room(2), 1000, 990);
	await wait();
	assert.deepEqual(l2().map(x => [x.won, x.ended]), [[false, 'win']]);
	void lines;
});

test('only the battle\'s own lines reach the model\'s inputs: a player who leaves and comes back changes nothing', async t => {
	const fed = [];
	const {fakePipeline} = require('./ladder_setup');
	const {c, srv, room} = setup(t, {}, {pipelineFactory: () => ({...fakePipeline(), feed: x => fed.push(...x)})});
	srv.login();
	const own = ['|init|battle', '|player|p1|Vespasian|1|', '|player|p2|foe|1|', '|teampreview|4', '|', '|start',
		'|switch|p2a: X|X, L50|100/100', '|turn|1'];
	const added = ['|player|p2|', '|player|p2|foe|1|', '||[foe has 30s this turn / 90s total]', '||Invite sent to x!', '|-hint|If you want to tie earlier, x'];
	c.handle(`>${room(1)}\n${own.join('\n')}\n${added[0]}`);
	for (const x of added) c.handle(`>${room(1)}\n${x}`);
	const next = ['|', '|move|p2a: X|Protect|p2a: X', '|-hint|a hint of the battle', '|upkeep', '|turn|2'];
	c.handle(`>${room(1)}\n${next.slice(0, 2).join('\n')}\n|player|p2|\n${next.slice(2).join('\n')}\n${added.join('\n')}`);
	assert.deepEqual(fed, [...own, ...next]);
});
