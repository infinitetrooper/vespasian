'use strict';
// V2, package W1b: what the observation and the calculator's input say of a few rare mechanics (docs/verification/v2/w1b.md).
// Every scenario is a scripted game; at each decision both players' observations (engine/src/obs4) are compared with
// Showdown's own state:
//   - two opponents that Skill Swap: read with open sheets, nothing given away with closed ones
//   - the layers of Spikes and Toxic Spikes, also after Court Change
//   - an own Pokemon in another form (Aegislash, Morpeko, Castform): its species, base stats and stats
// and the calculator's input (engine/src/calc/state.js): the stats of an own Pokemon that come from an opponent's hidden
// ones (Transform, Power Split, Guard Split, Speed Swap) are not known to the player, so they are null.

const test = require('node:test');
const assert = require('node:assert/strict');
const {Teams} = require('pokemon-showdown');
const {Game} = require('../src/game');
const {Observer4} = require('../src/obs4');
const {readState, schemaProblems} = require('../src/calc/state');

const id = s => String(s || '').toLowerCase().replace(/[^a-z0-9]+/g, '');
const mon = (species, ability, moves, item = '', evs = {hp: 32}, nature = 'Serious') => ({name: species, species, ability, item, moves,
	nature, gender: 'N', level: 50, evs: {hp: 0, atk: 0, def: 0, spa: 0, spd: 0, spe: 0, ...evs},
	ivs: {hp: 31, atk: 31, def: 31, spa: 31, spd: 31, spe: 31}});
const BENCH = {p1: [mon('Snorlax', 'Thick Fat', ['Protect', 'Amnesia', 'Body Slam', 'Curse']),
	mon('Milotic', 'Marvel Scale', ['Protect', 'Recover', 'Surf', 'Ice Beam'])],
p2: [mon('Hippowdon', 'Sand Force', ['Protect', 'Slack Off', 'Earthquake', 'Yawn']),
	mon('Vaporeon', 'Water Absorb', ['Protect', 'Acid Armor', 'Surf', 'Wish'])]};
const STATS5 = ['atk', 'def', 'spa', 'spd', 'spe'];

/** Plays a script ([p1's choice, p2's] a turn, null: no choice) and calls `at` at every decision after team preview. */
function play(p1, p2, turns, at = () => {}, {rules = 'open', seed = 7, start = () => {}} = {}) {
	const g = new Game({gameId: 'v2-obs4', seed, teams: {p1: Teams.pack([...p1, ...BENCH.p1]), p2: Teams.pack([...p2, ...BENCH.p2])}});
	start(g);
	const ob = {}, from = {p1: 0, p2: 0}, obs = {};
	for (const s of ['p1', 'p2']) ob[s] = new Observer4(s, {rules});
	const see = () => {
		for (const s of g.waiting()) {
			const lines = g.viewLines(s, from[s]);
			from[s] += lines.length;
			obs[s] = ob[s].update(lines).observe(g.request(s));
			if (!obs[s].preview) at({g, side: s, foe: s === 'p1' ? 'p2' : 'p1', obs: obs[s], request: g.request(s)});
		}
	};
	see();
	for (const [a, b] of [['team 1234', 'team 1234'], ...turns]) {
		for (const [s, c] of [['p1', a], ['p2', b]]) {
			if (c === null) continue;
			const r = g.choose(s, c);
			assert.ok(r.ok, `${s} ${c} was refused: ${JSON.stringify(r)}\n${g.protocolLog().slice(-15).join("\n")}`);
		}
		see();
	}
	return {g, obs, log: g.protocolLog()};
}
const shows = (log, ...res) => { for (const re of res) assert.ok(log.some(l => re.test(l)), `${re} was never shown\n${log.join('\n')}`); };
const entry = (obs, rel, name) => obs[rel].find(m => m.name === name);
const shown = (obs, name) => obs.revealed[obs.opp.findIndex(m => m.name === name)];

// ---------------------------------------------------------------------------------------------------- Skill Swap
const SWAP = second => [[mon('Rillaboom', 'Overgrow', ['Growth', 'Protect', 'Taunt', 'Drum Beating']),
	mon('Corviknight', 'Pressure', ['Iron Defense', 'Protect', 'Roost', 'Taunt'])],
[mon('Gardevoir', 'Synchronize', ['Skill Swap', 'Protect', 'Calm Mind', 'Psychic']),
	mon('Machamp', second, ['Bulk Up', 'Protect', 'Knock Off', 'Rest'])],
[['move growth, move irondefense', 'move skillswap -2, move bulkup'], ['move growth, move irondefense', 'move calmmind, move bulkup'],
	['move growth, move irondefense', 'switch 3, move bulkup']]];

