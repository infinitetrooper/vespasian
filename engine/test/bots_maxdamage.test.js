'use strict';
// Checks 1.6b (20 positions) and 1.6c (one named test per rule in the C3 spec).
//
// Contract (engine/src/bots/maxdamage.js):
//   new MaxDamageBot({seed, spreads}) — `spreads(speciesName)` returns the spread {nature, evs} the bot
//     assumes for an opponent's Pokémon (in production: that Pokémon's most common spread in the pinned
//     stats table; tests pass the fixture's own spread so answers don't depend on the table).
//   bot.decide({request, view, legal, exclude, factInput}) -> {choice, ranked}   (factInput added by 3.8, U14:
//     () -> the player's calculator input, Game.factInput; here the state reader on the test battle)
//     `ranked`: the joint options the bot scored, best first, as [{choice, score}] (turns only).
//   Uses only {request, view}: its own side from the request, everything else from the player view
//   (open sheets, HP percentages, revealed effects).
// Every position/rule here was checked against Smogon's calculator (the Phase 1 bot's calculator) when
// written: the expected option wins by >= 15% whether or not scores are capped at 100% of remaining HP.

const test = require('node:test');
const assert = require('node:assert/strict');
const {mon, RawBattle} = require('./helpers/showdown');
const {buildPosition} = require('./helpers/positions');
const F = require('./fixtures/maxdamage_positions');
const {POSITIONS, FOE_SPREAD, PHYS, SPEC, set} = F;

const fixtureSpreads = () => ({nature: FOE_SPREAD.nature, evs: {...FOE_SPREAD.evs}});

function decideAt(b, side, bot, exclude = []) {
	const {legalActions} = require('../src/actions');
	const {playerView} = require('../src/view');
	const request = b.request(side);
	const legal = legalActions(request, {exclude});
	// (3.8, U14) the bot's calculator input, the player's view through the state reader, as decide.js passes it
	const {readState} = require('../src/calc/state');
	const out = bot.decide({request, view: playerView(b.log, side), legal, exclude, factInput: () => readState(b.battle, side)});
	const action = legal.actions.find(a => a.choice === out.choice);
	assert.ok(action, `bot chose ${out.choice}, which is not on the legal list`);
	return {...out, action, legal};
}

const newBot = (seed = 1) => {
	const {MaxDamageBot} = require('../src/bots/maxdamage');
	return new MaxDamageBot({seed, spreads: fixtureSpreads});
};

// ------------------------------------------------------------------ 1.6b
for (const [k, pos] of POSITIONS.entries()) {
	test(`1.6b position ${k + 1}: ${pos.name}`, () => {
		const b = buildPosition(pos, 100 + k);
		const {action} = decideAt(b, 'p1', newBot(k));
		const s = action.slots[0];
		assert.equal(s.type, 'move');
		assert.equal(s.id, pos.expect.move);
		assert.equal(s.target, pos.expect.target);
	});
}

// ------------------------------------------------------------------ 1.6c rules
test('1.6c rule: a certain KO is preferred over a bigger non-KO hit', () => {
	// Heat Wave scores higher (uncapped 211 vs 207; capped 154 vs 100) but is 90% accurate;
	// Flamethrower's lowest roll (134) >= Kingambit's remaining 70 HP at 100% accuracy.
	const pos = {
		attacker: set('Charizard', 'Blaze', ['Flamethrower', 'Heat Wave', 'Fire Blast', 'Protect'], 'Leftovers', SPEC),
		foes: [set('Kingambit', 'Defiant', ['Protect', 'Kowtow Cleave', 'Sucker Punch', 'Iron Head'], 'Sitrus Berry'),
			set('Rillaboom', 'Grassy Surge', ['Protect', 'Wood Hammer', 'Fake Out', 'Grassy Glide'], 'Miracle Seed')],
		foeHp: [15, 100],
	};
	const {action} = decideAt(buildPosition(pos, 1), 'p1', newBot());
	assert.deepEqual([action.slots[0].id, action.slots[0].target], ['flamethrower', 1]);
});

