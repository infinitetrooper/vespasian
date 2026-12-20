'use strict';
// Writes and checks the speed scenario suite of check 3.4d (calc/scenarios/speed/<name>.json; unit U9). Every
// expected value comes from the reference (engine/src/reference/speed.js: Showdown's own getStat('spe'),
// getActionSpeed and the queue's resolveAction on copies of the battle), never typed by hand: a definition here
// names only the battle (teams and Showdown state changes, the setup format of engine/src/calc/gen/situation.js).
//
// usage:
//   node engine/tools/calc_speed_scenarios.js write     (re)write the defined scenarios; files not defined here
//                                                      (kept mismatches) are left alone
//   node engine/tools/calc_speed_scenarios.js refresh   re-run the reference for every file from its own setup
//                                                      and rewrite it
//   node engine/tools/calc_speed_scenarios.js check     re-run the reference for every file; exit 1 naming any
//                                                      whose committed values differ
//   node engine/tools/calc_speed_scenarios.js add-situation '<json>'   keep a generated speed situation as a
//        named scenario: {"seed", "index", "name", "topic", "description"} (the differential generator's speed
//        mode, built again from its seed and index; every mismatch found is added and stays)
//
// A speed scenario file:
//   {name, topic, description,
//    setup: {seed, p1, p2, steps}     the battle (engine/src/calc/gen/situation.js)
//    input                            the state reader's output for player p1, true spreads known
//    packed: {input: [int...]}        pack.js's ints, as the binding receives them (the Rust test reads these)
//    handlers: ['kind:id', ...]       every handler that ran in the reference (3.15b coverage)
//    expected: {speeds, order, priority}   referenceSpeeds(battle)}
//
// Exports: DEFINITIONS() -> [definition], makeSpeedScenario(definition), SPEED_DIR.

const fs = require('node:fs');
const path = require('node:path');
const pack = require('../src/calc/pack');
const scen = require('../src/calc/scenarios');
const {buildSituation} = require('../src/calc/gen/situation');
const {set} = require('./calc_scenarios');

const SPEED_DIR = path.join(scen.DIR, 'speed');
const TOPICS = ['tailwind', 'trick_room', 'paralysis', 'speed_items', 'weather_speed_abilities', 'priority_moves',
	'mega_speed', 'speed_abilities', 'speed_stages', 'speed_ties'];
const NAME_RE = /^[a-z0-9][a-z0-9_]*$/;

const FILL = [set('Pikachu', ['Thunderbolt']), set('Raichu', ['Thunderbolt'])];
const fast = {hp: 2, atk: 32, def: 0, spa: 0, spd: 0, spe: 32};

function teams(a, b, c, d, steps = [], seed = 1) {
	return {seed, p1: [a, b, ...FILL], p2: [c, d, ...FILL], steps};
}

// Plain leads (Run Away, no item): moves chosen so the priority list shows the move priorities
const CHOMP = o => set('Garchomp', ['Dragon Claw', 'Protect'], {evs: fast, nature: 'Jolly', ...o});
const GENGAR = o => set('Gengar', ['Shadow Ball', 'Sucker Punch'], {evs: fast, nature: 'Timid', ...o});
const SNORLAX = o => set('Snorlax', ['Body Slam', 'Trick Room'], {evs: {hp: 32, def: 18, spd: 16}, nature: 'Brave', ...o});
const CLEFABLE = o => set('Clefable', ['Moonblast', 'Follow Me'], {evs: {hp: 32, def: 17, spd: 17}, nature: 'Bold', ...o});
const DRAGONITE = o => set('Dragonite', ['Extreme Speed', 'Tailwind'], {evs: fast, nature: 'Adamant', ...o});

/** A definition: name, topic, description, setup. */
const d = (topic, name, description, setup) => ({topic, name, description, setup});

