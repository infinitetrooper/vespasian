'use strict';
// A client in ladder mode and a scripted fake server, for the client's tests (no server, no connection).

const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
require('../../engine/test/helpers/tmp'); // os.tmpdir() is in the repo's tmp/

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

module.exports = {BO1, BO3, wait, fakePipeline, setup};
