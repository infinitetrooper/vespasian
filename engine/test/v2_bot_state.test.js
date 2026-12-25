'use strict';
// V2, package W6b: the calculator's input the bot rebuilds from the lines (engine/src/bot/protocol_state.js) against the
// input training reads from the battle (engine/src/calc/state.js), on the mechanics the two read differently
// (docs/verification/v2/w6b.md). Every scenario is a scripted game; at every decision both players' two inputs must be
// the same, field by field, and the lines the scenario is about must have been shown.

const test = require('node:test');
const assert = require('node:assert/strict');
const {Dex, Teams} = require('pokemon-showdown');
const {Game} = require('../src/game');
const {BotPlayer} = require('../src/bot/pipeline');
const {readState, schemaProblems} = require('../src/calc/state');
const DEX_JSON = require('../../calc/data/dex.json');

const mon = (species, ability, moves, item = '', evs = {hp: 32}, gender = 'N') => ({name: Dex.species.get(species).baseSpecies, species, ability, item, moves,
	nature: 'Serious', gender, level: 50, evs: {hp: 0, atk: 0, def: 0, spa: 0, spd: 0, spe: 0, ...evs},
	ivs: {hp: 31, atk: 31, def: 31, spa: 31, spd: 31, spe: 31}});
const BENCH = {p1: [mon('Snorlax', 'Thick Fat', ['Protect', 'Amnesia', 'Growth', 'Curse']),
	mon('Milotic', 'Marvel Scale', ['Protect', 'Recover', 'Surf', 'Growth'])],
p2: [mon('Hippowdon', 'Sand Force', ['Protect', 'Slack Off', 'Growth', 'Yawn']),
	mon('Vaporeon', 'Water Absorb', ['Protect', 'Acid Armor', 'Growth', 'Wish'])]};
const IDLE = mon('Corviknight', 'Pressure', ['Growth', 'Protect', 'Roost', 'Taunt'], '', {hp: 32, def: 16});
const IDLE2 = mon('Umbreon', 'Inner Focus', ['Growth', 'Protect', 'Moonlight', 'Taunt'], '', {hp: 32, spd: 16});

/** Plays a script ([p1's choice, p2's] a turn, null: no choice); `at` is called at every decision after team preview. */
function play(p1, p2, turns, at = () => {}, {seed = 7, rules = 'open'} = {}) {
	const teams = {p1: Teams.pack([...p1, ...BENCH.p1]), p2: Teams.pack([...p2, ...BENCH.p2])};
	for (const t of [[...p1, ...BENCH.p1], [...p2, ...BENCH.p2]]) assert.equal(new Set(t.map(m => m.species)).size, t.length);
	const g = new Game({gameId: 'v2-bot-state', seed, teams});
	const bots = {}, fed = {p1: 0, p2: 0}, requests = {}, problems = [];
	for (const s of ['p1', 'p2']) bots[s] = new BotPlayer({team: teams[s], rules});
	const see = () => {
		for (const s of g.waiting()) {
			const lines = g.viewLines(s, fed[s]);
			fed[s] += lines.length;
			bots[s].feed(lines);
			requests[s] = g.request(s);
			bots[s].decide(requests[s]);
			if (requests[s].teamPreview) continue;
			const input = bots[s].state.input(), want = readState(g.battle, s);
			assert.deepEqual(schemaProblems(input), []);
			for (const d of differences(want, input)) problems.push(`turn ${g.battle.turn}, ${s}: ${d}`);
			at({g, side: s, foe: s === 'p1' ? 'p2' : 'p1', input, turn: g.battle.turn, bot: bots[s]});
		}
	};
	see();
	for (const [a, b] of [['team 1234', 'team 1234'], ...turns]) {
		for (const [s, c] of [['p1', a], ['p2', b]]) {
			if (c === null) continue;
			const r = g.choose(s, c);
			assert.ok(r.ok, `${s} ${c} was refused: ${JSON.stringify(r)}\n${g.protocolLog().slice(-15).join('\n')}`);
			bots[s].chose(numbered(c, requests[s]), requests[s]);
		}
		see();
	}
	return {g, log: g.protocolLog(), problems};
}

/** A choice as the bot writes it: moves by their number. */
function numbered(choice, request) {
	return choice.split(', ').map((c, i) => {
		const [word, move, ...rest] = c.split(' ');
		const k = word === 'move' && request.active[i] ? request.active[i].moves.findIndex(m => m.id === move) : -1;
		return k < 0 ? c : [word, k + 1, ...rest].join(' ');
	}).join(', ');
}

function differences(want, got, path = '') {
	if (want === got) return [];
	if (want && got && typeof want === 'object' && typeof got === 'object') {
		return [...new Set([...Object.keys(want), ...Object.keys(got)])].flatMap(k => differences(want[k], got[k], `${path}.${k}`));
	}
	return [`${path}: training has ${JSON.stringify(want)}, the bot ${JSON.stringify(got)}`];
}

/** The two inputs are the same all through the game, and every line in `shown` was written. */
function same(p1, p2, turns, shown, options = {}) {
	// the engine decides the chances: the first seed whose game shows the lines
	for (let seed = 1; seed <= (options.seeds || 60); seed++) {
		let r;
		try { r = play(p1, p2, turns, options.at, {seed}); } catch (e) {
			if (options.seeds && /was refused/.test(e.message)) continue; // the chances asked for another choice
			throw e;
		}
		const lines = r.log.filter(l => !l.startsWith('|showteam|')).join('\n'); // (a sheet names every move)
		if (!shown.every(re => re.test(lines))) {
			assert.ok(options.seeds, `not shown: ${shown.filter(re => !re.test(lines))}\n${lines}`);
			continue;
		}
		assert.deepEqual(r.problems, [], lines);
		return r;
	}
	throw new Error(`no seed shows ${shown}`);
}
const X = '(?:.|\\n)*'; // anything between two lines of a pattern
const re = (...parts) => new RegExp(parts.map(p => p.replace(/[|[\]()]/g, '\\$&')).join(X));

// ------------------------------------------------------------------------------------------------ the player's own stats
test('own stats made from an opponent\'s are null for the bot too, and come back when the Pokemon leaves', () => {
	const seen = {none: 0, own: 0};
	const at = ({side, input}) => { if (side === 'p1') seen[input.sides.p1.mons[0].stats === null ? 'none' : 'own']++; };
	same([mon('Ditto', 'Limber', ['Transform']), IDLE], [mon('Kingambit', 'Defiant', ['Growth', 'Protect']), IDLE2],
		[['move transform 1, move growth', 'move growth, move growth'], ['default', 'move growth, move growth'],
			['switch 3, move growth', 'move growth, move growth'], ['switch 3, move growth', 'move growth, move growth']],
		[/\|-transform\|p1a: Ditto\|p2a: Kingambit/], {at});
	assert.ok(seen.none >= 2 && seen.own >= 2, JSON.stringify(seen));
	same([mon('Ditto', 'Imposter', ['Transform']), IDLE], [mon('Kingambit', 'Defiant', ['Growth']), IDLE2],
		[['default', 'move growth, move growth']], [/\|-transform\|p1a: Ditto\|p2/]);
});