test('two opponents that Skill Swap have the right abilities with open sheets', () => {
	let swapped = 0;
	const {log} = play(...SWAP('Guts'), ({g, foe, obs}) => {
		for (const p of g.battle[foe].pokemon) assert.equal(entry(obs, 'opp', p.set.species).ability, p.ability, `turn ${g.battle.turn} ${p.name}`);
		if (g.battle.p2.active[0].ability === 'guts') swapped++;
	});
	shows(log, /^\|-activate\|p2a: Gardevoir\|Skill Swap\|\|\|\[of\] p2b: Machamp/);
	assert.ok(swapped > 0);
});

test('with closed sheets the same Skill Swap gives nothing away', () => {
	const seen = ability => {
		const out = [];
		play(...SWAP(ability), ({side, obs}) => { if (side === 'p1') out.push(JSON.stringify(obs)); }, {rules: 'closed'});
		return out;
	};
	const [a, b] = [seen('Guts'), seen('Steadfast')];
	assert.deepEqual(a, b, 'the observation depends on an ability never shown');
	assert.ok(a.length > 2);
	for (const text of a) for (const m of JSON.parse(text).opp) assert.equal(m.ability, null);
});

// ---------------------------------------------------------------------------------------------------- hazards
test('Spikes and Toxic Spikes keep their layers through Court Change, both ways', () => {
	const max = {spikes: 0, toxicspikes: 0};
	const {log} = play([mon('Cinderace', 'Blaze', ['Court Change', 'Protect', 'Bulk Up', 'Flamethrower']),
		mon('Greninja', 'Torrent', ['Spikes', 'Protect', 'Toxic Spikes', 'Rain Dance'])],
	[mon('Forretress', 'Sturdy', ['Spikes', 'Toxic Spikes', 'Protect', 'Iron Defense']),
		mon('Kingambit', 'Defiant', ['Swords Dance', 'Protect', 'Iron Defense', 'Taunt'])], [
		['move bulkup, move spikes', 'move spikes, move irondefense'],
		['move bulkup, move raindance', 'move spikes, move irondefense'],
		['move bulkup, move raindance', 'move spikes, move irondefense'],
		['move bulkup, move raindance', 'move toxicspikes, move irondefense'],
		['move bulkup, move raindance', 'move toxicspikes, move irondefense'],
		['move courtchange, move raindance', 'move irondefense, move irondefense'],
		['move bulkup, move spikes', 'move spikes, move irondefense'],
		['move courtchange, move toxicspikes', 'move irondefense, move irondefense'],
		['move courtchange, move raindance', 'move irondefense, move irondefense'],
		['move bulkup, move raindance', 'move irondefense, move irondefense'],
	], ({g, side, foe, obs}) => {
		for (const [rel, s] of [['own', side], ['opp', foe]]) for (const c of ['spikes', 'toxicspikes']) {
			const real = g.battle[s].sideConditions[c];
			assert.equal(obs.field.conditions[rel][c] || 0, real ? real.layers : 0, `turn ${g.battle.turn}, ${side}'s view, ${rel} ${c}`);
			if (real) max[c] = Math.max(max[c], real.layers);
		}
	});
	shows(log, /^\|-swapsideconditions/);
	assert.deepEqual(max, {spikes: 3, toxicspikes: 2});
});

// ---------------------------------------------------------------------------------------------------- own forms
/** The observation of the player's own Pokemon against the battle: species, base stats, stats (the request's). */
function forms(seen) {
	return ({g, side, foe, obs}) => {
		for (const [rel, s] of [['own', side], ['opp', foe]]) for (const p of g.battle[s].pokemon) {
			const m = entry(obs, rel, p.set.species), at = `turn ${g.battle.turn}, ${side}'s view, ${rel} ${p.name}`;
			assert.equal(m.species, p.species.id, `${at}: form`);
			assert.deepEqual(m.baseStats, p.species.baseStats, `${at}: base stats`);
			if (!p.fainted) assert.deepEqual(m.types, p.getTypes(true), `${at}: types`);
			if (rel === 'own') assert.deepEqual(m.stats, p.baseStoredStats && Object.fromEntries(STATS5.map(x => [x, p.baseStoredStats[x]])), `${at}: stats`);
			if (rel === 'own' && p.isActive) seen.add(p.species.id);
		}
	};
}

