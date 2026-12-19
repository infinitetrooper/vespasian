'use strict';
// Writes the named narrowing scenarios of check 3.11d (calc/scenarios/narrowing/<name>.json; U11). Each scenario
// is a constructed battle (engine/src/calc/gen/situation.js setup), one or two turns of choices, and what both
// players' narrowing must give: the sets are computed here with Showdown's own values (the reference narrowing of
// engine/src/harness/calc_narrow.js: every member spread at every HP the shown percentage allows, Showdown's own
// damage on a copy with that spread set, and Showdown's own speed for turn order), never typed by hand. The
// opponent's Pokémon carry a spread listed in their usage row (so the truth is a bucket member), mostly not the
// representative.
//
//   node engine/tools/calc_narrow_scenarios.js [--only name,name]    writes the files, prints one line each

const fs = require('node:fs');
const path = require('node:path');
const odds = require('../src/calc/odds');
const {makeNarrowingScenario, scenarioPath, runNamed} = require('../src/harness/calc_narrow');

const IVS = {hp: 31, atk: 31, def: 31, spa: 31, spd: 31, spe: 31};
const STATS = ['hp', 'atk', 'def', 'spa', 'spd', 'spe'];
const table = odds.loadTable();

/** A listed spread of a species' row: bucket `b` (by weight order), its member at `pos` (0..1) of the list. */
function listed(species, b = 0, pos = 0.5) {
	const row = odds.rowOf(species, table);
	const buckets = table.rows[row].map((x, i) => [x.weight, i]).sort((x, y) => y[0] - x[0]);
	const bucket = table.rows[row][buckets[b % buckets.length][1]];
	const text = bucket.members[Math.min(bucket.members.length - 1, Math.floor(pos * bucket.members.length))];
	const [nature, rest] = text.split(':');
	const v = rest.split('/').map(Number);
	const evs = {};
	STATS.forEach((s, i) => { evs[s] = v[i]; });
	return {nature, evs};
}

function set(species, moves, {item = '', ability = 'Run Away', spread = null, nature = 'Serious', evs = null} = {}) {
	const sp = spread || {nature, evs: evs || {hp: 2, atk: 32, def: 0, spa: 0, spd: 0, spe: 32}};
	return {name: '', species, item, ability, moves, nature: sp.nature, gender: '', evs: {...sp.evs}, ivs: {...IVS}, level: 50};
}

const FILL = [set('Pikachu', ['Protect', 'Swords Dance']), set('Raichu', ['Protect', 'Swords Dance'])];
const team = (...two) => [...two, ...FILL];

/** A choice for one Pokémon: the move's slot in its set, and a target (1 / 2 foes, -1 / -2 allies), or none. */
function use(s, move, target = null) {
	const i = s.moves.findIndex(m => m.toLowerCase().replace(/[^a-z0-9]/g, '') === move.toLowerCase().replace(/[^a-z0-9]/g, ''));
	if (i < 0) throw new Error(`${s.species} has no ${move}`);
	return target === null ? `move ${i + 1}` : `move ${i + 1} ${target}`;
}
const turn = (p1, p2) => ({p1: p1.join(', '), p2: p2.join(', ')});

const S = [];
function add(name, topic, description, p1, p2, choices, {steps = [], seed = 1, expect = {}, tune = null} = {}) {
	S.push({name, topic, description, setup: {seed, p1, p2, steps}, choices, expect, tune});
}

/**
 * tune: the scenario's variants, tried in order until one narrows something (each is computed with Showdown's own
 * values like any scenario; the first that rules a bucket out is kept, with expect.ruledOut): 'mySpeed' varies my
 * p1a's Speed Stat Points and nature; 'theirSpread' varies p2a's listed spread.
 */
function* variants(s) {
	yield s;
	const clone = () => JSON.parse(JSON.stringify(s));
	if (s.tune === 'mySpeed') {
		for (const nature of ['Serious', 'Jolly', 'Brave']) {
			for (let spe = 0; spe <= 32; spe += 4) {
				const v = clone();
				v.setup.p1[0].nature = nature;
				v.setup.p1[0].evs.spe = spe;
				v.setup.p1[0].evs.hp = Math.min(32, 66 - spe - v.setup.p1[0].evs.atk);
				yield v;
			}
		}
	} else if (s.tune === 'theirSpread') {
		for (let b = 0; b < 16; b++) {
			for (const pos of [0.2, 0.5, 0.8]) {
				const v = clone();
				const sp = listed(v.setup.p2[0].species, b, pos);
				v.setup.p2[0].nature = sp.nature;
				v.setup.p2[0].evs = sp.evs;
				yield v;
			}
		}
	}
}