function DEFINITIONS() {
	const out = [];
	// ---- tailwind
	out.push(d('tailwind', 'tailwind_own_side', 'Tailwind on p1 doubles both p1 Pokémon only',
		teams(CHOMP(), CLEFABLE(), GENGAR(), SNORLAX(), [{op: 'side', side: 'p1', id: 'tailwind'}])));
	out.push(d('tailwind', 'tailwind_both_sides', 'Tailwind on both sides',
		teams(CHOMP(), CLEFABLE(), GENGAR(), SNORLAX(), [{op: 'side', side: 'p1', id: 'tailwind'},
			{op: 'side', side: 'p2', id: 'tailwind'}])));
	out.push(d('tailwind', 'tailwind_scarf_paralysis', 'Tailwind with Choice Scarf, then paralysis halves the result last',
		teams(CHOMP({item: 'Choice Scarf'}), CLEFABLE(), GENGAR(), SNORLAX(), [{op: 'side', side: 'p1', id: 'tailwind'},
			{op: 'status', slot: 'p1a', status: 'par'}])));
	out.push(d('tailwind', 'tailwind_under_trick_room', 'Tailwind doubles the Speed; Trick Room then reverses the order',
		teams(CHOMP(), CLEFABLE(), GENGAR(), SNORLAX(), [{op: 'side', side: 'p2', id: 'tailwind'},
			{op: 'pseudo', id: 'trickroom'}])));
	// ---- trick room
	out.push(d('trick_room', 'trick_room_reverses_order', 'Trick Room: the action speed is the negated Speed',
		teams(CHOMP(), CLEFABLE(), GENGAR(), SNORLAX(), [{op: 'pseudo', id: 'trickroom'}])));
	out.push(d('trick_room', 'trick_room_priority_kept', 'Trick Room does not change move priorities (Protect, Extreme Speed, Trick Room -7)',
		teams(DRAGONITE(), SNORLAX(), CHOMP(), GENGAR(), [{op: 'pseudo', id: 'trickroom'}])));
	out.push(d('trick_room', 'trick_room_with_boosts', 'Trick Room with Speed stages on both sides',
		teams(CHOMP(), CLEFABLE(), GENGAR(), SNORLAX(), [{op: 'pseudo', id: 'trickroom'},
			{op: 'boosts', slot: 'p1a', boosts: {spe: 2}}, {op: 'boosts', slot: 'p2b', boosts: {spe: -3}}])));
	out.push(d('trick_room', 'trick_room_paralysis', 'Trick Room with a paralysed Pokémon: slower is first',
		teams(CHOMP(), CLEFABLE(), GENGAR(), SNORLAX(), [{op: 'pseudo', id: 'trickroom'},
			{op: 'status', slot: 'p2a', status: 'par'}])));
	// ---- paralysis
	out.push(d('paralysis', 'paralysis_halves', 'Paralysis halves the Speed (floor)',
		teams(CHOMP(), CLEFABLE(), GENGAR(), SNORLAX(), [{op: 'status', slot: 'p1a', status: 'par'},
			{op: 'status', slot: 'p2b', status: 'par'}])));
	out.push(d('paralysis', 'paralysis_quick_feet', 'Quick Feet: paralysis does not halve; 1.5x instead',
		teams(set('Jolteon', ['Thunderbolt', 'Protect'], {ability: 'Quick Feet', evs: fast}), CLEFABLE(), GENGAR(), SNORLAX(),
			[{op: 'status', slot: 'p1a', status: 'par'}])));
	out.push(d('paralysis', 'paralysis_after_stage', 'Paralysis on an odd Speed after a -1 stage (each step floors)',
		teams(CHOMP(), CLEFABLE(), GENGAR(), SNORLAX(), [{op: 'status', slot: 'p1a', status: 'par'},
			{op: 'boosts', slot: 'p1a', boosts: {spe: -1}}])));
	out.push(d('paralysis', 'paralysis_iron_ball_slow', 'Iron Ball, -6 and paralysis on a slow Pokémon',
		teams(SNORLAX({item: 'Iron Ball'}), CLEFABLE(), GENGAR(), CHOMP(), [{op: 'status', slot: 'p1a', status: 'par'},
			{op: 'boosts', slot: 'p1a', boosts: {spe: -6}}])));
	out.push(d('paralysis', 'paralysis_quick_feet_gastro_acid', 'Quick Feet suppressed by Gastro Acid: paralysis halves again',
		teams(set('Jolteon', ['Thunderbolt', 'Protect'], {ability: 'Quick Feet', evs: fast}), CLEFABLE(), GENGAR(), SNORLAX(),
			[{op: 'status', slot: 'p1a', status: 'par'}, {op: 'volatile', slot: 'p1a', id: 'gastroacid'}])));
	// ---- speed items
	out.push(d('speed_items', 'choice_scarf', 'Choice Scarf 1.5x',
		teams(CHOMP({item: 'Choice Scarf'}), CLEFABLE(), GENGAR({item: 'Choice Scarf'}), SNORLAX())));
	out.push(d('speed_items', 'iron_ball', 'Iron Ball 0.5x',
		teams(CHOMP({item: 'Iron Ball'}), CLEFABLE(), GENGAR(), SNORLAX())));
	out.push(d('speed_items', 'choice_scarf_klutz', 'Klutz: the holder ignores its Choice Scarf',
		teams(CHOMP({item: 'Choice Scarf', ability: 'Klutz'}), CLEFABLE(), GENGAR(), SNORLAX())));
	out.push(d('speed_items', 'items_magic_room', 'Magic Room: Choice Scarf and Iron Ball do nothing',
		teams(CHOMP({item: 'Choice Scarf'}), CLEFABLE({item: 'Iron Ball'}), GENGAR(), SNORLAX(), [{op: 'pseudo', id: 'magicroom'}])));
	out.push(d('speed_items', 'quick_claw', 'Quick Claw: the fractional priority is a random draw',
		teams(SNORLAX({item: 'Quick Claw'}), CLEFABLE(), GENGAR(), CHOMP())));
	out.push(d('speed_items', 'quick_claw_magic_room', 'Quick Claw under Magic Room: no draw',
		teams(SNORLAX({item: 'Quick Claw'}), CLEFABLE(), GENGAR(), CHOMP(), [{op: 'pseudo', id: 'magicroom'}])));
	out.push(d('speed_items', 'scarf_with_stages', 'Choice Scarf with +1 and -2 stages',
		teams(CHOMP({item: 'Choice Scarf'}), CLEFABLE(), GENGAR({item: 'Choice Scarf'}), SNORLAX(),
			[{op: 'boosts', slot: 'p1a', boosts: {spe: 1}}, {op: 'boosts', slot: 'p2a', boosts: {spe: -2}}])));
	// ---- weather speed abilities
	const swimmer = o => set('Basculegion', ['Wave Crash', 'Protect'], {ability: 'Swift Swim', evs: {hp: 2, spa: 32, spe: 32}, nature: 'Modest', ...o});
	const chloro = o => set('Venusaur', ['Grassy Glide', 'Sleep Powder'], {ability: 'Chlorophyll', evs: {hp: 2, spa: 32, spe: 32}, nature: 'Modest', ...o});
	const sandy = o => set('Excadrill', ['High Horsepower', 'Rock Slide'], {ability: 'Sand Rush', evs: fast, nature: 'Jolly', ...o});
	const slushy = o => set('Beartic', ['Icicle Crash', 'Protect'], {ability: 'Slush Rush', evs: fast, nature: 'Jolly', ...o});
	out.push(d('weather_speed_abilities', 'swift_swim_rain', 'Swift Swim doubles in rain',
		teams(swimmer(), CLEFABLE(), GENGAR(), SNORLAX(), [{op: 'weather', id: 'raindance'}])));
	out.push(d('weather_speed_abilities', 'swift_swim_no_rain', 'Swift Swim in sun: no change',
		teams(swimmer(), CLEFABLE(), GENGAR(), SNORLAX(), [{op: 'weather', id: 'sunnyday'}])));
	out.push(d('weather_speed_abilities', 'chlorophyll_sun', 'Chlorophyll doubles in sun',
		teams(chloro(), CLEFABLE(), GENGAR(), SNORLAX(), [{op: 'weather', id: 'sunnyday'}])));
	out.push(d('weather_speed_abilities', 'chlorophyll_desolate_land', 'Chlorophyll doubles in extremely harsh sunlight',
		teams(chloro(), CLEFABLE(), GENGAR(), SNORLAX(), [{op: 'weather', id: 'desolateland'}])));
	out.push(d('weather_speed_abilities', 'swift_swim_primordial_sea', 'Swift Swim doubles in heavy rain',
		teams(swimmer(), CLEFABLE(), GENGAR(), SNORLAX(), [{op: 'weather', id: 'primordialsea'}])));
	out.push(d('weather_speed_abilities', 'sand_rush_sandstorm', 'Sand Rush doubles in a sandstorm',
		teams(sandy(), CLEFABLE(), GENGAR(), SNORLAX(), [{op: 'weather', id: 'sandstorm'}])));
	out.push(d('weather_speed_abilities', 'slush_rush_snow', 'Slush Rush doubles in snow',
		teams(slushy(), CLEFABLE(), GENGAR(), SNORLAX(), [{op: 'weather', id: 'snowscape'}])));
	out.push(d('weather_speed_abilities', 'chlorophyll_cloud_nine', 'Cloud Nine on the field: sun does not double Chlorophyll',
		teams(chloro(), CLEFABLE(), set('Drampa', ['Draco Meteor', 'Protect'], {ability: 'Cloud Nine', evs: fast}), SNORLAX(),
			[{op: 'weather', id: 'sunnyday'}])));
	out.push(d('weather_speed_abilities', 'surge_surfer_electric_terrain', 'Surge Surfer doubles in Electric Terrain',
		teams(set('Raichu-Alola', ['Psychic', 'Protect'], {ability: 'Surge Surfer', evs: fast}), CLEFABLE(), GENGAR(), SNORLAX(),
			[{op: 'terrain', id: 'electricterrain'}])));
	out.push(d('weather_speed_abilities', 'surge_surfer_other_terrain', 'Surge Surfer in Psychic Terrain: no change',
		teams(set('Raichu-Alola', ['Psychic', 'Protect'], {ability: 'Surge Surfer', evs: fast}), CLEFABLE(), GENGAR(), SNORLAX(),
			[{op: 'terrain', id: 'psychicterrain'}])));
	out.push(d('weather_speed_abilities', 'swift_swim_rain_scarf_tailwind', 'Swift Swim, Choice Scarf and Tailwind together',
		teams(swimmer({item: 'Choice Scarf'}), CLEFABLE(), GENGAR(), SNORLAX(), [{op: 'weather', id: 'raindance'},
			{op: 'side', side: 'p1', id: 'tailwind'}])));
	out.push(d('weather_speed_abilities', 'chlorophyll_gastro_acid', 'Chlorophyll suppressed by Gastro Acid in sun',
		teams(chloro(), CLEFABLE(), GENGAR(), SNORLAX(), [{op: 'weather', id: 'sunnyday'},
			{op: 'volatile', slot: 'p1a', id: 'gastroacid'}])));
	// ---- priority moves
	out.push(d('priority_moves', 'priority_base_moves', 'Base move priorities: Protect +4, Extreme Speed +2, Sucker Punch +1, Trick Room -7',
		teams(DRAGONITE(), SNORLAX(), CHOMP(), GENGAR())));
	out.push(d('priority_moves', 'prankster_status_moves', 'Prankster: +1 for status moves only',
		teams(set('Whimsicott', ['Tailwind', 'Moonblast', 'Encore', 'Protect'], {ability: 'Prankster', evs: fast}), CLEFABLE(),
			GENGAR(), SNORLAX())));
	out.push(d('priority_moves', 'gale_wings_full_hp', 'Gale Wings: +1 for Flying moves at full HP',
		teams(set('Talonflame', ['Brave Bird', 'Tailwind', 'Flare Blitz', 'Protect'], {ability: 'Gale Wings', evs: fast}), CLEFABLE(),
			GENGAR(), SNORLAX())));
	out.push(d('priority_moves', 'gale_wings_not_full_hp', 'Gale Wings below full HP: no boost',
		teams(set('Talonflame', ['Brave Bird', 'Tailwind', 'Flare Blitz', 'Protect'], {ability: 'Gale Wings', evs: fast}), CLEFABLE(),
			GENGAR(), SNORLAX(), [{op: 'hp', slot: 'p1a', hp: 100}])));
	out.push(d('priority_moves', 'grassy_glide_grassy_terrain', 'Grassy Glide +1 in Grassy Terrain for a grounded user',
		teams(chloro(), set('Rillaboom', ['Grassy Glide', 'Fake Out'], {evs: fast}), GENGAR(), SNORLAX(), [{op: 'terrain', id: 'grassyterrain'}])));
	out.push(d('priority_moves', 'grassy_glide_not_grounded', 'Grassy Glide in Grassy Terrain for a Flying-type user: no boost',
		teams(set('Rillaboom', ['Grassy Glide', 'Fake Out'], {evs: fast}), CLEFABLE(), GENGAR(), SNORLAX(),
			[{op: 'terrain', id: 'grassyterrain'}, {op: 'types', slot: 'p1a', types: ['Grass', 'Flying']}])));
	out.push(d('priority_moves', 'grassy_glide_no_terrain', 'Grassy Glide without terrain: priority 0',
		teams(set('Rillaboom', ['Grassy Glide', 'Fake Out'], {evs: fast}), CLEFABLE(), GENGAR(), SNORLAX())));
	out.push(d('priority_moves', 'stall_fractional', 'Stall: fractional priority -0.1 on every move',
		teams(set('Sableye', ['Foul Play', 'Protect', 'Fake Out'], {ability: 'Stall', evs: fast}), CLEFABLE(), GENGAR(), SNORLAX())));
	out.push(d('priority_moves', 'quick_draw_random', 'Quick Draw: a random draw for attacking moves, none for status moves',
		teams(set('Slowbro-Galar', ['Shell Side Arm', 'Trick Room', 'Protect'], {ability: 'Quick Draw', evs: fast}), CLEFABLE(),
			GENGAR(), SNORLAX())));
	out.push(d('priority_moves', 'prankster_gastro_acid', 'Prankster suppressed by Gastro Acid: no boost',
		teams(set('Whimsicott', ['Tailwind', 'Moonblast'], {ability: 'Prankster', evs: fast}), CLEFABLE(), GENGAR(), SNORLAX(),
			[{op: 'volatile', slot: 'p1a', id: 'gastroacid'}])));
	// ---- mega evolution
	out.push(d('mega_speed', 'mega_before', 'Gengar holding Gengarite before Mega Evolving (base 110 Speed)',
		teams(GENGAR({item: 'Gengarite'}), CLEFABLE(), CHOMP(), SNORLAX())));
	out.push(d('mega_speed', 'mega_after', 'Mega Gengar after Mega Evolution (base 130 Speed)',
		teams(GENGAR({item: 'Gengarite'}), CLEFABLE(), CHOMP(), SNORLAX(), [{op: 'mega', slot: 'p1a'}])));
	out.push(d('mega_speed', 'mega_slower', 'Mega Evolution lowering Speed (Ampharos: base 55, Mega Ampharos 45)',
		teams(set('Ampharos', ['Thunderbolt', 'Protect'], {item: 'Ampharosite', evs: {hp: 2, spa: 32, spe: 32}}), CLEFABLE(),
			CHOMP(), SNORLAX(), [{op: 'mega', slot: 'p1a'}])));
	out.push(d('mega_speed', 'mega_with_tailwind', 'Mega Aerodactyl with Tailwind and a +1 stage',
		teams(set('Aerodactyl', ['Rock Slide', 'Tailwind'], {item: 'Aerodactylite', evs: fast, nature: 'Jolly'}), CLEFABLE(),
			CHOMP(), SNORLAX(), [{op: 'mega', slot: 'p1a'}, {op: 'side', side: 'p1', id: 'tailwind'},
				{op: 'boosts', slot: 'p1a', boosts: {spe: 1}}])));
	// ---- other speed abilities
	out.push(d('speed_abilities', 'quick_feet_status', 'Quick Feet with a burn: 1.5x',
		teams(set('Jolteon', ['Thunderbolt', 'Protect'], {ability: 'Quick Feet', evs: fast}), CLEFABLE(), GENGAR(), SNORLAX(),
			[{op: 'status', slot: 'p1a', status: 'brn'}])));
	out.push(d('speed_abilities', 'quick_feet_no_status', 'Quick Feet without a status: no change',
		teams(set('Jolteon', ['Thunderbolt', 'Protect'], {ability: 'Quick Feet', evs: fast}), CLEFABLE(), GENGAR(), SNORLAX())));
	out.push(d('speed_abilities', 'slow_start_active', 'Slow Start halves the Speed while its counter runs',
		teams(set('Regigigas', ['Body Slam', 'Protect'], {ability: 'Slow Start', evs: fast}), CLEFABLE(), GENGAR(), CHOMP())));
	out.push(d('speed_abilities', 'unburden_item_used', 'Unburden after the item is used up: 2x',
		teams(set('Sceptile', ['Leaf Storm', 'Protect'], {ability: 'Unburden', item: 'Sitrus Berry', evs: fast}), CLEFABLE(),
			GENGAR(), SNORLAX(), [{op: 'hp', slot: 'p1a', hp: 50}, {op: 'useItem', slot: 'p1a'}])));
	out.push(d('speed_abilities', 'unburden_item_regained', 'Unburden\'s volatile with an item held again: no change',
		teams(set('Sceptile', ['Leaf Storm', 'Protect'], {ability: 'Unburden', item: 'Sitrus Berry', evs: fast}), CLEFABLE(),
			GENGAR(), SNORLAX(), [{op: 'hp', slot: 'p1a', hp: 50}, {op: 'useItem', slot: 'p1a'},
				{op: 'item', slot: 'p1a', item: 'Leftovers'}])));
	out.push(d('speed_abilities', 'unburden_gastro_acid', 'Unburden\'s volatile while the ability is suppressed: no change',
		teams(set('Sceptile', ['Leaf Storm', 'Protect'], {ability: 'Unburden', item: 'Sitrus Berry', evs: fast}), CLEFABLE(),
			GENGAR(), SNORLAX(), [{op: 'hp', slot: 'p1a', hp: 50}, {op: 'useItem', slot: 'p1a'},
				{op: 'volatile', slot: 'p1a', id: 'gastroacid'}])));
	out.push(d('speed_abilities', 'speed_stack_near_cap', 'Swift Swim, Tailwind, Unburden\'s volatile and +6 together (Speed past 9,000)',
		teams(set('Regieleki', ['Thunderbolt', 'Protect'], {ability: 'Swift Swim', evs: fast, nature: 'Timid'}), CLEFABLE(), GENGAR(),
			SNORLAX(), [{op: 'weather', id: 'raindance'}, {op: 'side', side: 'p1', id: 'tailwind'},
				{op: 'volatile', slot: 'p1a', id: 'unburden'}, {op: 'boosts', slot: 'p1a', boosts: {spe: 6}}])));
	// ---- stages and ties
	for (const st of [-6, -4, -1, 1, 3, 6]) {
		out.push(d('speed_stages', `speed_stage_${st < 0 ? `minus${-st}` : `plus${st}`}`, `Speed stage ${st}`,
			teams(CHOMP(), CLEFABLE(), GENGAR(), SNORLAX(), [{op: 'boosts', slot: 'p1a', boosts: {spe: st}}])));
	}
	out.push(d('speed_ties', 'speed_tie_mirror', 'Two identical Pokémon: an exact tie (listed in slot order)',
		teams(CHOMP(), CLEFABLE(), CHOMP(), SNORLAX())));
	out.push(d('speed_ties', 'speed_tie_trick_room', 'An exact tie under Trick Room',
		teams(CHOMP(), CLEFABLE(), CHOMP(), SNORLAX(), [{op: 'pseudo', id: 'trickroom'}])));
	// after formal run 2 (3.2 seed 1078490747, the Clefable mirror): two Unaware holders of equal Speed tie on the
	// ModifyBoost event every Speed read runs, and Showdown shuffles the tie; the reference walks every order
	out.push(d('speed_ties', 'speed_tie_unaware_handlers', 'Two Unaware Clefable of equal Speed: their ModifyBoost handlers tie (every order walked)',
		teams(CLEFABLE({ability: 'Unaware'}), CHOMP(), CLEFABLE({ability: 'Unaware'}), SNORLAX())));
	return out;
}

