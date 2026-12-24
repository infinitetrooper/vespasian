'use strict';
// V2, package W1: the lines that only the whole legal pool writes (docs/v2-plan.md). Every scenario is a scripted game
// played through the training path and the bot's path side by side (engine/src/harness/bot_inputs.js). At every decision
// of both players:
//   - the position encodes (the harness throws when the Rust encoder refuses one)
//   - Tracker (engine/src/tracker.js, through Observer4): types, ability, item, boosts and side conditions are the battle's
//   - History (engine/src/obs4/history.js): field timers, Protect streaks, last moves and locks are the battle's, and known
//   - ProtocolState (engine/src/bot/protocol_state.js): the calculator's input is the one the training path reads

const test = require('node:test');
const assert = require('node:assert/strict');
const H = require('../src/harness/bot_inputs');
const {Tracker} = require('../src/tracker');

const id = s => String(s || '').toLowerCase().replace(/[^a-z0-9]+/g, '');
const mon = (species, ability, moves, item = '', nature = 'Serious') => ({name: species, species, ability, item, moves, nature,
	gender: 'N', level: 50, evs: {hp: 32, atk: 0, def: 0, spa: 0, spd: 0, spe: 0}, ivs: {hp: 31, atk: 31, def: 31, spa: 31, spd: 31, spe: 31}});
// Pokemon that only fill a place
const BENCH = {p1: [mon('Snorlax', 'Thick Fat', ['Protect', 'Amnesia', 'Body Slam', 'Curse']),
	mon('Milotic', 'Marvel Scale', ['Protect', 'Recover', 'Surf', 'Ice Beam'])],
p2: [mon('Hippowdon', 'Sand Force', ['Protect', 'Slack Off', 'Earthquake', 'Yawn']),
	mon('Vaporeon', 'Water Absorb', ['Protect', 'Acid Armor', 'Surf', 'Wish'])]};

function truth({side, training, g}) {
	const o = training.obs4;
	if (!o || o.preview) return;
	const b = g.battle, at = `turn ${b.turn}, ${side}'s view: `;
	for (const [rel, s] of [['own', side], ['opp', side === 'p1' ? 'p2' : 'p1']]) {
		const real = b[s];
		assert.deepEqual(Object.keys(o.field.conditions[rel]).sort(), Object.keys(real.sideConditions)
			.filter(c => !['wideguard', 'quickguard'].includes(c)).sort(), `${at}${rel} conditions`);
		const timers = o.history.field;
		for (const c of ['reflect', 'lightscreen', 'auroraveil', 'tailwind']) {
			const got = c === 'tailwind' ? timers.tailwind[rel] : timers.screens[rel][c];
			const want = real.sideConditions[c];
			assert.equal(got.turnsLeft, want ? want.duration : 0, `${at}${rel} ${c}`);
			assert.notEqual(got.known, false, `${at}${rel} ${c} known`);
		}
		for (const p of real.pokemon) {
			const m = o[rel].find(x => id(x.key) === id(p.baseSpecies.baseSpecies));
			const who = `${at}${rel} ${p.name}`;
			assert.equal(!!m.fainted, p.fainted, who);
			if (p.fainted) continue;
			assert.equal(id(m.ability), p.ability, `${who} ability`);
			assert.equal(id(m.item), p.item, `${who} item`);
			if (!p.isActive) continue;
			assert.deepEqual(m.types, p.getTypes(true), `${who} types`);
			for (const [k, v] of Object.entries(p.boosts)) assert.equal(m.boosts[k] || 0, v, `${who} ${k}`);
			if (rel === 'opp') assert.equal(id(m.species), id(p.species.name), `${who} form`);
			const h = o.history.mons[`${rel}:${id(m.key)}`];
			const stall = p.volatiles.stall;
			assert.equal(h.protectStreak, stall ? Math.round(Math.log(stall.counter) / Math.log(3)) : 0, `${who} streak`);
			assert.equal(h.lastMove, p.lastMove ? p.lastMove.id : '', `${who} last move`);
			assert.equal(h.firstTurn, p.activeMoveActions === 0, `${who} first turn`);
			const rage = p.volatiles.lockedmove;
			assert.equal(h.locks.rampage ? h.locks.rampage.move : null, rage ? rage.move : null, `${who} rampage`);
			const lock = p.volatiles.choicelock && p.getItem().isChoice ? p.volatiles.choicelock.move : null;
			assert.equal(h.locks.choice ? h.locks.choice.move : null, lock, `${who} choice lock`);
		}
	}
	const w = o.history.field.weather, t = o.history.field.terrain;
	assert.deepEqual([w.id, w.turnsLeft || 0, w.known], [b.field.weather, b.field.weatherState.duration || 0, true], `${at}weather`);
	assert.deepEqual([t.id, t.turnsLeft || 0, t.known], [b.field.terrain, b.field.terrainState.duration || 0, true], `${at}terrain`);
	assert.deepEqual([...o.field.pseudo].sort(), Object.keys(b.field.pseudoWeather).sort(), `${at}field`);
}