// --- speed topics: both sides use moves of equal priority that deal no damage, so only turn order is observed
{
	const inc = set('Incineroar', ['Protect', 'Flare Blitz'], {spread: listed('Incineroar', 2)});
	const chomp = set('Garchomp', ['Protect', 'Dragon Claw'], {spread: listed('Garchomp', 0)});
	const mine = (spe, species = 'Rillaboom') => set(species, ['Protect', 'Wood Hammer'], {evs: {hp: 32, atk: 2, def: 0, spa: 0, spd: 0, spe}});
	const both = turn([use(FILL[0], 'Protect'), 'move 1'], [use(FILL[0], 'Protect'), 'move 1']);
	add('order_plain_protect', 'speed_ties', 'equal-priority Protects: the order rules out the buckets on the wrong side of my Speed; ties are kept',
		team(mine(10), FILL[0]), team(inc, FILL[1]), [both], {tune: 'mySpeed', expect: {orders: 1}});
	// tailwind
	add('tailwind_their_side', 'tailwind', 'their Tailwind doubles their Speed in the order',
		team(mine(32, 'Garchomp'), FILL[0]), team(inc, FILL[1]), [both], {steps: [{op: 'side', side: 'p2', id: 'tailwind'}], tune: 'mySpeed', expect: {orders: 1}});
	add('tailwind_my_side', 'tailwind', 'my Tailwind doubles my Speed in the order',
		team(mine(0, 'Incineroar'), FILL[0]), team(chomp, FILL[1]), [both], {steps: [{op: 'side', side: 'p1', id: 'tailwind'}], expect: {orders: 1}});
	// trick room
	add('trick_room_slow_first', 'trick_room', 'under Trick Room the slower moves first',
		team(mine(16), FILL[0]), team(inc, FILL[1]), [both], {steps: [{op: 'pseudo', id: 'trickroom'}], tune: 'mySpeed', expect: {orders: 1}});
	add('trick_room_fast_hidden', 'trick_room', 'under Trick Room against a fast hidden Pokémon',
		team(mine(32, 'Incineroar'), FILL[0]), team(chomp, FILL[1]), [both], {steps: [{op: 'pseudo', id: 'trickroom'}], expect: {orders: 1}});
	// paralysis
	add('paralysis_hidden', 'paralysis', 'their paralysis halves their Speed in the order',
		team(mine(0, 'Incineroar'), FILL[0]), team(chomp, FILL[1]), [both], {steps: [{op: 'status', slot: 'p2a', status: 'par'}], expect: {orders: 1}});
	add('paralysis_mine', 'paralysis', 'my paralysis halves my Speed in the order',
		team(mine(32, 'Garchomp'), FILL[0]), team(inc, FILL[1]), [both], {steps: [{op: 'status', slot: 'p1a', status: 'par'}], tune: 'mySpeed', expect: {orders: 1}});
	// speed items
	add('choice_scarf_hidden', 'speed_items', 'their Choice Scarf (on the sheet) in the order',
		team(mine(32, 'Garchomp'), FILL[0]), team(set('Incineroar', ['Protect', 'Flare Blitz'], {item: 'Choice Scarf', spread: listed('Incineroar', 1)}), FILL[1]),
		[both], {tune: 'mySpeed', expect: {orders: 1}});
	add('iron_ball_hidden', 'speed_items', 'their Iron Ball in the order',
		team(mine(0, 'Incineroar'), FILL[0]), team(set('Garchomp', ['Protect', 'Dragon Claw'], {item: 'Iron Ball', spread: listed('Garchomp', 1)}), FILL[1]),
		[both], {tune: 'mySpeed', expect: {orders: 1}});
	// speed abilities
	add('swift_swim_rain', 'speed_abilities', 'their Swift Swim in rain',
		team(mine(32, 'Garchomp'), FILL[0]), team(set('Incineroar', ['Protect', 'Flare Blitz'], {ability: 'Swift Swim', spread: listed('Incineroar', 3)}), FILL[1]),
		[both], {steps: [{op: 'weather', id: 'raindance'}], tune: 'mySpeed', expect: {orders: 1}});
	add('chlorophyll_sun', 'speed_abilities', 'their Chlorophyll in sun',
		team(mine(32, 'Garchomp'), FILL[0]), team(set('Rillaboom', ['Protect', 'Wood Hammer'], {ability: 'Chlorophyll', spread: listed('Rillaboom', 0)}), FILL[1]),
		[both], {steps: [{op: 'weather', id: 'sunnyday'}], tune: 'mySpeed', expect: {orders: 1}});
	// stat changes
	add('speed_boost_hidden', 'stat_changes', 'their +1 Speed in the order',
		team(mine(32, 'Garchomp'), FILL[0]), team(inc, FILL[1]), [both], {steps: [{op: 'boosts', slot: 'p2a', boosts: {spe: 1}}], tune: 'mySpeed', expect: {orders: 1}});
	add('speed_drop_mine', 'stat_changes', 'my -1 Speed in the order',
		team(mine(32, 'Sneasler'), FILL[0]), team(chomp, FILL[1]), [both], {steps: [{op: 'boosts', slot: 'p1a', boosts: {spe: -1}}], expect: {orders: 1}});
	// priority: different priority gives no order observation; equal (+1 vs +1) does
	const qa = s => set(s.species, ['Quick Attack', 'Protect'], {spread: {nature: s.nature, evs: s.evs}});
	add('priority_differs', 'priority', 'Quick Attack (+1) against Protect (+4): no order observation from that pair',
		team(qa(mine(16)), FILL[0]), team(inc, FILL[1]),
		[turn([use(qa(mine(16)), 'Quick Attack', 1), 'move 1'], [use(inc, 'Flare Blitz', 1), 'move 1'])], {expect: {}});
	add('priority_equal', 'priority', 'Quick Attack against Quick Attack: equal priority, ordered by Speed',
		team(qa(mine(16)), FILL[0]), team(qa(inc), FILL[1]),
		[turn([use(qa(mine(16)), 'Quick Attack', 1), 'move 1'], [use(qa(inc), 'Quick Attack', 1), 'move 1'])], {expect: {orders: 1}});
	// exact speed ties
	const tieInc = listed('Incineroar', 0);
	add('speed_tie_exact', 'speed_ties', 'my Speed equal to their true Speed: whichever moves first, the truth is kept',
		team(set('Incineroar', ['Protect', 'Flare Blitz'], {spread: tieInc}), FILL[0]), team(set('Incineroar', ['Protect', 'Flare Blitz'], {spread: tieInc}), FILL[1]),
		[both], {expect: {orders: 1}});
	add('speed_tie_exact_other_seed', 'speed_ties', 'the same tie with another battle seed (the tie can go the other way)',
		team(set('Incineroar', ['Protect', 'Flare Blitz'], {spread: tieInc}), FILL[0]), team(set('Incineroar', ['Protect', 'Flare Blitz'], {spread: tieInc}), FILL[1]),
		[both], {seed: 7, expect: {orders: 1}});
	// move-order effects: After You and Quash change the order; the turn is not used
	const ay = set('Whimsicott', ['After You', 'Quash', 'Protect'], {evs: {hp: 2, atk: 0, def: 0, spa: 32, spd: 0, spe: 32}, nature: 'Timid'});
	add('after_you_excluded', 'move_order_effects', 'After You moves a Pokémon up: the turn gives no order observation',
		team(mine(0, 'Incineroar'), ay), team(chomp, FILL[1]),
		[turn([use(mine(0, 'Incineroar'), 'Protect'), use(ay, 'After You', -1)], ['move 1', 'move 1'])], {expect: {noOrder: true}});
	add('quash_excluded', 'move_order_effects', 'Quash moves a Pokémon last: the turn gives no order observation',
		team(mine(32, 'Garchomp'), ay), team(inc, FILL[1]),
		[turn([use(mine(32, 'Garchomp'), 'Protect'), use(ay, 'Quash', 1)], ['move 1', 'move 1'])], {expect: {noOrder: true}});
}

