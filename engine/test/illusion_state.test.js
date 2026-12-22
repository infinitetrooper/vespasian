'use strict';
// What an Illusion user carries over when it is shown as itself (|replace|), and what the Pokémon it was shown as gets
// back, in every reader of a player's lines, against the simulator's own state (decisions.md, "Illusion's end: ...").
// The random-game comparison is engine/tools/illusion_state.js; here a small run of it and scripted real battles.

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const {Teams, Dex} = require('pokemon-showdown');
const {Game} = require('../src/game');
const {Observer4} = require('../src/obs4');
const {readState} = require('../src/calc/state');
const {compareInputToBattle} = require('../src/harness/calc_state');
const {Channel} = require('../src/harness/bot_inputs');
const {BotPlayer} = require('../src/bot/pipeline');

const SC = JSON.parse(fs.readFileSync(path.join(__dirname, '../../tests/phase4/positions/history/illusion-opp-revealed.json'), 'utf8'));

/** A scripted game; both players' readers are fed at every decision. p2 holds Zoroark-Hisui. */
function play({choices, order, edits1 = [], edits2 = [], seed = SC.seed, rules = 'open'}) {
	const team = (text, edits) => Teams.import(edits.reduce((t, [a, b]) => {
		assert.ok(t.includes(a), a);
		return t.replace(a, b);
	}, text)).map(set => ({...set, name: Dex.species.get(set.species).baseSpecies})); // as the validator names them
	const teams = {p1: team(SC.teams.p2, edits1), p2: team(SC.teams.p1, edits2)};
	const g = new Game({gameId: 'illusion-state', seed, teams});
	const see = {};
	for (const s of ['p1', 'p2']) {
		see[s] = {ob: new Observer4(s, {rules}), n: 0, chan: new Channel(g, s), fed: 0,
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
	};
	for (const [side, choice] of [['p1', 'team 1234'], ['p2', `team ${order}`], ...choices]) {
		for (const s of g.waiting()) look(s);
		const r = g.choose(side, choice);
		assert.ok(r.ok, `${side} ${choice}: ${r.message || r.kind}`);
	}
	for (const s of ['p1', 'p2']) look(s);
	return {g, see, log: g.viewLines('p1', 0)};
}

/** Every Pokémon of p2 that p1 has seen, and all of p2's for p2, read as the simulator has them. */
function assertTrue({g, see}, rules = 'open') {
	for (const viewer of ['p1', 'p2']) {
		const v = see[viewer];
		const input = readState(g.battle, viewer);
		assert.deepEqual(compareInputToBattle(input, g.battle, viewer).mismatches, [], `${viewer}: the calculator's input`);
		assert.deepEqual(v.bot.state.input(), input, `${viewer}: the bot's input equals the training path's`);
		for (const p of g.battle.p2.pokemon) {
			if (viewer === 'p1' && !p.previouslySwitchedIn && !p.isActive) continue;
			const m = v.obs[viewer === 'p1' ? 'opp' : 'own'].find(x => x.sheet === g.battle.p2.team.indexOf(p.set));
			const what = `${viewer}: ${p.name}`;
			assert.equal(m.position, p.isActive ? p.position : null, what);
			assert.equal(m.fainted, p.fainted, what);
			assert.equal(viewer === 'p1' ? Math.round(100 * m.hpFrac) : m.hp, viewer === 'p1' ? parseInt(p.getHealth().shared, 10) : p.hp, what);
			assert.equal(m.status, p.status, what);
			assert.deepEqual(m.boosts, p.boosts, what);
			if (rules === 'open' || viewer === 'p2' || m.item !== null) assert.equal(m.item, p.item, what); // (closed: not shown)
			const h = v.obs.history.mons[`${viewer === 'p1' ? 'opp' : 'own'}:${m.key}`];
			assert.equal(h.active, p.isActive, what);
			assert.equal(h.lastMove, p.isActive && p.lastMove ? p.lastMove.id : '', what);
		}
	}
}

test('Illusion\'s end: HP, status and boosts go with the revealed Pokémon; the copied one is again hurt as it was before', () => {
	for (const rules of ['open', 'closed']) {
		// Sinistcha comes in first and is hurt; then Zoroark-Hisui comes in as Sinistcha, is paralysed, uses Nasty Plot, is hit
		const r = play({order: '2341', rules, seed: 4265, edits1: [['- Encore', '- Thunder Wave']], edits2: [['- Hyper Voice', '- Nasty Plot'], ['@ Focus Sash', '@ Expert Belt']],
			choices: [['p1', 'move moonblast 1, move protect'], ['p2', 'switch 3, move protect'],
				['p1', 'move thunderwave 1, move trickroom'], ['p2', 'switch 4, move protect'],
				['p1', 'move protect, move protect'], ['p2', 'move nastyplot, move protect'],
				['p1', 'move moonblast 1, move trickroom'], ['p2', 'move nastyplot, move protect']]});
		const z = r.g.battle.p2.pokemon.find(p => p.name === 'Zoroark'), k = r.g.battle.p2.pokemon.find(p => p.name === 'Sinistcha');
		assert.ok(r.log.some(l => l.startsWith('|replace|p2a: Zoroark')), 'revealed');
		assert.ok(z.hp < z.maxhp && z.status === 'par' && z.boosts.spa >= 2, `${z.hp}/${z.maxhp} ${z.status} ${z.boosts.spa}`);
		assert.ok(k.hp < k.maxhp && !k.isActive && !k.status, 'the real Sinistcha is hurt, on the bench');
		assertTrue(r, rules);
	}
});

test('Illusion\'s end: a Focus Sash used up under the disguise is the revealed Pokémon\'s; the copied one was never in', () => {
	const {g, see, log} = play({order: '1234', edits1: [['- Extreme Speed', '- Iron Head']], choices: [
		['p1', 'move protect, switch 3'], ['p2', 'move protect, move protect'],
		['p1', 'move protect, move dragonclaw 1'], ['p2', 'move shadowball 1, move protect']], seed: 4264});
	const z = g.battle.p2.pokemon.find(p => p.name === 'Zoroark');
	assert.ok(log.some(l => l.startsWith('|-enditem|p2a: Sinistcha|Focus Sash')), log.slice(-14).join('\n'));
	assert.ok(log.some(l => l.startsWith('|replace|p2a: Zoroark')));
	assert.equal(z.item, '');
	assertTrue({g, see});
	const k = see.p1.obs.opp.find(m => m.name === 'Sinistcha');
	assert.deepEqual([k.hpFrac, k.seen, k.item, k.position], [1, 'unseen', 'leftovers', null]);
});

test('closed sheets: an item the Illusion user showed under the disguise never shows the copied Pokémon\'s own item', () => {
	const {see, log} = play({order: '1234', rules: 'closed', edits1: [['- Extreme Speed', '- Iron Head']], choices: [
		['p1', 'move protect, switch 3'], ['p2', 'move protect, move protect'],
		['p1', 'move protect, move dragonclaw 1'], ['p2', 'move shadowball 1, move protect']], seed: 4264});
	assert.ok(log.some(l => l.startsWith('|-enditem|p2a: Sinistcha|Focus Sash')));
	const opp = n => see.p1.obs.opp.find(m => m.name === n);
	assert.equal(opp('Sinistcha').item, null);
	assert.deepEqual(opp('Sinistcha').moves, []);
	assert.equal(opp('Zoroark-Hisui').item, '');
	assert.ok(opp('Zoroark-Hisui').moves.some(m => m.id === 'protect'), 'what it used under the disguise is its own');
});

test('history: an item used up under the disguise is the revealed Pokémon\'s, not the copied one\'s', () => {
	const {History} = require('../src/obs4/history');
	const h = new History('p1');
	h.update(['|showteam|p2|Politoed||choicescarf|drizzle|surf||||||50|]Zoroark-Hisui||focussash|illusion|shadowball||||||50|',
		'|switch|p2a: Politoed|Politoed, L50, M|100/100', '|turn|1', '|', '|-enditem|p2a: Politoed|Focus Sash',
		'|-damage|p2a: Politoed|1/100', '|replace|p2a: Zoroark|Zoroark-Hisui, L50, M', '|-end|p2a: Zoroark|Illusion', '|', '|upkeep',
		'|turn|2', '|', '|switch|p2a: Politoed|Politoed, L50, M|100/100', '|', '|upkeep', '|turn|3', '|',
		'|move|p2a: Politoed|Surf|p1a: X', '|', '|upkeep', '|turn|4']);
	assert.equal(h.itemNow(h.mon('opp:zoroark')), '');
	assert.deepEqual(h.snapshot().mons['opp:politoed'].locks.choice, {move: 'surf'}, 'it still holds its Choice Scarf');
});

const MEMENTO = [['p1', 'move protect, move protect'], ['p2', 'move protect, switch 4'],
	['p1', 'move tailwind, move trickroom'], ['p2', 'move memento 2, move nightshade 1']];

test('a disguise fainting beside the Pokémon it copied: the calculator, its checker and the bot read the one standing as live', () => {
	for (const rest of [[], [['p2', 'switch 3']],
		// the one standing leaves and comes back: it is alive, so the Illusion user is the one that fainted
		[['p2', 'switch 3'], ['p1', 'move protect, move protect'], ['p2', 'move protect, switch 4'],
			['p1', 'move protect, move protect'], ['p2', 'move protect, switch 4']]]) {
		const {g, see} = play({order: '1234', edits2: [['- Hyper Voice', '- Memento']], choices: [...MEMENTO, ...rest]});
		const input = readState(g.battle, 'p1');
		const p2 = input.sides.p2;
		const back = rest.length > 1;
		assert.deepEqual([p2.mons[3].fainted, p2.mons[3].hpPercent], [false, 100], 'Sinistcha is live');
		assert.equal(p2.active[1], 3);
		assert.equal(p2.active[0], rest.length ? 2 : null, 'nobody is left in the slot it fainted in');
		assert.deepEqual([p2.mons[0].inPlay, p2.mons[0].fainted, p2.illusion], [back, back, !back]);
		assert.equal(see.p1.obs.opp.find(m => m.name === 'Zoroark-Hisui').fainted, back);
		for (const v of ['p1', 'p2']) {
			const i = readState(g.battle, v);
			assert.deepEqual(compareInputToBattle(i, g.battle, v).mismatches, []);
			assert.deepEqual(see[v].bot.state.input(), i, `${v}: the bot's input`);
		}
		const old = JSON.parse(JSON.stringify(input));
		Object.assign(old.sides.p2.mons[3], {fainted: true, hpPercent: 0});
		assert.ok(compareInputToBattle(old, g.battle, 'p1').mismatches.length, 'the checker refuses the old reading');
		// who hit whom never names Zoroark-Hisui while the player has not been told
		if (!back) assert.ok(input.sides.p1.mons.every(m => m.attackedBy.every(a => a.side !== 'p2' || a.index !== 0)));
	}
});

test('an attack knocks out the real one beside its disguise: the one standing is the Illusion user, before any |replace|', () => {
	// a hit always ends Illusion, a knockout too, and none was shown to end: the Sinistcha that fainted was the real one
	const start = [['p1', 'move protect, switch 3'], ['p2', 'move protect, switch 4'],
		['p1', 'move protect, move bravebird 2'], ['p2', 'move nastyplot, move nightshade 1'], ['p2', 'switch 3']];
	const edits = {order: '1234', edits1: [['- Extreme Speed', '- Brave Bird']], edits2: [['- Hyper Voice', '- Nasty Plot']]};
	const {g, see, log} = play({...edits, choices: start});
	assert.ok(log.includes('|-damage|p2b: Sinistcha|0 fnt') && log.includes('|faint|p2b: Sinistcha'), log.slice(-20).join('\n'));
	assert.ok(!log.some(l => l.startsWith('|replace|')));
	assert.ok(g.battle.p2.active[0].illusion && g.battle.p2.active[0].boosts.spa === 2, 'Zoroark-Hisui stands, still disguised');
	assertTrue({g, see});
	// its next moves, a knock and the reveal
	const next = play({...edits, choices: [...start, ['p1', 'move protect, move bravebird 1'], ['p2', 'move shadowball 1, move protect']]});
	assert.ok(next.log.some(l => l.startsWith('|replace|p2a: Zoroark')) || next.g.battle.p2.active[0].illusion);
	assertTrue(next);
	// or it leaves again under the name
	assertTrue(play({...edits, choices: [...start, ['p1', 'move protect, switch 4'], ['p2', 'switch 4, move protect']]}));
});

test('the real one faints with no hit (Memento) beside its disguise: as shown until |replace| puts it right', () => {
	const choices = [['p1', 'move protect, move protect'], ['p2', 'move protect, switch 4'],
		['p1', 'move tailwind, move protect'], ['p2', 'move shadowball 1, move memento 1'], ['p2', 'switch 3']];
	const edits = {order: '1234', edits2: [['- Matcha Gotcha', '- Memento']], edits1: [['- Extreme Speed', '- Iron Head']]};
	const {see, log} = play({...edits, choices});
	assert.ok(log.includes('|faint|p2b: Sinistcha') && !log.some(l => /^\|-damage\|p2b: Sinistcha/.test(l)));
	const k = see.p1.obs.opp.find(m => m.name === 'Sinistcha');
	assert.deepEqual([k.position, k.fainted], [0, false], 'the lines do not say which of the two fainted: as shown');
	const next = play({...edits, choices: [...choices, ['p1', 'move moonblast 1, move protect'], ['p2', 'move shadowball 1, move protect']]});
	assert.ok(next.log.some(l => l.startsWith('|replace|p2a: Zoroark')));
	assertTrue(next);
});

test('direct_hits.js: an attack\'s hit proves who was hit; costs, tagged damage and a Substitute do not', () => {
	const {DirectHits} = require('../src/direct_hits');
	const hit = (slot, ...lines) => {
		const d = new DirectHits();
		for (const l of lines) d.line(l);
		return d.hit(slot);
	};
	const atk = '|move|p1a: X|Surf|p2a: K|[spread] p2a,p2b';
	assert.equal(hit('p2a', atk, '|-damage|p2a: K|0 fnt'), true);
	assert.equal(hit('p2b', atk, '|-damage|p2a: K|50/100', '|-damage|p2b: L|0 fnt'), true, 'each target of a spread move');
	assert.equal(hit('p2a', atk, '|-damage|p2a: K|50/100', '|replace|p2a: Z|Zoroark-Hisui, L50'), false, 'it ended Illusion');
	assert.equal(hit('p2a', '|', '|-end|p2a: K|move: Future Sight', '|-damage|p2a: K|10/100'), true, 'Future Sight');
	assert.equal(hit('p2a', '|move|p2a: K|Curse|p1a: X', '|-damage|p2a: K|0 fnt'), false, 'its own move\'s cost');
	assert.equal(hit('p2a', atk, '|-activate|p2a: K|Substitute|[damage]'), false);
	assert.equal(hit('p2a', atk, '|', '|-damage|p2a: K|0 fnt|[from] psn'), false);
	assert.equal(hit('p2b', atk, '|-damage|p2a: K|50/100', '|swap|p2a: K|1|[from] move: Ally Switch'), true, 'Ally Switch');
	assert.equal(hit('p2a', atk, '|-damage|p2a: K|50/100', '|switch|p2a: L|L, L50|100/100'), false, 'a new stay');
});

test('random games with an Illusion user: every reader agrees with the simulator (small run of engine/tools/illusion_state.js)', () => {
	const {run} = require('../tools/illusion_state');
	const r = run({games: 30, seed: 20261222});
	assert.deepEqual([r.differ, r.examples], [0, []]);
	assert.equal(r.unrevealedHits, 0, 'every hit on a disguised Pokémon ended its Illusion');
	assert.ok(r.reveals >= 10 && r.compared >= 3000, JSON.stringify(r));
});

test('the 3.15a checker asserts that a Pokémon the lines say is the Illusion user really is', () => {
	const {g} = play({order: '1234', edits1: [['- Extreme Speed', '- Brave Bird']], edits2: [['- Hyper Voice', '- Nasty Plot']],
		choices: [['p1', 'move protect, switch 3'], ['p2', 'move protect, switch 4'],
			['p1', 'move protect, move bravebird 2'], ['p2', 'move nastyplot, move nightshade 1'], ['p2', 'switch 3']]});
	const input = readState(g.battle, 'p1');
	const told = () => compareInputToBattle(input, g.battle, 'p1').mismatches.filter(m => /told/.test(m.path)).length;
	assert.equal(told(), 0);
	const z = g.battle.p2.active[0];
	const real = z.set;
	z.set = g.battle.p2.pokemon.find(p => p.name === 'Garchomp').set; // planted: it is somebody else
	assert.equal(told(), 1);
	z.set = real;
});
