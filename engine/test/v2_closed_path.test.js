'use strict';
// V2, package W6: the closed path (docs/v2-plan.md 2.5): BotPlayer with beliefs, fed only view lines and requests.
// The counts here keep the file quick; the plan's full counts (2,000 pairs, 500 and 2,000 games) are the harnesses' command
// lines (leak.js --closed, closed_narrow.js, closed_soak.js), with their results in docs/verification/v2/w6.md.

const test = require('node:test');
const assert = require('node:assert/strict');
const {Dex} = require('pokemon-showdown');
const {Game} = require('../src/game');
const {Rng} = require('../src/rng');
const {BotPlayer} = require('../src/bot/pipeline');
const {believeTeam} = require('../src/belief');
const P = require('../src/harness/closed_play');
const L = require('../src/harness/legal_teams');
const H = require('../src/harness/bot_inputs');
const leak = require('../src/harness/leak');
const narrow = require('../src/harness/closed_narrow');
const soak = require('../src/harness/closed_soak');

const kit = P.setup(), universe = L.load();
const id = s => String(s || '').toLowerCase().replace(/[^a-z0-9]+/g, '');
const foeOf = s => (s === 'p1' ? 'p2' : 'p1');
const mon = (species, ability, moves, item = '', nature = 'Serious') => ({name: species, species, ability, item, moves, nature, gender: '', level: 50,
	evs: {hp: 32, atk: 0, def: 0, spa: 0, spd: 0, spe: 0}, ivs: {hp: 31, atk: 31, def: 31, spa: 31, spd: 31, spe: 31}});
const BENCH = [mon('Milotic', 'Marvel Scale', ['Protect', 'Recover', 'Surf', 'Ice Beam']), mon('Hippowdon', 'Sand Force', ['Protect', 'Slack Off', 'Earthquake', 'Yawn'])];

/** A random game of two random legal teams, both seats closed. onDecision({seat, side, d, game}) */
function randomGame(seed, onDecision, options) {
	const rng = new Rng(seed);
	const game = new Game({gameId: 'closed', seed: rng.u32(), teams: {p1: L.randomTeam(universe, rng), p2: L.randomTeam(universe, rng)}});
	const seats = {p1: new P.Seat(kit, game, 'p1', options), p2: new P.Seat(kit, game, 'p2', options)};
	while (!game.ended) {
		const side = game.waiting()[0], d = seats[side].look();
		onDecision({seat: seats[side], side, d, game});
		seats[side].choose(d.legal[rng.int(d.legal.length)]);
	}
	return seats;
}

test('leak by construction: another opposing sheet in the view changes nothing', () => {
	const rng = new Rng(21);
	let blocks = 0;
	for (let g = 0; g < 4; g++) {
		const game = new Game({gameId: 'swap', seed: rng.u32(), teams: {p1: L.randomTeam(universe, rng), p2: L.randomTeam(universe, rng)}});
		const wrong = `|showteam|p2|${new Game({gameId: 'x', seed: 1, teams: {p1: L.randomTeam(universe, rng), p2: L.randomTeam(universe, rng)}}).packedTeams.p2}`;
		const bots = [0, 1, 2].map(() => P.player(kit, 'p1', game.packedTeams.p1));
		let read = 0, sheets = 0;
		while (!game.ended) {
			const side = game.waiting()[0];
			const legal = game.legal(side).actions.map(a => a.choice);
			const choice = legal[rng.int(legal.length)];
			if (side === 'p1') {
				const lines = game.viewLines('p1', read), request = game.request('p1');
				read += lines.length;
				const sheet = l => l.startsWith('|showteam|p2|');
				sheets += lines.filter(sheet).length;
				bots[0].feed(lines);
				bots[1].feed(lines.map(l => (sheet(l) ? wrong : l)));
				bots[2].feed(lines.filter(l => !l.startsWith('|showteam|'))); // what a closed-sheet server sends
				const [a, ...others] = bots.map(b => b.decide(request, {refused: game._refused.p1}));
				for (const b of others) {
					assert.deepEqual(b.obs4, a.obs4);
					assert.equal(b.facts, a.facts);
					if (a.n > 1) assert.equal(Buffer.compare(a.block, b.block), 0);
				}
				if (a.n > 1) blocks++;
				for (const b of bots) b.chose(choice, request);
			}
			game.choose(side, choice);
		}
		assert.ok(sheets > 0, 'the view had a sheet to replace');
	}
	assert.ok(blocks > 60);
});

