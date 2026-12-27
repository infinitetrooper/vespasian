'use strict';
// A session for one kind of team sheets (start --open, start --close; src/ladder.js `sheets`). In best of one Showdown asks
// both players after the match is made, so only best of three, where the sheets are always open, can promise open ones;
// and one player's no is enough for closed ones.

const test = require('node:test');
const assert = require('node:assert/strict');
const {BO1, BO3, wait, setup} = require('./ladder_setup');

const OFFER = '|uhtml|otsrequest|<button name="send" value="/acceptopenteamsheets">Accept</button>';
const answers = sent => sent.filter(x => /openteamsheets/.test(x));
const challenges = events => events.filter(e => e.event === 'challenge').map(e => [e.format, e.action, e.reason]);

test('open only: a best-of-one challenge is turned down, a best-of-three one is taken', async t => {
	const {srv, events, accepts, rejects} = setup(t, {format: BO3, rated: false, sheets: 'open'});
	srv.login();
	await wait();
	srv.challenge('one', BO1);
	srv.challenge('three', BO3);
	assert.deepEqual([rejects(), accepts()], [['|/reject one'], ['|/accept three']]);
	assert.deepEqual(challenges(events), [[BO1, 'declined', 'open team sheets only: best of three'], [BO3, 'accepted', null]]);
});

test('closed only: a best-of-three challenge is turned down, a best-of-one one is taken', async t => {
	const {srv, events, accepts, rejects} = setup(t, {rated: false, sheets: 'closed'});
	srv.login();
	await wait();
	srv.challenge('three', BO3);
	srv.challenge('one', BO1);
	assert.deepEqual([rejects(), accepts()], [['|/reject three'], ['|/accept one']]);
	assert.deepEqual(challenges(events), [[BO3, 'declined', 'closed team sheets only: best of one'], [BO1, 'accepted', null]]);
});

test('closed only: the bot says no to open sheets, waits for nobody, and the game counts as closed', async t => {
	const {c, srv, sent, lines, room} = setup(t, {maxGames: 1, sheets: 'closed'}, {sheetWaitMs: 60000});
	srv.login();
	await wait();
	srv.start(room(1));
	c.handle(`>${room(1)}\n${OFFER}`);
	c.handle(`>${room(1)}\n|request|${JSON.stringify({teamPreview: true, side: {id: 'p1', pokemon: []}, rqid: 1})}\n|teampreview|4`);
	await wait();
	assert.deepEqual(answers(sent), [`${room(1)}|/rejectopenteamsheets`]);
	assert.ok(sent.some(x => x.startsWith(`${room(1)}|/choose`)), sent.join('\n'));
	assert.equal(c.stats.sheetsDenied, 0);                     // that counts the opponents who said no
	srv.win(room(1), 'Vespasian');
	srv.rating(room(1), 1000, 1020);
	await wait();
	assert.deepEqual(lines().map(x => x.sheets), ['closed']);
});

test('both, the default: both kinds of challenges are taken and open sheets are accepted', async t => {
	for (const format of [BO1, BO3]) {
		const {srv, accepts} = setup(t, {rated: false});
		srv.login();
		await wait();
		srv.challenge('x', format);
		assert.deepEqual(accepts(), ['|/accept x']);
	}
	const {c, srv, sent, room} = setup(t);
	srv.login();
	await wait();
	srv.start(room(1));
	c.handle(`>${room(1)}\n${OFFER}`);
	assert.deepEqual(answers(sent), [`${room(1)}|/acceptopenteamsheets`]);
});

test('a rated format that cannot keep the promise, or another word, is refused', t => {
	assert.throws(() => setup(t, {format: BO1, sheets: 'open'}), /best of three/);
	assert.throws(() => setup(t, {format: BO3, sheets: 'closed'}), /best of one/);
	assert.throws(() => setup(t, {sheets: 'shut'}), /sheets/);
});