const {Dex} = require('pokemon-showdown');
const DEX = Dex.mod('champions');
const inData = x => x.exists && !x.isNonstandard;

/** Refuses a set with anything outside the Champions data (as engine/tools/calc_scenarios.js does). */
function checkSets(name, setup) {
	for (const s of [...setup.p1, ...setup.p2]) {
		const bad = [];
		if (!inData(DEX.species.get(s.species))) bad.push(`species ${s.species}`);
		if (!inData(DEX.abilities.get(s.ability))) bad.push(`ability ${s.ability}`);
		if (s.item && !inData(DEX.items.get(s.item))) bad.push(`item ${s.item}`);
		for (const m of s.moves) if (!inData(DEX.moves.get(m))) bad.push(`move ${m}`);
		if (bad.length) throw new Error(`speed scenario ${name}: not in the Champions data: ${bad.join(', ')}`);
	}
}

/** A speed scenario file's object: the battle is built, read, packed and run through the reference. */
function makeSpeedScenario({name, topic, description = '', setup}) {
	if (!NAME_RE.test(name)) throw new Error(`speed scenario name ${JSON.stringify(name)}: lower case, digits and _ only`);
	if (!TOPICS.includes(topic)) throw new Error(`speed scenario ${name}: unknown topic ${topic}`);
	checkSets(name, setup);
	const {referenceSpeedsTraced} = require('../src/reference/speed');
	const {game, battle} = buildSituation(setup);
	const before = JSON.stringify(battle.toJSON());
	const ref = referenceSpeedsTraced(battle);
	const input = game.factInput('p1', {trueSpreads: true});
	if (JSON.stringify(battle.toJSON()) !== before) throw new Error(`speed scenario ${name}: the battle changed while it was read`);
	if (input.sides.p1.illusion || input.sides.p2.illusion) throw new Error(`speed scenario ${name}: a possible Illusion (not computed)`);
	const packed = pack.packState(input);
	if (packed.strings.length) throw new Error(`speed scenario ${name}: strings outside the dictionary: ${packed.strings.join(', ')}`);
	const {handlers, ...expected} = ref;
	return {name, topic, description, setup, input, packed: {input: Array.from(packed.ints)}, handlers, expected};
}