test('an own Pokemon that changes form has that form\'s species and stats until it changes back or leaves', () => {
	const seen = new Set();
	play([mon('Aegislash', 'Stance Change', ['Shadow Sneak', 'King\'s Shield', 'Swords Dance', 'Iron Head']),
		mon('Morpeko', 'Hunger Switch', ['Aura Wheel', 'Protect', 'Bulk Up', 'Taunt'])],
	[mon('Snorlax', 'Thick Fat', ['Protect', 'Amnesia', 'Curse', 'Rest']), mon('Milotic', 'Marvel Scale', ['Protect', 'Recover', 'Surf', 'Ice Beam'])], [
		['move shadowsneak 2, move bulkup', 'move curse, move recover'],
		['move swordsdance, move bulkup', 'move curse, move recover'],
		['move kingsshield, move bulkup', 'move curse, move recover'],
		['move shadowsneak 2, move bulkup', 'move curse, move recover'],
		['switch 3, switch 4', 'move curse, move recover'],
		['switch 3, switch 4', 'move curse, move recover'],
		['move swordsdance, move bulkup', 'move curse, move recover'],
	], forms(seen));
	for (const f of ['aegislash', 'aegislashblade', 'morpeko', 'morpekohangry']) assert.ok(seen.has(f), `${f} was never on the field`);
});

test('an own Castform follows the weather', () => {
	const seen = new Set();
	play([mon('Castform', 'Forecast', ['Rain Dance', 'Sunny Day', 'Snowscape', 'Protect']), mon('Corviknight', 'Pressure', ['Iron Defense', 'Protect', 'Roost', 'Taunt'])],
		[mon('Snorlax', 'Thick Fat', ['Protect', 'Amnesia', 'Curse', 'Rest']), mon('Milotic', 'Marvel Scale', ['Protect', 'Recover', 'Surf', 'Ice Beam'])], [
			['move raindance, move irondefense', 'move curse, move recover'],
			['move sunnyday, move irondefense', 'move curse, move recover'],
			['move snowscape, move irondefense', 'move curse, move recover'],
			['switch 3, move irondefense', 'move curse, move recover'],
		], forms(seen));
	assert.deepEqual([...seen].sort(), ['castform', 'castformrainy', 'castformsnowy', 'castformsunny', 'corviknight', 'milotic', 'snorlax']);
});

test('a transformed own Ditto stays a Ditto with the stats the request shows', () => {
	play([mon('Ditto', 'Imposter', ['Transform']), BENCH.p2[0]], [mon('Kingambit', 'Defiant', ['Swords Dance', 'Protect', 'Iron Defense', 'Taunt']),
		mon('Garchomp', 'Rough Skin', ['Protect', 'Swords Dance', 'Earthquake', 'Dragon Claw'])], [], ({g, side, obs, request}) => {
		if (side !== 'p1') return;
		const p = g.battle.p1.active[0], m = entry(obs, 'own', 'Ditto');
		assert.ok(p.transformed);
		assert.notDeepEqual(request.side.pokemon[0].stats, {...p.storedStats}, 'the request does not show the copied stats');
		assert.equal(m.species, 'ditto');
		assert.deepEqual(m.stats, request.side.pokemon[0].stats);
	});
});

// ---------------------------------------------------------------------------------------------------- stats from an opponent
const FOES = evs => [mon('Kingambit', 'Defiant', ['Swords Dance', 'Protect', 'Iron Head', 'Taunt'], '', evs[0]),
	mon('Garchomp', 'Rough Skin', ['Protect', 'Swords Dance', 'Earthquake', 'Dragon Claw'], '', evs[1])];
const SPREADS = [[{hp: 32}, {hp: 32}], [{hp: 32, atk: 32, spe: 2}, {hp: 32, spe: 32, def: 2}], [{hp: 32, def: 32, spd: 2}, {hp: 32, spa: 32, spd: 2}]];
/** The own entries of p1's calculator input at the end of a script, for every spread of the opponents. */
function inputs(p1, turns) {
	return SPREADS.map(evs => {
		const {g, log} = play(p1, FOES(evs), turns);
		const input = readState(g.battle, 'p1');
		assert.deepEqual(schemaProblems(input), []);
		return {g, input, log, mons: input.sides.p1.mons};
	});
}
const stored = p => Object.fromEntries(STATS5.map(x => [x, p.storedStats[x]]));
const PARTNER = mon('Snorlax', 'Thick Fat', ['Protect', 'Amnesia', 'Curse', 'Rest']);
const PARTNER_FOE = mon('Rillaboom', 'Overgrow', ['Growth', 'Protect', 'Taunt', 'Drum Beating']);