test('Power Split, Guard Split, Speed Swap, Transform and Power Trick: null with an opponent, exact with the partner', () => {
	const slow = mon('Shuckle', 'Sturdy', ['Power Split', 'Guard Split', 'Power Trick', 'Growth']);
	const swap = mon('Gardevoir', 'Synchronize', ['Speed Swap', 'Power Split', 'Growth', 'Protect']);
	const foes = [mon('Kingambit', 'Defiant', ['Growth', 'Protect', 'Taunt']), IDLE2];
	for (const target of ['1', '-2']) {
		for (const move of ['powersplit', 'guardsplit']) {
			const r = same([slow, IDLE], foes, [[`move ${move} ${target}, move growth`, 'move growth, move growth'],
				['move growth, move growth', 'move growth, move growth'], ['move powertrick, move growth', 'move growth, move growth'],
				['switch 3, switch 4', 'move growth, move growth']], [/\|-activate\|p1a: Shuckle\|move: (Power|Guard) Split/, /Power Trick/],
			{at: ({side, input, turn}) => {
				if (side !== 'p1' || turn < 2 || turn > 4) return;
				assert.equal(input.sides.p1.mons[0].stats === null, target === '1');
				assert.equal(input.sides.p1.mons[1].stats === null, false);
			}});
			assert.ok(r);
		}
		same([swap, IDLE], foes, [[`move speedswap ${target}, move growth`, 'move growth, move growth'],
			['move growth, move growth', 'move growth, move growth'], ['switch 3, move growth', 'move growth, move growth']],
		[/move: Speed Swap/]);
	}
	// an opponent does it to the player; and a mix with a partner whose stats are not known any more
	same([IDLE, IDLE2], [swap, mon('Shuckle', 'Sturdy', ['Power Split', 'Guard Split'])],
		[['move growth, move growth', 'move speedswap 1, move guardsplit 2'], ['move growth, move growth', 'move growth, move powersplit 1'],
			['switch 3, move growth', 'move growth, move powersplit 1']], [/Speed Swap/, /Guard Split/, /Power Split/]);
	same([swap, slow], foes, [['move speedswap 1, move powertrick', 'move growth, move growth'],
		['move powersplit -2, move growth', 'move growth, move growth'], ['move growth, move growth', 'move growth, move growth']],
	[/Speed Swap/, /Power Split/]);
	same([mon('Ditto', 'Limber', ['Transform']), slow], foes, [['move transform -2, move powertrick', 'move growth, move growth'],
		['default', 'move growth, move growth'], ['switch 3, move powertrick', 'move growth, move growth']], [/\|-transform\|p1a: Ditto\|p1b/]);
	// an opponent that copied the player's own Pokemon has stats the player knows
	same([swap, IDLE], [mon('Ditto', 'Limber', ['Transform']), IDLE2], [['move growth, move growth', 'move transform 1, move growth'],
		['move speedswap 1, move growth', 'move growth, move growth'], ['move growth, move growth', 'move growth, move growth']],
	[/\|-transform\|p2a: Ditto\|p1a/, /Speed Swap/]);
});

test('Power Trick goes on with Baton Pass, and a change of form ends any mix', () => {
	same([mon('Smeargle', 'Own Tempo', ['Power Trick', 'Baton Pass', 'Growth'], '', {atk: 32}), IDLE], [IDLE, IDLE2],
		[['move powertrick, move growth', 'move growth, move growth'], ['move batonpass, move growth', 'move growth, move growth'],
			['switch 3', null], ['move growth, move growth', 'move growth, move growth']], [/Power Trick/, /Baton Pass/]);
	same([mon('Aegislash', 'Stance Change', ['Iron Head', 'Kings Shield', 'Growth']), IDLE],
		[mon('Shuckle', 'Sturdy', ['Power Split', 'Growth']), IDLE2],
		[['move growth, move growth', 'move powersplit 1, move growth'], ['move ironhead 2, move growth', 'move growth, move growth'],
			['move kingsshield, move growth', 'move growth, move growth']], [/Power Split/, /-formechange\|p1a: Aegislash\|Aegislash-Blade/]);
});

// ------------------------------------------------------------------------------------------------ Counter and Mirror Coat
test('the bot\'s own Counter is in its input from the start of its turn, an opponent\'s once its line is shown', () => {
	let own = 0, foe = 0;
	const has = (m, id) => m.volatiles.some(v => v.id === id);
	// the pivot leaves after Counter was used: a decision in the middle of the turn
	const at = ({side, input, g}) => {
		const m = input.sides.p1.mons[1];
		if (g.battle.requestState === 'switch' && has(m, 'counter')) { if (side === 'p1') own++; else foe++; }
	};
	same([mon('Rillaboom', 'Overgrow', ['U-turn', 'Growth'], '', {spe: 32}), mon('Wobbuffet', 'Telepathy', ['Counter', 'Mirror Coat'])],
		[mon('Kingambit', 'Defiant', ['Iron Head', 'Growth']), IDLE2],
		[['move uturn 2, move counter', 'move ironhead 2, move growth'], ['switch 3', null], ['move growth, move mirrorcoat', 'move growth, move growth']],
		[/U-turn/, /Counter/], {at});
	same([mon('Torkoal', 'White Smoke', ['Parting Shot', 'Growth']), mon('Wobbuffet', 'Telepathy', ['Counter', 'Mirror Coat'])],
		[mon('Kingambit', 'Defiant', ['Iron Head', 'Growth']), mon('Scizor', 'Technician', ['Teleport', 'Growth'])],
		[['move growth, move counter', 'move ironhead 2, move teleport'], [null, 'switch 3'], ['move growth, move mirrorcoat', 'move growth, move growth']],
		[/\|Counter\|/, /\|Teleport\|/], {at, seeds: 20});
	assert.ok(own > 0 && foe > 0, `${own} ${foe}`);
});

