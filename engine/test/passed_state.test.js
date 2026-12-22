'use strict';
// What Baton Pass and Shed Tail hand on (Showdown's copyVolatileFrom), read by both players' observers and by the bot's
// reader, against the simulator; and the stall counter Wide Guard and Quick Guard raise (bot reader). The random-game
// comparison is engine/tools/passed_state.js; a small run of it is here.

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const {Teams, Dex} = require('pokemon-showdown');
const {Game} = require('../src/game');
const {Observer4} = require('../src/obs4');
const {readState} = require('../src/calc/state');
const {Channel} = require('../src/harness/bot_inputs');
const {BotPlayer} = require('../src/bot/pipeline');

const SC = JSON.parse(fs.readFileSync(path.join(__dirname, '../../tests/phase4/positions/history/illusion-opp-revealed.json'), 'utf8'));

/** p1 leads its 5th and 2nd Pokémon (Ninetales-Alola, Sinistcha), p2 Garchomp and Incineroar. */
function play({edits1, edits2 = [], choices, seed}) {
	const team = (text, edits) => Teams.import(edits.reduce((t, [a, b]) => {
		assert.ok(t.includes(a), a);
		return t.replace(a, b);
	}, text)).map(set => ({...set, name: Dex.species.get(set.species).baseSpecies}));
	const teams = {p1: team(SC.teams.p2, edits1), p2: team(SC.teams.p1, edits2)};
	const g = new Game({gameId: 'passed', seed, teams});
	const see = {};
	for (const s of ['p1', 'p2']) {
		see[s] = {ob: new Observer4(s, {rules: 'open'}), n: 0, chan: new Channel(g, s), fed: 0,
			bot: new BotPlayer({side: s, team: Teams.pack(teams[s]), rules: 'open'})};
	}
	const look = s => {
		const v = see[s];
		const lines = g.viewLines(s, v.n);
		v.n += lines.length;
		v.ob.update(lines);
		const {request} = g.requestAndLegal(s);
		v.obs = v.ob.observe(request, {facts: null});
		const raw = v.chan.sync();
		v.bot.feed(raw.slice(v.fed));
		v.fed = raw.length;
		v.bot.state.request(request);
		assert.deepEqual(v.bot.state.input(), readState(g.battle, s), `${s}: the bot's input, turn ${g.battle.turn}`);
	};
	for (const [side, choice] of [['p1', 'team 5234'], ['p2', 'team 2345'], ...choices]) {
		for (const s of g.waiting()) look(s);
		const r = g.choose(side, choice);
		assert.ok(r.ok, `${side} ${choice}: ${r.message || r.kind}`);
	}
	for (const s of g.waiting()) look(s);
	return {g, see, of: (s, name) => see[s].obs[s === 'p1' ? 'own' : 'opp'].find(m => m.name === name)};
}

test('Baton Pass hands on boosts, Substitute, confusion and Leech Seed; both players see it', () => {
	const {g, of} = play({seed: 9106,
		edits1: [['- Aurora Veil', '- Calm Mind'], ['- Blizzard', '- Baton Pass'], ['- Encore  \n\nRotom', '- Substitute  \n\nRotom']],
		edits2: [['- Outrage', '- Leech Seed'], ['- Low Kick', '- Confuse Ray']],
		choices: [['p1', 'move calmmind, move protect'], ['p2', 'move protect, move confuseray 1'],
			['p1', 'move calmmind, move protect'], ['p2', 'move leechseed 1, move protect'],
			['p1', 'move substitute, move protect'], ['p2', 'move protect, move protect'],
			['p1', 'move batonpass, move protect'], ['p2', 'move protect, move protect'], ['p1', 'switch 3']]});
	const p = g.battle.p1.active[0];
	assert.equal(p.name, 'Dragonite');
	assert.ok(p.boosts.spa >= 1 && p.volatiles.substitute && p.volatiles.leechseed && p.volatiles.confusion, JSON.stringify([p.boosts, Object.keys(p.volatiles)]));
	for (const s of ['p1', 'p2']) {
		const m = of(s, 'Dragonite');
		assert.deepEqual(m.boosts, p.boosts, s);
		for (const v of ['substitute', 'confusion', 'leechseed']) assert.equal(m.volatiles[v], 1, `${s} ${v}`);
		assert.deepEqual(of(s, 'Ninetales-Alola').volatiles, {}, s);
	}
});