test('Transform into an opponent: the copied stats are not in the input, whatever its spread', () => {
	const runs = inputs([mon('Ditto', 'Imposter', ['Transform']), mon('Corviknight', 'Pressure', ['Iron Defense', 'Protect', 'Roost', 'Taunt'])], []);
	assert.notDeepEqual(stored(runs[0].g.battle.p1.active[0]), stored(runs[1].g.battle.p1.active[0]));
	for (const r of runs) {
		assert.ok(r.g.battle.p1.active[0].transformed);
		assert.equal(r.mons[0].stats, null);
		assert.equal(r.mons[0].transformed, true);
		// everything the player does see of it is there
		assert.ok(['kingambit', 'garchomp'].includes(r.mons[0].speciesId));
		assert.equal(r.mons[0].hp, r.g.battle.p1.active[0].hp);
		assert.ok(r.mons[0].spread);
		assert.deepEqual(r.input, runs[0].input, 'the input tells the opponent\'s spread');
		assert.deepEqual(readState(r.g.battle, 'p1', {trueSpreads: true}).sides.p1.mons[0].stats, stored(r.g.battle.p1.active[0]), 'the test-only form');
		// the opponent's view of the Ditto never had stats; the opponent's own Pokemon are read as before
		assert.equal(readState(r.g.battle, 'p2').sides.p1.mons[0].stats, null);
		assert.deepEqual(readState(r.g.battle, 'p2').sides.p2.mons[0].stats, stored(r.g.battle.p2.active[0]));
	}
});

test('a Ditto that has left the field, or took its partner\'s form, has known stats', () => {
	const CORV = mon('Corviknight', 'Pressure', ['Iron Defense', 'Protect', 'Roost', 'Taunt'], '', {hp: 32, spd: 32});
	let r = play([mon('Ditto', 'Imposter', ['Transform']), CORV], FOES(SPREADS[1]), [['switch 3, move irondefense', 'move swordsdance, move swordsdance']]);
	let m = readState(r.g.battle, 'p1').sides.p1.mons[0];
	assert.deepEqual([m.transformed, m.stats], [false, stored(r.g.battle.p1.pokemon.find(p => p.set.species === 'Ditto'))]);
	r = play([mon('Ditto', 'Limber', ['Transform']), CORV], FOES(SPREADS[1]), [['move transform -2, move irondefense', 'move swordsdance, move swordsdance']]);
	shows(r.log, /^\|-transform\|p1a: Ditto\|p1b: Corviknight/);
	m = readState(r.g.battle, 'p1').sides.p1.mons[0];
	assert.deepEqual([m.transformed, m.stats], [true, stored(r.g.battle.p1.active[0])]);
	assert.equal(m.stats.spd, stored(r.g.battle.p1.active[1]).spd);
	// used on an opponent, after changing places
	r = play([mon('Ditto', 'Limber', ['Transform']), mon('Oranguru', 'Inner Focus', ['Ally Switch', 'Protect', 'Psychic', 'Calm Mind'])], FOES(SPREADS[1]),
		[['move transform 1, move calmmind', 'move swordsdance, move swordsdance'], ['move swordsdance, move allyswitch', 'move swordsdance, move swordsdance']]);
	shows(r.log, /^\|swap\|/);
	const mons = readState(r.g.battle, 'p1').sides.p1.mons;
	assert.equal(mons[0].stats, null);
	assert.deepEqual(mons[1].stats, stored(r.g.battle.p1.active[0]));
});

