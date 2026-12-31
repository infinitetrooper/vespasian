'use strict';
// Look-ahead at team preview (engine/src/lookahead/preview.js): the world, what reaches it, and the search through it.

const test = require('node:test');
const assert = require('node:assert/strict');
const {Game} = require('../src/game');
const {Rng} = require('../src/rng');
const {legalActions} = require('../src/actions');
const {readState} = require('../src/calc/state');
const odds = require('../src/calc/odds');
const {loadCalc, loadEncoder, gameTeams} = require('../src/harness/bot_inputs');
const leak = require('../src/harness/lookahead_leak');
const {previewWorld} = require('../src/lookahead/preview');
const {fromPlayer} = require('../src/lookahead/root');
const lookahead = require('../src/lookahead');

const calc = loadCalc(), encoder = loadEncoder();
const table = odds.loadTable();
const OPP = {p1: 'p2', p2: 'p1'};
const SEED = 'sodium,00000000000000000000000000000abc';
const plain = r => JSON.stringify({...r, ms: 0});
const cfgOf = (text, over = {}) => ({...leak.runCfg(text, {depth: 1}), preview: 1, ...over});

/** Games at team preview, without Illusion users: {g, seats, text: {p1, p2}}. */
function previews(n, seed = 5) {
	const out = [];
	for (let gi = 0; out.length < n; gi++) {
		const teams = gameTeams(seed, gi, 'generator');
		if (leak.hasIllusion(teams.p1) || leak.hasIllusion(teams.p2)) continue;
		const g = new Game({gameId: `pv-${seed}-${gi}`, seed: 1000 + gi, teams});
		const seats = new leak.Seats(g, calc);
		const text = {};
		for (const s of ['p1', 'p2']) {
			seats.observe(s, g.requestAndLegal(s).request);
			text[s] = seats.text(s);
		}
		out.push({g, seats, text});
	}
	return out;
}
const some = previews(6);

test('the root of a team-preview decision is a text, and the world stands at both players\' preview with the real options', () => {
	for (const {g, text} of some) {
		for (const s of ['p1', 'p2']) {
			const root = JSON.parse(text[s]);
			assert.ok(root.request.teamPreview && root.input.preview);
			const {battle, spreads} = previewWorld(root, new Rng(7), SEED, table);
			assert.equal(battle.requestState, 'teampreview');
			assert.equal(spreads.length, 6);
			for (const side of ['p1', 'p2']) {
				assert.deepEqual(legalActions(battle[side].activeRequest).actions.map(a => a.choice), g.requestAndLegal(side).legal.actions.map(a => a.choice));
			}
			// my own team is the real one; the opponent's is its sheet with drawn spreads
			assert.deepEqual(battle[s].team.map(x => [x.species, x.item, x.ability, x.moves, x.nature, x.evs]),
				g.battle[s].team.map(x => [x.species, x.item, x.ability, x.moves, x.nature, x.evs]));
			assert.deepEqual(battle[OPP[s]].team.map(x => [x.species, x.item, x.ability, x.moves]),
				g.battle[OPP[s]].team.map(x => [x.species, x.item, x.ability, x.moves]));
			assert.deepEqual(battle[OPP[s]].team.map(x => ({nature: x.nature, evs: x.evs})), spreads);
		}
	}
});

test('the bot\'s player, which holds lines and no battle, writes the same text as the game\'s seat', () => {
	for (const {g, text} of some) {
		for (const s of ['p1', 'p2']) {
			const bot = leak.botFor(g, s, calc);
			const {request} = g.requestAndLegal(s);
			bot.catchUp();
			bot.decide(request, {refused: []});
			assert.equal(fromPlayer(bot, request, {refused: []}), text[s]);
		}
	}
});