test('leak by pairs: one hidden detail differs, and no input block does before a line shows it', async () => {
	const r = await leak.runClosed({pairs: 200, seed: 11});
	assert.equal(r.differingBlocks, 0, JSON.stringify(r.examples));
	assert.equal(r.pairs, 200);
	for (const k of Object.values(r.byKind)) assert.ok(k.pairs === 50 && k.blocks > 300 && k.ended.line > 5, JSON.stringify(r.byKind));
});

test('leak by pairs, control: the true sheet planted into the stand-in is reported', async () => {
	const r = await leak.runClosed({pairs: 40, seed: 5, plant: 'sheet'});
	for (const [kind, k] of Object.entries(r.byKind)) assert.ok(k.differingBlocks > 0, kind);
	await assert.rejects(() => leak.runClosed({pairs: 1, seed: 1, plant: 'peek'}), /plant/);
});

test('a shown item is believed from the next decision on, and the buckets of that Pokémon start again', () => {
	const teams = {
		p1: [mon('Gardevoir', 'Trace', ['Psychic', 'Protect', 'Moonblast', 'Thunderbolt'], 'Lum Berry'), mon('Slowbro', 'Own Tempo', ['Protect', 'Slack Off', 'Surf', 'Psychic']), ...BENCH],
		p2: [mon('Snorlax', 'Thick Fat', ['Counter', 'Body Slam', 'Rest', 'Curse'], 'Leftovers'), mon('Clefable', 'Magic Guard', ['Protect', 'Moonblast', 'Follow Me', 'Encore']), ...BENCH]};
	const game = new Game({gameId: 'reveal', seed: 3, teams});
	const seat = new P.Seat(kit, game, 'p1');
	const n = seat.bot.narrowing, resets = [];
	const reset = n.reset.bind(n);
	n.reset = k => {
		const count = () => (n.narrowing.remaining(k) || []).length; // (none before the first action)
		const before = count();
		reset(k);
		resets.push({k, before, after: count()});
	};
	seat.look();
	seat.choose('team 1234');
	game.choose('p2', 'team 1234');
	const d0 = seat.look(), snorlax = d => d.obs4.opp.find(m => m.sheet === 0);
	const all = kit.factPath.odds.prior(kit.table, kit.factPath.odds.rowOf('snorlax', kit.table)).length;
	assert.equal(snorlax(d0).item, null);
	assert.ok(snorlax(d0).belief.item && snorlax(d0).belief.item !== 'leftovers' && snorlax(d0).belief.itemP < 1, 'the guess is another item');
	seat.choose('move 1 1, move 1'); // Psychic into Snorlax; its Leftovers heal at the end of the turn
	assert.ok(game.choose('p2', 'move 1, move 1').ok);
	const d1 = seat.look();
	const m = snorlax(d1);
	assert.equal(m.item === null ? m.belief.item : id(m.item), 'leftovers');
	assert.deepEqual([m.belief.item, m.belief.itemP], [null, 0], 'obs4 shows it itself');
	const input = seat.bot.lastInput.sides.p2.mons[0];
	assert.deepEqual([input.item, input.sheetItem], ['leftovers', 'leftovers']);
	assert.deepEqual([seat.bot.beliefs.now()[0].item, seat.bot.beliefs.now()[0].itemP], ['leftovers', 1]);
	const r = resets.filter(x => x.k === 0).pop();
	assert.ok(r && r.before > 0 && r.before < all, `the hit had ruled buckets out: ${JSON.stringify(resets)}`);
	assert.equal(r.after, all);
	assert.equal(n.narrowing.remaining(0).length, all);
});