test('Power Split, Guard Split and Speed Swap with an opponent: not known; with the partner, and Power Trick: known', () => {
	const USER = [mon('Mr. Rime', 'Screen Cleaner', ['Power Split', 'Protect', 'Calm Mind', 'Psychic'], '', {spa: 32}),
		mon('Alakazam', 'Inner Focus', ['Speed Swap', 'Guard Split', 'Protect', 'Calm Mind'], '', {spe: 32})];
	const swords = 'move swordsdance, move swordsdance';
	for (const [turns, null0, null1] of [
		[[['move powersplit 1, move calmmind', swords]], true, false],
		[[['move calmmind, move speedswap 2', swords]], false, true],
		[[['move calmmind, move guardsplit 1', swords]], false, true],
		[[['move powersplit -2, move calmmind', swords]], false, false],
		[[['move calmmind, move speedswap -1', swords]], false, false],
		[[['move powersplit 1, move calmmind', swords], ['move calmmind, move guardsplit -1', swords]], true, true], // passed on
	]) {
		const runs = inputs(USER, turns), what = JSON.stringify(turns);
		for (const r of runs) {
			[null0, null1].forEach((hidden, i) => {
				assert.deepEqual(r.mons[i].stats, hidden ? null : stored(r.g.battle.p1.active[i]), what);
			});
			// (what an opponent's entry says never changes with its spread either)
			assert.deepEqual(r.mons, runs[0].mons, what);
		}
	}
	const r = play([mon('Forretress', 'Sturdy', ['Power Trick', 'Protect', 'Iron Defense', 'Spikes']), PARTNER], FOES(SPREADS[1]),
		[['move powertrick, move curse', swords]]);
	const p = r.g.battle.p1.active[0], m = readState(r.g.battle, 'p1').sides.p1.mons[0];
	assert.deepEqual(m.stats, stored(p));
	assert.equal(m.stats.atk, p.baseStoredStats.def);
});

test('an opponent that uses the move on the player hides the player\'s stats too', () => {
	const foes = [mon('Alakazam', 'Inner Focus', ['Speed Swap', 'Protect', 'Calm Mind', 'Psychic'], '', {spe: 32}), PARTNER_FOE];
	const {g, log} = play([mon('Corviknight', 'Pressure', ['Iron Defense', 'Protect', 'Roost', 'Taunt']), PARTNER], foes,
		[['move irondefense, move curse', 'move speedswap 1, move growth']]);
	shows(log, /Speed Swap\|\[of\] p1a: Corviknight/);
	assert.deepEqual(readState(g.battle, 'p1').sides.p1.mons.slice(0, 2).map(m => m.stats === null), [true, false]);
	assert.deepEqual(readState(g.battle, 'p2').sides.p2.mons.slice(0, 2).map(m => m.stats === null), [true, false]);
});


test('a Counter or Mirror Coat an opponent has chosen but not used yet is not in the input', () => {
	// Flip Turn stops the turn before the slow moves: p1 chooses its switch while p2's move is still hidden
	const at = move => {
		let mid = null;
		const {g} = play([mon('Clawitzer', 'Mega Launcher', ['Flip Turn', 'Protect', 'Dark Pulse', 'Aura Sphere']), PARTNER],
			[mon('Greninja', 'Torrent', ['Counter', 'Mirror Coat', 'Protect', 'Taunt']), PARTNER_FOE], [
				[`move flipturn 2, move curse`, `move ${move}, move growth`],
			], ({g: x, side}) => { if (x.battle.requestState === 'switch') mid = {side, input: readState(x.battle, 'p1'), theirs: readState(x.battle, 'p2')}; });
		assert.ok(mid && mid.side === 'p1' && !g.protocolLog().some(l => l.startsWith('|move|p2a')), 'p1 chooses in the middle of the turn');
		return mid;
	};
	const [counter, coat] = [at('counter'), at('mirrorcoat')];
	assert.deepEqual(counter.input, coat.input, 'the input tells which move is still to come');
	assert.deepEqual(counter.input.sides.p2.mons[0].volatiles, []);
	assert.deepEqual(counter.theirs.sides.p2.mons[0].volatiles.map(v => v.id), ['counter'], 'its own player knows it');
	// once its line is shown it is known, for the rest of the turn (Eject Button: p1 chooses after the Counter)
	let after = null;
	const {log} = play([mon('Clawitzer', 'Mega Launcher', ['Flip Turn', 'Protect', 'Dark Pulse', 'Body Slam'], 'Eject Button'), PARTNER],
		[mon('Greninja', 'Torrent', ['Counter', 'Mirror Coat', 'Protect', 'Taunt'], '', {hp: 32, def: 32}), PARTNER_FOE],
		[['move bodyslam 1, move curse', 'move counter, move growth']],
		({g: x, side}) => { if (x.battle.requestState === 'switch') after = {side, input: readState(x.battle, 'p1')}; });
	shows(log, /^\|move\|p2a: Greninja\|Counter/, /^\|-enditem\|p1a: Clawitzer\|Eject Button/);
	assert.equal(after.side, 'p1');
	assert.deepEqual(after.input.sides.p2.mons[0].volatiles.map(v => v.id), ['counter']);
});