/** Plays the turns ([p1's choice, p2's], a null where the script stops before the choice), checks every decision and that each of
 * `shows` was written. -> {log, last: {p1, p2} (each side's last observation)} */
function play(p1, p2, turns, shows, seed = 7) {
	const teams = {p1: [...p1, ...BENCH.p1], p2: [...p2, ...BENCH.p2]};
	const choices = [['team 1234', 'team 1234'], ...turns]
		.flatMap(([a, b]) => [a && {side: 'p1', choice: a}, b && {side: 'p2', choice: b}]).filter(Boolean);
	const last = {};
	let game;
	const r = H.compareEngineGames({logged: {seed: `sodium,${seed.toString(16).padStart(32, '0')}`, teams, choices},
		onPosition: pos => {
			game = pos.g;
			truth(pos);
			last[pos.side] = pos.training.obs4 || last[pos.side];
		}});
	const log = game.protocolLog();
	assert.equal(r.replayErrors || 0, 0, `a choice of the script was refused\n${log.join('\n')}`);
	for (const re of shows) assert.ok(log.some(l => re.test(l)), `${re} was never shown\n${log.join('\n')}`);
	assert.deepEqual(r.otherDifferences, [], 'the bot reads another calculator input than training');
	assert.ok(r.positions > 2);
	return {log, last};
}
const active = (o, rel, position) => o[rel].find(m => m.position === position && !m.fainted);

test('Reflect Type: the user takes the types the target has now, for both players and the bot', () => {
	const p1 = [mon('Latias', 'Levitate', ['Reflect Type', 'Protect', 'Recover', 'Surf']),
		mon('Gourgeist', 'Frisk', ['Trick-or-Treat', 'Protect', 'Synthesis', 'Hex'])];
	const p2 = [mon('Rillaboom', 'Overgrow', ['Protect', 'Growth', 'Drum Beating', 'Taunt']),
		mon('Corviknight', 'Pressure', ['Roost', 'Protect', 'Body Press', 'Taunt'])];
	const {last} = play(p1, p2, [['move reflecttype 1, move synthesis', 'move growth, move protect'], ['move recover, move synthesis', null]],
		[/^\|-start\|p1a: Latias\|typechange\|\[from\] move: Reflect Type\|\[of\] p2a: Rillaboom$/]);
	assert.deepEqual(active(last.p1, 'own', 0).types, ['Grass']);
	assert.deepEqual(active(last.p1, 'own', 0).types, active(last.p1, 'opp', 0).types);
	assert.deepEqual(active(last.p2, 'opp', 0).types, ['Grass']);
	// types that were themselves changed, an added type, and a Flying type that Roost has taken for the turn
	play(p1, p2, [
		['move reflecttype 1, move trickortreat 2', 'move growth, move roost'],
		['move reflecttype 2, move synthesis', 'move growth, move protect'],
		['move recover, move synthesis', 'move growth, move roost'],
		['move reflecttype 2, move synthesis', 'move growth, move roost'],
		['switch 3, move synthesis', 'move growth, move roost'],
		['switch 3, move synthesis', 'move growth, move roost'],
	], [/typechange\|\[from\] move: Reflect Type\|\[of\] p2b: Corviknight/, /typeadd\|Ghost/]);
});