// ------------------------------------------------------------------------------------------------ did the move work
test('a stat drop that changes nothing is a move that failed', () => {
	const turn = ['move faketears 1, move growth', 'move protect, move growth'];
	same([mon('Sylveon', 'Pixilate', ['Fake Tears', 'Growth']), IDLE], [mon('Metagross', 'Clear Body', ['Growth', 'Protect']), IDLE2],
		[['move faketears 1, move growth', 'move growth, move growth'], ['move growth, move growth', 'move growth, move growth']],
		[/-fail\|p2a: Metagross\|unboost/]);
	same([mon('Sylveon', 'Pixilate', ['Fake Tears', 'Growth']), IDLE], [mon('Kingambit', 'Pressure', ['Growth', 'Protect']), IDLE2],
		[...Array(4).fill(['move faketears 1, move growth', 'move growth, move growth']), turn,
			['move growth, move growth', 'move growth, move growth']], [/-unboost\|p2a: Kingambit\|spd\|0/]);
	// one that also hits did its work
	same([mon('Sylveon', 'Pixilate', ['Snarl', 'Growth']), IDLE], [mon('Metagross', 'Clear Body', ['Growth', 'Protect']), IDLE2],
		[['move snarl, move growth', 'move growth, move growth'], ['move growth, move growth', 'move growth, move growth']], [/Snarl/]);
});

test('Swagger on a Pokemon that cannot be confused still raised its Attack', () => {
	const team = [mon('Sylveon', 'Pixilate', ['Swagger', 'Growth', 'Misty Terrain']), IDLE];
	const end = ['move growth, move growth', 'move growth, move growth'];
	same(team, [mon('Slowbro', 'Own Tempo', ['Growth']), IDLE2], [['move swagger 1, move growth', 'move growth, move growth'], end],
		[/-immune\|p2a: Slowbro\|confusion/], {seeds: 40});
	same(team, [mon('Slowbro', 'Regenerator', ['Growth']), IDLE2], [['move mistyterrain, move growth', 'move growth, move growth'],
		['move swagger 1, move growth', 'move growth, move growth'], end], [/-activate\|p2a: Slowbro\|move: Misty Terrain/], {seeds: 40});
});

test('a veil that blocks a move makes it fail', () => {
	const team = [mon('Sylveon', 'Pixilate', ['Taunt', 'Yawn', 'Growth', 'Attract'], '', {}, 'F'), IDLE];
	const end = ['move growth, move growth', 'move growth, move growth'];
	same(team, [IDLE, mon('Aromatisse', 'Aroma Veil', ['Growth'])], [['move taunt 1, move growth', 'move growth, move growth'], end],
		[/-block\|p2a: Corviknight\|ability: Aroma Veil/]);
	same(team, [IDLE, mon('Slurpuff', 'Sweet Veil', ['Growth', 'Rest'])], [['move yawn 1, move growth', 'move growth, move growth'], end],
		[/-block\|p2a: Corviknight\|ability: Sweet Veil/]);
});

test('a status move into a Substitute counts as one that worked, one that failed does not', () => {
	const end = ['move growth, move growth', 'move growth, move growth'];
	same([mon('Sylveon', 'Pixilate', ['Thunder Wave', 'Growth']), IDLE], [mon('Hydreigon', 'Levitate', ['Substitute', 'Growth'], '', {spe: 32}), IDLE2],
		[['move thunderwave 1, move growth', 'move substitute, move growth'], end], [/-start\|p2a: Hydreigon\|Substitute/, /-fail\|p1a: Sylveon/]);
	same([mon('Sylveon', 'Pixilate', ['Thunder Wave', 'Growth', 'Toxic']), IDLE], [mon('Hydreigon', 'Levitate', ['Growth']), IDLE2],
		[['move toxic 1, move growth', 'move growth, move growth'], ['move thunderwave 1, move growth', 'move growth, move growth'], end],
		[/-status\|p2a: Hydreigon\|tox/, /-fail\|p1a: Sylveon/], {seeds: 20});
});

test('Gastro Acid, Corrosive Gas and Conversion 2 hit their target', () => {
	const end = ['move growth, move growth', 'move growth, move growth'];
	same([mon('Sylveon', 'Pixilate', ['Gastro Acid', 'Growth', 'Corrosive Gas', 'Conversion 2']), IDLE],
		[mon('Hydreigon', 'Levitate', ['Growth'], 'Leftovers'), IDLE2],
		[['move gastroacid 1, move growth', 'move growth, move growth'], end, ['move corrosivegas, move growth', 'move growth, move growth'], end,
			['move conversion2 1, move growth', 'move growth, move growth'], end], [/-endability\|p2a/, /Corrosive Gas/, /typechange/]);
});

// ------------------------------------------------------------------------------------------------ moves inside moves
test('a move called by another is the one that hits, misses or charges', () => {
	const end = ['move growth, move growth', 'move growth, move growth'];
	const foes = [mon('Kingambit', 'Pressure', ['Body Slam', 'Growth', 'Aura Sphere'], '', {spe: 32}), IDLE2];
	const copy = [mon('Shuckle', 'Sturdy', ['Copycat', 'Growth', 'Sleep Talk', 'Rest']), IDLE];
	same(copy, foes, [['move copycat, move protect', 'move bodyslam 1, move protect'], end],
		[/\|move\|p1a: Shuckle\|Body Slam\|p2.: [^|]*\|\[from\] move: Copycat/]);
	same([mon('Shuckle', 'Sturdy', ['Copycat', 'Growth']), IDLE], [mon('Gengar', 'Cursed Body', ['Shadow Ball', 'Growth'], '', {spe: 32}),
		mon('Snorlax', 'Thick Fat', ['Growth', 'Endure'])], [['move copycat, move protect', 'move shadowball 1, move endure'], end],
	[/-immune\|p2b: Snorlax/], {seeds: 40});
	same([mon('Shuckle', 'Sturdy', ['Copycat', 'Growth']), IDLE], [mon('Venusaur', 'Overgrow', ['Solar Beam', 'Growth'], '', {spe: 32}), IDLE2],
		[['move copycat, move protect', 'move solarbeam 1, move protect'], ['default', 'default']], [/\|move\|p1a: Shuckle\|Solar Beam\|/], {seeds: 20});
});

test('Instruct and Dancer: the other Pokemon\'s move is its own second one', () => {
	const end = ['move growth, move growth', 'move growth, move growth'];
	same([mon('Oranguru', 'Inner Focus', ['Instruct', 'Growth']), mon('Kangaskhan', 'Scrappy', ['Body Slam', 'Growth'], '', {spe: 32})],
		[IDLE, IDLE2], [['move instruct -2, move bodyslam 1', 'move growth, move growth'], end], [/move: Instruct/, re('Body Slam', 'Body Slam')]);
	same([mon('Oricorio', 'Dancer', ['Growth', 'Revelation Dance']), IDLE], [mon('Venusaur', 'Overgrow', ['Petal Dance', 'Growth'], '', {spe: 32}), IDLE2],
		[['move growth, move growth', 'move petaldance, move growth'], ['move growth, move growth', 'default']], [/ability: Dancer/]);
});