// --- damage topics: hits both ways (mine on their hidden Pokémon: its shown HP; theirs on mine: my exact HP); the
// Pokémon not attacking uses Swords Dance (no damage, no protection)
{
	const SD = 'Swords Dance';
	const t1 = (a, b) => [turn([a, 'move 1'], [b, 'move 1'])];
	const kg = set('Kingambit', ['Kowtow Cleave', SD, 'Iron Head'], {spread: listed('Kingambit', 1)});
	const chomp = set('Garchomp', ['Dragon Claw', 'Earthquake', 'Rock Slide', SD], {spread: listed('Garchomp', 2)});
	const rilla = set('Rillaboom', ['Wood Hammer', SD, 'Grassy Glide'], {evs: {hp: 32, atk: 32, def: 0, spa: 0, spd: 2, spe: 0}, nature: 'Adamant'});
	const inc = set('Incineroar', ['Flare Blitz', SD, 'Knock Off'], {spread: listed('Incineroar', 0, 0.3)});
	add('rolls_their_hit', 'damage_rolls', 'their hit on mine: my exact HP loss is one of the values',
		team(rilla, FILL[0]), team(inc, FILL[1]), t1(use(rilla, SD), use(inc, 'Flare Blitz', 1)), {tune: 'theirSpread', expect: {hits: 1}});
	add('rolls_my_hit', 'damage_rolls', 'my hit on theirs: their shown HP before and after',
		team(rilla, FILL[0]), team(inc, FILL[1]), t1(use(rilla, 'Wood Hammer', 1), use(inc, SD)), {expect: {hits: 1}});
	add('rolls_both_ways', 'damage_rolls', 'both hit each other in one turn',
		team(rilla, FILL[0]), team(kg, FILL[1]), t1(use(rilla, 'Wood Hammer', 1), use(kg, 'Iron Head', 1)), {expect: {hits: 2}});
	add('rolls_two_turns', 'damage_rolls', 'two turns of hits: the second narrows what the first left',
		team(rilla, FILL[0]), team(kg, FILL[1]), [...t1(use(rilla, 'Wood Hammer', 1), use(kg, 'Iron Head', 1)),
			...t1(use(rilla, 'Wood Hammer', 1), use(kg, 'Iron Head', 1))], {expect: {hits: 3}});
	const fb = s => set(s.species, ['Frost Breath', SD], {spread: {nature: s.nature, evs: s.evs}});
	add('crit_their_hit', 'critical_hits', 'their Frost Breath always lands a critical hit: the critical values are used',
		team(rilla, FILL[0]), team(fb(chomp), FILL[1]), t1(use(rilla, SD), use(fb(chomp), 'Frost Breath', 1)), {expect: {hits: 1}});
	add('crit_my_hit', 'critical_hits', 'my Frost Breath on theirs: a critical hit on a hidden spread',
		team(fb(rilla), FILL[0]), team(chomp, FILL[1]), t1(use(fb(rilla), 'Frost Breath', 1), use(chomp, SD)), {expect: {hits: 1}});
	add('spread_their_earthquake', 'spread_reduction', 'their Earthquake hits both of mine at 0.75',
		team(rilla, set('Incineroar', [SD])), team(chomp, FILL[1]),
		[turn([use(rilla, SD), 'move 1'], [use(chomp, 'Earthquake'), 'move 1'])], {expect: {hits: 2}});
	const slider = set('Garchomp', ['Rock Slide', SD], {nature: 'Jolly'});
	add('spread_my_rock_slide', 'spread_reduction', 'my Rock Slide hits both of theirs at 0.75',
		team(slider, FILL[0]), team(set('Charizard', [SD, 'Air Slash'], {spread: listed('Charizard', 1)}), set('Talonflame', [SD], {spread: listed('Talonflame', 0)})),
		[turn([use(slider, 'Rock Slide'), 'move 1'], ['move 1', 'move 1'])], {expect: {hits: 2}});
	add('reflect_their_side', 'screens', 'their Reflect against my physical hit',
		team(rilla, FILL[0]), team(inc, FILL[1]), t1(use(rilla, 'Wood Hammer', 1), use(inc, SD)),
		{steps: [{op: 'side', side: 'p2', id: 'reflect'}], expect: {hits: 1}});
	const zard = set('Charizard', ['Heat Wave', SD, 'Air Slash'], {spread: listed('Charizard', 0)});
	add('light_screen_my_side', 'screens', 'my Light Screen against their special hit',
		team(rilla, FILL[0]), team(zard, FILL[1]), t1(use(rilla, SD), use(zard, 'Air Slash', 1)),
		{steps: [{op: 'side', side: 'p1', id: 'lightscreen'}], expect: {hits: 1}});
	add('sun_their_fire', 'weather', 'sun boosts their Fire hit',
		team(rilla, FILL[0]), team(inc, FILL[1]), t1(use(rilla, SD), use(inc, 'Flare Blitz', 1)),
		{steps: [{op: 'weather', id: 'sunnyday'}], tune: 'theirSpread', expect: {hits: 1}});
	const peli = set('Pelipper', ['Hurricane', 'Weather Ball', SD], {nature: 'Modest', evs: {hp: 2, atk: 0, def: 0, spa: 32, spd: 0, spe: 32}});
	add('rain_my_water', 'weather', 'rain boosts my Weather Ball on theirs',
		team(peli, FILL[0]), team(inc, FILL[1]), t1(use(peli, 'Weather Ball', 1), use(inc, SD)),
		{steps: [{op: 'weather', id: 'raindance'}], tune: 'theirSpread', expect: {hits: 1}});
	const pika = set('Pikachu', ['Thunderbolt', SD], {nature: 'Modest', evs: {hp: 2, atk: 0, def: 0, spa: 32, spd: 0, spe: 32}});
	add('electric_terrain_my_hit', 'terrain', 'Electric Terrain boosts my grounded Electric hit',
		team(pika, FILL[1]), team(inc, FILL[0]), t1(use(pika, 'Thunderbolt', 1), use(inc, SD)),
		{steps: [{op: 'terrain', id: 'electricterrain'}], tune: 'theirSpread', expect: {hits: 1}});
	add('grassy_terrain_their_earthquake', 'terrain', 'Grassy Terrain halves their Earthquake',
		team(rilla, set('Incineroar', [SD])), team(chomp, FILL[1]),
		[turn([use(rilla, SD), 'move 1'], [use(chomp, 'Earthquake'), 'move 1'])], {steps: [{op: 'terrain', id: 'grassyterrain'}], expect: {hits: 2}});
	const gho = set('Gholdengo', ['Psyshock', SD, 'Make It Rain'], {spread: listed('Gholdengo', 0)});
	add('psychic_terrain_their_hit', 'terrain', 'Psychic Terrain boosts their grounded Psychic hit',
		team(rilla, FILL[0]), team(gho, FILL[1]), t1(use(rilla, SD), use(gho, 'Psyshock', 1)),
		{steps: [{op: 'terrain', id: 'psychicterrain'}], tune: 'theirSpread', expect: {hits: 1}});
	const lo = set('Garchomp', ['Dragon Claw', SD], {item: 'Life Orb', spread: listed('Garchomp', 1)});
	add('life_orb_their_hit', 'damage_items_abilities', 'their Life Orb (on the sheet)',
		team(rilla, FILL[0]), team(lo, FILL[1]), t1(use(rilla, SD), use(lo, 'Dragon Claw', 1)), {expect: {hits: 1}});
	const cb = set('Kingambit', ['Iron Head', SD], {item: 'Choice Band', spread: listed('Kingambit', 0)});
	add('choice_band_their_hit', 'damage_items_abilities', 'their Choice Band',
		team(rilla, FILL[0]), team(cb, FILL[1]), t1(use(rilla, SD), use(cb, 'Iron Head', 1)), {tune: 'theirSpread', expect: {hits: 1}});
	const chompA = set('Garchomp', ['Dragon Claw', SD], {nature: 'Adamant'});
	const nite = set('Dragonite', [SD, 'Extreme Speed'], {ability: 'Multiscale', spread: listed('Dragonite', 0)});
	add('multiscale_my_hit', 'damage_items_abilities', 'their Multiscale at full HP halves my hit',
		team(chompA, FILL[0]), team(nite, FILL[1]), t1(use(chompA, 'Dragon Claw', 1), use(nite, SD)), {expect: {hits: 1}});
	const chompB = set('Garchomp', ['Dragon Claw', SD], {nature: 'Adamant', item: 'Choice Band'});
	const sash = set('Gengar', [SD, 'Shadow Ball'], {item: 'Focus Sash', spread: listed('Gengar', 0)});
	add('focus_sash_my_hit', 'damage_items_abilities', 'their Focus Sash: a hit that would faint leaves 1 HP',
		team(set('Kingambit', ['Kowtow Cleave', SD], {nature: 'Adamant', item: 'Choice Band'}), FILL[0]), team(sash, FILL[1]),
		t1('move 1 1', use(sash, SD)), {tune: 'theirSpread', expect: {hits: 1}});
	add('dragon_claw_into_sash_other', 'damage_items_abilities', 'a Choice Band hit on a Focus Sash holder that may or may not reach it',
		team(chompB, FILL[0]), team(set('Gengar', [SD, 'Shadow Ball'], {item: 'Focus Sash', spread: listed('Gengar', 1)}), FILL[1]),
		t1(use(chompB, 'Dragon Claw', 1), 'move 1'), {expect: {hits: 1}});
	const seed = set('Rillaboom', ['Bullet Seed', SD], {spread: listed('Rillaboom', 1)});
	add('bullet_seed_their_hit', 'multi_hit', 'their Bullet Seed: the first hit is observed',
		team(set('Incineroar', [SD]), FILL[0]), team(seed, FILL[1]), t1('move 1', use(seed, 'Bullet Seed', 1)), {expect: {hits: 1}});
	const blast = set('Garchomp', ['Rock Blast', SD], {nature: 'Adamant'});
	add('rock_blast_my_hit', 'multi_hit', 'my Rock Blast on theirs: the first hit is observed',
		team(blast, FILL[0]), team(set('Charizard', [SD, 'Air Slash'], {spread: listed('Charizard', 2)}), FILL[1]),
		t1(use(blast, 'Rock Blast', 1), 'move 1'), {expect: {hits: 1}});
	const wing = set('Talonflame', ['Dual Wingbeat', SD], {spread: listed('Talonflame', 0)});
	add('dual_wingbeat_their_hit', 'multi_hit', 'their Dual Wingbeat',
		team(set('Rillaboom', [SD]), FILL[0]), team(wing, FILL[1]), t1('move 1', use(wing, 'Dual Wingbeat', 1)), {expect: {hits: 1}});
	// found by the formal call (3.11 shard s28, run seed 3726142613, game 8; engine/test/calc_hunt3.test.js): my Dual
	// Wingbeat into their Aegislash-Blade (Stance Change on turn 1, at 37 HP), hit 1 to 5%, hit 2 knocks it out and
	// Showdown reverts it to Aegislash: the reference must evaluate (and key its cases by) the Blade forme
	const aero = set('Aerodactyl', ['Dual Wingbeat', 'Protect'], {item: 'Focus Sash', ability: 'Unnerve', nature: 'Jolly',
		evs: {hp: 2, atk: 32, def: 0, spa: 0, spd: 0, spe: 32}});
	const aeg = set('Aegislash', ['Shadow Sneak', SD], {item: 'Life Orb', ability: 'Stance Change', nature: 'Adamant',
		evs: {hp: 27, atk: 32, def: 0, spa: 0, spd: 0, spe: 7}});
	add('found_hunt3_dual_wingbeat_blade_faints', 'multi_hit', 'my Dual Wingbeat into their Aegislash-Blade that faints on hit 2',
		team(aero, FILL[0]), team(aeg, FILL[1]),
		[turn([use(aero, 'Protect'), use(FILL[0], 'Protect')], [use(aeg, 'Shadow Sneak', 1), use(FILL[1], 'Protect')]),
			turn([use(aero, 'Dual Wingbeat', 1), use(FILL[0], 'Protect')], [use(aeg, SD), use(FILL[1], 'Protect')])],
		{steps: [{op: 'hp', slot: 'p2a', hp: 37}], seed: 6, expect: {hits: 1}});
}