test('the same root, draws and seed give the same world; another seed for the draws gives other spreads', () => {
	const root = JSON.parse(some[0].text.p1);
	const a = previewWorld(root, new Rng(7), SEED, table), b = previewWorld(root, new Rng(7), SEED, table);
	assert.deepEqual(a.spreads, b.spreads);
	assert.deepEqual(a.battle.log, b.battle.log);
	const others = [8, 9, 10, 11].map(k => JSON.stringify(previewWorld(root, new Rng(k), SEED, table).spreads));
	assert.ok(others.some(x => x !== JSON.stringify(a.spreads)));
});

test('what the player is not shown does not reach the root: the opponent\'s spreads, stats and the battle\'s dice', () => {
	for (const {g, seats, text} of some) {
		for (const s of ['p1', 'p2']) {
			const rng = new Rng(3);
			const undo = ['spreads', 'stats', 'prng'].map(k => leak.HIDDEN[k](g, s, rng));
			try {
				assert.equal(seats.text(s), text[s]);
			} finally {
				for (const u of undo.reverse()) u();
			}
		}
	}
});

test('with the true spreads, both real choices lead to the position the real game shows the player at turn 1', () => {
	for (const {g, text} of previews(4, 11)) {
		const pick = {p1: g.requestAndLegal('p1').legal.actions[3].choice, p2: g.requestAndLegal('p2').legal.actions[40].choice};
		const worlds = {};
		for (const s of ['p1', 'p2']) {
			const root = JSON.parse(text[s]);
			const truth = g.battle[OPP[s]].team.map(x => ({nature: x.nature, evs: {...x.evs}}));
			worlds[s] = previewWorld(root, new Rng(1), SEED, table, {spreads: truth}).battle;
			for (const side of ['p1', 'p2']) assert.ok(worlds[s].choose(side, pick[side]));
			assert.equal(worlds[s].requestState, 'move');
		}
		for (const s of ['p1', 'p2']) g.choose(s, pick[s]);
		for (const s of ['p1', 'p2']) {
			const real = g.factInput(s), world = readState(worlds[s], s);
			// (who is in front and behind, HP, stats, abilities that started: everything but the dice of ties)
			assert.deepEqual(world.sides, real.sides);
			assert.deepEqual(legalActions(worlds[s][s].activeRequest).actions.map(a => a.choice), g.requestAndLegal(s).legal.actions.map(a => a.choice));
		}
	}
});

test('the search at team preview: a full table at every depth, rows within the formula, the same bytes again', async () => {
	for (const {text} of some.slice(0, 3)) {
		for (const preview of [1, 2, 3]) {
			const cfg = cfgOf(text.p1, {preview, preview_worlds: 2, max_leaves: 400});
			const m = leak.fakeModel(3);
			const r = await lookahead.open({calc, encoder, evaluate: m.evaluate}).run(text.p1, cfg);
			assert.equal(r.skipped, null);
			assert.equal(r.worlds.length, 2);
			for (const w of r.worlds) {
				assert.ok(w.opp.every(c => c.startsWith('team ')));
				assert.ok(w.table.length === cfg.cand.length && w.table.every(row => row.length === w.opp.length && row.every(v => v >= 0 && v <= 1)));
			}
			const cells = cfg.cand.length * 3;
			assert.ok(r.rows === m.rows.length && r.rows <= 2 * (1 + cells * (1 + 2 * (preview - 1))), `${preview}: ${r.rows}`);
			const again = await lookahead.open({calc, encoder, evaluate: leak.fakeModel(3, {jitter: 5}).evaluate}).run(text.p1, cfg);
			assert.equal(plain(again), plain(r));
		}
	}
});

test('preview_worlds 0 takes `worlds`; closed sheets are not looked ahead at team preview', async () => {
	const {text} = some[0];
	const la = lookahead.open({calc, encoder, evaluate: leak.fakeModel(2).evaluate});
	const r = await la.run(text.p2, cfgOf(text.p2, {worlds: 3, max_leaves: 400}));
	assert.equal(r.worlds.length, 3);
	const closed = JSON.stringify({...JSON.parse(text.p2), rules: 'closed'});
	assert.equal((await la.run(closed, cfgOf(closed))).skipped, 'unsupported:preview-closed');
});