test('what the lines have shown is true, the observation agrees with it, and obs4.belief holds only the rest', () => {
	let seen = 0;
	for (let g = 0; g < 12; g++) {
		randomGame(500 + g, ({seat, side, d, game}) => {
			if (d.n <= 1) return;
			const foe = game.battle[foeOf(side)];
			const disguise = foe.team.some(s => id(s.ability) === 'illusion');
			for (const m of d.obs4.opp) {
				const b = m.belief, shown = seat.bot.state.shown(m.sheet), true_ = foe.team[m.sheet];
				assert.deepEqual(Object.keys(b), ['item', 'itemP', 'ability', 'abilityP', 'moves']);
				for (const [x, p] of [['item', 'itemP'], ['ability', 'abilityP']]) {
					if (m[x] === null) assert.ok(typeof b[x] === 'string' && b[p] >= 0 && b[p] <= 1);
					else assert.deepEqual([b[x], b[p]], [null, 0]);
				}
				const has = m.moves.map(x => x.id);
				assert.ok(b.moves.every(x => !has.includes(x.id) && x.p >= 0.01 && x.p <= 1));
				assert.ok(has.length + b.moves.length <= 4);
				if (disguise) continue;
				seen++;
				if (shown.item !== null) assert.equal(shown.item, id(true_.item));
				if (shown.ability !== null) assert.equal(shown.ability, id(true_.ability));
				assert.ok(shown.moves.every(x => true_.moves.map(id).includes(x)));
				assert.ok(!shown.ruledOut.includes(id(true_.ability)));
			}
			const input = JSON.stringify(seat.bot.lastInput.sides[foeOf(side)].mons);
			assert.ok(!/"(item|sheetItem|ability|sheetAbility|baseAbility)":null|"hidden"/.test(input), 'the calculator gets every detail');
		});
	}
	assert.ok(seen > 1000);
});

/** Every belief must hold what the lines have shown by now, and no Pokémon more than its 4 moves. */
function holdsWhatIsShown(seat, d) {
	const {state, beliefs, setOdds} = seat.bot;
	const entries = state.sides[state.foe].sheet.map((_, k) => state.shown(k));
	assert.deepEqual(beliefs.now(), believeTeam(setOdds, entries), 'the beliefs are those of the lines read so far');
	if (d.n <= 1) return;
	for (const m of d.obs4.opp) assert.ok(m.moves.length + m.belief.moves.length <= 4, `${m.name}: ${JSON.stringify([m.moves, m.belief.moves])}`);
}

test('a disguised Zoroark beside the Pokémon it copies: the beliefs follow when one of the two leaves', () => {
	const {seed, teams, choices} = require('./fixtures/v2-illusion-twins.json');
	const game = new Game({gameId: 'twins', seed, teams});
	const seats = {p1: new P.Seat(kit, game, 'p1'), p2: new P.Seat(kit, game, 'p2')};
	for (const [side, choice] of choices) {
		holdsWhatIsShown(seats[side], seats[side].look());
		assert.ok(seats[side].choose(choice).ok);
	}
	const d = seats.p1.look();
	holdsWhatIsShown(seats.p1, d);
	assert.ok(d.block && d.obs4.opp.some(m => m.name === 'Heatran' && m.moves.length === 1));
});

test('many games against an Illusion user: the beliefs are never behind the lines', () => {
	const rng = new Rng(31), teams = P.packTeams();
	const isUser = s => id(s.ability) === 'illusion', disguised = teams.flat().filter(isUser);
	assert.ok(disguised.length > 5);
	// every team with one of the pack's Illusion users: its own, or one in place of its first Pokemon
	const users = teams.map((t, i) => (t.some(isUser) ? t : [disguised[i % disguised.length], ...t.slice(1)]));
	for (let g = 0; g < 60; g++) {
		const game = new Game({gameId: 'illusion', seed: rng.u32(), teams: {p1: teams[rng.int(teams.length)], p2: users[rng.int(users.length)]}});
		const seat = new P.Seat(kit, game, 'p1');
		while (!game.ended) {
			const side = game.waiting()[0];
			if (side === 'p1') {
				const d = seat.look();
				holdsWhatIsShown(seat, d);
				seat.choose(d.legal[rng.int(d.legal.length)]);
				continue;
			}
			const legal = game.legal(side).actions;
			game.choose(side, legal[rng.int(legal.length)].choice);
		}
	}
});

test('guessed moves fill only the slots that the shown ones leave free', () => {
	const moves = n => Array.from({length: n}, (_, i) => ({id: `shown${i}`}));
	for (let shown = 0; shown <= 4; shown++) {
		const bot = Object.assign(Object.create(BotPlayer.prototype), {state: {now: () => ({ability: null})},
			beliefs: {forObserver: () => ({item: 'x', itemP: 0.5, ability: 'y', abilityP: 0.5, moves: ['a', 'b', 'c', 'd'].map(m => ({id: m, p: 0.5}))})}});
		const obs = {opp: [{sheet: 0, item: null, ability: null, moves: moves(shown)}]};
		bot._beliefsInto(obs);
		assert.deepEqual(obs.opp[0].belief.moves.map(m => m.id), ['a', 'b', 'c', 'd'].slice(0, 4 - shown));
	}
});