test('Shed Tail hands on only the Substitute', () => {
	const {g, of} = play({seed: 9102, edits1: [['- Aurora Veil', '- Calm Mind'], ['- Blizzard', '- Shed Tail']],
		choices: [['p1', 'move calmmind, move protect'], ['p2', 'move protect, move protect'],
			['p1', 'move shedtail, move protect'], ['p2', 'move dragonclaw 2, move lowkick 2'], ['p1', 'switch 3']]});
	const p = g.battle.p1.active[0];
	assert.deepEqual([p.name, !!p.volatiles.substitute, p.boosts.spa], ['Dragonite', true, 0]);
	for (const s of ['p1', 'p2']) {
		assert.deepEqual(of(s, 'Dragonite').volatiles, {substitute: 1}, s);
		assert.deepEqual(of(s, 'Dragonite').boosts, p.boosts, s);
	}
});

test('history: Baton Pass hands on the Protect streak until the turn ends', () => {
	const {History} = require('../src/obs4/history');
	const h = new History('p2');
	h.update(['|switch|p1a: Espeon|Espeon, L50, F|100/100', '|switch|p1b: Milotic|Milotic, L50, F|100/100', '|turn|1', '|',
		'|move|p1a: Espeon|Protect|p1a: Espeon', '|-singleturn|p1a: Espeon|Protect', '|', '|upkeep', '|turn|2', '|',
		'|move|p1a: Espeon|Baton Pass|p1a: Espeon', '|switch|p1a: Garchomp|Garchomp, L50, M|100/100|[from] Baton Pass']);
	assert.equal(h.snapshot().mons['opp:garchomp'].protectStreak, 1);
	assert.equal(h.snapshot().mons['opp:espeon'].protectStreak, 0);
	h.update(['|', '|upkeep', '|turn|3']);
	assert.equal(h.snapshot().mons['opp:garchomp'].protectStreak, 0);
});

test('the bot\'s reader: Wide Guard raises its user\'s stall counter (8.4c, found at seed 81147)', () => {
	// (play() compares the bot's input with the training path's at every decision, both sides)
	const {g} = play({seed: 9103, edits1: [['- Aurora Veil', '- Wide Guard']], choices: [
		['p1', 'move wideguard, move protect'], ['p2', 'move protect, move protect'],
		['p1', 'move wideguard, move nightshade 1'], ['p2', 'move dragonclaw 2, move lowkick 2']]});
	assert.ok(g.battle.p1.active[0].volatiles.stall);
	const r = require('../src/harness/bot_inputs').compareEngineGames({games: 1, seed: 81147, rules: 'open', teams: 'illusion'});
	assert.equal(r.identical + r.residue, r.positions);
});

test('random games with a Baton Pass or Shed Tail user: both observers agree with the simulator (engine/tools/passed_state.js)', () => {
	const {run} = require('../tools/passed_state');
	const r = run({games: 16, seed: 20261223});
	assert.deepEqual([r.differ, r.examples], [0, []]);
	assert.ok(r.passes.batonpass >= 3 && r.passes.shedtail >= 1, JSON.stringify(r.passes));
});

test('the bot\'s reader: after Ally Switch the partner\'s move in the traded slot is its own action; the move\'s own counter', () => {
	// (play() compares the bot's input with the training path's at every decision, both sides)
	const {g} = play({seed: 9104, edits1: [['- Aurora Veil', '- Ally Switch']], choices: [
		['p1', 'move allyswitch, move nightshade 1'], ['p2', 'move dragonclaw 2, move lowkick 1'],
		['p1', 'move nightshade 1, move allyswitch'], ['p2', 'move protect, move protect'],
		['p1', 'move protect, move protect'], ['p2', 'move dragonclaw 1, move protect']]});
	assert.ok(g.battle.log.filter(l => l.startsWith('|swap|')).length >= 1);
});