test('1.6c rule: no double overkill — the second Pokémon leaves a certain-KO target alone', () => {
	// Charizard's Flamethrower is a certain KO on Kingambit (10% HP). Milotic's own best would be Scald into
	// Kingambit (99) — it must instead take its best other damaging option, Ice Beam into Garchomp (50).
	const pos = {
		attacker: set('Charizard', 'Blaze', ['Flamethrower', 'Air Slash', 'Dragon Pulse', 'Protect'], 'Leftovers', SPEC),
		foes: [set('Kingambit', 'Defiant', ['Protect', 'Kowtow Cleave', 'Sucker Punch', 'Iron Head'], 'Sitrus Berry'),
			set('Garchomp', 'Rough Skin', ['Protect', 'Earthquake', 'Dragon Claw', 'Rock Slide'], 'Yache Berry')],
		foeHp: [10, 100],
	};
	const milotic = set('Milotic', 'Competitive', ['Scald', 'Ice Beam', 'Protect', 'Recover'], 'Focus Sash', SPEC);
	const {action} = decideAt(buildPosition(pos, 2, {p1Slot2: milotic}), 'p1', newBot());
	const [a, b] = action.slots;
	assert.deepEqual([a.id, a.target], ['flamethrower', 1]);
	assert.deepEqual([b.id, b.target], ['icebeam', 2]);
});

test('1.6c rule: a spread move counts damage to its own partner against it', () => {
	const base = {
		attacker: set('Garchomp', 'Rough Skin', ['Earthquake', 'Dragon Claw', 'Protect', 'Rock Slide'], 'Leftovers', PHYS),
		foes: [set('Gholdengo', 'Good as Gold', ['Protect', 'Make It Rain', 'Shadow Ball', 'Nasty Plot'], 'Sitrus Berry'),
			set('Farigiraf', 'Armor Tail', ['Protect', 'Psychic', 'Trick Room', 'Hyper Voice'], 'Mental Herb')],
	};
	// Partner Toxtricity at 30% HP takes 4x from Earthquake: EQ falls to 15 (capped) / -554 (uncapped);
	// Dragon Claw into Farigiraf (41) is best.
	const tox = set('Toxtricity', 'Punk Rock', ['Protect', 'Taunt'], 'Lum Berry');
	const hit = decideAt(buildPosition({...base, ownHp: [100, 30]}, 3, {p1Slot2: tox}), 'p1', newBot());
	assert.deepEqual([hit.action.slots[0].id, hit.action.slots[0].target], ['dragonclaw', 2]);
	// Control: an immune (Flying) partner — Earthquake (115) is best.
	const corv = set('Corviknight', 'Pressure', ['Protect', 'Tailwind'], 'Lum Berry');
	const ctl = decideAt(buildPosition(base, 3, {p1Slot2: corv}), 'p1', newBot());
	assert.deepEqual([ctl.action.slots[0].id, ctl.action.slots[0].target], ['earthquake', null]);
});

test('1.6c rule: accuracy is applied (Flamethrower over the stronger 50%-accurate Inferno)', () => {
	const k = POSITIONS.findIndex(p => /accuracy applied/.test(p.name));
	assert.ok(k >= 0);
	const {action} = decideAt(buildPosition(POSITIONS[k], 100 + k), 'p1', newBot());
	assert.equal(action.slots[0].id, 'flamethrower');
});

test('1.6c rule: Mega Evolves on the first turn it can, once', () => {
	const pos = {
		attacker: set('Charizard', 'Blaze', ['Flamethrower', 'Air Slash', 'Dragon Pulse', 'Protect'], 'Charizardite Y', SPEC),
		foes: [set('Kingambit', 'Defiant', ['Protect', 'Kowtow Cleave', 'Sucker Punch', 'Iron Head'], 'Sitrus Berry'),
			set('Rillaboom', 'Grassy Surge', ['Protect', 'Wood Hammer', 'Fake Out', 'Grassy Glide'], 'Miracle Seed')],
	};
	const one = decideAt(buildPosition(pos, 4), 'p1', newBot());
	assert.equal(one.action.slots[0].mega, true, 'the only Mega Stone holder Mega Evolves on turn 1');
	// Two holders: exactly one Mega Evolves (the list allows one per turn and per battle).
	const gengar = set('Gengar', 'Cursed Body', ['Shadow Ball', 'Sludge Bomb', 'Protect', 'Imprison'], 'Gengarite', SPEC);
	const two = decideAt(buildPosition(pos, 4, {p1Slot2: gengar}), 'p1', newBot());
	assert.equal(two.action.slots.filter(s => s.type === 'move' && s.mega).length, 1);
});