function main() {
	const only = (() => {
		const i = process.argv.indexOf('--only');
		return i > 0 ? new Set(process.argv[i + 1].split(',')) : null;
	})();
	const dir = path.dirname(scenarioPath({name: 'x'}));
	fs.mkdirSync(dir, {recursive: true});
	let failed = 0;
	for (const s of S) {
		if (only && !only.has(s.name)) continue;
		try {
			let sc = null;
			for (const v of variants(s)) {
				const x = makeNarrowingScenario({name: v.name, topic: v.topic, description: v.description, setup: v.setup,
					choices: v.choices, expect: v.expect});
				if (!sc) sc = x;
				if (!s.tune) break;
				if (x.expected.events.some(e => !e.reset && e.after.length < e.before.length)) {
					sc = makeNarrowingScenario({name: v.name, topic: v.topic, description: v.description, setup: v.setup,
						choices: v.choices, expect: {...v.expect, ruledOut: true}});
					break;
				}
			}
			const r = runNamed(sc);
			fs.writeFileSync(scenarioPath(sc), JSON.stringify(sc, null, '\t') + '\n');
			const ev = sc.expected.events;
			console.log(`${r.passed ? 'ok  ' : 'FAIL'} ${s.name} (${s.topic}): ${ev.length} observations, ` +
				`${ev.filter(e => e.after.length < e.before.length).length} narrowing${r.passed ? '' : ' ' + JSON.stringify(r.details).slice(0, 600)}`);
			if (!r.passed) failed++;
		} catch (e) {
			failed++;
			console.log(`ERR  ${s.name}: ${String(e.message).slice(0, 600)}`);
		}
	}
	process.exit(failed ? 1 : 0);
}

if (require.main === module) main();
module.exports = {SCENARIOS: S};