// ------------------------------------------------------------------------------------------------ effects that end
test('an effect that needs its user on the field ends when the user leaves', () => {
	const g = 'move growth, move growth';
	const target = mon('Kingambit', 'Pressure', ['Growth', 'Crunch']);
	const has = (input, id) => input.sides.p2.mons[0].volatiles.some(v => v.id === id);
	const last = {};
	const at = id => ({input}) => { last[id] = has(input, id); };
	same([mon('Grapploct', 'Limber', ['Octolock', 'Growth']), IDLE], [target, IDLE2], [['move octolock 1, move growth', g], [g, g],
		['switch 3, move growth', g], [g, g]], [/move: Octolock/, /Octolock\|\[partiallytrapped\]/], {at: at('octolock')});
	same([mon('Decidueye', 'Overgrow', ['Spirit Shackle', 'Growth']), IDLE], [target, IDLE2], [['move spiritshackle 1, move growth', g], [g, g],
		['switch 3, move growth', g], [g, g]], [/-activate\|p2a: Kingambit\|trapped/], {at: at('trapped')});
	same([mon('Umbreon', 'Inner Focus', ['Mean Look', 'Growth']), IDLE], [mon('Kingambit', 'Pressure', ['Growth', 'Teleport']), IDLE2],
		[['move meanlook 1, move growth', g], [g, 'move teleport, move growth'], [null, 'switch 3'], [g, g]], [/trapped/, /Teleport/]);
	same([mon('Heliolisk', 'Dry Skin', ['Attract', 'Growth'], '', {}, 'F'), IDLE], [{...target, gender: 'M'}, IDLE2],
		[['move attract 1, move growth', g], ['switch 3, move growth', g], [g, g]], [/Attract/, /-end\|p2a: Kingambit\|Attract/], {at: at('attract'), seeds: 20});
	same([mon('Torkoal', 'White Smoke', ['Fire Spin', 'Growth']), IDLE], [target, IDLE2], [['move firespin 1, move growth', g],
		['switch 3, move growth', g], [g, g]], [/move: Fire Spin/], {at: at('partiallytrapped'), seeds: 20});
	same([mon('Hydrapple', 'Regenerator', ['Syrup Bomb', 'Growth']), IDLE], [target, IDLE2], [['move syrupbomb 1, move growth', g],
		['switch 3, move growth', g], [g, g]], [/-start\|p2a: Kingambit\|Syrup Bomb/], {at: at('syrupbomb'), seeds: 20});
	assert.deepEqual(last, {octolock: false, trapped: false, attract: false, partiallytrapped: false, syrupbomb: false});
	// Jaw Lock holds both; a trap of a Pokemon's own (No Retreat) needs nobody
	same([mon('Drednaw', 'Strong Jaw', ['Jaw Lock', 'Growth']), IDLE], [target, IDLE2], [['move jawlock 1, move growth', g], [g, g]], [/trapped/]);
	same([mon('Falinks', 'Defiant', ['No Retreat', 'Growth']), IDLE], [target, IDLE2], [['move noretreat, move growth', g], [g, 'switch 3, move growth'], [g, g]],
		[/No Retreat/]);
});

test('a rampage ends with its confusion, or when it is stopped', () => {
	const g = 'move growth, move growth';
	const team = [mon('Dragapult', 'Clear Body', ['Outrage', 'Growth']), IDLE];
	same(team, [IDLE, mon('Snorlax', 'Thick Fat', ['Growth', 'Protect'])], [['move outrage, move growth', g], ['default', g], ['default', g], ['default', g]],
		[/confusion\|\[fatigue\]/], {seeds: 20});
	same(team, [mon('Snorlax', 'Thick Fat', ['Growth', 'Protect']), mon('Ampharos', 'Static', ['Growth', 'Protect'])],
		[['move outrage, move growth', g], ['default', 'move protect, move protect'], ['move growth, move growth', g]],
		[/\[from\] lockedmove/, /-activate\|p2.: \w+\|move: Protect/], {seeds: 40});
	same([mon('Slowbro', 'Own Tempo', ['Outrage', 'Growth']), IDLE], [IDLE, mon('Snorlax', 'Thick Fat', ['Growth', 'Protect'])],
		[['move outrage, move growth', g], ['default', g], ['default', g]], [/lockedmove/], {seeds: 20, at: ({side, input}) => side === 'p1' && input});
});

test('a Choice item got in a Trick locks nothing in until the next move, for its user and its target', () => {
	const g = 'move growth, move growth', locks = [];
	const at = ({side, input}) => { if (side === 'p1') locks.push(['p1', 'p2'].map(s => (input.sides[s].mons[0].volatiles.find(v => v.id === 'choicelock') || {move: ''}).move)); };
	same([mon('Gardevoir', 'Synchronize', ['Trick', 'Growth'], 'Choice Scarf'), IDLE],
		[mon('Kangaskhan', 'Scrappy', ['Growth', 'Protect'], 'Choice Band'), IDLE2],
		[[g, g], ['switch 3, move growth', g], ['switch 3, move growth', g], ['move trick 1, move growth', g], [g, g]],
		[/-item\|p1a: Gardevoir\|Choice Band\|\[from\] move: Trick/], {at});
	assert.deepEqual(locks.slice(-2), [['', 'growth'], ['growth', 'growth']]);
});

test('Destiny Bond lasts until its user moves again', () => {
	const g = 'move growth, move growth';
	same([mon('Mabosstiff', 'Intimidate', ['Destiny Bond', 'Growth']), IDLE], [mon('Kingambit', 'Pressure', ['Growth', 'Taunt']), IDLE2],
		[['move destinybond, move growth', g], ['move growth, move growth', g], ['move destinybond, move growth', g], ['move destinybond, move growth', g], [g, g]],
		[/-singlemove\|p1a: Mabosstiff\|Destiny Bond/]);
});

test('Smack Down brings a Pokemon in the air down', () => {
	const g = 'move growth, move growth';
	same([mon('Dragonite', 'Inner Focus', ['Fly', 'Growth'], '', {spe: 32}), IDLE], [mon('Tyranitar', 'Unnerve', ['Smack Down', 'Growth'], '', {}), IDLE2],
		[['move fly 1, move growth', 'move smackdown 1, move growth'], ['default', g]], [/-prepare\|p1a: Dragonite\|Fly/, /-start\|p1a: Dragonite\|Smack Down/],
		{seeds: 40});
});

