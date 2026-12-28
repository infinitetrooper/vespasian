'use strict';
// Look-ahead LA2 (docs/think-ahead-plan.md 4.4, checks LA2.1, LA2.2, LA2.5): the root text and its two producers.
// The formal counts are run by engine/tools/lookahead_leak.js; small ones here.

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const {execFileSync} = require('node:child_process');
const {Game} = require('../src/game');
const {gameTeams, loadCalc} = require('../src/harness/bot_inputs');
const {fromGame} = require('../src/lookahead_seam');
const {rootText, fromPlayer, refuseBattle} = require('../src/lookahead/root');
const leak = require('../src/harness/lookahead_leak');

const DIR = path.resolve(__dirname, '../src/lookahead');

/** A game at its first turn decision, with both producers' state for p1. */
function atTurn1({i = 1, rules = 'open'} = {}) {
	const calc = loadCalc();
	const g = new Game({gameId: 'root', seed: 5, teams: gameTeams(78, i, 'generator')});
	const seats = new leak.Seats(g, calc);
	const bot = leak.botFor(g, 'p1', calc, rules);
	for (;;) {
		const {request, legal} = g.requestAndLegal('p1');
		bot.catchUp();
		bot.decide(request);
		seats.observe('p1', request);
		if (legal.kind === 'move') return {g, seats, bot, request, legal};
		g.choose('p1', legal.actions[0].choice);
		g.choose('p2', g.legal('p2').actions[0].choice);
	}
}

test('LA2.1 no look-ahead module reaches the game, the worker, a harness or the bot client', () => {
	const src = path.resolve(__dirname, '../src');
	const banned = /\/(game|worker|decide|lookahead_seam)\.js$|\/harness\/|\/bot\/(client|ladder|server)\.js$|\/calc\/(ingame|session)\.js$/;
	const seen = new Set();
	const walk = f => {
		if (seen.has(f)) return;
		seen.add(f);
		assert.doesNotMatch(f, banned);
		for (const [, r] of fs.readFileSync(f, 'utf8').matchAll(/require\('(\.[^']+)'\)/g)) {
			const t = path.resolve(path.dirname(f), r);
			const file = [t, `${t}.js`, path.join(t, 'index.js')].find(x => fs.existsSync(x) && fs.statSync(x).isFile());
			if (file && file.endsWith('.js') && file.startsWith(src)) walk(file);
		}
	};
	const files = fs.readdirSync(DIR).filter(f => f.endsWith('.js'));
	assert.ok(files.includes('root.js') && files.includes('shadow.js'));
	for (const f of files) walk(path.join(DIR, f));
});

test('LA2.1 requiring the seam loads no look-ahead module', () => {
	const out = execFileSync(process.execPath, ['-e', `require(${JSON.stringify(path.resolve(__dirname, '../src/lookahead_seam'))});
		console.log(Object.keys(require.cache).filter(f => f.includes('/lookahead/')).length)`], {encoding: 'utf8'});
	assert.equal(out.trim(), '0');
});