test('1.6c rule: never switches by choice (10 games against the random bot)', () => {
	const {Game} = require('../src/game');
	const {TeamSource} = require('../src/teams');
	const {RandomBot} = require('../src/bots/random');
	const {MaxDamageBot} = require('../src/bots/maxdamage');
	const {decide} = require('../src/decide');
	const src = new TeamSource({seed: 600});
	let free = 0;
	for (let i = 0; i < 10; i++) {
		const g = new Game({gameId: `nsw${i}`, seed: 600 + i, teams: {p1: src.next(), p2: src.next()}});
		const md = new MaxDamageBot({seed: i, spreads: fixtureSpreads});
		const watched = {
			decide(input) {
				const out = md.decide(input);
				const a = input.legal.actions.find(x => x.choice === out.choice);
				if (input.legal.kind === 'move') {
					free++;
					assert.ok(!a.slots.some(s => s.type === 'switch'), `switched by choice: ${out.choice}`);
				}
				return out;
			},
		};
		const bots = {p1: watched, p2: new RandomBot({seed: 50 + i})};
		while (!g.ended) for (const side of g.waiting()) decide(g, side, bots[side]);
	}
	assert.ok(free > 50);
});

test('1.6c rule: with no damaging option it picks at random and still does not switch', () => {
	const pos = POSITIONS[0];
	const seen = new Set();
	for (let seed = 1; seed <= 30; seed++) {
		const {action} = decideAt(buildPosition(pos, 100), 'p1', newBot(seed));
		const s = action.slots[1]; // SUPPORT: Protect, Helping Hand, Follow Me, Trick Room
		assert.notEqual(s.type, 'switch');
		seen.add(`${s.id}:${s.target}`);
	}
	assert.ok(seen.size >= 3, `slot 2 should vary across seeds, saw ${[...seen]}`);
});

const WATERGRASS = [
	mon('Venusaur', {item: 'Coba Berry', ability: 'Overgrow', moves: ['Energy Ball', 'Giga Drain', 'Protect', 'Sleep Powder']}),
	mon('Milotic', {item: 'Leftovers', ability: 'Competitive', moves: ['Scald', 'Hydro Pump', 'Protect', 'Recover']}),
	mon('Rillaboom', {item: 'Miracle Seed', ability: 'Grassy Surge', moves: ['Wood Hammer', 'Grassy Glide', 'Protect', 'Fake Out']}),
	mon('Pelipper', {item: 'Damp Rock', ability: 'Drizzle', moves: ['Hydro Pump', 'Surf', 'Protect', 'Tailwind']}),
	mon('Swampert', {item: 'Shuca Berry', ability: 'Torrent', moves: ['Liquidation', 'Surf', 'Protect', 'Yawn']}),
	mon('Primarina', {item: 'Mystic Water', ability: 'Torrent', moves: ['Surf', 'Hydro Pump', 'Protect', 'Aqua Jet']}),
];
const FIRE = [
	mon('Charizard', {item: 'Charcoal', ability: 'Blaze', moves: ['Flamethrower', 'Heat Wave', 'Fire Blast', 'Protect']}),
	mon('Arcanine', {item: 'Sitrus Berry', ability: 'Intimidate', moves: ['Flare Blitz', 'Fire Fang', 'Protect', 'Extreme Speed']}),
	mon('Incineroar', {item: 'Leftovers', ability: 'Intimidate', moves: ['Flare Blitz', 'Fake Out', 'Protect', 'Parting Shot']}),
	mon('Delphox', {item: 'Focus Sash', ability: 'Blaze', moves: ['Flamethrower', 'Heat Wave', 'Protect', 'Trick Room']}),
	mon('Camerupt', {item: 'Lum Berry', ability: 'Solid Rock', moves: ['Flamethrower', 'Heat Wave', 'Protect', 'Will-O-Wisp']}),
	mon('Talonflame', {item: 'Mental Herb', ability: 'Gale Wings', moves: ['Flare Blitz', 'Protect', 'Tailwind', 'Will-O-Wisp']}),
];