test('Future Sight hits when it lands, and is the hit of the one that used it', () => {
	const g = 'move growth, move growth';
	const sees = [mon('Slowking', 'Own Tempo', ['Future Sight', 'Growth', 'Ally Switch']), IDLE];
	const foes = [mon('Snorlax', 'Thick Fat', ['Growth', 'Substitute']), mon('Kingambit', 'Pressure', ['Growth', 'Protect'])];
	const lands = /-end\|p2a: Snorlax\|move: Future Sight/;
	const r = same(sees, foes.slice().map(x => x), [['move futuresight 1, move growth', g], [g, g], [g, g], [g, g]], [lands]);
	assert.equal(r.g.battle.p2.pokemon.find(p => p.set.species === 'Snorlax').timesAttacked, 1);
	// its user gone when it lands; one that a Substitute takes; the user's own slot changed
	same(sees, foes, [['move futuresight 1, move growth', g], [g, g], ['switch 3, move growth', g], [g, g]], [lands]);
	same(sees, foes, [['move futuresight 1, move growth', g], [g, 'move substitute, move growth'], [g, g], [g, g]], [/Substitute/]);
	same(sees, foes, [['move futuresight 1, move growth', g], ['move allyswitch, move growth', g], [g, g], [g, g]], [lands, /\|swap\|/]);
});

test('one that Future Sight fells was hit by it, also when its user has left', () => {
	const g = 'move growth, move growth';
	const sees = [mon('Slowking', 'Own Tempo', ['Future Sight', 'Growth'], '', {spa: 32}), IDLE];
	const foes = [mon('Gengar', 'Cursed Body', ['Memento', 'Growth'], '', {}), mon('Kingambit', 'Pressure', ['Growth', 'Protect'])];
	const fells = /-end\|p2a: Gengar\|move: Future Sight(.|\n)*faint\|p2a: Gengar/;
	same(sees, foes, [['move futuresight 1, move growth', g], [g, g], [g, g], [null, 'switch 3, pass'], [g, g]], [fells], {seeds: 20});
	same(sees, foes, [['move futuresight 1, move growth', g], [g, g], ['switch 3, move growth', g]], [fells], {seeds: 20});
	// (the place its user has on the bench is known to its own player only: training's input gives it to the other one too)
	const r = play(sees, foes, [['move futuresight 1, move growth', g], [g, g], ['switch 4, move growth', g]]);
	assert.deepEqual(r.problems, ['turn 3, p2: .sides.p2.mons.0.attackedBy.0.slot: training has "p1d", the bot "p1c"']);
});

test('stats set to the top (Belly Drum, Anger Point) were raised this turn', () => {
	const g = 'move growth, move growth';
	same([mon('Azumarill', 'Huge Power', ['Belly Drum', 'Growth'], '', {hp: 32, spe: 32}), IDLE],
		[mon('Garchomp', 'Rough Skin', ['U-turn', 'Growth'], '', {}), IDLE2],
		[['move bellydrum, move growth', 'move uturn 2, move growth'], [null, 'switch 3, pass'], [g, g]], [/-setboost\|p1a: Azumarill\|atk\|6/]);
});

test('a move whose effect brings Intimidate still worked on its target', () => {
	const g = 'move growth, move growth';
	same([mon('Mr. Rime', 'Tangled Feet', ['Role Play', 'Growth']), IDLE], [mon('Arcanine', 'Intimidate', ['Growth', 'Substitute'], '', {spe: 32}), IDLE2],
		[['move roleplay 1, move growth', 'move substitute, move growth'], [g, g]], [/-ability\|p1a: Mr. Rime\|Intimidate/, /-immune\|p2a: Arcanine/]);
	same([mon('Smeargle', 'Own Tempo', ['Doodle', 'Growth']), IDLE], [mon('Arcanine', 'Flash Fire', ['Growth']), IDLE2],
		[['move doodle 1, move growth', g], [g, g]], [/move: Doodle/]);
});

test('Swagger at the top of Attack still confuses', () => {
	const g = 'move growth, move growth';
	same([mon('Azumarill', 'Huge Power', ['Belly Drum', 'Growth'], '', {hp: 32}), IDLE], [mon('Whimsicott', 'Chlorophyll', ['Swagger', 'Growth'], '', {}), IDLE2],
		[['move bellydrum, move growth', g], ['move growth, move growth', 'move swagger 1, move growth'], [g, g]],
		[/-boost\|p1a: Azumarill\|atk\|0/, /-start\|p1a: Azumarill\|confusion/], {seeds: 20});
});

test('Gravity brings down one that is flying, and its move ends', () => {
	const g = 'move growth, move growth';
	same([mon('Dragonite', 'Inner Focus', ['Fly', 'Growth'], '', {spe: 32}), IDLE], [mon('Garganacl', 'Sturdy', ['Gravity', 'Growth'], '', {}), IDLE2],
		[['move fly 1, move growth', 'move gravity, move growth'], [g, g]], [/-activate\|p1a: Dragonite\|move: Gravity/]);
});

test('Uproar goes on through its second turn', () => {
	const g = 'move growth, move growth';
	same([mon('Primarina', 'Torrent', ['Uproar', 'Growth'], '', {spe: 32}), IDLE], [mon('Golisopod', 'Tough Claws', ['Growth', 'U-turn'], '', {hp: 32}), IDLE2],
		[['move uproar, move growth', g], ['default', 'move uturn 2, move growth'], [null, 'switch 3, pass'], ['default', g]], [/Uproar\|.*\[from\] lockedmove/]);
});

test('Cud Chew counts from the berry to the end of the next turn', () => {
	const g = 'move growth, move growth';
	same([mon('Tauros-Paldea-Blaze', 'Cud Chew', ['Growth', 'Protect'], 'Sitrus Berry', {}), IDLE],
		[mon('Garchomp', 'Rough Skin', ['Super Fang', 'Growth'], '', {}), IDLE2],
		[[g, 'move superfang 1, move growth'], [g, g], [g, g]], [/-enditem\|p1a: Tauros\|Sitrus Berry/, /ability: Cud Chew/], {seeds: 40});
});

test('what the move of another shows on the way does not undo it: Synchronize, a berry against ice, a White Herb from Trick', () => {
	const g = 'move growth, move growth';
	same([mon('Umbreon', 'Synchronize', ['Covet', 'Growth'], '', {}), IDLE], [mon('Heatran', 'Flame Body', ['Growth', 'U-turn'], '', {hp: 32}), IDLE2],
		[['move covet 1, move growth', g], [g, g]], [/ability: Synchronize/, /-immune\|p2a: Heatran/], {seeds: 40});
	same([mon('Glalie', 'Inner Focus', ['Growth', 'Protect']), mon('Kecleon', 'Protean', ['Trick', 'Growth'], 'Aspear Berry', {hp: 32})],
		[mon('Glaceon', 'Ice Body', ['Ice Beam', 'Growth'], '', {spe: 32}), IDLE2],
		[['move growth, move trick -1', 'move icebeam 2, move growth'], [g, g]], [/-curestatus\|p1b: Kecleon\|frz/], {seeds: 150});
	same([mon('Hydreigon', 'Levitate', ['Growth', 'Overheat'], 'Charcoal', {spe: 32}), IDLE],
		[mon('Whimsicott', 'Chlorophyll', ['Switcheroo', 'Growth'], 'White Herb', {}), IDLE2],
		[['move overheat 2, move growth', 'move switcheroo 1, move growth'], [g, g]], [/-enditem\|p1a: Hydreigon\|White Herb/], {seeds: 20});
});