test('the same lines give the same blocks', () => {
	const blocks = () => {
		const out = [];
		randomGame(77, ({d}) => out.push(d.block && d.block.toString('base64')));
		return out;
	};
	assert.deepEqual(blocks(), blocks());
});

test('without beliefs, and with open sheets, nothing is guessed', () => {
	for (const rules of ['open', 'closed']) {
		const rng = new Rng(4);
		const game = new Game({gameId: 'plain', seed: 5, teams: {p1: L.randomTeam(universe, rng), p2: L.randomTeam(universe, rng)}});
		const bot = P.player(kit, 'p1', game.packedTeams.p1, {rules: 'open'});
		const option = P.player(kit, 'p1', game.packedTeams.p1, {rules: 'open'});
		option.setOdds = kit.odds; // the option with open sheets
		if (rules === 'closed') bot.setRules('closed');
		bot.feed(game.viewLines('p1'));
		option.feed(game.viewLines('p1'));
		const d = bot.decide(game.request('p1'));
		assert.ok(d.obs4.opp.every(m => !('belief' in m)));
		assert.equal(bot.beliefs, null);
		if (rules === 'open') assert.equal(Buffer.compare(option.decide(game.request('p1')).block, d.block), 0);
	}
});

test('narrowing never rules the true spread out while the beliefs about the field are right', async () => {
	const r = await narrow.run({games: 40, seed: 2});
	assert.deepEqual([r.ruledOut, r.narrowingErrors], [0, 0], JSON.stringify(r.examples));
	assert.ok(r.judged > 1000 && r.wrongBelief > 0, JSON.stringify(r));
});

test('a Pokémon with the Speed of another one is not observed until it leaves (Speed Swap)', () => {
	const teams = {
		p1: [mon('Raichu', 'Static', ['Speed Swap', 'Protect', 'Thunderbolt', 'Charm']), mon('Slowbro', 'Own Tempo', ['Protect', 'Slack Off', 'Surf', 'Curse']), ...BENCH],
		p2: [mon('Snorlax', 'Thick Fat', ['Curse', 'Body Slam', 'Rest', 'Protect'], 'Leftovers'), mon('Clefable', 'Magic Guard', ['Cosmic Power', 'Moonblast', 'Follow Me', 'Encore']), ...BENCH]};
	const game = new Game({gameId: 'swap', seed: 3, teams});
	const seats = {p1: new P.Seat(kit, game, 'p1'), p2: new P.Seat(kit, game, 'p2')};
	const seen = {p1: [], p2: []}; // the opponent's Pokémon that each player's narrowing is told of
	for (const s of ['p1', 'p2']) {
		const n = seats[s].bot.narrowing.narrowing, order = n.observeOrder.bind(n);
		n.observeOrder = o => { seen[s].push(o.hiddenIndex); return order(o); };
	}
	const turn = (a, b) => {
		seen.p1 = [];
		seen.p2 = [];
		for (const [s, choice] of [['p1', a], ['p2', b]]) {
			seats[s].look();
			assert.ok(seats[s].choose(choice).ok, choice);
		}
		seats.p1.look();
		seats.p2.look();
		return [seen.p1.includes(0), seen.p1.includes(1), seen.p2.includes(0), seen.p2.includes(1)]; // Snorlax, Clefable, Raichu, Slowbro
	};
	turn('team 1234', 'team 1234');
	assert.deepEqual(turn('move 4 1, move 4', 'move 1, move 1'), [true, true, true, true]);
	assert.deepEqual(turn('move 1 1, move 4', 'move 1, move 1'), [true, true, true, true]); // the turn of the swap itself: ordered before it
	assert.deepEqual(turn('move 4 1, move 4', 'move 1, move 1'), [false, true, false, true]);
	turn('move 4 1, move 4', 'switch 3, move 1');
	turn('move 4 1, move 4', 'switch 3, move 1'); // Snorlax is back with its own Speed; Raichu still has the other one
	assert.deepEqual(turn('move 4 2, move 4', 'move 1, move 1').slice(0, 3), [true, true, false]);
});