test('the facts of a transformed own Pokemon are "not computed" where they need its stats, and narrowing rules out nothing by them', () => {
	const calc = require('../src/calc/binding').load({mode: 'verify'});
	const {FactSession} = require('../src/calc/session');
	const {factsFromInput} = require('../src/calc/index');
	const facts = new FactSession({calc, costCounters: false});
	const {g} = play([mon('Ditto', 'Imposter', ['Transform']), PARTNER],
		[PARTNER_FOE, mon('Kingambit', 'Defiant', ['Iron Head', 'Protect', 'Low Kick', 'Night Slash'], '', {atk: 32, spd: 32}, 'Adamant')], [
			['move ironhead 2, move curse', 'move growth, move ironhead 1'],
		], () => {}, {start: x => facts.startGame(x)});
	const ditto = g.battle.p1.active[0];
	assert.ok(ditto.transformed && ditto.species.id === 'kingambit', ditto.species.id);
	assert.ok(g.protocolLog().some(l => /^\|-damage\|p1a: Ditto/.test(l)) && g.protocolLog().some(l => /^\|-damage\|p2b: Kingambit/.test(l)));
	const n = facts.games.get(g).narrowing('p1');
	const f = factsFromInput(calc, readState(g.battle, 'p1'), {narrowing: n});
	let rows = 0;
	for (const list of Object.values(f.groups)) for (const x of list || []) {
		if (![x.attacker, x.target].includes('p1a')) continue;
		rows++;
		assert.ok(x.notComputed || (x.kind !== 'damage' && x.faster.notComputed), JSON.stringify(x));
	}
	assert.ok(rows > 2);
	assert.equal(n.stats.ruledOut, 0, 'no bucket may go by a hit whose other side has unknown stats');
	assert.equal(facts.games.get(g).errors, 0, facts.games.get(g).lastError);
});

// ------------------------------------------------------------------------------------------------ what the lines reveal
test('a berry eaten through Bug Bite, Pluck or Fling is not the eater\'s own item', () => {
	const g = 'move growth, move growth';
	const SUB = 'move substitute, move growth'; // (it loses HP, so a Sitrus Berry heals it)
	const eater = item => mon('Appletun', 'Thick Fat', ['Bug Bite', 'Pluck', 'Growth', 'Substitute'], item);
	const idle = mon('Corviknight', 'Pressure', ['Growth', 'Protect']);
	const holder = berry => mon('Umbreon', 'Inner Focus', ['Growth', 'Fling', 'Protect'], berry);
	for (const [a1, b1, first, then, line] of [
		[SUB, g, 'move bugbite 1, move growth', g, /-heal\|p1a: Appletun\|.*\[from\] item: Sitrus Berry/],
		[SUB, g, 'move pluck 1, move growth', g, /-heal\|p1a: Appletun\|.*\[from\] item: Sitrus Berry/],
		[g, 'move growth, move bodyslam 1', 'move growth, move growth', 'move fling 1, move growth', /-heal\|p1a: Appletun\|.*\[from\] item: Sitrus Berry/],
	]) {
		for (const rules of ['open', 'closed']) {
			let checked = 0;
			const {log} = play([eater('Leftovers'), idle], [holder('Sitrus Berry'), mon('Snorlax', 'Thick Fat', ['Growth', 'Body Slam'])],
				[[a1, b1], [first, then]], ({g: game, side, obs}) => {
					if (side !== 'p2' || !game.protocolLog().some(l => /item: Sitrus Berry/.test(l))) return;
					const m = entry(obs, 'opp', 'Appletun');
					assert.equal(m.item, 'leftovers', first);
					assert.equal(shown(obs, 'Appletun').item, true); // (its Leftovers were shown at the end of the turn)
					checked++;
				}, {rules});
			shows(log, line);
			assert.ok(checked > 0, first);
		}
		// one whose own item was never shown: still hidden
		const {obs} = play([eater('Occa Berry'), idle], [holder('Sitrus Berry'), mon('Snorlax', 'Thick Fat', ['Growth', 'Body Slam'])],
			[[a1, b1], [first, then]], () => {}, {rules: 'closed'});
		assert.equal(entry(obs.p2, 'opp', 'Appletun').item, null, first);
		const open = play([eater('Occa Berry'), idle], [holder('Sitrus Berry'), mon('Snorlax', 'Thick Fat', ['Growth', 'Body Slam'])],
			[[a1, b1], [first, then]]);
		assert.equal(entry(open.obs.p2, 'opp', 'Appletun').item, 'occaberry', first);
		assert.equal(shown(open.obs.p2, 'Appletun').item, false, first);
	}
	// a berry of its own that it eats in the same action is its own
	const {obs, log} = play([mon('Corviknight', 'Pressure', ['Growth', 'Bug Bite'], 'Occa Berry'), mon('Appletun', 'Thick Fat', ['Growth'])],
		[mon('Umbreon', 'Inner Focus', ['Flamethrower', 'Growth']), mon('Snorlax', 'Thick Fat', ['Growth', 'Body Slam'])],
		[['move growth, move growth', 'move flamethrower 1, move growth']], () => {}, {rules: 'closed'});
	shows(log, /^\|-enditem\|p1a: Corviknight\|Occa Berry/);
	assert.notEqual(entry(obs.p2, 'opp', 'Corviknight').item, null);
});