test('Beak Blast\'s heat is gone when its move is over, or its turn', () => {
	const g = 'move growth, move growth';
	same([mon('Toucannon', 'Keen Eye', ['Beak Blast', 'Growth'], '', {hp: 32}), IDLE], [mon('Bellibolt', 'Static', ['Growth', 'Thunder Wave'], '', {hp: 32}), IDLE2],
		[['move beakblast 1, move growth', g], [g, g], ['move beakblast 1, move growth', 'move thunderwave 1, move growth'], [g, g]], [/Beak Blast/]);
});

test('a status move that a Substitute stops on one side of a spread still works on the other', () => {
	const g = 'move growth, move growth';
	same([mon('Alcremie', 'Sweet Veil', ['Sweet Scent', 'Growth'], '', {}), IDLE], [mon('Pikachu', 'Static', ['Substitute', 'Growth'], '', {spe: 32}), IDLE2],
		[['move sweetscent, move growth', 'move substitute, move growth'], [g, g]], [/Sweet Scent\|.*\[still\]/, /-unboost\|p2b/]);
});

test('Protean can change the type again after the Mega Evolution', () => {
	const g = 'move growth, move growth';
	same([mon('Greninja', 'Protean', ['Growth', 'Surf'], 'Greninjite'), IDLE], [mon('Kingambit', 'Pressure', ['Growth']), IDLE2],
		[['move surf, move growth', g], ['move growth mega, move growth', g], [g, g]], [/ability: Protean/, /-mega\|p1a: Greninja/]);
});

test('a Metronome item does nothing for one that comes in under Magic Room', () => {
	const g = 'move growth, move growth';
	same([IDLE, mon('Umbreon', 'Inner Focus', ['Growth']), mon('Persian', 'Technician', ['Growth'], 'Metronome')],
		[mon('Klefki', 'Prankster', ['Magic Room', 'Growth']), mon('Sylveon', 'Pixilate', ['Growth'])],
		[[g, 'move magicroom, move growth'], ['switch 3, move growth', g], [g, g], [g, 'move magicroom, move growth'], [g, g]], [/Magic Room/, /p1a: Persian/]);
});

test('an item given while a resist berry works is held', () => {
	const g = 'move growth, move growth';
	same([mon('Passimian', 'Defiant', ['Growth'], 'Coba Berry'), mon('Florges', 'Symbiosis', ['Growth'], 'Damp Rock')],
		[mon('Corviknight', 'Pressure', ['Aerial Ace', 'Growth']), IDLE2], [[g, 'move aerialace 1, move growth'], [g, g]], [/ability: Symbiosis/, /\[weaken\]/]);
});

test('a Substitute broken by a hit takes it, whatever else the move shows', () => {
	const g = 'move growth, move growth';
	same([mon('Gourgeist', 'Pickup', ['Poltergeist', 'Growth'], '', {atk: 32}), IDLE],
		[mon('Gardevoir', 'Synchronize', ['Substitute', 'Growth'], 'Leftovers', {spe: 32}), IDLE2],
		[['move poltergeist 1, move growth', 'move substitute, move growth'], [g, g]],
		[/-activate\|p2a: Gardevoir\|move: Poltergeist/, /-end\|p2a: Gardevoir\|Substitute/], {seeds: 20});
});

test('one that falls to its own confusion has no result of a move', () => {
	const g = 'move growth, move growth';
	const memento = species => mon(species, 'Inner Focus', ['Memento', 'Growth']);
	// (nobody is left to take its place, so its entry is still an active one in the next turn)
	same([mon('Shedinja', 'Wonder Guard', ['Growth'], '', {atk: 32}), memento('Umbreon'), memento('Sylveon'), IDLE],
		[mon('Kingambit', 'Pressure', ['Growth', 'Confuse Ray']), IDLE2],
		[['move growth, move memento 1', g], ['pass, switch 3', null], ['move growth, move memento 1', g], ['pass, switch 4', null],
			[g, 'move confuseray 1, move growth'], [g, g], ['pass, move growth', g]],
		[/-damage\|p1a: Shedinja\|0 fnt\|\[from\] confusion(.|\n)*\|turn\|6/], {seeds: 100});
});

test('a status move aimed at one that has gone goes to the other opponent, and into its Substitute', () => {
	const g = 'move growth, move growth';
	same([mon('Sylveon', 'Pixilate', ['Thunder Wave', 'Growth']), mon('Garchomp', 'Rough Skin', ['Earth Power', 'Growth'], '', {spa: 32, spe: 32})],
		[mon('Magnezone', 'Magnet Pull', ['Growth', 'Memento']), mon('Hydreigon', 'Levitate', ['Substitute', 'Growth'], '', {hp: 32, spe: 32})],
		[['move thunderwave 1, move earthpower 1', 'move growth, move substitute'], [null, 'switch 3, pass'], [g, g]],
		[/faint\|p2a: Magnezone/, /-start\|p2b: Hydreigon\|Substitute/, /-fail\|p1a: Sylveon/], {seeds: 40});
});

test('a Pokemon held back by Attract is not the target of the move before', () => {
	const g = 'move growth, move growth';
	same([mon('Slowking', 'Own Tempo', ['Future Sight', 'Attract', 'Growth'], '', {spe: 32}, 'F'), IDLE],
		[mon('Incineroar', 'Blaze', ['Growth'], '', {hp: 32}, 'M'), IDLE2],
		[['move attract 1, move growth', g], ['move futuresight 1, move growth', g], [g, g], [g, g]], [/-activate\|p2a: Incineroar\|move: Attract/], {seeds: 20});
});

test('Chilly Reception is known from the start of the turn to the player that chose it only', () => {
	const g = 'move growth, move growth';
	const see = [];
	same([mon('Slowking', 'Own Tempo', ['Chilly Reception', 'Growth']), IDLE], [mon('Garchomp', 'Rough Skin', ['U-turn', 'Growth'], '', {spe: 32}), IDLE2],
		[['move chillyreception, move growth', 'move uturn 2, move growth'], [null, 'switch 3, pass'], ['switch 3, pass', null], [g, g]],
		[/-prepare\|p1a: Slowking\|Chilly Reception/], {at: ({input, side, turn}) => {
			if (turn === 1) see.push([side, input.sides.p1.mons[0].volatiles.some(v => v.id === 'chillyreception')]);
		}});
	assert.deepEqual(see, [['p1', false], ['p2', false], ['p2', false], ['p1', true]]);
});