test('Reflect and Light Screen of a Pokemon whose slot has already acted keep their known count (Ally Switch)', () => {
	// The cause of "history: own_reflect_turns_left has no known/unknown marker but is unknown": the slot of the setter had
	// acted, since the partner that acted from it had changed places with it.
	const p1 = [mon('Alakazam', 'Inner Focus', ['Ally Switch', 'Protect', 'Recover', 'Psychic']),
		mon('Slowbro', 'Oblivious', ['Reflect', 'Light Screen', 'Slack Off', 'Protect'], 'Light Clay')];
	const p2 = [mon('Rillaboom', 'Overgrow', ['Protect', 'Growth', 'Drum Beating', 'Taunt']),
		mon('Corviknight', 'Pressure', ['Roost', 'Protect', 'Iron Defense', 'Taunt'])];
	const {last} = play(p1, p2, [
		['move allyswitch, move reflect', 'move growth, move irondefense'],
		['move slackoff, move recover', 'move growth, move irondefense'],
		['move slackoff, move recover', 'move growth, move irondefense'],
		['move lightscreen, move allyswitch', 'move growth, move irondefense'],
	], [/^\|swap\|p1a: Alakazam/, /^\|-sidestart\|p1: P1\|Reflect/, /^\|-sidestart\|p1: P1\|move: Light Screen/]);
	assert.deepEqual(last.p1.history.field.screens.own.reflect.known, true);
	assert.equal(last.p1.history.field.screens.own.lightscreen.turnsLeft, 7); // Light Clay is the setter's, not the partner's
});

test('weather a Pokemon sets again because of Instruct is its own', () => {
	play([mon('Greninja', 'Torrent', ['Rain Dance', 'Protect', 'Surf', 'Spikes'], 'Damp Rock'),
		mon('Oranguru', 'Inner Focus', ['Instruct', 'Protect', 'Psychic', 'Calm Mind'])],
	[mon('Ninetales', 'Flash Fire', ['Sunny Day', 'Protect', 'Nasty Plot', 'Flamethrower']),
		mon('Corviknight', 'Pressure', ['Roost', 'Protect', 'Iron Defense', 'Taunt'])],
	[['move raindance, move instruct -1', 'move sunnyday, move irondefense'], ['move spikes, move calmmind', 'move protect, move protect']],
	[/move: Instruct/, /^\|-weather\|SunnyDay/, /^\|-weather\|RainDance/]);
});

test('Psych Up copies to its user; Worry Seed, Trace and Skill Swap end when the Pokemon leaves', () => {
	play([mon('Gardevoir', 'Trace', ['Psych Up', 'Protect', 'Calm Mind', 'Skill Swap']),
		mon('Venusaur', 'Chlorophyll', ['Worry Seed', 'Protect', 'Synthesis', 'Growth'])],
	[mon('Kingambit', 'Defiant', ['Swords Dance', 'Protect', 'Iron Defense', 'Taunt']),
		mon('Corviknight', 'Pressure', ['Roost', 'Protect', 'Iron Defense', 'Taunt'])], [
		['move calmmind, move worryseed 1', 'move swordsdance, move irondefense'],
		['move psychup 1, move synthesis', 'move swordsdance, move irondefense'],
		['move skillswap 2, move synthesis', 'move swordsdance, move irondefense'],
		['switch 3, move synthesis', 'switch 3, move irondefense'],
		['switch 3, move synthesis', 'switch 3, switch 4'],
		['move protect, move synthesis', 'move swordsdance, move protect'],
	], [/^\|-copyboost\|p1a: Gardevoir\|p2a: Kingambit/, /ability: Trace/, /move: Worry Seed/, /^\|-activate\|p1a: Gardevoir\|Skill Swap\|/]);
});