/** Plays the choices with open sheets; the bot's buckets must be training's at every decision, as the model's input. -> the log */
function asTraining(teams, script) {
	const choices = script.map(([side, choice]) => ({side, choice}));
	let log = [], narrowed = 0;
	const r = H.compareEngineGames({logged: {seed: [1, 2, 3, 4], teams, choices}, onPosition: ({g, side, tstate, botPlayer}) => {
		log = g.battle.log.slice();
		const want = tstate.facts.games.get(g).narrowing(side).snapshot();
		assert.deepEqual(botPlayer.narrowing.narrowing.snapshot(), want, `turn ${g.battle.turn}, ${side}`);
		narrowed++;
	}});
	assert.equal(r.replayErrors || 0, 0, log.join('\n'));
	assert.deepEqual(r.differences, []);
	assert.ok(narrowed > 4);
	return log;
}

// (Milotic and Hippowdon have rows in the open bot's bucket table; most of the other fillers have none)
test('Counter after a hit by an own ally: the bot narrows as training does (the four differences W1 saw)', () => {
	const teams = {
		p1: [mon('Snorlax', 'Thick Fat', ['Counter', 'Protect', 'Rest', 'Curse']), mon('Hippowdon', 'Sand Force', ['Earthquake', 'Protect', 'Yawn', 'Slack Off']), ...BENCH.slice(0, 1),
			mon('Vaporeon', 'Water Absorb', ['Protect', 'Surf', 'Wish', 'Acid Armor'])],
		p2: [mon('Milotic', 'Marvel Scale', ['Body Slam', 'Protect', 'Recover', 'Surf']), mon('Slowbro', 'Own Tempo', ['Surf', 'Protect', 'Slack Off', 'Psychic']),
			mon('Vaporeon', 'Water Absorb', ['Protect', 'Surf', 'Wish', 'Acid Armor']), mon('Clefable', 'Magic Guard', ['Protect', 'Moonblast', 'Follow Me', 'Encore'])]};
	const turn = [['p1', 'move 1, move 1'], ['p2', 'move 1 1, move 2']];
	const log = asTraining(teams, [['p1', 'team 1234'], ['p2', 'team 1234'], ...turn, ...turn]);
	assert.ok(log.some((l, i) => l.startsWith('|move|p1a: Snorlax|Counter|p2a') && log[i + 1].startsWith('|split|p2')), log.join('\n'));
});

test('a Pokémon that Uproar wakes has not begun its own action: the bot narrows as training does', () => {
	const teams = {
		p1: [mon('Snorlax', 'Thick Fat', ['Rest', 'Protect', 'Body Slam', 'Curse']), mon('Rotom', 'Levitate', ['Uproar', 'Protect', 'Discharge', 'Thunderbolt'], '', 'Timid'), ...BENCH],
		p2: [{...mon('Hippowdon', 'Sand Force', ['Earthquake', 'Protect', 'Slack Off', 'Body Slam'], '', 'Jolly'), evs: {hp: 0, atk: 0, def: 0, spa: 0, spd: 0, spe: 32}},
			mon('Vaporeon', 'Water Absorb', ['Protect', 'Surf', 'Wish', 'Acid Armor']), mon('Clefable', 'Magic Guard', ['Protect', 'Moonblast', 'Follow Me', 'Encore']), BENCH[0]]};
	const log = asTraining(teams, [['p1', 'team 1234'], ['p2', 'team 1234'], ['p1', 'move 1, move 3'], ['p2', 'move 4 1, move 1'],
		['p1', 'move 3 1, move 1'], ['p2', 'move 3, move 4'], ['p1', 'move 3 1, move 1'], ['p2', 'move 3, move 4']]);
	const at = log.findIndex(l => l.startsWith('|move|p1b: Rotom|Uproar'));
	assert.ok(at > 0 && log.slice(at, at + 3).some(l => l.startsWith('|-curestatus|p1a: Snorlax|slp')), log.join('\n'));
});

test('the soak runs both paths over the same choices', async () => {
	const r = await soak.run({games: 6, seed: 9});
	assert.deepEqual([r.games, r.crashes, r.narrowingErrors, r.unmarkedFacts, r.listDifferences], [6, 0, 0, 0, 0], JSON.stringify(r.examples));
	assert.ok(r.decisions > 100 && r.closed.cpuDecisionsPerSecond > 0 && r.open.cpuDecisionsPerSecond > 0 && r.ratio > 0);
});