test('1.6c rule: picks its 4 by type matchup at preview; leads are random', () => {
	// Water attackers vs Fire teams: +; Grass attackers: -. Positions 2, 4, 5, 6 are the Water types.
	const leads = new Set();
	for (let seed = 1; seed <= 20; seed++) {
		const b = new RawBattle({p1: WATERGRASS, p2: FIRE, seed});
		const {action} = decideAt(b, 'p1', newBot(seed));
		assert.deepEqual(action.bring.slice().sort(), [2, 4, 5, 6]);
		leads.add(action.lead.slice().sort().join(''));
	}
	assert.ok(leads.size >= 3, `leads should vary across seeds, saw ${[...leads]}`);
});

const IMP_P1 = [
	mon('Kingambit', {item: 'Leftovers', ability: 'Defiant', moves: ['Protect', 'Kowtow Cleave', 'Sucker Punch', 'Iron Head']}),
	mon('Sylveon', {item: 'Fairy Feather', ability: 'Pixilate', moves: ['Moonblast', 'Quick Attack', 'Protect', 'Wish']}),
	mon('Milotic', {item: 'Focus Sash', ability: 'Competitive', moves: ['Protect', 'Scald', 'Recover', 'Ice Beam']}),
	mon('Farigiraf', {item: 'Sitrus Berry', ability: 'Armor Tail', moves: ['Protect', 'Psychic', 'Trick Room', 'Hyper Voice']}),
	mon('Toxtricity', {item: 'Lum Berry', ability: 'Punk Rock', moves: ['Protect', 'Overdrive', 'Sludge Bomb', 'Boomburst']}),
	mon('Whimsicott', {item: 'Mental Herb', ability: 'Infiltrator', moves: ['Protect', 'Tailwind', 'Moonblast', 'Helping Hand']}),
];
const IMP_P2 = [
	mon('Gardevoir', {item: 'Sitrus Berry', ability: 'Trace', moves: ['Imprison', 'Moonblast', 'Protect', 'Psychic']}),
	mon('Garchomp', {item: 'Yache Berry', ability: 'Rough Skin', moves: ['Protect', 'Earthquake', 'Dragon Claw', 'Rock Slide']}),
	mon('Hatterene', {item: 'Leftovers', ability: 'Magic Bounce', moves: ['Healing Wish', 'Protect', 'Psychic', 'Dazzling Gleam']}),
	mon('Clefable', {item: 'Lum Berry', ability: 'Magic Guard', moves: ['Healing Wish', 'Protect', 'Moonblast', 'Follow Me']}),
	mon('Charizard', {item: 'Charizardite Y', ability: 'Blaze', moves: ['Heat Wave', 'Protect', 'Flamethrower', 'Inferno']}),
	mon('Incineroar', {item: 'Charcoal', ability: 'Intimidate', moves: ['Flare Blitz', 'Fake Out', 'Protect', 'Parting Shot']}),
];

test('1.6c rule: a refused choice (hidden Imprison) is replaced by its next-best option [C1]', () => {
	const b = new RawBattle({p1: IMP_P1, p2: IMP_P2, seed: 5});
	b.turn('team 1234', 'team 1234');
	b.turn('move 1, move 3', 'move 1, move 1'); // Gardevoir Imprisons (shares Moonblast and Protect)
	const bot = newBot(7);
	const first = decideAt(b, 'p1', bot);
	assert.equal(first.action.slots[1].id, 'moonblast', 'Sylveon\'s best is Moonblast (Fairy into Garchomp)');
	const r = b.choose('p1', first.choice);
	assert.match(r.error || '', /^\[Unavailable choice\]/, 'precondition: refused as unavailable');
	const second = decideAt(b, 'p1', bot, [first.choice]);
	assert.notEqual(second.choice, first.choice);
	const stillLegal = new Set(second.legal.actions.map(a => a.choice));
	const nextBest = first.ranked.find(x => x.choice !== first.choice && stillLegal.has(x.choice));
	assert.equal(second.choice, nextBest.choice);
	assert.ok(b.choose('p1', second.choice).ok);
});

test('1.6c rule (small): decides identically in 20 pairs differing only in hidden information', () => {
	const {run} = require('../src/harness/botpairs');
	const r = run({pairs: 20, seed: 8});
	assert.equal(r.pairs, 20);
	assert.equal(r.identical, 20);
});

test('1.6c: the bot harness catches a planted bot that peeks at hidden information', () => {
	const {run} = require('../src/harness/botpairs');
	assert.ok(run({pairs: 20, seed: 9, plant: 'peek'}).identical < 20);
});