test('abilities taken by contact: Mummy and Wandering Spirit', () => {
	play([mon('Machamp', 'Guts', ['Brick Break', 'Protect', 'Bulk Up', 'Knock Off']),
		mon('Tauros', 'Intimidate', ['Body Slam', 'Protect', 'Bulk Up', 'Bite'])],
	[mon('Cofagrigus', 'Mummy', ['Protect', 'Calm Mind', 'Iron Defense', 'Hex']),
		mon('Runerigus', 'Wandering Spirit', ['Protect', 'Calm Mind', 'Iron Defense', 'Hex'])], [
		['move knockoff 1, move bite 2', 'move irondefense, move irondefense'],
		['move bulkup, move bulkup', 'move irondefense, move irondefense'],
		['switch 3, switch 4', 'switch 3, switch 4'],
		['switch 3, switch 4', 'switch 3, switch 4'],
	], [/ability: Mummy/, /Wandering Spirit/]);
});

test('items that change hands without a line for the one that loses them', () => {
	const p2 = [mon('Kingambit', 'Defiant', ['Swords Dance', 'Protect', 'Iron Defense', 'Taunt'], 'Leftovers'),
		mon('Weavile', 'Pickpocket', ['Protect', 'Swords Dance', 'Taunt', 'Ice Shard'])];
	play([mon('Delphox', 'Magician', ['Flamethrower', 'Protect', 'Calm Mind', 'Psychic']),
		mon('Kangaskhan', 'Scrappy', ['Covet', 'Protect', 'Bulk Up', 'Fake Out'], '')],
	p2, [['move flamethrower 1, move covet 1', 'move swordsdance, move swordsdance'],
		['move calmmind, move protect', 'move irondefense, move swordsdance'],
		['move calmmind, move covet 2', 'move irondefense, move swordsdance']],
	[/^\|-item\|p1a: Delphox\|Leftovers\|\[from\] ability: Magician/]);
	play([mon('Kangaskhan', 'Scrappy', ['Covet', 'Protect', 'Bulk Up', 'Fake Out'], ''),
		mon('Tauros', 'Intimidate', ['Body Slam', 'Protect', 'Bulk Up', 'Bite'], 'Sitrus Berry')],
	p2, [['move covet 1, move bodyslam 2', 'move swordsdance, move swordsdance']],
	[/\[from\] move: Covet/, /\[from\] ability: Pickpocket/]);
});

test('Symbiosis gives the item on; Cud Chew eats a berry that is not held', () => {
	play([mon('Oranguru', 'Symbiosis', ['Protect', 'Calm Mind', 'Psychic', 'Foul Play'], 'Leftovers'),
		mon('Tauros', 'Intimidate', ['Body Slam', 'Protect', 'Bulk Up', 'Fling'], 'Sitrus Berry')],
	[mon('Farigiraf', 'Cud Chew', ['Protect', 'Calm Mind', 'Psychic', 'Foul Play'], 'Lum Berry'),
		mon('Ninetales', 'Flash Fire', ['Will-O-Wisp', 'Protect', 'Nasty Plot', 'Flamethrower'])],
	[['move calmmind, move fling 2', 'move calmmind, move willowisp -1'], ['move calmmind, move bulkup', 'move calmmind, move nastyplot'],
		['move calmmind, move bulkup', 'move calmmind, move nastyplot']], [/ability: Symbiosis/, /ability: Cud Chew/]);
});

test('Court Change moves screens, Tailwind and hazards with their turns', () => {
	play([mon('Cinderace', 'Blaze', ['Court Change', 'Protect', 'Bulk Up', 'Flamethrower']),
		mon('Slowbro', 'Oblivious', ['Reflect', 'Light Screen', 'Slack Off', 'Stealth Rock'], 'Light Clay')],
	[mon('Corviknight', 'Pressure', ['Tailwind', 'Protect', 'Iron Defense', 'Taunt']),
		mon('Kingambit', 'Defiant', ['Swords Dance', 'Protect', 'Iron Defense', 'Taunt'])], [
		['move bulkup, move reflect', 'move tailwind, move swordsdance'],
		['move bulkup, move stealthrock', 'move irondefense, move swordsdance'],
		['move courtchange, move slackoff', 'move irondefense, move swordsdance'],
		['move bulkup, move slackoff', 'move irondefense, move swordsdance'],
	], [/^\|-swapsideconditions/]);
});