test('a Round that another Round calls is its user\'s own move, and so revealed', () => {
	const sing = species => mon(species, 'Inner Focus', ['Round', 'Growth']);
	const {obs, log} = play([sing('Umbreon'), sing('Corviknight')], [mon('Kangaskhan', 'Scrappy', ['Growth']), mon('Kingambit', 'Pressure', ['Growth'])],
		[['move round 1, move round 1', 'move growth, move growth']], () => {}, {rules: 'closed'});
	shows(log, /\|move\|p1.: \w+\|Round\|.*\[from\] move: Round/);
	for (const name of ['Umbreon', 'Corviknight']) {
		assert.deepEqual(entry(obs.p2, 'opp', name).moves.map(m => m.id), ['round'], name);
	}
});

test('an item that comes while another is used up is the one it holds: Symbiosis against a hit, a White Herb from Trick', () => {
	const g = 'move growth, move growth';
	for (const rules of ['open', 'closed']) {
		let n = 0;
		const symb = play([mon('Passimian', 'Defiant', ['Growth'], 'Coba Berry'), mon('Florges', 'Symbiosis', ['Growth'], 'Damp Rock')],
			[mon('Corviknight', 'Pressure', ['Aerial Ace', 'Growth']), mon('Snorlax', 'Thick Fat', ['Growth'])], [[g, 'move aerialace 1, move growth'], [g, g]],
			({g: game, side, foe, obs}) => {
				for (const p of game.battle[side].pokemon) assert.equal(entry(obs, 'own', p.set.species).item, p.item, `${rules} own ${p.name}`);
				if (game.battle.turn < 2) return;
				n++;
				if (side === 'p2') for (const p of game.battle[foe].active) assert.equal(entry(obs, 'opp', p.set.species).item || '', p.item, `${rules} opp ${p.name}`);
			}, {rules});
		shows(symb.log, /-activate\|p1b: Florges\|ability: Symbiosis\|Damp Rock/);
		shows(symb.log, /-enditem\|p1a: Passimian\|Coba Berry\|\[weaken\]/);
		assert.ok(n > 0);
		const herb = play([mon('Hydreigon', 'Levitate', ['Growth', 'Overheat'], 'Charcoal'), mon('Corviknight', 'Pressure', ['Growth'])],
			[mon('Whimsicott', 'Chlorophyll', ['Switcheroo', 'Growth'], 'White Herb'), mon('Snorlax', 'Thick Fat', ['Growth'])],
			[['move overheat 2, move growth', g], [g, 'move switcheroo 1, move growth'], [g, g]], ({g: game, side, foe, obs}) => {
				for (const p of game.battle[side].pokemon) assert.equal(entry(obs, 'own', p.set.species).item, p.item, `${rules} own ${p.name}`);
				if (game.battle.turn < 3) return;
				for (const p of game.battle[foe].active) if (p.name !== 'Snorlax' && p.name !== 'Corviknight') assert.equal(entry(obs, 'opp', p.set.species).item || '', p.item, `${rules} opp ${p.name}`);
			}, {rules});
		shows(herb.log, /-enditem\|p1a: Hydreigon\|White Herb/);
	}
});