// ------------------------------------------------------------------------------------------------ items
test('a flung berry is eaten by the one it hits; Ripen halves the next hit when it was a resist berry', () => {
	const g = 'move growth, move growth';
	const at = ({turn, input}) => { if (turn === 2) assert.deepEqual([input.sides.p2.mons[0].ateBerry, input.sides.p2.mons[0].berryWeaken], [true, true]); };
	same([mon('Kingambit', 'Pressure', ['Fling', 'Growth', 'Crunch'], 'Payapa Berry'), IDLE], [mon('Appletun', 'Ripen', ['Growth']), IDLE2],
		[['move fling 1, move growth', g], [g, g], ['move crunch 1, move growth', g], [g, g]], [/Payapa Berry\|\[from\] move: Fling/], {at});
	same([mon('Kingambit', 'Pressure', ['Fling', 'Growth'], 'Payapa Berry'), IDLE], [mon('Appletun', 'Ripen', ['Protect', 'Growth']), IDLE2],
		[['move fling 1, move growth', 'move protect, move growth'], [g, 'move growth, move growth']], [/move: Fling/]);
	same([mon('Appletun', 'Ripen', ['Bug Bite', 'Growth']), IDLE], [mon('Snorlax', 'Thick Fat', ['Growth', 'Teatime'], 'Coba Berry'), IDLE2],
		[['move bugbite 1, move growth', g], [g, g]], [/\[from\] stealeat/]);
	same([mon('Appletun', 'Ripen', ['Growth', 'Bug Bite'], 'Yache Berry'), IDLE], [mon('Snorlax', 'Thick Fat', ['Growth', 'Teatime', 'Body Slam']), IDLE2],
		[['move growth, move growth', 'move teatime, move growth'], [g, 'move bodyslam 1, move growth'], [g, g]], [/Teatime/, /Yache Berry\|\[eat\]/]);
});

test('an item picked up, grown again or recycled is no longer the last one used', () => {
	const g = 'move growth, move growth';
	same([mon('Gourgeist', 'Pickup', ['Growth']), IDLE], [mon('Kingambit', 'Pressure', ['Fling', 'Growth'], 'Leftovers'), IDLE2],
		[[g, 'move fling 1, move growth'], [g, g]], [/\[from\] ability: Pickup/]);
	same([mon('Dedenne', 'Plus', ['Stuff Cheeks', 'Recycle', 'Growth'], 'Sitrus Berry'), IDLE], [mon('Kingambit', 'Pressure', ['Growth']), IDLE2],
		[['move stuffcheeks, move growth', g], ['move recycle, move growth', g], [g, g]], [/\[from\] move: Recycle/]);
});

test('Trick takes the item before it gives one: Unburden stays ready', () => {
	const g = 'move growth, move growth';
	same([mon('Liepard', 'Unburden', ['Trick', 'Growth', 'Fling'], 'Coba Berry'), IDLE], [mon('Kingambit', 'Pressure', ['Growth'], 'Leftovers'), IDLE2],
		[['move trick 1, move growth', g], [g, g], ['move fling 1, move growth', g], [g, g]], [/-item\|p1a: Liepard\|Leftovers/]);
});

// ------------------------------------------------------------------------------------------------ species and abilities
test('Slow Start\'s count is what it was when its Pokemon left', () => {
	const g = 'move growth, move growth';
	same([mon('Regigigas', 'Slow Start', ['Growth', 'Protect']), IDLE], [mon('Kingambit', 'Pressure', ['Growth', 'Gastro Acid']), IDLE2],
		[[g, g], ['switch 3, move growth', g], [g, g], ['switch 3, move growth', g], [g, 'move gastroacid 1, move growth'], [g, g]], [/Slow Start/]);
});

test('a Pokemon the lines name by another form keeps the one on its sheet', () => {
	const g = 'move growth, move growth';
	same([mon('Greninja-Bond', 'Battle Bond', ['Growth', 'Protect'], '', {}, 'M'), IDLE], [IDLE, IDLE2], [[g, g], ['switch 3, move growth', g], [g, g]], [/Greninja/],
		{at: ({input}) => assert.equal(input.sides.p1.mons[0].speciesId, 'greninjabond')});
});

/** The cosmetic forms this format can use that the calculator's data does not list. */
function unlisted() {
	const dex = Dex.mod('champions');
	return dex.species.all().flatMap(s => [s, ...(s.cosmeticFormes || []).map(n => dex.species.get(n))])
		.filter(s => s.isCosmeticForme && !s.isNonstandard && s.tier !== 'Illegal' && !DEX_JSON.species[s.id]);
}

test('a cosmetic form the calculator does not list is read as the form it is listed under', () => {
	const g = 'move growth, move growth';
	const forms = unlisted();
	assert.ok(forms.length >= 14, `${forms.length} forms`);
	for (const sp of forms) {
		const base = Dex.mod('champions').species.get(sp.baseSpecies).id;
		same([mon(sp.name, sp.abilities[0], ['Growth', 'Protect']), IDLE], [mon('Ditto', 'Limber', ['Transform']), IDLE2],
			[[g, 'move transform 1, move growth'], ['switch 3, move growth', 'default']], [/-transform/], {at: ({input}) => {
				const m = input.sides.p1.mons[0];
				assert.deepEqual([m.sheetSpecies, m.speciesId, m.baseSpeciesId], [base, base, base], sp.name);
				for (const s of ['p1', 'p2']) for (const x of input.sides[s].mons) assert.ok(DEX_JSON.species[x.speciesId], x.speciesId);
			}});
	}
});