test('types and forms that follow the field: Mimicry and Forecast', () => {
	const p1 = [mon('Rillaboom', 'Overgrow', ['Grassy Terrain', 'Protect', 'Growth', 'Taunt']),
		mon('Politoed', 'Water Absorb', ['Rain Dance', 'Protect', 'Surf', 'Haze'])];
	const p2 = [mon('Stunfisk-Galar', 'Mimicry', ['Protect', 'Iron Defense', 'Curse', 'Yawn']),
		mon('Castform', 'Forecast', ['Protect', 'Amnesia', 'Weather Ball', 'Flamethrower'])];
	const quiet = ['move growth, move haze', 'move irondefense, move amnesia'];
	const {last} = play(p1, p2, [['move grassyterrain, move raindance', quiet[1]], quiet, quiet, quiet, quiet, quiet],
		[/typechange\|Grass\|\[from\] ability: Mimicry/, /^\|-end\|p2a: Stunfisk\|typechange/, /^\|-formechange\|p2b: Castform\|Castform-Rainy/]);
	assert.deepEqual(active(last.p1, 'opp', 0).types, ['Ground', 'Steel']);
});

test('moves out of turn: Round, and Quick Guard called by Copycat; Feint ends a Protect streak', () => {
	const p2 = [mon('Corviknight', 'Pressure', ['Protect', 'Iron Defense', 'Roost', 'Taunt']),
		mon('Kingambit', 'Defiant', ['Swords Dance', 'Protect', 'Iron Defense', 'Taunt'])];
	play([mon('Kangaskhan', 'Scrappy', ['Round', 'Protect', 'Bulk Up', 'Feint']),
		mon('Slowbro', 'Oblivious', ['Round', 'Copycat', 'Slack Off', 'Protect'])], p2, [
		['move round 1, move round 1', 'move irondefense, move swordsdance'],
		['move feint 1, move slackoff', 'move protect, move swordsdance'],
		['move bulkup, move slackoff', 'move protect, move swordsdance'],
	], [/\|Round\|.*\[from\] move: Round/, /^\|-activate\|p2a: Corviknight\|move: Feint/]);
	play([mon('Lucario', 'Inner Focus', ['Quick Guard', 'Protect', 'Bulk Up', 'Feint']),
		mon('Alakazam', 'Inner Focus', ['Round', 'Copycat', 'Recover', 'Protect'])], p2, [
		['move quickguard, move copycat', 'move irondefense, move swordsdance'],
		['move bulkup, move copycat', 'move irondefense, move swordsdance'],
	], [/\|Quick Guard\|.*\[from\] move: Copycat/]);
});

test('items that do nothing: Magic Room and Klutz set no choice lock and stretch no timer', () => {
	play([mon('Slowbro', 'Oblivious', ['Magic Room', 'Protect', 'Slack Off', 'Reflect'], 'Light Clay'),
		mon('Tauros', 'Intimidate', ['Bulk Up', 'Protect', 'Body Slam', 'Bite'], 'Choice Scarf')],
	[mon('Lopunny', 'Klutz', ['Light Screen', 'Protect', 'Bulk Up', 'Taunt'], 'Light Clay'),
		mon('Kingambit', 'Defiant', ['Swords Dance', 'Protect', 'Iron Defense', 'Taunt'])], [
		['move magicroom, move protect', 'move lightscreen, move swordsdance'],
		['move reflect, move bulkup', 'move bulkup, move swordsdance'],
		['move slackoff, move protect', 'move bulkup, move swordsdance'],
	], [/Magic Room/, /p1: P1\|Reflect/, /p2: P2\|move: Light Screen/]);
});