test('LA2.1 an object holding a battle is refused at every door', () => {
	const {g, seats, request} = atTurn1();
	assert.throws(() => refuseBattle(g, 'x'), /must not hold a battle/);
	assert.throws(() => refuseBattle(g.battle, 'x'), /must not hold a battle/);
	assert.throws(() => fromPlayer(g, request), /must not hold a battle/);
	assert.throws(() => fromPlayer({side: 'p1', sides: 1}, request), /must not hold a battle/);
	const good = {side: 'p1', rules: 'open', team: 'x', input: g.factInput('p1'), request, remaining: {}, observer: seats.obs.p1,
		shadow: seats.shadow.p1, lines: g.viewLines('p1')};
	assert.equal(typeof rootText(good), 'string');
	assert.throws(() => rootText({...good, beliefs: {battle: g.battle}}), /must not hold a battle/);
	assert.throws(() => rootText({...good, request: {...request, sides: []}}), /must not hold a battle/);
	assert.throws(() => rootText({...good, input: g.factInput('p1', {trueSpreads: true})}), /opponent's exact/);
	assert.throws(() => rootText({...good, input: g.factInput('p2')}), /p2's view/);
	assert.throws(() => rootText({...good, request: g.request('p2')}), /not p1's/);
	assert.throws(() => rootText({...good, shadow: seats.shadow.p2}), /not of this side/);
	assert.throws(() => rootText({...good, input: {...good.input, turn: 7}}), /behind/);
	const extra = {...good.input, secret: 1};
	assert.equal(rootText({...good, input: extra}), rootText(good), 'a field the schema does not name cannot get in');
});

test('the text: fields in their order, plain JSON, both producers equal, the request without the server\'s number', () => {
	const {g, seats, bot, request} = atTurn1();
	const text = seats.text('p1');
	const root = JSON.parse(text);
	assert.deepEqual(Object.keys(root), ['v', 'side', 'rules', 'profile', 'team', 'input', 'request', 'refused', 'remaining', 'observer',
		'shadow', 'timers', 'beliefs']);
	assert.equal(JSON.stringify(root), text);
	assert.equal(root.team, g.packedTeams.p1);
	assert.equal(root.shadow.viewer, 'p1');
	assert.equal(fromPlayer(bot, request), text);
	assert.equal(fromPlayer(bot, {rqid: 12, ...request}), text);
	assert.equal(seats.text('p1'), text, 'asking twice changes nothing');
	assert.equal(Object.keys(root.remaining).length, 6, 'every opponent entry, also before anything was narrowed');
	assert.deepEqual(JSON.parse(fromPlayer(bot, request, {refused: ['move 1, move 1'], profile: 'x'})).refused, ['move 1, move 1']);
});

test('only turn and team-preview decisions, only after decide(), and closed sheets only from a player', () => {
	const {g, seats, bot, request, legal} = atTurn1();
	g.choose('p1', legal.actions[0].choice);
	g.choose('p2', g.legal('p2').actions[0].choice);
	bot.catchUp();
	assert.throws(() => fromPlayer(bot, request), /unread lines|decide/);
	assert.throws(() => seats.text('p1'), /behind|turn decisions/);
	const fresh = new Game({gameId: 'pv', seed: 5, teams: gameTeams(78, 1, 'generator')});
	const s2 = new leak.Seats(fresh, loadCalc());
	s2.observe('p1', fresh.request('p1'));
	assert.ok(JSON.parse(s2.text('p1')).request.teamPreview); // (team preview has a root too: lookahead_preview.test.js)
	const closed = atTurn1({rules: 'closed'});
	const root = JSON.parse(fromPlayer(closed.bot, closed.request));
	assert.equal(root.rules, 'closed');
	assert.ok(root.input.sides.p2.mons.every((m, k) => m.item === null && m.moves.length === 0 && root.beliefs.sets[k].moves.length > 0));
	assert.throws(() => fromGame(closed.g, 'p1', closed.bot.obs, closed.seats.shadow.p1, closed.seats.narrowing('p1')), /closed-sheet seats/);
});

test('LA2.2 and LA2.5 (small): both producers write the same bytes, the battle is untouched, nothing hidden moves the text', () => {
	const r = leak.producers({decisions: 250, seed: 12});
	assert.deepEqual([r.different, r.scrambledDifferent, r.touched, r.battleJson, r.narrowingErrors], [0, 0, 0, 0, 0], JSON.stringify(r.examples));
	assert.equal(r.untouched, 250);
	assert.ok(r.narrowedDecisions > 50, 'the narrowing has ruled things out');
	for (const k of ['spreads', 'stats', 'hp', 'prng', 'bench', 'damage', 'choice']) assert.ok(r.scrambledThings[k] > 50, k);
});