function scenarioPath(s) {
	return path.join(SPEED_DIR, `${s.name}.json`);
}

/** The file text: scenarios.js's format, with the top-level `handlers` list kept a list (one line). */
function format(s) {
	const {handlers, expected, ...rest} = s;
	const text = scen.format({...rest, handlers: '@@HANDLERS@@', expected});
	return text.replace('"@@HANDLERS@@"', JSON.stringify(handlers));
}

function writeOne(s) {
	fs.mkdirSync(SPEED_DIR, {recursive: true});
	fs.writeFileSync(scenarioPath(s), format(s));
	return scenarioPath(s);
}

function main(argv) {
	const cmd = argv[0];
	if (cmd === 'write') {
		const names = new Set();
		for (const def of DEFINITIONS()) {
			if (names.has(def.name)) throw new Error(`speed scenario ${def.name} defined twice`);
			names.add(def.name);
			writeOne(makeSpeedScenario(def));
		}
		process.stdout.write(`wrote ${names.size} speed scenarios to ${path.relative(process.cwd(), SPEED_DIR)}\n`);
		return 0;
	}
	if (cmd === 'refresh' || cmd === 'check') {
		const differ = [];
		for (const s of scen.loadAll(SPEED_DIR)) {
			const fresh = makeSpeedScenario(s);
			const text = format(fresh);
			if (cmd === 'refresh') writeOne(fresh);
			else if (fs.readFileSync(scenarioPath(s), 'utf8') !== text) differ.push(s.name);
		}
		if (differ.length) {
			process.stderr.write(`speed scenarios differ from a fresh reference run: ${differ.join(', ')}\n`);
			return 1;
		}
		process.stdout.write(`speed scenarios: ${cmd === 'refresh' ? 'refreshed' : 'every file is up to date'}\n`);
		return 0;
	}
	if (cmd === 'add-situation') {
		const a = JSON.parse(argv[1]);
		const {makeSituation} = require('../src/calc/gen/differential');
		const sit = makeSituation({seed: a.seed, index: a.index, mode: 'speed', ported: !!a.ported});
		const p = writeOne(makeSpeedScenario({name: a.name, topic: a.topic,
			description: a.description || `differential speed situation seed ${a.seed} index ${a.index}`, setup: sit.setup}));
		process.stdout.write(`wrote ${p}\n`);
		return 0;
	}
	process.stderr.write('usage: node engine/tools/calc_speed_scenarios.js write | refresh | check | add-situation <json>\n');
	return 2;
}

module.exports = {DEFINITIONS, makeSpeedScenario, SPEED_DIR, TOPICS};

if (require.main === module) process.exitCode = main(process.argv.slice(2));