test('what the bot must keep though only one line names it: Minimize, Lock-On, a trap that ends, Telepathy, Rest', () => {
	play([mon('Clefable', 'Magic Guard', ['Minimize', 'Protect', 'Moonlight', 'Rest']),
		mon('Regice', 'Ice Body', ['Lock-On', 'Protect', 'Iron Defense', 'Discharge'])],
	[mon('Volcarona', 'Swarm', ['Infestation', 'Protect', 'Quiver Dance', 'Flamethrower']),
		mon('Kingambit', 'Defiant', ['Swords Dance', 'Protect', 'Iron Defense', 'Taunt'])], [
		['move minimize, move lockon 2', 'move infestation 2, move swordsdance'],
		['move moonlight, move irondefense', 'move quiverdance, move swordsdance'],
		['move moonlight, move irondefense', 'switch 3, move swordsdance'],
		['move moonlight, move irondefense', 'move yawn 1, move swordsdance'],
	], [/move: Lock-On/, /\[partiallytrapped\]/, /\|Minimize\|/]);
	play([mon('Noivern', 'Telepathy', ['Future Sight', 'Protect', 'Roost', 'Taunt']),
		mon('Regice', 'Ice Body', ['Discharge', 'Protect', 'Iron Defense', 'Rest'])],
	[mon('Torkoal', 'Shell Armor', ['Protect', 'Iron Defense', 'Rest', 'Yawn']),
		mon('Garchomp', 'Rough Skin', ['Rest', 'Protect', 'Swords Dance', 'Taunt'])], [
		['move futuresight 1, move discharge', 'move rest, move rest'],
		['move roost, move irondefense', 'move protect, move swordsdance'],
	], [/ability: Telepathy/, /move: Future Sight/, /^\|-fail\|p2b: Garchomp\|heal/]);
});

test('a rampage that is taken in does not lock; Power Swap and a second Substitute for the bot', () => {
	play([mon('Infernape', 'Blaze', ['Raging Fury', 'Protect', 'Bulk Up', 'Taunt']),
		mon('Roserade', 'Natural Cure', ['Petal Dance', 'Protect', 'Synthesis', 'Growth'])],
	[mon('Flareon', 'Flash Fire', ['Protect', 'Curse', 'Yawn', 'Substitute']),
		mon('Azumarill', 'Sap Sipper', ['Protect', 'Bulk Up', 'Power Swap', 'Substitute'])], [
		['move protect, move growth', 'move protect, move protect'],
		['move ragingfury, move petaldance', 'move curse, move bulkup'],
		['move bulkup, move synthesis', 'move substitute, move powerswap 1'],
		['move protect, move protect', 'move substitute, move powerswap 2'],
		['move bulkup, move synthesis', 'move curse, move bulkup'],
	], [/\|ability: Flash Fire/, /\|Sap Sipper\|boost/, /^\|-swapboost\|p2b/, /^\|-fail\|p2a: Flareon\|move: Substitute$/], 9);
});

test('Skill Swap between two opponents: read with open sheets, not given away with closed ones', () => {
	const lines = ['|switch|p2a: A|Gardevoir, L50|100/100', '|switch|p2b: B|Machamp, L50|100/100'];
	const swap = '|-activate|p2a: A|Skill Swap|||[of] p2b: B';
	const teams = [mon('Gardevoir', 'Synchronize', ['Skill Swap']), mon('Machamp', 'Guts', ['Bulk Up'])];
	const {Teams} = require('pokemon-showdown');
	const at = (open, side) => {
		const t = new Tracker(side, {open});
		const packed = Teams.pack(teams.map((m, i) => ({...m, name: 'AB'[i]})));
		t.updateLines([`|showteam|p2|${packed}`, ...lines, swap]);
		return t.sides.p2.active.map(m => m.ability);
	};
	assert.deepEqual(at(true, 'p1'), ['Guts', 'Synchronize']);
	assert.deepEqual(at(false, 'p1'), ['Synchronize', 'Guts']);
	assert.deepEqual(at(false, 'p2'), ['Guts', 'Synchronize']); // its own side
});