// ------------------------------------------------------------------------------------------------ narrowing
/** What the bot with p1's team observes for its narrowing in a scripted game: {log, seen: [turn, slot, slot]}. */
function observed(p1, p2, turns) {
	const H = require('../src/harness/bot_inputs');
	const calc = H.loadCalc(), encoder = H.loadEncoder(), factPath = H.factPath();
	const teams = {p1: Teams.pack([...p1, ...BENCH.p1]), p2: Teams.pack([...p2, ...BENCH.p2])};
	const g = new Game({gameId: 'v2-bot-narrow', seed: 7, teams});
	const bot = new BotPlayer({team: teams.p1, rules: 'open', calc, encoder, factPath});
	const seen = []; // the two slots of every observation made
	let fed = 0, request = null, watched = false;
	const see = () => {
		const lines = g.viewLines('p1', fed);
		fed += lines.length;
		bot.feed(lines);
		if (!g.waiting().includes('p1')) return;
		request = g.request('p1');
		bot.decide(request);
		if (bot.narrowing && !watched) {
			watched = true;
			const n = bot.narrowing.narrowing, {observeHit, observeOrder} = n;
			n.observeHit = o => { seen.push([g.battle.turn, o.request.attacker, o.request.target]); return observeHit.call(n, o); };
			n.observeOrder = o => { seen.push([g.battle.turn, o.order.hiddenSlot, o.order.mySlot]); return observeOrder.call(n, o); };
		}
	};
	see();
	for (const [a, b] of [['team 1234', 'team 1234'], ...turns]) {
		for (const [s, c] of [['p1', a], ['p2', b]]) {
			const r = g.choose(s, c);
			assert.ok(r.ok, `${s} ${c}: ${JSON.stringify(r)}`);
			if (s === 'p1') bot.chose(numbered(c, request), request);
		}
		see();
	}
	assert.equal(bot.narrowing.stats.errors, 0, bot.narrowing.stats.lastError);
	return {log: g.protocolLog(), seen};
}

test('no spread is ruled out by an action of or against a transformed Pokemon, on either side, open sheets too', () => {
	const attacker = mon('Kingambit', 'Defiant', ['Iron Head', 'Growth', 'Protect', 'Night Slash'], '', {atk: 32});
	const ditto = mon('Ditto', 'Imposter', ['Transform']);
	const turns = [['move growth, move growth', 'move ironhead 2, move growth'], ['move growth, move ironhead 1', 'move growth, move growth']];
	// an opponent that turns into the bot's Kingambit in the first turn (not a Ditto: that one has no spreads to rule out)
	const theirs = observed([IDLE, attacker], [mon('Incineroar', 'Blaze', ['Transform', 'Growth']), IDLE2],
		[['move growth, move ironhead 1', 'move transform 2, move growth'], ...turns]);
	const lines = theirs.log.slice(theirs.log.findIndex(l => l.startsWith('|-transform|p2a')));
	for (const line of [/^\|-transform\|p2a/, /^\|-damage\|p1b/, /^\|-damage\|p2a/]) assert.ok(lines.some(l => line.test(l)), String(line));
	// the bot's own Ditto, a copy of an opponent
	const own = observed([ditto, IDLE], [IDLE2, attacker], turns.map(([a, b]) => [b, a]));
	for (const line of [/^\|-transform\|p1a/, /^\|-damage\|p1a/, /^\|-damage\|p2b/]) assert.ok(own.log.some(l => line.test(l)), String(line));
	const copy = (r, slot, from) => r.seen.filter(x => x[0] >= from && x.includes(slot));
	assert.deepEqual([copy(theirs, 'p2a', 3), copy(own, 'p1a', 1)], [[], []]);
	// what was done before the copy, or by the others, is an observation still, and so are the same hits by one that is no copy
	assert.ok(theirs.seen.some(x => x.includes('p2a')) && own.seen.length > 0);
	const plain = observed([IDLE, attacker], [{...attacker, species: 'Incineroar', name: 'Incineroar'}, IDLE2], turns);
	assert.ok(plain.seen.some(x => x.includes('p2a')));
});

test('Ally Switch: the bot\'s chosen moves go with their Pokemon, so the order of moves is still seen', () => {
	const mine = [mon('Umbreon', 'Inner Focus', ['Ally Switch', 'Growth']), mon('Kingambit', 'Defiant', ['Iron Head', 'Growth'])];
	const {log, seen} = observed(mine, [mon('Incineroar', 'Blaze', ['Growth'], '', {spe: 32}), IDLE], [['move allyswitch, move ironhead 1', 'move growth, move growth']]);
	assert.ok(log.some(l => l.startsWith('|swap|p1a')));
	// the Incineroar's Growth, then the Kingambit's Iron Head, which is now in the other slot
	assert.ok(seen.some(x => x[1] === 'p2a' && x[2] === 'p1b') || seen.some(x => x[1] === 'p2a' && x[2] === 'p1a'), JSON.stringify(seen));
});

// ------------------------------------------------------------------------------------------------ think ahead's finds
test('Commander: the Dondozo is marked while its Tatsugiri is inside, and the Tatsugiri comes out when the Dondozo faints', () => {
	const inside = [], fish = [mon('Dondozo', 'Unaware', ['Growth', 'Protect', 'Rest', 'Surf'].map(m => (m === 'Growth' ? 'Curse' : m))),
		mon('Tatsugiri', 'Commander', ['Protect', 'Surf', 'Taunt', 'Rest'])];
	const at = ({side, input}) => { if (side === 'p1') inside.push(input.sides.p1.mons.slice(0, 2).map(m => [m.fainted, ...m.volatiles.map(v => v.id)])); };
	const hit = 'move closecombat 1, move closecombat 1';
	same(fish, [mon('Lucario', 'Inner Focus', ['Close Combat', 'Protect'], '', {atk: 32}), mon('Sneasler', 'Unburden', ['Close Combat', 'Protect'], '', {atk: 32})],
		[['move rest, pass', hit], ['default', hit], ['default', hit], ['default', null]],
		[/\|-activate\|p1b: Tatsugiri\|ability: Commander/, /\|faint\|p1a: Dondozo/], {at, seeds: 200});
	assert.ok(inside.some(([a, b]) => a.includes('commanded') && b.includes('commanding')), JSON.stringify(inside));
	assert.ok(inside.some(([a, b]) => a[0] === true && b.length === 1), JSON.stringify(inside));
	// the Dondozo's switch was chosen before its Tatsugiri went inside: both are free again
	const free = [], growth = 'move growth, move growth';
	same([IDLE, ...fish], [mon('Kingambit', 'Defiant', ['Growth']), IDLE2], [['switch 3, switch 4', growth], ['default', growth]], [/ability: Commander/],
		{at: ({side, input, turn}) => { if (side === 'p1' && turn === 2) free.push(...input.sides.p1.mons.slice(1, 3).map(m => m.volatiles.length)); }});
	assert.deepEqual(free, [0, 0]);
});

test('Perish Song: the fall after the end of the turn is known to a player who is asked nothing before the next turn', () => {
	const growth = 'move growth, move growth';
	same([mon('Politoed', 'Damp', ['Perish Song', 'Growth', 'Protect'].map(m => (m === 'Growth' ? 'Surf' : m))), IDLE], [mon('Kingambit', 'Defiant', ['Growth']), IDLE2],
		[['move perishsong, move growth', growth], ['switch 3, switch 4', growth], [growth, growth], [growth, growth], [null, 'switch 3, switch 4'], ['default', 'default']],
		[/perish0/, /\|upkeep\n(?:\|\n)?\|faint\|p2/]);
});
