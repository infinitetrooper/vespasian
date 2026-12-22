'use strict';
// Writes and checks the scenario suite of check 3.1 (calc/scenarios/<category>/<name>.json; decisions.md, "Made
// during build", row "Phase 3 scenario files"). Every expected value comes from the reference (Showdown's own
// damage function on a copy of the battle, engine/src/reference/damage.js), never typed by hand: a definition
// here names only the battle (teams and Showdown state changes) and the attack.
//
// usage:
//   node engine/tools/calc_scenarios.js write [category ...]   (re)write the defined scenarios (all, or those
//                                                              categories); files not defined here (kept
//                                                              mismatches) are left alone
//   node engine/tools/calc_scenarios.js refresh                re-run the reference for every file from its own
//                                                              setup and rewrite it (after a layout change)
//   node engine/tools/calc_scenarios.js check                  re-run the reference for every file; exit 1 naming
//                                                              any whose committed values differ (3.1d)
//   node engine/tools/calc_scenarios.js add-situation '<json>' keep a generated situation as a named scenario:
//        {"seed", "index", "mode"?, "plain"?, "ported"?, "name", "category", "description"}  (the differential generator's
//        situation, built again from its seed and index; 3.1: every mismatch found is added and stays)
//
// Exports: DEFINITIONS() -> [definition], set(...) (a Showdown set for a definition).

const fs = require('node:fs');
const path = require('node:path');
const scen = require('../src/calc/scenarios');

// ---------------------------------------------------------------------------------------------------------
// Building blocks. Abilities and items: ones with no handler-table row (calc/data/handler-rows.json), so the
// core categories test the core formula alone; checked when written (the tool refuses a core scenario in which
// the reference ran any handler-table row).

const PLAIN_ABILITY = 'Run Away';
const NEUTRAL = 'Serious';

/** A Showdown set. o: {item, ability, nature, evs (Stat Points), level, gender}. */
function set(species, moves, o = {}) {
	return {
		name: '', species, item: o.item || '', ability: o.ability || PLAIN_ABILITY, moves,
		nature: o.nature || NEUTRAL, gender: o.gender || '',
		evs: {hp: 0, atk: 0, def: 0, spa: 0, spd: 0, spe: 0, ...(o.evs || {hp: 2, atk: 32, def: 0, spa: 0, spd: 0, spe: 32})},
		ivs: {hp: 31, atk: 31, def: 31, spa: 31, spd: 31, spe: 31}, level: o.level || 50,
	};
}

const FILL = [set('Pikachu', ['Thunderbolt']), set('Raichu', ['Thunderbolt'])];

/** A setup: p1 leads a, b; p2 leads c, d. */
function teams(a, b, c, d, steps = [], seed = 1) {
	return {seed, p1: [a, b, ...FILL], p2: [c, d, ...FILL], steps};
}

const toID = s => String(s || '').toLowerCase().replace(/[^a-z0-9]+/g, '');

/** A one-attack definition: attacker p1a's move into target (default p2a). */
function def(category, name, description, setup, move, {attacker = 'p1a', target = 'p2a', hit = 1} = {}) {
	return {category, name, description, setup, attacker, target, move: toID(move), hit};
}

// Bulky, plain defaults
const CHOMP = (moves = ['Dragon Claw', 'Earthquake', 'Rock Slide', 'Crunch'], o) => set('Garchomp', moves, o);
const GENGAR = (moves = ['Sludge Bomb', 'Shadow Ball', 'Dazzling Gleam', 'Thunderbolt'], o) =>
	set('Gengar', moves, {evs: {hp: 2, spa: 32, spe: 32}, nature: 'Timid', ...o});
const SNORLAX = (moves = ['Body Slam'], o) => set('Snorlax', moves, {evs: {hp: 32, def: 18, spd: 16}, ...o});
const METAGROSS = (moves = ['Iron Head'], o) => set('Metagross', moves, {evs: {hp: 32, atk: 32, def: 2}, nature: 'Adamant', ...o});
const CLEFABLE = (moves = ['Moonblast'], o) => set('Clefable', moves, {evs: {hp: 32, def: 17, spd: 17}, nature: 'Bold', ...o});

// ---------------------------------------------------------------------------------------------------------
// Definitions, by category (U4: the core formula's categories)

function boosts() {
	const out = [];
	for (let st = -6; st <= 6; st++) {
		const sign = st < 0 ? `minus${-st}` : st > 0 ? `plus${st}` : 'zero';
		out.push(def('boosts', `boosts_attack_${sign}`, `Physical attack at Attack stage ${st} (calculateStat's boost table)`,
			teams(CHOMP(), GENGAR(), SNORLAX(), CLEFABLE(), st ? [{op: 'boosts', slot: 'p1a', boosts: {atk: st}}] : []),
			'Dragon Claw'));
		if (st === 0) continue;
		out.push(def('boosts', `boosts_defense_${sign}`, `Physical attack into Defense stage ${st}`,
			teams(CHOMP(), GENGAR(), SNORLAX(), CLEFABLE(), [{op: 'boosts', slot: 'p2a', boosts: {def: st}}]),
			'Dragon Claw'));
		out.push(def('boosts', `boosts_spatk_${sign}`, `Special attack at Sp. Atk stage ${st}`,
			teams(GENGAR(), CHOMP(), SNORLAX(), CLEFABLE(), [{op: 'boosts', slot: 'p1a', boosts: {spa: st}}]),
			'Sludge Bomb'));
		out.push(def('boosts', `boosts_spdef_${sign}`, `Special attack into Sp. Def stage ${st}`,
			teams(GENGAR(), CHOMP(), SNORLAX(), CLEFABLE(), [{op: 'boosts', slot: 'p2a', boosts: {spd: st}}]),
			'Sludge Bomb'));
		out.push(def('boosts', `boosts_accuracy_${sign}`, `Rock Slide (95% accurate) at accuracy stage ${st}`,
			teams(CHOMP(), GENGAR(), SNORLAX(), CLEFABLE(), [{op: 'boosts', slot: 'p1a', boosts: {accuracy: st}}]),
			'Rock Slide'));
		out.push(def('boosts', `boosts_evasion_${sign}`, `Rock Slide into evasion stage ${st}`,
			teams(CHOMP(), GENGAR(), SNORLAX(), CLEFABLE(), [{op: 'boosts', slot: 'p2a', boosts: {evasion: st}}]),
			'Rock Slide'));
	}
	out.push(def('boosts', 'boosts_attack_and_defense_both', 'Attack +2 into Defense +1 at once',
		teams(CHOMP(), GENGAR(), SNORLAX(), CLEFABLE(), [{op: 'boosts', slot: 'p1a', boosts: {atk: 2}},
			{op: 'boosts', slot: 'p2a', boosts: {def: 1}}]), 'Dragon Claw'));
	out.push(def('boosts', 'boosts_accuracy_and_evasion_clamped', 'Accuracy +6 against evasion -6: the stage is clamped to +6',
		teams(CHOMP(), GENGAR(), SNORLAX(), CLEFABLE(), [{op: 'boosts', slot: 'p1a', boosts: {accuracy: 6}},
			{op: 'boosts', slot: 'p2a', boosts: {evasion: -6}}]), 'Rock Slide'));
	out.push(def('boosts', 'boosts_accuracy_cancels_evasion', 'Accuracy +2 against evasion +2: no change',
		teams(CHOMP(), GENGAR(), SNORLAX(), CLEFABLE(), [{op: 'boosts', slot: 'p1a', boosts: {accuracy: 2}},
			{op: 'boosts', slot: 'p2a', boosts: {evasion: 2}}]), 'Rock Slide'));
	out.push(def('boosts', 'boosts_ignored_stat_physical', 'Sp. Atk +6 does not change a physical attack',
		teams(CHOMP(), GENGAR(), SNORLAX(), CLEFABLE(), [{op: 'boosts', slot: 'p1a', boosts: {spa: 6}}]), 'Dragon Claw'));
	out.push(def('boosts', 'boosts_always_hits_with_evasion', 'Aerial Ace never misses: evasion +6 has no effect on accuracy',
		teams(CHOMP(['Aerial Ace']), GENGAR(), SNORLAX(), CLEFABLE(), [{op: 'boosts', slot: 'p2a', boosts: {evasion: 6}}]),
		'Aerial Ace'));
	return out;
}

function criticalHits() {
	const out = [];
	const base = (steps, attacker = CHOMP(), move = 'Dragon Claw') => teams(attacker, GENGAR(), SNORLAX(), CLEFABLE(), steps);
	out.push(def('critical_hits', 'crit_physical_plain', 'Critical hit, no stages', base([]), 'Dragon Claw'));
	out.push(def('critical_hits', 'crit_special_plain', 'Critical hit on a special move',
		teams(GENGAR(), CHOMP(), SNORLAX(), CLEFABLE(), []), 'Sludge Bomb'));
	for (const st of [-1, -3, -6]) {
		out.push(def('critical_hits', `crit_ignores_attack_minus${-st}`, `A critical hit ignores Attack stage ${st}`,
			base([{op: 'boosts', slot: 'p1a', boosts: {atk: st}}]), 'Dragon Claw'));
	}
	for (const st of [1, 3, 6]) {
		out.push(def('critical_hits', `crit_ignores_defense_plus${st}`, `A critical hit ignores Defense stage +${st}`,
			base([{op: 'boosts', slot: 'p2a', boosts: {def: st}}]), 'Dragon Claw'));
	}
	out.push(def('critical_hits', 'crit_keeps_attack_plus2', 'A critical hit keeps Attack +2',
		base([{op: 'boosts', slot: 'p1a', boosts: {atk: 2}}]), 'Dragon Claw'));
	out.push(def('critical_hits', 'crit_keeps_defense_minus2', 'A critical hit keeps Defense -2',
		base([{op: 'boosts', slot: 'p2a', boosts: {def: -2}}]), 'Dragon Claw'));
	out.push(def('critical_hits', 'crit_ignores_spatk_minus2', 'A critical hit ignores Sp. Atk stage -2',
		teams(GENGAR(), CHOMP(), SNORLAX(), CLEFABLE(), [{op: 'boosts', slot: 'p1a', boosts: {spa: -2}}]), 'Sludge Bomb'));
	out.push(def('critical_hits', 'crit_ignores_spdef_plus2', 'A critical hit ignores Sp. Def stage +2',
		teams(GENGAR(), CHOMP(), SNORLAX(), CLEFABLE(), [{op: 'boosts', slot: 'p2a', boosts: {spd: 2}}]), 'Sludge Bomb'));
	out.push(def('critical_hits', 'crit_mixed_stages', 'Attack -1 and Defense +1 both ignored on a critical hit, used without',
		base([{op: 'boosts', slot: 'p1a', boosts: {atk: -1}}, {op: 'boosts', slot: 'p2a', boosts: {def: 1}}]), 'Dragon Claw'));
	out.push(def('critical_hits', 'crit_spread_move', 'A critical hit on a spread move (spread reduction then 1.5x)',
		base([]), 'Rock Slide', {target: 'p2b'}));
	out.push(def('critical_hits', 'crit_super_effective', 'A critical hit that is super effective',
		teams(CHOMP(), GENGAR(), set('Dragonite', ['Extreme Speed'], {evs: {hp: 32, def: 32}}), CLEFABLE(), []), 'Dragon Claw'));
	out.push(def('critical_hits', 'crit_resisted', 'A critical hit that is resisted',
		teams(CHOMP(), GENGAR(), METAGROSS(), CLEFABLE(), []), 'Dragon Claw'));
	out.push(def('critical_hits', 'crit_weak_attack_minimum', 'A weak resisted hit: the values reach the minimum of 1',
		teams(set('Pikachu', ['Nuzzle'], {evs: {atk: 0}, nature: 'Modest'}), GENGAR(),
			set('Snorlax', ['Body Slam'], {evs: {hp: 32, def: 32}, nature: 'Impish'}), CLEFABLE(),
			[{op: 'boosts', slot: 'p1a', boosts: {atk: -6}}, {op: 'boosts', slot: 'p2a', boosts: {def: 6}}]), 'Nuzzle'));
	return out;
}

function stab() {
	const out = [];
	// one Pokémon of each type using a move of its type (same-type bonus), and the same move from one without it
	const BY_TYPE = [
		['Bug', 'Scizor', 'X-Scissor', 'phys'], ['Dark', 'Kingambit', 'Crunch', 'phys'],
		['Dragon', 'Dragonite', 'Dragon Claw', 'phys'], ['Electric', 'Raichu', 'Thunderbolt', 'spec'],
		['Fairy', 'Sylveon', 'Moonblast', 'spec'], ['Fighting', 'Lucario', 'Close Combat', 'phys'],
		['Fire', 'Arcanine', 'Flamethrower', 'spec'], ['Flying', 'Corviknight', 'Drill Peck', 'phys'],
		['Ghost', 'Gengar', 'Shadow Ball', 'spec'], ['Grass', 'Venusaur', 'Energy Ball', 'spec'],
		['Ground', 'Garchomp', 'Earthquake', 'phys'], ['Ice', 'Glalie', 'Ice Beam', 'spec'],
		['Normal', 'Snorlax', 'Body Slam', 'phys'], ['Poison', 'Gengar', 'Sludge Bomb', 'spec'],
		['Psychic', 'Alakazam', 'Psychic', 'spec'], ['Rock', 'Tyranitar', 'Rock Slide', 'phys'],
		['Steel', 'Metagross', 'Iron Head', 'phys'], ['Water', 'Gyarados', 'Waterfall', 'phys'],
	];
	for (const [type, species, move, kind] of BY_TYPE) {
		const evs = kind === 'phys' ? {hp: 2, atk: 32, spe: 32} : {hp: 2, spa: 32, spe: 32};
		const target = set('Blastoise', ['Protect'], {evs: {hp: 32, def: 17, spd: 17}});
		out.push(def('stab', `stab_${toID(type)}_${toID(species)}`, `${species} (${type}) using ${move}: same-type bonus 1.5x`,
			teams(set(species, [move], {evs}), GENGAR(), target, SNORLAX(), []), move));
	}
	out.push(def('stab', 'stab_none_offtype_physical', 'Garchomp using Iron Head: no same-type bonus',
		teams(CHOMP(['Iron Head']), GENGAR(), SNORLAX(), CLEFABLE(), []), 'Iron Head'));
	out.push(def('stab', 'stab_none_offtype_special', 'Gengar using Thunderbolt: no same-type bonus',
		teams(GENGAR(), CHOMP(), SNORLAX(), CLEFABLE(), []), 'Thunderbolt'));
	// after Mega Evolution: the Mega form's types (Showdown's own runMegaEvo; the Mega's own ability is swapped
	// for a plain one so only the type change is tested)
	const MEGA = [
		['Charizard', 'Charizardite X', 'Dragon Claw', 'phys', 'Charizard-Mega-X gains Dragon'],
		['Ampharos', 'Ampharosite', 'Dragon Pulse', 'spec', 'Ampharos-Mega gains Dragon'],
		['Gyarados', 'Gyaradosite', 'Crunch', 'phys', 'Gyarados-Mega gains Dark'],
		['Altaria', 'Altarianite', 'Dazzling Gleam', 'spec', 'Altaria-Mega gains Fairy'],
		['Lopunny', 'Lopunnite', 'Close Combat', 'phys', 'Lopunny-Mega gains Fighting'],
		['Pinsir', 'Pinsirite', 'Aerial Ace', 'phys', 'Pinsir-Mega gains Flying'],
		['Meganium', 'Meganiumite', 'Dazzling Gleam', 'spec', 'Meganium-Mega gains Fairy'],
		['Gyarados', 'Gyaradosite', 'Waterfall', 'phys', 'Gyarados-Mega keeps Water'],
	];
	for (const [species, stone, move, kind, why] of MEGA) {
		const evs = kind === 'phys' ? {hp: 2, atk: 32, spe: 32} : {hp: 2, spa: 32, spe: 32};
		const mon = () => set(species, [move], {item: stone, evs});
		const tag = `${toID(species)}_${toID(move)}`;
		out.push(def('stab', `stab_mega_after_${tag}`, `${why}: ${move} after Mega Evolution`,
			teams(mon(), GENGAR(), SNORLAX(), CLEFABLE(), [{op: 'mega', slot: 'p1a'},
				{op: 'ability', slot: 'p1a', ability: PLAIN_ABILITY}]), move));
		out.push(def('stab', `stab_mega_before_${tag}`, `${species} before Mega Evolution using ${move}`,
			teams(mon(), GENGAR(), SNORLAX(), CLEFABLE(), []), move));
	}
	out.push(def('stab', 'stab_added_type_grass', 'An added type (Forest\'s Curse) gives the same-type bonus to Grass moves',
		teams(CHOMP(['Seed Bomb']), GENGAR(), SNORLAX(), CLEFABLE(), [{op: 'addType', slot: 'p1a', type: 'Grass'}]), 'Seed Bomb'));
	out.push(def('stab', 'stab_added_type_ghost', 'An added type (Trick-or-Treat) gives the same-type bonus to Ghost moves',
		teams(set('Snorlax', ['Shadow Punch']), GENGAR(), METAGROSS(), CLEFABLE(), [{op: 'addType', slot: 'p1a', type: 'Ghost'}]),
		'Shadow Punch'));
	out.push(def('stab', 'stab_changed_types', 'Types changed to Fire: Dragon Claw loses its bonus, Fire Fang gains it',
		teams(CHOMP(['Fire Fang']), GENGAR(), SNORLAX(), CLEFABLE(), [{op: 'types', slot: 'p1a', types: ['Fire']}]), 'Fire Fang'));
	return out;
}

function typeImmunities() {
	const out = [];
	const IMMUNE = [
		['Normal', 'Body Slam', 'Snorlax', 'Gengar'], ['Fighting', 'Close Combat', 'Lucario', 'Gengar'],
		['Ghost', 'Shadow Ball', 'Gengar', 'Snorlax'], ['Electric', 'Thunderbolt', 'Raichu', 'Garchomp'],
		['Ground', 'Earthquake', 'Garchomp', 'Corviknight'], ['Poison', 'Sludge Bomb', 'Gengar', 'Metagross'],
		['Psychic', 'Psychic', 'Alakazam', 'Kingambit'], ['Dragon', 'Dragon Claw', 'Garchomp', 'Sylveon'],
	];
	for (const [type, move, user, target] of IMMUNE) {
		out.push(def('type_immunities', `immune_${toID(type)}_into_${toID(target)}`, `${type} (${move}) into ${target}: immune`,
			teams(set(user, [move]), CHOMP(), set(target, ['Protect']), CLEFABLE(), []), move));
	}
	out.push(def('type_immunities', 'immune_dual_type_fighting_into_ghost_steel', 'Fighting into a Ghost/Steel: immune even though Steel is weak',
		teams(set('Lucario', ['Close Combat']), CHOMP(), set('Aegislash', ['Protect']), CLEFABLE(), []), 'Close Combat'));
	out.push(def('type_immunities', 'immune_ground_into_normal_flying', 'Ground into a Normal/Flying: not grounded',
		teams(CHOMP(), GENGAR(), set('Staraptor', ['Protect']), CLEFABLE(), []), 'Earthquake'));
	out.push(def('type_immunities', 'immune_added_ghost_type', 'Normal into a target given the Ghost type (Trick-or-Treat): immune',
		teams(set('Snorlax', ['Body Slam']), CHOMP(), METAGROSS(), CLEFABLE(), [{op: 'addType', slot: 'p2a', type: 'Ghost'}]),
		'Body Slam'));
	out.push(def('type_immunities', 'immune_changed_type_flying', 'Ground into a target whose type was changed to Flying: immune',
		teams(CHOMP(), GENGAR(), SNORLAX(), CLEFABLE(), [{op: 'types', slot: 'p2a', types: ['Flying']}]), 'Earthquake'));
	out.push(def('type_immunities', 'immune_status_move_thunder_wave_into_ground', 'A status move into an immune type (Thunder Wave into Garchomp): immune',
		teams(set('Raichu', ['Thunder Wave']), GENGAR(), CHOMP(), CLEFABLE(), []), 'Thunder Wave'));
	out.push(def('type_immunities', 'nodamage_status_move_thunder_wave', 'A status move into a type that is not immune: no damage value',
		teams(set('Raichu', ['Thunder Wave']), GENGAR(), SNORLAX(), CLEFABLE(), []), 'Thunder Wave'));
	out.push(def('type_immunities', 'nodamage_status_move_will_o_wisp_into_fire', 'Will-O-Wisp into a Fire type: getDamage gives no value (not a type immunity)',
		teams(set('Gengar', ['Will-O-Wisp']), CHOMP(), set('Arcanine', ['Protect']), CLEFABLE(), []), 'Will-O-Wisp'));
	out.push(def('type_immunities', 'effectiveness_double_weak', 'Ice into Garchomp: four times (typeMod 2)',
		teams(set('Glalie', ['Ice Beam'], {evs: {spa: 32}}), GENGAR(), CHOMP(), CLEFABLE(), []), 'Ice Beam'));
	out.push(def('type_immunities', 'effectiveness_double_resist', 'Grass into Charizard (Fire/Flying): a quarter (typeMod -2)',
		teams(set('Venusaur', ['Energy Ball'], {evs: {spa: 32}}), GENGAR(), set('Charizard', ['Protect']), CLEFABLE(), []), 'Energy Ball'));
	out.push(def('type_immunities', 'effectiveness_weak_and_resist_cancel', 'Ground into Venusaur (Grass/Poison): weak and resisted cancel (typeMod 0)',
		teams(CHOMP(), GENGAR(), set('Venusaur', ['Protect']), CLEFABLE(), []), 'Earthquake'));
	out.push(def('type_immunities', 'effectiveness_rock_into_lucario', 'Rock into Lucario (Fighting/Steel): a quarter (typeMod -2)',
		teams(set('Tyranitar', ['Rock Slide']), GENGAR(), set('Lucario', ['Protect']), CLEFABLE(), []), 'Rock Slide'));
	out.push(def('type_immunities', 'effectiveness_resisted_tiny_damage_minimum_one', 'A tiny resisted hit: halving gives 0, and getDamage\'s minimum of 1 applies',
		teams(set('Pikachu', ['Nuzzle'], {evs: {atk: 0}, nature: 'Modest'}), GENGAR(),
			set('Venusaur', ['Protect'], {evs: {hp: 32, def: 32}, nature: 'Impish'}), CLEFABLE(),
			[{op: 'boosts', slot: 'p1a', boosts: {atk: -6}}, {op: 'boosts', slot: 'p2a', boosts: {def: 6}}]), 'Nuzzle'));
	out.push(def('type_immunities', 'effectiveness_single_weak', 'Dragon into Dragonite: twice (typeMod 1)',
		teams(CHOMP(), GENGAR(), set('Dragonite', ['Extreme Speed']), CLEFABLE(), []), 'Dragon Claw'));
	out.push(def('type_immunities', 'effectiveness_single_resist', 'Dragon into Metagross: half (typeMod -1)',
		teams(CHOMP(), GENGAR(), METAGROSS(), CLEFABLE(), []), 'Dragon Claw'));
	return out;
}

function spreadReduction() {
	const out = [];
	const base = (steps, a = CHOMP()) => teams(a, GENGAR(), SNORLAX(), CLEFABLE(), steps);
	out.push(def('spread_reduction', 'spread_rock_slide_two_foes', 'Rock Slide with both foes standing: 0.75x',
		base([]), 'Rock Slide'));
	out.push(def('spread_reduction', 'spread_rock_slide_one_foe_fainted', 'Rock Slide with one foe fainted: no reduction',
		base([{op: 'faint', slot: 'p2b'}]), 'Rock Slide'));
	out.push(def('spread_reduction', 'spread_rock_slide_one_foe_at_zero_hp_first_target', 'Rock Slide into p2b with p2a fainted: no reduction',
		base([{op: 'faint', slot: 'p2a'}]), 'Rock Slide', {target: 'p2b'}));
	out.push(def('spread_reduction', 'spread_earthquake_three_targets', 'Earthquake hits the ally and both foes: 0.75x',
		teams(CHOMP(), SNORLAX(), SNORLAX(), CLEFABLE(), []), 'Earthquake'));
	out.push(def('spread_reduction', 'spread_earthquake_ally_and_one_foe', 'Earthquake with one foe fainted still hits two (ally and foe): 0.75x',
		teams(CHOMP(), SNORLAX(), SNORLAX(), CLEFABLE(), [{op: 'faint', slot: 'p2b'}]), 'Earthquake'));
	out.push(def('spread_reduction', 'spread_earthquake_only_one_target', 'Earthquake with the ally and one foe fainted: one target, no reduction',
		teams(CHOMP(), SNORLAX(), SNORLAX(), CLEFABLE(), [{op: 'faint', slot: 'p2b'}, {op: 'faint', slot: 'p1b'}]), 'Earthquake'));
	out.push(def('spread_reduction', 'spread_earthquake_into_ally', 'Earthquake into its own ally: 0.75x',
		teams(CHOMP(), SNORLAX(), SNORLAX(), CLEFABLE(), []), 'Earthquake', {target: 'p1b'}));
	out.push(def('spread_reduction', 'spread_earthquake_flying_ally_still_counts', 'Earthquake with an immune Flying ally: the ally still counts as a target',
		teams(CHOMP(), set('Corviknight', ['Protect']), SNORLAX(), CLEFABLE(), [{op: 'faint', slot: 'p2b'}]), 'Earthquake'));
	const SPREAD_MOVES = [
		['Hyper Voice', 'Snorlax', 'spec'], ['Dazzling Gleam', 'Sylveon', 'spec'], ['Heat Wave', 'Arcanine', 'spec'],
		['Surf', 'Gyarados', 'spec'], ['Discharge', 'Raichu', 'spec'], ['Bulldoze', 'Garchomp', 'phys'],
		['Icy Wind', 'Glalie', 'spec'], ['Snarl', 'Kingambit', 'spec'], ['Muddy Water', 'Gyarados', 'spec'],
		['Breaking Swipe', 'Garchomp', 'phys'], ['Boomburst', 'Snorlax', 'spec'], ['Sludge Wave', 'Gengar', 'spec'],
	];
	for (const [move, user, kind] of SPREAD_MOVES) {
		const evs = kind === 'phys' ? {hp: 2, atk: 32, spe: 32} : {hp: 2, spa: 32, spe: 32};
		out.push(def('spread_reduction', `spread_${toID(move)}`, `${move} (${user}) with both foes standing`,
			teams(set(user, [move], {evs}), GENGAR(), SNORLAX(), METAGROSS(), []), move, {target: 'p2b'}));
	}
	out.push(def('spread_reduction', 'spread_single_target_move_no_reduction', 'A single-target move with both foes standing: no reduction',
		base([]), 'Dragon Claw'));
	return out;
}

// ---- U5: conditions (weather, terrain and the rooms, screens, burn and the other statuses, ally support) ----

const DRAGONITE = (moves, o) => set('Dragonite', moves, {evs: {hp: 2, atk: 32, spe: 32}, nature: 'Adamant', ...o});
const SPECIAL = {hp: 2, spa: 32, spe: 32};
const BULKY = {hp: 32, def: 17, spd: 17};
const GYARADOS = (moves = ['Waterfall'], o) => set('Gyarados', moves, {evs: {hp: 2, atk: 32, spe: 32}, nature: 'Adamant', ...o});
const ARCANINE = (moves = ['Flamethrower'], o) => set('Arcanine', moves, {evs: SPECIAL, nature: 'Modest', ...o});
const BLASTOISE = (moves = ['Surf'], o) => set('Blastoise', moves, {evs: SPECIAL, nature: 'Modest', ...o});

function weather() {
	const out = [];
	const w = (name, description, weatherId, attacker, move, target, extra = []) =>
		out.push(def('weather', name, description,
			teams(attacker, GENGAR(), target, SNORLAX(), [{op: 'weather', id: weatherId}, ...extra]), move));
	w('weather_rain_water_boost', 'Rain: a Water move 1.5x', 'raindance', BLASTOISE(['Surf']), 'Surf', SNORLAX());
	w('weather_rain_water_physical', 'Rain: Waterfall 1.5x (with the same-type bonus)', 'raindance', GYARADOS(), 'Waterfall', CLEFABLE());
	w('weather_rain_fire_weakened', 'Rain: a Fire move 0.5x', 'raindance', ARCANINE(), 'Flamethrower', SNORLAX());
	w('weather_rain_neutral_move', 'Rain: an Electric move is not changed', 'raindance', set('Raichu', ['Thunderbolt'], {evs: SPECIAL}),
		'Thunderbolt', SNORLAX());
	w('weather_sun_fire_boost', 'Sun: a Fire move 1.5x', 'sunnyday', ARCANINE(), 'Flamethrower', SNORLAX());
	w('weather_sun_fire_physical', 'Sun: Fire Fang 1.5x', 'sunnyday', ARCANINE(['Fire Fang'], {evs: {hp: 2, atk: 32, spe: 32}}), 'Fire Fang', METAGROSS());
	w('weather_sun_water_weakened', 'Sun: a Water move 0.5x', 'sunnyday', BLASTOISE(), 'Surf', SNORLAX());
	w('weather_sun_spread_heat_wave', 'Sun: Heat Wave spread into two foes (spread 0.75x then sun 1.5x)', 'sunnyday',
		ARCANINE(['Heat Wave']), 'Heat Wave', METAGROSS());
	w('weather_primordialsea_water', 'Heavy rain (Primordial Sea): a Water move 1.5x', 'primordialsea', BLASTOISE(), 'Surf', SNORLAX());
	w('weather_desolateland_fire', 'Extremely harsh sun (Desolate Land): a Fire move 1.5x', 'desolateland', ARCANINE(), 'Flamethrower', SNORLAX());
	w('weather_desolateland_water', 'Extremely harsh sun: a Water move is not weakened by this weather\'s damage handler',
		'desolateland', BLASTOISE(['Muddy Water']), 'Muddy Water', SNORLAX());
	w('weather_sand_rock_spd', 'Sandstorm: a Rock-type target\'s Sp. Def 1.5x', 'sandstorm', BLASTOISE(), 'Surf',
		set('Tyranitar', ['Rock Slide'], {evs: BULKY}));
	w('weather_sand_rock_physical_unchanged', 'Sandstorm: a Rock-type target\'s Defense is not changed', 'sandstorm',
		METAGROSS(['Iron Head']), 'Iron Head', set('Tyranitar', ['Rock Slide'], {evs: BULKY}));
	w('weather_sand_nonrock_unchanged', 'Sandstorm: a target that is not Rock-type keeps its Sp. Def', 'sandstorm',
		BLASTOISE(), 'Surf', SNORLAX());
	w('weather_snow_ice_def', 'Snow: an Ice-type target\'s Defense 1.5x', 'snowscape', METAGROSS(['Iron Head']), 'Iron Head',
		set('Glalie', ['Ice Shard'], {evs: BULKY}));
	w('weather_snow_ice_special_unchanged', 'Snow: an Ice-type target\'s Sp. Def is not changed', 'snowscape',
		ARCANINE(), 'Flamethrower', set('Glalie', ['Ice Shard'], {evs: BULKY}));
	w('weather_snow_ice_attacker', 'Snow: an Ice-type attacker\'s own Defense boost does not touch its attack',
		'snowscape', set('Glalie', ['Ice Shard'], {evs: {hp: 2, atk: 32, spe: 32}}), 'Ice Shard', SNORLAX());
	w('weather_deltastream_flying_weakness', 'Strong winds (Delta Stream): Ice into a Flying type is not super effective',
		'deltastream', set('Glalie', ['Ice Beam'], {evs: SPECIAL}), 'Ice Beam', DRAGONITE(['Dragon Claw']));
	w('weather_deltastream_rock_into_flying', 'Strong winds: Rock Slide into Charizard (Fire/Flying) only loses the Flying weakness',
		'deltastream', set('Tyranitar', ['Rock Slide']), 'Rock Slide', set('Charizard', ['Flamethrower'], {evs: BULKY}));
	w('weather_deltastream_not_flying', 'Strong winds: a target that is not Flying keeps its weakness', 'deltastream',
		set('Glalie', ['Ice Beam'], {evs: SPECIAL}), 'Ice Beam', CHOMP());
	// after Mega Evolution (the Mega's own ability swapped for a plain one): the weather applies to the new form
	out.push(def('weather', 'weather_sun_mega_charizard_y', 'Sun: Charizard after Mega Evolution (Y) using Flamethrower',
		teams(set('Charizard', ['Flamethrower'], {item: 'Charizardite Y', evs: SPECIAL, nature: 'Modest'}), GENGAR(), SNORLAX(), CLEFABLE(),
			[{op: 'mega', slot: 'p1a'}, {op: 'ability', slot: 'p1a', ability: PLAIN_ABILITY}, {op: 'weather', id: 'sunnyday'}]), 'Flamethrower'));
	out.push(def('weather', 'weather_rain_mega_gyarados', 'Rain: Gyarados after Mega Evolution using Waterfall',
		teams(GYARADOS(['Waterfall'], {item: 'Gyaradosite'}), GENGAR(), SNORLAX(), CLEFABLE(),
			[{op: 'mega', slot: 'p1a'}, {op: 'ability', slot: 'p1a', ability: PLAIN_ABILITY}, {op: 'weather', id: 'raindance'}]), 'Waterfall'));
	out.push(def('weather', 'weather_rain_crit', 'Rain and a critical hit: the order of weather (before) and the critical hit',
		teams(BLASTOISE(['Hydro Pump']), GENGAR(), METAGROSS(), CLEFABLE(), [{op: 'weather', id: 'raindance'},
			{op: 'boosts', slot: 'p2a', boosts: {spd: 2}}]), 'Hydro Pump'));
	return out;
}

function terrain() {
	const out = [];
	const t = (name, description, steps, attacker, move, target, o = {}) =>
		out.push(def('terrain', name, description, teams(attacker, GENGAR(), target, SNORLAX(), steps), move, o));
	const RAICHU = (moves = ['Thunderbolt']) => set('Raichu', moves, {evs: SPECIAL, nature: 'Modest'});
	t('terrain_electric_boost', 'Electric Terrain: a grounded attacker\'s Electric move 5325/4096', [{op: 'terrain', id: 'electricterrain'}],
		RAICHU(), 'Thunderbolt', SNORLAX());
	t('terrain_electric_flying_attacker', 'Electric Terrain: a Flying-type attacker is not grounded (no boost)',
		[{op: 'terrain', id: 'electricterrain'}], DRAGONITE(['Thunder Punch']), 'Thunder Punch', SNORLAX());
	t('terrain_electric_flying_attacker_gravity', 'Electric Terrain under Gravity: the Flying-type attacker is grounded (boost)',
		[{op: 'terrain', id: 'electricterrain'}, {op: 'pseudo', id: 'gravity'}], DRAGONITE(['Thunder Punch']), 'Thunder Punch', SNORLAX());
	t('terrain_electric_flying_target', 'Electric Terrain: only the attacker must be grounded (a Flying target still takes the boost)',
		[{op: 'terrain', id: 'electricterrain'}], RAICHU(), 'Thunderbolt', set('Corviknight', ['Brave Bird'], {evs: BULKY}));
	t('terrain_grassy_boost', 'Grassy Terrain: a grounded attacker\'s Grass move 5325/4096', [{op: 'terrain', id: 'grassyterrain'}],
		set('Venusaur', ['Energy Ball'], {evs: SPECIAL}), 'Energy Ball', SNORLAX());
	t('terrain_grassy_earthquake_halved', 'Grassy Terrain: Earthquake into a grounded target 0.5x', [{op: 'terrain', id: 'grassyterrain'}],
		CHOMP(['Earthquake']), 'Earthquake', METAGROSS());
	t('terrain_grassy_bulldoze_halved', 'Grassy Terrain: Bulldoze into a grounded target 0.5x', [{op: 'terrain', id: 'grassyterrain'}],
		CHOMP(['Bulldoze']), 'Bulldoze', METAGROSS());
	t('terrain_grassy_earthquake_flying_gravity', 'Grassy Terrain and Gravity: Earthquake hits a Flying type, halved (grounded)',
		[{op: 'terrain', id: 'grassyterrain'}, {op: 'pseudo', id: 'gravity'}], CHOMP(['Earthquake']), 'Earthquake',
		set('Corviknight', ['Brave Bird'], {evs: BULKY}));
	t('terrain_misty_dragon_halved', 'Misty Terrain: a Dragon move into a grounded target 0.5x', [{op: 'terrain', id: 'mistyterrain'}],
		CHOMP(['Dragon Claw']), 'Dragon Claw', SNORLAX());
	t('terrain_misty_dragon_flying_target', 'Misty Terrain: a Dragon move into a Flying target is not halved',
		[{op: 'terrain', id: 'mistyterrain'}], CHOMP(['Dragon Claw']), 'Dragon Claw', set('Corviknight', ['Brave Bird'], {evs: BULKY}));
	t('terrain_psychic_boost', 'Psychic Terrain: a grounded attacker\'s Psychic move 5325/4096', [{op: 'terrain', id: 'psychicterrain'}],
		set('Alakazam', ['Psychic'], {evs: SPECIAL, nature: 'Modest'}), 'Psychic', SNORLAX());
	// the second turn of a two-turn move whose user was semi-invulnerable: its own onTryMove ends that before the hit, so an
	// Electrified one takes Electric Terrain's boost (user decision 2026-12-22)
	const second = move => ({op: 'volatile', slot: 'p1a', id: 'twoturnmove', move: toID(move), target: 'p2a'});
	const ELECTRIFIED = {op: 'volatile', slot: 'p1a', id: 'electrify'};
	const ELECTRIC = {op: 'terrain', id: 'electricterrain'};
	for (const [move, species] of [['Fly', 'Golurk'], ['Dig', 'Machamp'], ['Dive', 'Milotic'], ['Bounce', 'Lopunny'], ['Phantom Force', 'Golurk']]) {
		t(`terrain_electric_electrified_${toID(move)}_second_turn`, `Electric Terrain: ${move} on its second turn, Electrified: the user is no longer semi-invulnerable (boost)`,
			[ELECTRIC, second(move), ELECTRIFIED], set(species, [move], {ability: 'No Guard'}), move, SNORLAX());
	}
	t('terrain_electric_electrified_fly_second_turn_flying', 'Electric Terrain: a Flying-type user of an Electrified Fly on its second turn is not grounded (no boost)',
		[ELECTRIC, second('Fly'), ELECTRIFIED], set('Corviknight', ['Fly'], {ability: 'No Guard'}), 'Fly', SNORLAX());
	t('terrain_misty_baneful_bunker_dig_second_turn', 'Misty Terrain: Dig on its second turn into Baneful Bunker: the user is grounded and hittable again, so it is not poisoned (no Guts)',
		[{op: 'terrain', id: 'mistyterrain'}, second('Dig'), {op: 'volatile', slot: 'p2a', id: 'banefulbunker'}], set('Machamp', ['Dig'], {ability: 'Guts'}), 'Dig', SNORLAX());
	t('terrain_electric_dig_second_turn', 'Electric Terrain: Dig on its second turn, not Electrified (no boost)',
		[ELECTRIC, second('Dig')], set('Machamp', ['Dig'], {ability: 'No Guard'}), 'Dig', SNORLAX());
	t('terrain_psychic_semi_invulnerable_none', 'Psychic Terrain: a non-Psychic move is not changed', [{op: 'terrain', id: 'psychicterrain'}],
		GENGAR(['Sludge Bomb']), 'Sludge Bomb', SNORLAX());
	// Gravity, Magic Room and Wonder Room (field effects)
	t('field_gravity_ground_into_flying', 'Gravity: Earthquake hits a Flying type', [{op: 'pseudo', id: 'gravity'}],
		CHOMP(['Earthquake']), 'Earthquake', set('Corviknight', ['Brave Bird'], {evs: BULKY}));
	t('field_gravity_accuracy', 'Gravity: Rock Slide\'s accuracy 90 x 6840/4096', [{op: 'pseudo', id: 'gravity'}],
		set('Tyranitar', ['Rock Slide']), 'Rock Slide', SNORLAX());
	t('field_gravity_accuracy_boosts', 'Gravity with accuracy and evasion stages', [{op: 'pseudo', id: 'gravity'},
		{op: 'boosts', slot: 'p1a', boosts: {accuracy: -1}}, {op: 'boosts', slot: 'p2a', boosts: {evasion: 2}}],
		set('Tyranitar', ['Rock Slide']), 'Rock Slide', SNORLAX());
	t('field_gravity_move_cannot', 'Gravity: High Jump Kick cannot be used', [{op: 'pseudo', id: 'gravity'}],
		set('Lucario', ['High Jump Kick']), 'High Jump Kick', SNORLAX());
	t('field_wonderroom_physical', 'Wonder Room: a physical move uses the target\'s Sp. Def', [{op: 'pseudo', id: 'wonderroom'}],
		METAGROSS(['Iron Head']), 'Iron Head', set('Clefable', ['Moonblast'], {evs: {hp: 32, def: 32, spd: 2}, nature: 'Bold'}));
	t('field_wonderroom_special', 'Wonder Room: a special move uses the target\'s Defense', [{op: 'pseudo', id: 'wonderroom'}],
		GENGAR(['Shadow Ball']), 'Shadow Ball', set('Clefable', ['Moonblast'], {evs: {hp: 32, def: 32, spd: 2}, nature: 'Bold'}));
	t('field_wonderroom_boosts', 'Wonder Room: the stages stay with their stat (Defense stage on the swapped Sp. Def value)',
		[{op: 'pseudo', id: 'wonderroom'}, {op: 'boosts', slot: 'p2a', boosts: {def: 2, spd: -1}}],
		METAGROSS(['Iron Head']), 'Iron Head', set('Clefable', ['Moonblast'], {evs: {hp: 32, def: 32, spd: 2}, nature: 'Bold'}));
	t('field_magicroom_no_item_effect', 'Magic Room with items that have no damage effect: no change', [{op: 'pseudo', id: 'magicroom'}],
		CHOMP(['Dragon Claw'], {item: 'Leftovers'}), 'Dragon Claw', SNORLAX());
	t('field_trickroom_no_damage_effect', 'Trick Room changes only the order: the damage is not changed', [{op: 'pseudo', id: 'trickroom'}],
		CHOMP(['Dragon Claw']), 'Dragon Claw', SNORLAX());
	return out;
}

function screens() {
	const out = [];
	const sc = (name, description, steps, attacker, move, target, o = {}) =>
		out.push(def('screens', name, description, teams(attacker, GENGAR(), target, CLEFABLE(), steps), move, o));
	sc('screens_reflect_physical', 'Reflect: a physical move 2732/4096 (doubles)', [{op: 'side', side: 'p2', id: 'reflect'}],
		CHOMP(['Dragon Claw']), 'Dragon Claw', SNORLAX());
	sc('screens_reflect_special_unchanged', 'Reflect: a special move is not changed', [{op: 'side', side: 'p2', id: 'reflect'}],
		GENGAR(['Sludge Bomb']), 'Sludge Bomb', SNORLAX());
	sc('screens_reflect_own_side_unchanged', 'Reflect on the attacker\'s side: no change', [{op: 'side', side: 'p1', id: 'reflect'}],
		CHOMP(['Dragon Claw']), 'Dragon Claw', SNORLAX());
	sc('screens_reflect_spread', 'Reflect with a spread move into two foes', [{op: 'side', side: 'p2', id: 'reflect'}],
		CHOMP(['Rock Slide']), 'Rock Slide', SNORLAX());
	sc('screens_lightscreen_special', 'Light Screen: a special move 2732/4096', [{op: 'side', side: 'p2', id: 'lightscreen'}],
		GENGAR(['Sludge Bomb']), 'Sludge Bomb', SNORLAX());
	sc('screens_lightscreen_physical_unchanged', 'Light Screen: a physical move is not changed', [{op: 'side', side: 'p2', id: 'lightscreen'}],
		CHOMP(['Dragon Claw']), 'Dragon Claw', SNORLAX());
	sc('screens_auroraveil_physical', 'Aurora Veil: a physical move 2732/4096', [{op: 'side', side: 'p2', id: 'auroraveil'}],
		CHOMP(['Dragon Claw']), 'Dragon Claw', SNORLAX());
	sc('screens_auroraveil_special', 'Aurora Veil: a special move 2732/4096', [{op: 'side', side: 'p2', id: 'auroraveil'}],
		GENGAR(['Sludge Bomb']), 'Sludge Bomb', SNORLAX());
	// (Aurora Veil with Reflect or Light Screen on one side is not a scenario: Showdown orders the two side
	// conditions' handlers at random, which a scenario refuses; the differential run compares such situations.)
	sc('screens_wideguard_no_damage_effect', 'Wide Guard: the damage a spread move would do is not changed',
		[{op: 'side', side: 'p2', id: 'wideguard'}], CHOMP(['Rock Slide']), 'Rock Slide', SNORLAX());
	sc('screens_quickguard_no_damage_effect', 'Quick Guard: the damage is not changed', [{op: 'side', side: 'p2', id: 'quickguard'}],
		set('Glalie', ['Ice Shard']), 'Ice Shard', CHOMP());
	// Quick Guard / Wide Guard let a contact move through for an Unseen Fist or Piercing Drill user, and the
	// Champions modifyDamage then gives 0.25x (found by the U5 development run, seed 502)
	sc('screens_quickguard_unseenfist_contact', 'Quick Guard and an Unseen Fist user\'s priority contact move: let through at 0.25x',
		[{op: 'side', side: 'p2', id: 'quickguard'}], set('Feraligatr', ['Aqua Jet'], {ability: 'Unseen Fist'}), 'Aqua Jet', SNORLAX());
	sc('screens_quickguard_piercingdrill_contact', 'Quick Guard and a Piercing Drill user\'s priority contact move: let through at 0.25x',
		[{op: 'side', side: 'p2', id: 'quickguard'}], set('Excadrill', ['Mach Punch'], {ability: 'Piercing Drill'}), 'Mach Punch', SNORLAX());
	sc('screens_quickguard_unseenfist_noncontact', 'Quick Guard and an Unseen Fist user\'s priority move without contact: values not changed',
		[{op: 'side', side: 'p2', id: 'quickguard'}], set('Glalie', ['Ice Shard'], {ability: 'Unseen Fist'}), 'Ice Shard', CHOMP());
	sc('screens_quickguard_unseenfist_no_priority', 'Quick Guard does not act on a move without priority: an Unseen Fist contact move is not changed',
		[{op: 'side', side: 'p2', id: 'quickguard'}], set('Lucario', ['Close Combat'], {ability: 'Unseen Fist'}), 'Close Combat', SNORLAX());
	sc('screens_wideguard_unseenfist_spread_contact', 'Wide Guard and an Unseen Fist user\'s spread contact move: let through at 0.25x',
		[{op: 'side', side: 'p2', id: 'wideguard'}], set('Garchomp', ['Breaking Swipe'], {ability: 'Unseen Fist'}), 'Breaking Swipe', SNORLAX());
	sc('screens_wideguard_piercingdrill_single_target', 'Wide Guard does not act on a single-target move: a Piercing Drill contact move is not changed',
		[{op: 'side', side: 'p2', id: 'wideguard'}], set('Excadrill', ['Dragon Claw'], {ability: 'Piercing Drill'}), 'Dragon Claw', SNORLAX());
	sc('screens_quickguard_unseenfist_reflect', 'Quick Guard, Reflect and an Unseen Fist priority contact move: 2732/4096, then 0.25x',
		[{op: 'side', side: 'p2', id: 'quickguard'}, {op: 'side', side: 'p2', id: 'reflect'}], set('Feraligatr', ['Aqua Jet'], {ability: 'Unseen Fist'}),
		'Aqua Jet', SNORLAX());
	sc('screens_tailwind_no_damage_effect', 'Tailwind changes only speed: the damage is not changed', [{op: 'side', side: 'p1', id: 'tailwind'}],
		CHOMP(['Dragon Claw']), 'Dragon Claw', SNORLAX());
	return out;
}

function burn() {
	const out = [];
	const b = (name, description, steps, attacker, move, target) =>
		out.push(def('burn', name, description, teams(attacker, GENGAR(), target, CLEFABLE(), steps), move));
	b('burn_physical_halved', 'Burn: a physical move 0.5x', [{op: 'status', slot: 'p1a', status: 'brn'}], CHOMP(['Dragon Claw']), 'Dragon Claw', SNORLAX());
	b('burn_special_unchanged', 'Burn: a special move is not changed', [{op: 'status', slot: 'p1a', status: 'brn'}],
		GENGAR(['Sludge Bomb']), 'Sludge Bomb', SNORLAX());
	b('burn_physical_crit', 'Burn and a critical hit: still halved', [{op: 'status', slot: 'p1a', status: 'brn'},
		{op: 'boosts', slot: 'p1a', boosts: {atk: -2}}], CHOMP(['Earthquake']), 'Earthquake', METAGROSS());
	b('burn_target_burned_unchanged', 'A burned target: the damage it takes is not changed', [{op: 'status', slot: 'p2a', status: 'brn'}],
		CHOMP(['Dragon Claw']), 'Dragon Claw', SNORLAX());
	b('burn_spread_weather', 'Burn with a spread move in sun (several modifiers)', [{op: 'status', slot: 'p1a', status: 'brn'},
		{op: 'weather', id: 'sunnyday'}], ARCANINE(['Fire Fang'], {evs: {hp: 2, atk: 32, spe: 32}}), 'Fire Fang', METAGROSS());
	b('status_frozen_defrost_move', 'Frozen attacker using Scald (thaws it first): damage as usual', [{op: 'status', slot: 'p1a', status: 'frz'}],
		BLASTOISE(['Scald']), 'Scald', SNORLAX());
	b('status_frozen_other_move', 'Frozen attacker using a move that does not thaw: damage as usual', [{op: 'status', slot: 'p1a', status: 'frz'}],
		BLASTOISE(['Surf']), 'Surf', SNORLAX());
	b('status_paralysis_no_damage_effect', 'Paralysis changes only speed: the damage is not changed', [{op: 'status', slot: 'p1a', status: 'par'}],
		CHOMP(['Dragon Claw']), 'Dragon Claw', SNORLAX());
	b('status_poison_no_damage_effect', 'Poison: the damage is not changed', [{op: 'status', slot: 'p1a', status: 'psn'}],
		CHOMP(['Dragon Claw']), 'Dragon Claw', SNORLAX());
	return out;
}

function allySupport() {
	const out = [];
	const a = (name, description, steps, attacker, move, target, o = {}) =>
		out.push(def('ally_support', name, description, teams(attacker, GENGAR(), target, CLEFABLE(), steps), move, o));
	a('ally_helpinghand_physical', 'Helping Hand: base power 1.5x', [{op: 'volatile', slot: 'p1a', id: 'helpinghand'}],
		CHOMP(['Dragon Claw']), 'Dragon Claw', SNORLAX());
	a('ally_helpinghand_special_spread', 'Helping Hand on a spread move', [{op: 'volatile', slot: 'p1a', id: 'helpinghand'}],
		ARCANINE(['Heat Wave']), 'Heat Wave', METAGROSS());
	a('ally_helpinghand_twice', 'Helping Hand twice (1.5 x 1.5 = 2.25x)', [{op: 'volatile', slot: 'p1a', id: 'helpinghand'},
		{op: 'volatile', slot: 'p1a', id: 'helpinghand'}], CHOMP(['Dragon Claw']), 'Dragon Claw', SNORLAX());
	a('ally_helpinghand_weak_move', 'Helping Hand on a 40-power move (rounding of the boosted power)', [{op: 'volatile', slot: 'p1a', id: 'helpinghand'}],
		set('Glalie', ['Ice Shard']), 'Ice Shard', CHOMP());
	a('ally_helpinghand_terrain', 'Helping Hand and Electric Terrain on one move (two base-power modifiers chained)',
		[{op: 'volatile', slot: 'p1a', id: 'helpinghand'}, {op: 'terrain', id: 'electricterrain'}],
		set('Raichu', ['Thunderbolt'], {evs: SPECIAL, nature: 'Modest'}), 'Thunderbolt', SNORLAX());
	a('ally_charge_electric', 'Charge: an Electric move 2x', [{op: 'volatile', slot: 'p1a', id: 'charge'}],
		set('Raichu', ['Thunderbolt'], {evs: SPECIAL, nature: 'Modest'}), 'Thunderbolt', SNORLAX());
	a('ally_charge_other_type', 'Charge: a move that is not Electric is not changed', [{op: 'volatile', slot: 'p1a', id: 'charge'}],
		set('Raichu', ['Surf'], {evs: SPECIAL, nature: 'Modest'}), 'Surf', SNORLAX());
	a('ally_charge_helpinghand', 'Charge and Helping Hand together', [{op: 'volatile', slot: 'p1a', id: 'charge'},
		{op: 'volatile', slot: 'p1a', id: 'helpinghand'}], set('Raichu', ['Thunderbolt'], {evs: SPECIAL, nature: 'Modest'}), 'Thunderbolt', SNORLAX());
	a('ally_focusenergy_values', 'Focus Energy changes only the critical-hit chance: the values are not changed',
		[{op: 'volatile', slot: 'p1a', id: 'focusenergy'}], CHOMP(['Dragon Claw']), 'Dragon Claw', SNORLAX());
	a('ally_dragoncheer_values', 'Dragon Cheer changes only the critical-hit chance: the values are not changed',
		[{op: 'volatile', slot: 'p1a', id: 'dragoncheer'}], CHOMP(['Dragon Claw']), 'Dragon Claw', SNORLAX());
	a('ally_commanding_partner_spread', 'A commanding foe is left out of the targets: Rock Slide hits one foe (no spread reduction)',
		[{op: 'volatile', slot: 'p2b', id: 'commanding'}], set('Tyranitar', ['Rock Slide']), 'Rock Slide', SNORLAX());
	a('ally_commanding_own_ally_earthquake', 'A commanding ally is left out of Earthquake\'s targets', [{op: 'volatile', slot: 'p1b', id: 'commanding'},
		{op: 'faint', slot: 'p2b'}], CHOMP(['Earthquake']), 'Earthquake', METAGROSS());
	a('ally_commanding_attacker_values', 'A commanding Pokemon as the attacker (Commanding present on it): the values are the plain ones',
		[{op: 'volatile', slot: 'p1a', id: 'commanding'}], set('Tatsugiri', ['Draco Meteor'], {evs: SPECIAL, nature: 'Modest'}),
		'Draco Meteor', SNORLAX());
	a('ally_gem_volatile', 'A Gem used up this move (its volatile): base power 5325/4096', [{op: 'volatile', slot: 'p1a', id: 'gem'}],
		SNORLAX(['Body Slam'], {evs: {hp: 2, atk: 32, spe: 32}}), 'Body Slam', METAGROSS());
	return out;
}

// ---- U6: items (held, used up, removed; berries and the item-use events) ----

function damageItems() {
	const out = [];
	const it = (name, description, attacker, move, target, steps = [], o = {}) =>
		out.push(def('damage_items', name, description,
			teams(attacker, o.partner || GENGAR(), target, o.targetPartner || CLEFABLE(), steps), move, o));
	const PHYS = {evs: {hp: 2, atk: 32, spe: 32}, nature: 'Adamant'};
	const SPEC = {evs: SPECIAL, nature: 'Modest'};
	// the 18 type-boosting items, each with a move of its own type (4915/4096 at base-power priority 15)
	const typeItems = [
		['Black Belt', 'Lucario', 'Close Combat', PHYS, METAGROSS()],
		['Black Glasses', 'Garchomp', 'Crunch', PHYS, SNORLAX()],
		['Charcoal', 'Arcanine', 'Flamethrower', SPEC, SNORLAX()],
		['Dragon Fang', 'Garchomp', 'Dragon Claw', PHYS, SNORLAX()],
		['Fairy Feather', 'Clefable', 'Moonblast', SPEC, SNORLAX()],
		['Hard Stone', 'Tyranitar', 'Rock Slide', PHYS, SNORLAX()],
		['Magnet', 'Raichu', 'Thunderbolt', SPEC, SNORLAX()],
		['Metal Coat', 'Metagross', 'Iron Head', PHYS, SNORLAX()],
		['Miracle Seed', 'Venusaur', 'Energy Ball', SPEC, SNORLAX()],
		['Mystic Water', 'Blastoise', 'Surf', SPEC, SNORLAX()],
		['Never-Melt Ice', 'Glalie', 'Ice Beam', SPEC, SNORLAX()],
		['Poison Barb', 'Gengar', 'Sludge Bomb', SPEC, SNORLAX()],
		['Sharp Beak', 'Dragonite', 'Aerial Ace', PHYS, SNORLAX()],
		['Silk Scarf', 'Snorlax', 'Body Slam', PHYS, CHOMP()],
		['Silver Powder', 'Scizor', 'X-Scissor', PHYS, SNORLAX()],
		['Soft Sand', 'Garchomp', 'Earthquake', PHYS, METAGROSS()],
		['Spell Tag', 'Gengar', 'Shadow Ball', SPEC, CHOMP()],
		['Twisted Spoon', 'Alakazam', 'Psychic', SPEC, SNORLAX()],
	];
	for (const [item, species, move, o, target] of typeItems) {
		it(`items_${toID(item)}_own_type`, `${item}: a ${move} (its type) 4915/4096`, set(species, [move], {...o, item}), move, target);
	}
	it('items_charcoal_other_type', 'Charcoal: a move of another type is not changed', set('Arcanine', ['Dragon Pulse'], {...SPEC, item: 'Charcoal'}),
		'Dragon Pulse', SNORLAX());
	it('items_mysticwater_spread_crit', 'Mystic Water on a spread move with the spread reduction and a critical hit',
		set('Blastoise', ['Hydro Pump', 'Surf'], {...SPEC, item: 'Mystic Water'}), 'Surf', METAGROSS());
	it('items_silkscarf_terrain_helpinghand', 'Silk Scarf with Helping Hand and Psychic Terrain: base-power modifiers at three priorities',
		set('Snorlax', ['Body Slam'], {...PHYS, item: 'Silk Scarf'}), 'Body Slam', CHOMP(), [{op: 'volatile', slot: 'p1a', id: 'helpinghand'},
			{op: 'terrain', id: 'psychicterrain'}]);
	it('items_magnet_electric_terrain_charge', 'Magnet with Electric Terrain and Charge', set('Raichu', ['Thunderbolt'], {...SPEC, item: 'Magnet'}),
		'Thunderbolt', SNORLAX(), [{op: 'terrain', id: 'electricterrain'}, {op: 'volatile', slot: 'p1a', id: 'charge'}]);
	// Muscle Band / Wise Glasses (4505/4096 at priority 16)
	it('items_muscleband_physical', 'Muscle Band: a physical move 4505/4096', CHOMP(['Dragon Claw'], {item: 'Muscle Band'}), 'Dragon Claw', SNORLAX());
	it('items_muscleband_special_unchanged', 'Muscle Band: a special move is not changed', set('Garchomp', ['Dragon Pulse'], {item: 'Muscle Band'}),
		'Dragon Pulse', SNORLAX());
	it('items_wiseglasses_special', 'Wise Glasses: a special move 4505/4096', GENGAR(['Shadow Ball'], {item: 'Wise Glasses'}), 'Shadow Ball', CHOMP());
	it('items_wiseglasses_physical_unchanged', 'Wise Glasses: a physical move is not changed', CHOMP(['Earthquake'], {item: 'Wise Glasses'}),
		'Earthquake', METAGROSS());
	// Normal Gem (used in the TryPrimaryHit step: the Gem volatile's 5325/4096)
	it('items_normalgem_normal_move', 'Normal Gem: used up by a Normal move, base power 5325/4096', SNORLAX(['Body Slam'], {...PHYS, item: 'Normal Gem'}),
		'Body Slam', METAGROSS());
	it('items_normalgem_other_type', 'Normal Gem: a move of another type does not use it', SNORLAX(['Crunch'], {...PHYS, item: 'Normal Gem'}),
		'Crunch', METAGROSS());
	it('items_normalgem_spread', 'Normal Gem on a spread Normal move (Hyper Voice)', set('Snorlax', ['Hyper Voice'], {...SPEC, item: 'Normal Gem'}),
		'Hyper Voice', METAGROSS());
	it('items_normalgem_magicroom', 'Normal Gem under Magic Room: not used, no boost', SNORLAX(['Body Slam'], {...PHYS, item: 'Normal Gem'}),
		'Body Slam', METAGROSS(), [{op: 'pseudo', id: 'magicroom'}]);
	it('items_normalgem_with_gem_volatile', 'Normal Gem used while the Gem volatile is already on: one Gem boost',
		SNORLAX(['Body Slam'], {...PHYS, item: 'Normal Gem'}), 'Body Slam', METAGROSS(), [{op: 'volatile', slot: 'p1a', id: 'gem'}]);
	it('items_normalgem_symbiosis_ally_no_item', 'Normal Gem with a Symbiosis ally holding nothing: nothing is handed over',
		SNORLAX(['Body Slam'], {...PHYS, item: 'Normal Gem'}), 'Body Slam', METAGROSS(), [],
		{partner: set('Florges', ['Moonblast'], {ability: 'Symbiosis'})});
	// Choice items, Light Ball, Assault Vest
	it('items_choiceband_physical', 'Choice Band: Attack 1.5x', CHOMP(['Dragon Claw'], {item: 'Choice Band'}), 'Dragon Claw', SNORLAX());
	it('items_choiceband_special_unchanged', 'Choice Band: a special move is not changed', set('Garchomp', ['Dragon Pulse'], {item: 'Choice Band'}),
		'Dragon Pulse', SNORLAX());
	it('items_choiceband_boosted', 'Choice Band with Attack +2', CHOMP(['Dragon Claw'], {item: 'Choice Band'}), 'Dragon Claw', SNORLAX(),
		[{op: 'boosts', slot: 'p1a', boosts: {atk: 2}}]);
	it('items_choicespecs_special', 'Choice Specs: Sp. Atk 1.5x', GENGAR(['Sludge Bomb'], {item: 'Choice Specs'}), 'Sludge Bomb', SNORLAX());
	it('items_choicespecs_physical_unchanged', 'Choice Specs: a physical move is not changed', set('Gengar', ['Ice Punch'], {item: 'Choice Specs'}),
		'Ice Punch', CHOMP());
	it('items_choicescarf_damage_unchanged', 'Choice Scarf changes only speed: the damage is not changed', CHOMP(['Dragon Claw'], {item: 'Choice Scarf'}),
		'Dragon Claw', SNORLAX());
	it('items_lightball_pikachu_special', 'Light Ball on Pikachu: Sp. Atk 2x', set('Pikachu', ['Thunderbolt'], {...SPEC, item: 'Light Ball'}),
		'Thunderbolt', SNORLAX());
	it('items_lightball_pikachu_physical', 'Light Ball on Pikachu: Attack 2x', set('Pikachu', ['Volt Tackle'], {...PHYS, item: 'Light Ball'}),
		'Volt Tackle', SNORLAX());
	it('items_lightball_not_pikachu', 'Light Ball on Raichu: no change', set('Raichu', ['Thunderbolt'], {...SPEC, item: 'Light Ball'}),
		'Thunderbolt', SNORLAX());
	it('items_assaultvest_special', 'Assault Vest: the target\'s Sp. Def 1.5x', GENGAR(['Sludge Bomb']), 'Sludge Bomb',
		SNORLAX(['Body Slam'], {item: 'Assault Vest'}));
	it('items_assaultvest_physical_unchanged', 'Assault Vest: a physical move is not changed', CHOMP(['Dragon Claw']), 'Dragon Claw',
		SNORLAX(['Body Slam'], {item: 'Assault Vest'}));
	it('items_assaultvest_sandstorm_rock', 'Assault Vest and Sandstorm on a Rock-type target (Sp. Def modifiers at priorities 10 and 1)',
		BLASTOISE(['Surf']), 'Surf', set('Tyranitar', ['Rock Slide'], {evs: BULKY, item: 'Assault Vest'}), [{op: 'weather', id: 'sandstorm'}]);
	it('items_assaultvest_wonderroom', 'Assault Vest under Wonder Room: the Sp. Def event on the swapped value', GENGAR(['Shadow Ball']), 'Shadow Ball',
		set('Clefable', ['Moonblast'], {evs: {hp: 32, def: 32, spd: 2}, nature: 'Bold', item: 'Assault Vest'}), [{op: 'pseudo', id: 'wonderroom'}]);
	it('items_assaultvest_attacker_unchanged', 'Assault Vest on the attacker changes nothing', GENGAR(['Sludge Bomb'], {item: 'Assault Vest'}),
		'Sludge Bomb', SNORLAX());
	// final damage modifiers
	it('items_lifeorb', 'Life Orb: 5324/4096', CHOMP(['Dragon Claw'], {item: 'Life Orb'}), 'Dragon Claw', SNORLAX());
	it('items_lifeorb_special_spread', 'Life Orb on a special spread move', ARCANINE(['Heat Wave'], {item: 'Life Orb'}), 'Heat Wave', METAGROSS());
	it('items_lifeorb_reflect', 'Life Orb into Reflect: two final modifiers chained', CHOMP(['Dragon Claw'], {item: 'Life Orb'}), 'Dragon Claw',
		SNORLAX(), [{op: 'side', side: 'p2', id: 'reflect'}]);
	it('items_lifeorb_magicroom', 'Life Orb under Magic Room: no boost', CHOMP(['Dragon Claw'], {item: 'Life Orb'}), 'Dragon Claw', SNORLAX(),
		[{op: 'pseudo', id: 'magicroom'}]);
	it('items_lifeorb_removed', 'A Life Orb taken away: no boost', CHOMP(['Dragon Claw'], {item: 'Life Orb'}), 'Dragon Claw', SNORLAX(),
		[{op: 'item', slot: 'p1a', item: ''}]);
	it('items_lifeorb_burn_crit', 'Life Orb, burn and a critical hit', CHOMP(['Earthquake'], {item: 'Life Orb'}), 'Earthquake', METAGROSS(),
		[{op: 'status', slot: 'p1a', status: 'brn'}]);
	it('items_expertbelt_super_effective', 'Expert Belt: a super-effective hit 4915/4096', CHOMP(['Earthquake'], {item: 'Expert Belt'}),
		'Earthquake', METAGROSS());
	it('items_expertbelt_double_super_effective', 'Expert Belt: a 4x super-effective hit', set('Glalie', ['Ice Beam'], {...SPEC, item: 'Expert Belt'}),
		'Ice Beam', CHOMP());
	it('items_expertbelt_neutral_unchanged', 'Expert Belt: a neutral hit is not changed', CHOMP(['Dragon Claw'], {item: 'Expert Belt'}),
		'Dragon Claw', SNORLAX());
	it('items_expertbelt_resisted_unchanged', 'Expert Belt: a resisted hit is not changed', CHOMP(['Dragon Claw'], {item: 'Expert Belt'}),
		'Dragon Claw', METAGROSS());
	it('items_metronome_first_use', 'Metronome item, first use of the move (count 0, its TryMove step keeps 0): 4096/4096',
		CHOMP(['Dragon Claw'], {item: 'Metronome'}), 'Dragon Claw', SNORLAX());
	it('items_metronome_item_removed', 'The Metronome item taken away, its volatile left with a stored count of 0: no boost',
		CHOMP(['Dragon Claw'], {item: 'Metronome'}), 'Dragon Claw', SNORLAX(), [{op: 'item', slot: 'p1a', item: ''}]);
	it('items_metronome_lifeorb_partner', 'Metronome item with a Life Orb holder as the partner: no change from either',
		CHOMP(['Dragon Claw'], {item: 'Metronome'}), 'Dragon Claw', SNORLAX(), [], {partner: GENGAR(['Sludge Bomb'], {item: 'Life Orb'})});
	// berries (the defender's onSourceModifyDamage; Pokemon.eatItem)
	const berries = [
		['Babiri Berry', METAGROSS(['Iron Head']), 'Iron Head', CLEFABLE()],
		['Charti Berry', set('Tyranitar', ['Rock Slide'], PHYS), 'Rock Slide', set('Charizard', ['Flamethrower'], {evs: BULKY})],
		['Chople Berry', set('Lucario', ['Close Combat'], PHYS), 'Close Combat', SNORLAX()],
		['Coba Berry', DRAGONITE(['Aerial Ace']), 'Aerial Ace', set('Venusaur', ['Energy Ball'], {evs: BULKY})],
		['Colbur Berry', CHOMP(['Crunch']), 'Crunch', set('Gengar', ['Shadow Ball'], {evs: BULKY})],
		['Haban Berry', CHOMP(['Dragon Claw']), 'Dragon Claw', DRAGONITE(['Dragon Claw'], {evs: BULKY})],
		['Kasib Berry', GENGAR(['Shadow Ball']), 'Shadow Ball', set('Alakazam', ['Psychic'], {evs: BULKY})],
		['Kebia Berry', GENGAR(['Sludge Bomb']), 'Sludge Bomb', CLEFABLE()],
		['Occa Berry', ARCANINE(['Flamethrower']), 'Flamethrower', METAGROSS()],
		['Passho Berry', BLASTOISE(['Surf']), 'Surf', set('Tyranitar', ['Rock Slide'], {evs: BULKY})],
		['Payapa Berry', set('Alakazam', ['Psychic'], SPEC), 'Psychic', set('Lucario', ['Close Combat'], {evs: BULKY})],
		['Rindo Berry', set('Venusaur', ['Energy Ball'], SPEC), 'Energy Ball', BLASTOISE(['Surf'], {evs: BULKY})],
		['Roseli Berry', CLEFABLE(['Moonblast'], SPEC), 'Moonblast', CHOMP()],
		['Shuca Berry', CHOMP(['Earthquake']), 'Earthquake', METAGROSS()],
		['Tanga Berry', set('Scizor', ['X-Scissor'], PHYS), 'X-Scissor', set('Alakazam', ['Psychic'], {evs: BULKY})],
		['Wacan Berry', set('Raichu', ['Thunderbolt'], SPEC), 'Thunderbolt', BLASTOISE(['Surf'], {evs: BULKY})],
		['Yache Berry', set('Glalie', ['Ice Beam'], SPEC), 'Ice Beam', CHOMP()],
	];
	for (const [berry, attacker, move, target] of berries) {
		const holder = {...target, item: berry};
		it(`items_${toID(berry)}_super_effective`, `${berry}: a super-effective ${move} 0.5x (the berry is eaten)`, attacker, move, holder);
	}
	it('items_chilanberry_normal', 'Chilan Berry: a Normal move 0.5x (no super-effective need)', SNORLAX(['Body Slam'], PHYS), 'Body Slam',
		CHOMP(['Dragon Claw'], {item: 'Chilan Berry'}));
	it('items_chilanberry_other_type', 'Chilan Berry: a move of another type is not changed', CHOMP(['Dragon Claw']), 'Dragon Claw',
		SNORLAX(['Body Slam'], {item: 'Chilan Berry'}));
	it('items_occaberry_not_super_effective', 'Occa Berry: a Fire move that is not super effective does not eat it', ARCANINE(['Flamethrower']),
		'Flamethrower', SNORLAX(['Body Slam'], {item: 'Occa Berry'}));
	it('items_occaberry_other_type', 'Occa Berry: a super-effective move of another type does not eat it', CHOMP(['Earthquake']), 'Earthquake',
		METAGROSS(['Iron Head'], {item: 'Occa Berry'}));
	it('items_yacheberry_double_super_effective_crit', 'Yache Berry against a 4x Ice Beam, critical hit included', set('Glalie', ['Ice Beam'], SPEC),
		'Ice Beam', CHOMP(['Dragon Claw'], {item: 'Yache Berry'}));
	it('items_shucaberry_spread_lifeorb', 'Shuca Berry against a spread Earthquake from a Life Orb holder (three final modifiers)',
		CHOMP(['Earthquake'], {item: 'Life Orb'}), 'Earthquake', METAGROSS(['Iron Head'], {item: 'Shuca Berry'}), [{op: 'faint', slot: 'p1b'}]);
	it('items_occaberry_reflect_screens', 'Occa Berry with Light Screen on the holder\'s side', ARCANINE(['Flamethrower']), 'Flamethrower',
		METAGROSS(['Iron Head'], {item: 'Occa Berry'}), [{op: 'side', side: 'p2', id: 'lightscreen'}]);
	// merge of U6 and U7: Ripen meets the berries (its onEatItem sets berryWeaken, its onSourceModifyDamage then halves
	// again; Unnerve stops the berry and so Ripen's half; Mold Breaker cannot stop Ripen, whose flags are empty)
	it('items_occaberry_ripen', 'Occa Berry on a Ripen holder: the berry 0.5x, then Ripen 0.5x again (berryWeaken set by eating it)',
		ARCANINE(['Flamethrower']), 'Flamethrower', METAGROSS(['Iron Head'], {item: 'Occa Berry', ability: 'Ripen'}));
	it('items_chilanberry_ripen', 'Chilan Berry on a Ripen holder: a Normal move 0.5x twice', SNORLAX(['Body Slam'], PHYS), 'Body Slam',
		CHOMP(['Dragon Claw'], {item: 'Chilan Berry', ability: 'Ripen'}));
	it('items_occaberry_ripen_unnerve', 'Occa Berry on a Ripen holder, Unnerve on the attacker: not eaten, so no Ripen half either',
		ARCANINE(['Flamethrower'], {ability: 'Unnerve'}), 'Flamethrower', METAGROSS(['Iron Head'], {item: 'Occa Berry', ability: 'Ripen'}));
	it('items_occaberry_ripen_not_super_effective', 'Occa Berry on a Ripen holder, a Fire move that is not super effective: neither applies',
		ARCANINE(['Flamethrower']), 'Flamethrower', SNORLAX(['Body Slam'], {item: 'Occa Berry', ability: 'Ripen'}));
	it('items_shucaberry_ripen_moldbreaker', 'Shuca Berry on a Ripen holder against a Mold Breaker Earthquake: Ripen is not breakable',
		set('Excadrill', ['Earthquake'], {...PHYS, ability: 'Mold Breaker'}), 'Earthquake', METAGROSS(['Iron Head'], {item: 'Shuca Berry', ability: 'Ripen'}),
		[{op: 'faint', slot: 'p1b'}]);
	// merge of U6 and U8: a berry eaten in the hit, then Showdown's damage step (the dealt values): Cheek Pouch heals a
	// third of the max HP first (the HP cap rises); Symbiosis hands the ally's item over; Unburden's AfterUseItem only
	// adds its speed volatile
	it('items_occaberry_cheekpouch_low_hp', 'Occa Berry eaten by a Cheek Pouch holder at 20 HP: healed before the damage step, so the dealt values are capped higher',
		ARCANINE(['Flamethrower']), 'Flamethrower', METAGROSS(['Iron Head'], {item: 'Occa Berry', ability: 'Cheek Pouch'}),
		[{op: 'hp', slot: 'p2a', hp: 20}]);
	it('items_occaberry_cheekpouch_full_hp', 'Occa Berry eaten by a Cheek Pouch holder at full HP: no heal',
		ARCANINE(['Flamethrower']), 'Flamethrower', METAGROSS(['Iron Head'], {item: 'Occa Berry', ability: 'Cheek Pouch'}));
	it('items_occaberry_cheekpouch_not_eaten', 'Cheek Pouch with an Occa Berry that is not eaten (not super effective): no heal',
		ARCANINE(['Flamethrower']), 'Flamethrower', SNORLAX(['Body Slam'], {item: 'Occa Berry', ability: 'Cheek Pouch'}),
		[{op: 'hp', slot: 'p2a', hp: 20}]);
	it('items_occaberry_symbiosis_lifeorb', 'Occa Berry eaten next to a Symbiosis ally holding Life Orb: handed over, no value changes',
		ARCANINE(['Flamethrower']), 'Flamethrower', METAGROSS(['Iron Head'], {item: 'Occa Berry'}), [],
		{targetPartner: set('Florges', ['Moonblast'], {ability: 'Symbiosis', item: 'Life Orb'})});
	it('items_occaberry_symbiosis_focussash_low_hp', 'Occa Berry eaten below full HP next to a Symbiosis ally holding Focus Sash: the Sash cannot act',
		ARCANINE(['Flamethrower']), 'Flamethrower', METAGROSS(['Iron Head'], {item: 'Occa Berry'}), [{op: 'hp', slot: 'p2a', hp: 30}],
		{targetPartner: set('Florges', ['Moonblast'], {ability: 'Symbiosis', item: 'Focus Sash'})});
	it('items_occaberry_unburden', 'Occa Berry eaten by an Unburden holder: the values are the berry\'s (Unburden changes only speed)',
		ARCANINE(['Flamethrower']), 'Flamethrower', METAGROSS(['Iron Head'], {item: 'Occa Berry', ability: 'Unburden'}));
	it('items_chilanberry_cheekpouch_sturdy_free', 'Chilan Berry eaten by a Cheek Pouch holder at 1 HP: healed by a third, then the cap',
		SNORLAX(['Body Slam'], PHYS), 'Body Slam', CHOMP(['Dragon Claw'], {item: 'Chilan Berry', ability: 'Cheek Pouch'}),
		[{op: 'hp', slot: 'p2a', hp: 1}]);
	it('items_berry_magicroom', 'A resist berry under Magic Room: not eaten', CHOMP(['Earthquake']), 'Earthquake',
		METAGROSS(['Iron Head'], {item: 'Shuca Berry'}), [{op: 'pseudo', id: 'magicroom'}]);
	it('items_berry_used_up', 'A resist berry already used up: full damage', CHOMP(['Earthquake']), 'Earthquake',
		METAGROSS(['Iron Head'], {item: 'Shuca Berry'}), [{op: 'useItem', slot: 'p2a'}]);
	it('items_berry_removed', 'A resist berry taken away: full damage', CHOMP(['Earthquake']), 'Earthquake',
		METAGROSS(['Iron Head'], {item: 'Shuca Berry'}), [{op: 'item', slot: 'p2a', item: ''}]);
	it('items_berry_ally_target', 'A resist berry on the attacker\'s own ally (a hit into the ally)', CHOMP(['Earthquake']), 'Earthquake',
		SNORLAX(), [], {partner: METAGROSS(['Iron Head'], {item: 'Shuca Berry'}), target: 'p1b'});
	// Unnerve (onFoeTryEatItem): the berry is not eaten
	it('items_berry_unnerve_attacker', 'Unnerve on the attacker: the target\'s resist berry is not eaten', CHOMP(['Earthquake'], {ability: 'Unnerve'}),
		'Earthquake', METAGROSS(['Iron Head'], {item: 'Shuca Berry'}));
	it('items_berry_unnerve_partner', 'Unnerve on the attacker\'s partner: the target\'s berry is not eaten', CHOMP(['Earthquake']), 'Earthquake',
		METAGROSS(['Iron Head'], {item: 'Shuca Berry'}), [], {partner: set('Persian', ['Fake Out'], {ability: 'Unnerve'})});
	it('items_berry_unnerve_fainted_partner', 'Unnerve on a fainted partner of the attacker: the berry is eaten', CHOMP(['Earthquake']), 'Earthquake',
		METAGROSS(['Iron Head'], {item: 'Shuca Berry'}), [{op: 'faint', slot: 'p1b'}], {partner: set('Persian', ['Fake Out'], {ability: 'Unnerve'})});
	it('items_berry_unnerve_own_side', 'Unnerve on the berry holder\'s own partner: the berry is eaten', CHOMP(['Earthquake']), 'Earthquake',
		METAGROSS(['Iron Head'], {item: 'Shuca Berry'}), [], {targetPartner: set('Persian', ['Fake Out'], {ability: 'Unnerve'})});
	it('items_berry_unnerve_into_ally', 'A hit into the attacker\'s ally that holds a berry, with Unnerve on the other side', CHOMP(['Earthquake']),
		'Earthquake', SNORLAX(['Body Slam'], {ability: 'Unnerve'}), [], {partner: METAGROSS(['Iron Head'], {item: 'Shuca Berry'}), target: 'p1b'});
	// abilities that react to the berry being eaten (item-use events)
	it('items_berry_cheekpouch', 'Cheek Pouch on the berry holder: the berry is eaten (its heal changes only the HP after the hit)',
		set('Raichu', ['Thunderbolt'], SPEC), 'Thunderbolt', set('Dedenne', ['Dazzling Gleam'], {ability: 'Cheek Pouch', item: 'Wacan Berry'}),
		[{op: 'hp', slot: 'p2a', hp: 40}]);
	it('items_berry_cudchew', 'Cud Chew on the berry holder: the berry is eaten (remembered for later only)', SNORLAX(['Body Slam'], PHYS),
		'Body Slam', set('Farigiraf', ['Psychic'], {evs: BULKY, ability: 'Cud Chew', item: 'Chilan Berry'}));
	it('items_berry_symbiosis_partner', 'Symbiosis on the berry holder\'s partner: it hands its item over after the berry (the values are not changed)',
		CHOMP(['Earthquake']), 'Earthquake', METAGROSS(['Iron Head'], {item: 'Shuca Berry'}), [],
		{targetPartner: set('Florges', ['Moonblast'], {ability: 'Symbiosis', item: 'Life Orb'})});
	// accuracy items
	it('items_brightpowder', 'Bright Powder: Rock Slide\'s accuracy 3686/4096', set('Tyranitar', ['Rock Slide'], PHYS), 'Rock Slide',
		SNORLAX(['Body Slam'], {item: 'Bright Powder'}));
	it('items_brightpowder_always_hits', 'Bright Powder against a move that never misses', DRAGONITE(['Aerial Ace']), 'Aerial Ace',
		SNORLAX(['Body Slam'], {item: 'Bright Powder'}));
	it('items_widelens', 'Wide Lens: Rock Slide\'s accuracy 4505/4096', set('Tyranitar', ['Rock Slide'], {...PHYS, item: 'Wide Lens'}), 'Rock Slide', SNORLAX());
	it('items_widelens_brightpowder_evasion', 'Wide Lens against Bright Powder and evasion +1', set('Tyranitar', ['Rock Slide'], {...PHYS, item: 'Wide Lens'}),
		'Rock Slide', SNORLAX(['Body Slam'], {item: 'Bright Powder'}), [{op: 'boosts', slot: 'p2a', boosts: {evasion: 1}}]);
	it('items_zoomlens_target_moved', 'Zoom Lens when the target has no move left this turn: accuracy 4915/4096',
		set('Tyranitar', ['Rock Slide'], {...PHYS, item: 'Zoom Lens'}), 'Rock Slide', SNORLAX());
	it('items_widelens_gravity', 'Wide Lens under Gravity (two accuracy modifiers)', set('Tyranitar', ['Rock Slide'], {...PHYS, item: 'Wide Lens'}),
		'Rock Slide', SNORLAX(), [{op: 'pseudo', id: 'gravity'}]);
	// Iron Ball and Air Balloon (grounding and effectiveness)
	it('items_ironball_flying_ground', 'Iron Ball on a Flying type: Earthquake hits, neutrally', CHOMP(['Earthquake']), 'Earthquake',
		DRAGONITE(['Dragon Claw'], {item: 'Iron Ball'}));
	it('items_ironball_steel_flying', 'Iron Ball on a Flying / Steel type: Earthquake neutral (the Steel weakness is gone too)', CHOMP(['Earthquake']),
		'Earthquake', set('Corviknight', ['Brave Bird'], {evs: BULKY, item: 'Iron Ball'}));
	it('items_ironball_gravity', 'Iron Ball under Gravity: the Flying holder takes Ground moves by the type chart again', CHOMP(['Earthquake']),
		'Earthquake', set('Corviknight', ['Brave Bird'], {evs: BULKY, item: 'Iron Ball'}), [{op: 'pseudo', id: 'gravity'}]);
	it('items_ironball_not_flying', 'Iron Ball on a target that is not Flying: no change', CHOMP(['Earthquake']), 'Earthquake',
		METAGROSS(['Iron Head'], {item: 'Iron Ball'}));
	it('items_ironball_other_type', 'Iron Ball on a Flying type: a move that is not Ground is not changed', set('Raichu', ['Thunderbolt'], SPEC),
		'Thunderbolt', DRAGONITE(['Dragon Claw'], {item: 'Iron Ball'}));
	it('items_ironball_magicroom', 'Iron Ball under Magic Room: the Flying holder is immune to Ground again', CHOMP(['Earthquake']), 'Earthquake',
		DRAGONITE(['Dragon Claw'], {item: 'Iron Ball'}), [{op: 'pseudo', id: 'magicroom'}]);
	it('items_airballoon_ground_immune', 'Air Balloon: immune to Ground moves', CHOMP(['Earthquake']), 'Earthquake',
		METAGROSS(['Iron Head'], {item: 'Air Balloon'}));
	it('items_airballoon_gravity', 'Air Balloon under Gravity: Ground moves hit', CHOMP(['Earthquake']), 'Earthquake',
		METAGROSS(['Iron Head'], {item: 'Air Balloon'}), [{op: 'pseudo', id: 'gravity'}]);
	it('items_airballoon_other_move', 'Air Balloon: a move that is not Ground is not changed', CHOMP(['Dragon Claw']), 'Dragon Claw',
		METAGROSS(['Iron Head'], {item: 'Air Balloon'}));
	it('items_airballoon_attacker_terrain', 'Air Balloon on the attacker in Electric Terrain: not grounded, no terrain boost',
		set('Raichu', ['Thunderbolt'], {...SPEC, item: 'Air Balloon'}), 'Thunderbolt', SNORLAX(), [{op: 'terrain', id: 'electricterrain'}]);
	// the Damage step (getDamage's values unchanged; the dealt values change)
	it('items_focussash_full_hp', 'Focus Sash at full HP against a hit that would KO: the getDamage values are unchanged (the dealt ones stop at 1 HP)',
		CHOMP(['Earthquake'], {item: 'Choice Band'}), 'Earthquake', set('Raichu', ['Thunderbolt'], {item: 'Focus Sash'}));
	it('items_focussash_not_full_hp', 'Focus Sash below full HP: no effect', CHOMP(['Earthquake']), 'Earthquake',
		set('Raichu', ['Thunderbolt'], {item: 'Focus Sash'}), [{op: 'hp', slot: 'p2a', hp: 100}]);
	// no change to the values
	it('items_kingsrock', 'King\'s Rock adds only a flinch chance: the values are not changed', CHOMP(['Dragon Claw'], {item: 'King\'s Rock'}),
		'Dragon Claw', SNORLAX());
	it('items_scopelens', 'Scope Lens changes only the critical-hit chance: the values are not changed', CHOMP(['Dragon Claw'], {item: 'Scope Lens'}),
		'Dragon Claw', SNORLAX());
	it('items_leek_sirfetchd', 'Leek on Sirfetch\'d changes only the critical-hit chance: the values are not changed',
		set('Sirfetch’d', ['Close Combat'], {...PHYS, item: 'Leek'}), 'Close Combat', SNORLAX());
	return out;
}

// U7: the ability rows (category damage_abilities). Each scenario has the ability on a Pokémon of the battle and
// an attack whose value the handler changes (or, for a handler that changes no value the calculator reports,
// leaves as it is); every expected value is the reference's.
function damageAbilities() {
	const out = [];
	const PHYS = {hp: 2, atk: 32, spe: 32};
	const A = (name, description, attacker, target, move, steps = [], o = {}) =>
		out.push(def('damage_abilities', name, description,
			teams(attacker, o.ally || GENGAR(), target, o.foeAlly || CLEFABLE(), steps), move, o));
	const ab = (species, moves, ability, o = {}) => set(species, moves, {ability, ...o});
	const phys = (species, moves, ability, o = {}) => ab(species, moves, ability, {evs: PHYS, nature: 'Adamant', ...o});
	const spec = (species, moves, ability, o = {}) => ab(species, moves, ability, {evs: SPECIAL, nature: 'Modest', ...o});
	const tgt = (ability, o = {}) => SNORLAX(['Body Slam'], {ability, ...o});

	// base power
	A('ab_technician_weak_move', 'Technician: a 40 base power move 1.5x', phys('Scizor', ['Bullet Punch'], 'Technician'), tgt('Run Away'), 'Bullet Punch');
	A('ab_technician_60_power', 'Technician: a 60 base power move is boosted (<= 60)', phys('Scizor', ['Aerial Ace'], 'Technician'), tgt('Run Away'), 'Aerial Ace');
	A('ab_technician_strong_move', 'Technician: an 80 base power move is not boosted', phys('Scizor', ['X-Scissor'], 'Technician'), tgt('Run Away'), 'X-Scissor');
	A('ab_technician_helpinghand', 'Technician (priority 30) runs before Helping Hand (10): 40 x 1.5 x 1.5',
		phys('Scizor', ['Bullet Punch'], 'Technician'), tgt('Run Away'), 'Bullet Punch', [{op: 'volatile', slot: 'p1a', id: 'helpinghand'}]);
	A('ab_pixilate_hyper_voice', 'Pixilate: a Normal move becomes Fairy, boosted 4915/4096', spec('Sylveon', ['Hyper Voice'], 'Pixilate'), CHOMP(), 'Hyper Voice');
	A('ab_pixilate_fairy_move', 'Pixilate: a Fairy move is not changed', spec('Sylveon', ['Moonblast'], 'Pixilate'), CHOMP(), 'Moonblast');
	A('ab_aerilate_body_slam', 'Aerilate: Body Slam becomes Flying', phys('Salamence', ['Body Slam'], 'Aerilate'), set('Meganium', ['Energy Ball']), 'Body Slam');
	A('ab_refrigerate_extreme_speed', 'Refrigerate: Extreme Speed becomes Ice', phys('Glalie', ['Extreme Speed'], 'Refrigerate'), CHOMP(), 'Extreme Speed');
	A('ab_dragonize_double_edge', 'Dragonize: Double-Edge becomes Dragon', phys('Feraligatr', ['Double-Edge'], 'Dragonize'), CHOMP(), 'Double-Edge');
	A('ab_dragonize_ghost_target', 'Dragonize: a Normal move into a Ghost type hits as Dragon', phys('Feraligatr', ['Body Slam'], 'Dragonize'), GENGAR(), 'Body Slam');
	A('ab_liquidvoice_hyper_voice', 'Liquid Voice: a sound move becomes Water (no boost)', spec('Primarina', ['Hyper Voice'], 'Liquid Voice'), CHOMP(), 'Hyper Voice');
	A('ab_ironfist_punch', 'Iron Fist: a punching move 4915/4096', phys('Lucario', ['Ice Punch'], 'Iron Fist'), CHOMP(), 'Ice Punch');
	A('ab_ironfist_other', 'Iron Fist: a move that is not a punch is not changed', phys('Lucario', ['Close Combat'], 'Iron Fist'), tgt('Run Away'), 'Close Combat');
	A('ab_reckless_recoil', 'Reckless: a recoil move 4915/4096', phys('Staraptor', ['Brave Bird'], 'Reckless'), CHOMP(), 'Brave Bird');
	A('ab_reckless_no_recoil', 'Reckless: a move without recoil is not changed', phys('Staraptor', ['Close Combat'], 'Reckless'), tgt('Run Away'), 'Close Combat');
	A('ab_sheerforce_secondary', 'Sheer Force: a move with a secondary effect 5325/4096', spec('Arcanine', ['Flamethrower'], 'Sheer Force'), METAGROSS(), 'Flamethrower');
	A('ab_sheerforce_no_secondary', 'Sheer Force: a move without a secondary effect is not changed', phys('Garchomp', ['Dragon Claw'], 'Sheer Force'), tgt('Run Away'), 'Dragon Claw');
	A('ab_toughclaws_contact', 'Tough Claws: a contact move 5325/4096', phys('Garchomp', ['Dragon Claw'], 'Tough Claws'), tgt('Run Away'), 'Dragon Claw');
	A('ab_toughclaws_no_contact', 'Tough Claws: Earthquake (no contact) is not changed', phys('Garchomp', ['Earthquake'], 'Tough Claws'), METAGROSS(), 'Earthquake');
	A('ab_strongjaw_bite', 'Strong Jaw: a biting move 1.5x', phys('Tyranitar', ['Crunch'], 'Strong Jaw'), GENGAR(), 'Crunch', [], {ally: CHOMP()});
	A('ab_megalauncher_pulse', 'Mega Launcher: a pulse move 1.5x', spec('Blastoise', ['Water Pulse'], 'Mega Launcher'), CHOMP(), 'Water Pulse');
	A('ab_sharpness_slicing', 'Sharpness: a slicing move 1.5x', phys('Scizor', ['X-Scissor'], 'Sharpness'), tgt('Run Away'), 'X-Scissor');
	A('ab_toxicboost_poisoned', 'Toxic Boost (Champions): a physical move 2x while poisoned', phys('Garchomp', ['Dragon Claw'], 'Toxic Boost'),
		tgt('Run Away'), 'Dragon Claw', [{op: 'status', slot: 'p1a', status: 'psn'}]);
	A('ab_toxicboost_special', 'Toxic Boost (Champions): a special move is not boosted', spec('Gengar', ['Sludge Bomb'], 'Toxic Boost'),
		tgt('Run Away'), 'Sludge Bomb', [{op: 'status', slot: 'p1a', status: 'tox'}]);
	A('ab_punkrock_attacker', 'Punk Rock: a sound move 5325/4096', spec('Toxtricity', ['Boomburst'], 'Punk Rock'), tgt('Run Away'), 'Boomburst');
	A('ab_punkrock_target', 'Punk Rock on the target: a sound move 0.5x', spec('Sylveon', ['Hyper Voice'], 'Run Away'), tgt('Punk Rock'), 'Hyper Voice');
	A('ab_rivalry_same_gender', 'Rivalry: same gender 1.25x', phys('Garchomp', ['Dragon Claw'], 'Rivalry', {gender: 'M'}), tgt('Run Away', {gender: 'M'}), 'Dragon Claw');
	A('ab_rivalry_opposite_gender', 'Rivalry: opposite gender 0.75x', phys('Garchomp', ['Dragon Claw'], 'Rivalry', {gender: 'M'}), tgt('Run Away', {gender: 'F'}), 'Dragon Claw');
	A('ab_rivalry_genderless_target', 'Rivalry into a genderless Pokemon (gender N is set: 0.75x)', phys('Garchomp', ['Dragon Claw'], 'Rivalry', {gender: 'F'}), METAGROSS(), 'Dragon Claw');
	A('ab_analytic_no_one_left_to_move', 'Analytic: no other Pokemon still to move this turn: 5325/4096', spec('Starmie', ['Flash Cannon'], 'Analytic'), tgt('Run Away'), 'Flash Cannon');
	A('ab_sandforce_sandstorm', 'Sand Force in sand: a Ground move 5325/4096', phys('Excadrill', ['Earthquake'], 'Sand Force'), METAGROSS(), 'Earthquake', [{op: 'weather', id: 'sandstorm'}]);
	A('ab_sandforce_no_sand', 'Sand Force without sand: not changed', phys('Excadrill', ['Iron Head'], 'Sand Force'), tgt('Run Away'), 'Iron Head');
	A('ab_supremeoverlord_one_fallen', 'Supreme Overlord with one fainted ally: 4506/4096',
		phys('Kingambit', ['Iron Head'], 'Run Away'), tgt('Run Away'), 'Iron Head',
		[{op: 'faint', slot: 'p1b'}, {op: 'ability', slot: 'p1a', ability: 'Supreme Overlord'}]);
	A('ab_steelyspirit_ally', 'Steely Spirit on the attacker\'s ally: a Steel move 1.5x', METAGROSS(['Iron Head']), tgt('Run Away'), 'Iron Head', [],
		{ally: set('Perrserker', ['Iron Head'], {ability: 'Steely Spirit'})});
	A('ab_steelyspirit_both', 'Steely Spirit on the attacker and its ally: 1.5x twice', METAGROSS(['Iron Head'], {ability: 'Steely Spirit'}), tgt('Run Away'), 'Iron Head', [],
		{ally: set('Perrserker', ['Iron Head'], {ability: 'Steely Spirit'})});
	A('ab_fairyaura_attacker', 'Fairy Aura on the attacker: a Fairy move 5448/4096', CLEFABLE(['Moonblast'], {ability: 'Fairy Aura', evs: SPECIAL, nature: 'Modest'}), CHOMP(), 'Moonblast');
	A('ab_fairyaura_foe_and_ally', 'Fairy Aura on a foe and on the ally: one boost only', CLEFABLE(['Moonblast'], {evs: SPECIAL, nature: 'Modest'}), CHOMP(), 'Moonblast', [],
		{ally: set('Gardevoir', ['Moonblast'], {ability: 'Fairy Aura'}), foeAlly: set('Hatterene', ['Psychic'], {ability: 'Fairy Aura'})});
	A('ab_dryskin_fire', 'Dry Skin on the target: a Fire move\'s base power 1.25x', ARCANINE(), tgt('Dry Skin'), 'Flamethrower');
	A('ab_dryskin_water_heal', 'Dry Skin heals from a Water move (TryHit); the values are the move\'s', BLASTOISE(), tgt('Dry Skin'), 'Surf',
		[{op: 'hp', slot: 'p2a', hp: 100}]);

	// attack and defense
	A('ab_blaze_low_hp', 'Blaze at a third of its HP or less: a Fire move 1.5x', spec('Arcanine', ['Flamethrower'], 'Blaze'), METAGROSS(), 'Flamethrower',
		[{op: 'hp', slot: 'p1a', hp: 50}]);
	A('ab_blaze_high_hp', 'Blaze above a third of its HP: not changed', spec('Arcanine', ['Flamethrower'], 'Blaze'), METAGROSS(), 'Flamethrower');
	A('ab_overgrow_low_hp', 'Overgrow at low HP: a Grass move 1.5x', spec('Meganium', ['Energy Ball'], 'Overgrow'), tgt('Run Away'), 'Energy Ball',
		[{op: 'hp', slot: 'p1a', hp: 30}]);
	A('ab_torrent_low_hp_physical', 'Torrent at low HP: a physical Water move 1.5x', phys('Feraligatr', ['Waterfall'], 'Torrent'), tgt('Run Away'), 'Waterfall',
		[{op: 'hp', slot: 'p1a', hp: 40}]);
	A('ab_swarm_low_hp', 'Swarm at low HP: a Bug move 1.5x', spec('Volcarona', ['Bug Buzz'], 'Swarm'), tgt('Run Away'), 'Bug Buzz',
		[{op: 'hp', slot: 'p1a', hp: 20}]);
	A('ab_blaze_and_thickfat', 'Blaze (attacker) and Thick Fat (target) in one band of the Sp. Atk event', spec('Arcanine', ['Flamethrower'], 'Blaze'),
		tgt('Thick Fat'), 'Flamethrower', [{op: 'hp', slot: 'p1a', hp: 50}]);
	A('ab_dragonsmaw', 'Dragon\'s Maw: a Dragon move 1.5x', spec('Garchomp', ['Draco Meteor'], "Dragon's Maw"), tgt('Run Away'), 'Draco Meteor');
	A('ab_firemane', 'Fire Mane (Champions): a Fire move 1.5x', spec('Pyroar', ['Flamethrower'], 'Fire Mane'), tgt('Run Away'), 'Flamethrower');
	A('ab_transistor', 'Transistor: an Electric move 5325/4096', spec('Raichu', ['Thunderbolt'], 'Transistor'), tgt('Run Away'), 'Thunderbolt');
	A('ab_stakeout_new_target', 'Stakeout: a target that has not been on the field a full turn: 2x', phys('Garchomp', ['Dragon Claw'], 'Stakeout'), tgt('Run Away'), 'Dragon Claw');
	A('ab_flashfire_volatile', 'Flash Fire\'s boost (the volatile, Champions: kept whatever the ability): a Fire move 1.5x', spec('Arcanine', ['Flamethrower'], 'Flash Fire'),
		METAGROSS(), 'Flamethrower', [{op: 'volatile', slot: 'p1a', id: 'flashfire'}]);
	A('ab_flashfire_volatile_other_ability', 'The Flash Fire volatile on a Pokemon without Flash Fire still boosts (Champions)', spec('Arcanine', ['Flamethrower'], 'Run Away'),
		METAGROSS(), 'Flamethrower', [{op: 'volatile', slot: 'p1a', id: 'flashfire'}]);
	A('ab_flashfire_target_always_hits', 'Flash Fire on the target: its TryHit makes the move always hit (Fire Blast, 85%)', spec('Arcanine', ['Fire Blast'], 'Run Away'),
		tgt('Flash Fire'), 'Fire Blast');
	A('ab_guts_burned', 'Guts while burned: Attack 1.5x and no burn halving', phys('Garchomp', ['Dragon Claw'], 'Guts'), tgt('Run Away'), 'Dragon Claw',
		[{op: 'status', slot: 'p1a', status: 'brn'}]);
	A('ab_guts_poisoned', 'Guts while poisoned: Attack 1.5x', phys('Garchomp', ['Dragon Claw'], 'Guts'), tgt('Run Away'), 'Dragon Claw',
		[{op: 'status', slot: 'p1a', status: 'psn'}]);
	A('ab_hugepower', 'Huge Power: Attack 2x', phys('Azumarill', ['Waterfall'], 'Huge Power'), tgt('Run Away'), 'Waterfall');
	A('ab_hugepower_special_unchanged', 'Huge Power: a special move is not changed', spec('Azumarill', ['Surf'], 'Huge Power'), tgt('Run Away'), 'Surf');
	A('ab_purepower', 'Pure Power: Attack 2x', phys('Medicham', ['Close Combat'], 'Pure Power'), tgt('Run Away'), 'Close Combat');
	A('ab_hustle_attack_and_accuracy', 'Hustle: Attack x1.5 (modify) and a physical move\'s accuracy 3277/4096', phys('Garchomp', ['Rock Slide'], 'Hustle'), tgt('Run Away'), 'Rock Slide');
	A('ab_hustle_special_accuracy', 'Hustle: a special move\'s accuracy is not changed', spec('Gengar', ['Focus Blast'], 'Hustle'), tgt('Run Away'), 'Focus Blast');
	A('ab_plus_with_minus_ally', 'Plus with a Minus ally: Sp. Atk 1.5x', spec('Raichu', ['Thunderbolt'], 'Plus'), tgt('Run Away'), 'Thunderbolt', [],
		{ally: set('Pikachu', ['Thunderbolt'], {ability: 'Minus'})});
	A('ab_minus_with_plus_ally', 'Minus with a Plus ally: Sp. Atk 1.5x', spec('Raichu', ['Thunderbolt'], 'Minus'), tgt('Run Away'), 'Thunderbolt', [],
		{ally: set('Pikachu', ['Thunderbolt'], {ability: 'Plus'})});
	A('ab_plus_alone', 'Plus without a Plus or Minus ally: not changed', spec('Raichu', ['Thunderbolt'], 'Plus'), tgt('Run Away'), 'Thunderbolt');
	A('ab_solarpower_sun', 'Solar Power in sun: Sp. Atk 1.5x', spec('Charizard', ['Air Slash'], 'Solar Power'), tgt('Run Away'), 'Air Slash', [{op: 'weather', id: 'sunnyday'}]);
	A('ab_slowstart_halved', 'Slow Start (its counter set when it came in): Attack 0.5x', phys('Snorlax', ['Body Slam'], 'Slow Start'), METAGROSS(), 'Body Slam');
	A('ab_waterbubble_attacker', 'Water Bubble: a Water move 2x', spec('Araquanid', ['Surf'], 'Water Bubble'), tgt('Run Away'), 'Surf');
	A('ab_waterbubble_target', 'Water Bubble on the target: a Fire move 0.5x', ARCANINE(), tgt('Water Bubble'), 'Flamethrower');
	A('ab_heatproof_fire', 'Heatproof on the target: a Fire move\'s attack 0.5x', ARCANINE(), METAGROSS(['Iron Head'], {ability: 'Heatproof'}), 'Flamethrower');
	A('ab_purifyingsalt_ghost', 'Purifying Salt on the target: a Ghost move 0.5x', GENGAR(), METAGROSS(['Iron Head'], {ability: 'Purifying Salt'}), 'Shadow Ball');
	A('ab_thickfat_ice', 'Thick Fat: an Ice move 0.5x', spec('Glalie', ['Ice Beam'], 'Run Away'), tgt('Thick Fat'), 'Ice Beam');
	A('ab_thickfat_physical_fire', 'Thick Fat: a physical Fire move 0.5x', phys('Arcanine', ['Flare Blitz'], 'Run Away'), tgt('Thick Fat'), 'Flare Blitz');
	A('ab_furcoat', 'Fur Coat: Defense 2x', CHOMP(['Dragon Claw']), tgt('Fur Coat'), 'Dragon Claw');
	A('ab_furcoat_special', 'Fur Coat: a special move is not changed', GENGAR(), tgt('Fur Coat'), 'Sludge Bomb');
	A('ab_grasspelt_grassy_terrain', 'Grass Pelt in Grassy Terrain: Defense 1.5x', CHOMP(['Dragon Claw']), tgt('Grass Pelt'), 'Dragon Claw', [{op: 'terrain', id: 'grassyterrain'}]);
	A('ab_marvelscale_statused', 'Marvel Scale with a status: Defense 1.5x', CHOMP(['Dragon Claw']), tgt('Marvel Scale'), 'Dragon Claw', [{op: 'status', slot: 'p2a', status: 'par'}]);

	// final damage
	A('ab_sniper_values', 'Sniper: the critical-hit values 1.5x more', phys('Garchomp', ['Dragon Claw'], 'Sniper'), tgt('Run Away'), 'Dragon Claw');
	A('ab_friendguard_ally_of_target', 'Friend Guard on the target\'s ally: 0.75x', CHOMP(['Dragon Claw']), tgt('Run Away'), 'Dragon Claw', [],
		{foeAlly: CLEFABLE(['Moonblast'], {ability: 'Friend Guard'})});
	A('ab_friendguard_on_target_itself', 'Friend Guard on the target itself: not changed', CHOMP(['Dragon Claw']), tgt('Friend Guard'), 'Dragon Claw');
	A('ab_auraguard_contact', 'Aura Guard (Champions) on the target: a contact move 0.5x', CHOMP(['Dragon Claw']), tgt('Aura Guard'), 'Dragon Claw');
	A('ab_auraguard_no_contact', 'Aura Guard: a move without contact is not changed', CHOMP(['Earthquake']), tgt('Aura Guard'), 'Earthquake');
	A('ab_filter_super_effective', 'Filter: super-effective damage 0.75x', CHOMP(['Earthquake']), METAGROSS(['Iron Head'], {ability: 'Filter'}), 'Earthquake');
	A('ab_filter_neutral', 'Filter: neutral damage is not changed', CHOMP(['Dragon Claw']), tgt('Filter'), 'Dragon Claw');
	A('ab_solidrock_super_effective', 'Solid Rock: super-effective damage 0.75x', BLASTOISE(), set('Tyranitar', ['Rock Slide'], {ability: 'Solid Rock'}), 'Surf');
	A('ab_fluffy_contact', 'Fluffy: a contact move 0.5x', CHOMP(['Dragon Claw']), tgt('Fluffy'), 'Dragon Claw');
	A('ab_fluffy_fire', 'Fluffy: a Fire move 2x', ARCANINE(), tgt('Fluffy'), 'Flamethrower');
	A('ab_fluffy_contact_fire', 'Fluffy: a contact Fire move 2x and 0.5x', phys('Arcanine', ['Flare Blitz'], 'Run Away'), tgt('Fluffy'), 'Flare Blitz');
	A('ab_multiscale_full_hp', 'Multiscale at full HP: 0.5x', CHOMP(['Dragon Claw']), set('Dragonite', ['Extreme Speed'], {ability: 'Multiscale', evs: BULKY}), 'Dragon Claw');
	A('ab_multiscale_not_full', 'Multiscale below full HP: not changed', CHOMP(['Dragon Claw']), set('Dragonite', ['Extreme Speed'], {ability: 'Multiscale', evs: BULKY}),
		'Dragon Claw', [{op: 'hp', slot: 'p2a', hp: 150}]);
	A('ab_ripen_no_berry', 'Ripen with no resist berry eaten: not changed', CHOMP(['Dragon Claw']), tgt('Ripen'), 'Dragon Claw');

	// accuracy
	A('ab_compoundeyes', 'Compound Eyes: accuracy 5325/4096', spec('Gengar', ['Focus Blast'], 'Compound Eyes'), tgt('Run Away'), 'Focus Blast');
	A('ab_sandveil_sand', 'Sand Veil in sand: the attacker\'s accuracy 3277/4096', CHOMP(['Rock Slide']), tgt('Sand Veil'), 'Rock Slide', [{op: 'weather', id: 'sandstorm'}]);
	A('ab_snowcloak_snow', 'Snow Cloak in snow: accuracy 3277/4096', CHOMP(['Rock Slide']), tgt('Snow Cloak'), 'Rock Slide', [{op: 'weather', id: 'snowscape'}]);
	A('ab_tangledfeet_confused', 'Tangled Feet while confused: accuracy 0.5x', CHOMP(['Rock Slide']), tgt('Tangled Feet'), 'Rock Slide',
		[{op: 'volatile', slot: 'p2a', id: 'confusion'}]);
	A('ab_noguard_attacker', 'No Guard on the attacker: the move always hits', phys('Machamp', ['Dynamic Punch'], 'No Guard'), tgt('Run Away'), 'Dynamic Punch');
	A('ab_noguard_target', 'No Guard on the target: the move always hits', CHOMP(['Rock Slide']), tgt('No Guard'), 'Rock Slide', [{op: 'boosts', slot: 'p2a', boosts: {evasion: 2}}]);
	A('ab_keeneye_evasion', 'Keen Eye: the target\'s evasion stages are ignored', phys('Staraptor', ['Rock Slide'], 'Keen Eye'), tgt('Run Away'), 'Rock Slide',
		[{op: 'boosts', slot: 'p2a', boosts: {evasion: 3}}]);
	A('ab_illuminate_evasion', 'Illuminate: the target\'s evasion stages are ignored', spec('Starmie', ['Hydro Pump'], 'Illuminate'), tgt('Run Away'), 'Hydro Pump',
		[{op: 'boosts', slot: 'p2a', boosts: {evasion: 2}}, {op: 'boosts', slot: 'p1a', boosts: {accuracy: 1}}]);
	A('ab_unaware_target_attack_stage', 'Unaware on the target: the attacker\'s Attack and accuracy stages are ignored', CHOMP(['Rock Slide']), tgt('Unaware'), 'Rock Slide',
		[{op: 'boosts', slot: 'p1a', boosts: {atk: 2, accuracy: 2}}]);
	A('ab_unaware_attacker_defense_stage', 'Unaware on the attacker: the target\'s Defense and evasion stages are ignored', phys('Garchomp', ['Rock Slide'], 'Unaware'),
		tgt('Run Away'), 'Rock Slide', [{op: 'boosts', slot: 'p2a', boosts: {def: 3, evasion: 1}}]);
	A('ab_unaware_crit_negative_defense', 'Unaware on the attacker with the target at Defense -2: the stage is ignored, critical hit or not', phys('Garchomp', ['Dragon Claw'], 'Unaware'),
		tgt('Run Away'), 'Dragon Claw', [{op: 'boosts', slot: 'p2a', boosts: {def: -2}}]);

	// critical hits, effectiveness, same-type bonus, weather
	A('ab_battlearmor', 'Battle Armor: no critical hit (the critical-hit values are the plain ones)', CHOMP(['Dragon Claw']), tgt('Battle Armor'), 'Dragon Claw');
	A('ab_shellarmor', 'Shell Armor: no critical hit', GENGAR(), tgt('Shell Armor'), 'Sludge Bomb');
	A('ab_disguise_mimikyu', 'Disguise on Mimikyu: effectiveness 0 and no critical hit', GENGAR(), set('Mimikyu', ['Play Rough'], {ability: 'Disguise'}), 'Shadow Ball');
	A('ab_disguise_other_species', 'Disguise on a Pokemon that is not Mimikyu: nothing', CHOMP(['Dragon Claw']), tgt('Disguise'), 'Dragon Claw');
	A('ab_disguise_moldbreaker', 'Mold Breaker ignores Disguise', phys('Excadrill', ['Iron Head'], 'Mold Breaker'), set('Mimikyu', ['Play Rough'], {ability: 'Disguise'}), 'Iron Head');
	A('ab_merciless_poisoned_target', 'Merciless into a poisoned target: only the critical-hit chance changes', phys('Toxapex', ['Poison Jab'], 'Merciless'), tgt('Run Away'), 'Poison Jab',
		[{op: 'status', slot: 'p2a', status: 'psn'}]);
	A('ab_superluck', 'Super Luck: only the critical-hit chance changes', phys('Garchomp', ['Dragon Claw'], 'Super Luck'), tgt('Run Away'), 'Dragon Claw');
	A('ab_adaptability_stab', 'Adaptability: the same-type bonus 2x', phys('Garchomp', ['Dragon Claw'], 'Adaptability'), tgt('Run Away'), 'Dragon Claw');
	A('ab_adaptability_no_stab', 'Adaptability: a move of another type is not changed', phys('Garchomp', ['Rock Slide'], 'Adaptability'), tgt('Run Away'), 'Rock Slide');
	A('ab_megasol_no_weather_fire', 'Mega Sol: a Fire move 1.5x as in sun with no weather', spec('Meganium', ['Flamethrower'], 'Mega Sol'), METAGROSS(), 'Flamethrower');
	A('ab_megasol_rain_water', 'Mega Sol in rain: a Water move 0.5x (the attacker\'s sun, not the field\'s rain)', spec('Meganium', ['Surf'], 'Mega Sol'), tgt('Run Away'), 'Surf',
		[{op: 'weather', id: 'raindance'}]);
	A('ab_megasol_cloudnine', 'Mega Sol with Cloud Nine on the field: still sun for its move', spec('Meganium', ['Flamethrower'], 'Mega Sol'), METAGROSS(), 'Flamethrower',
		[{op: 'weather', id: 'raindance'}], {foeAlly: CLEFABLE(['Moonblast'], {ability: 'Cloud Nine'})});
	A('ab_cloudnine_rain', 'Cloud Nine: rain does not boost a Water move', BLASTOISE(), tgt('Cloud Nine'), 'Surf', [{op: 'weather', id: 'raindance'}]);

	// the move's preparation
	A('ab_moldbreaker_levitate', 'Mold Breaker: Earthquake hits a Levitate target', phys('Excadrill', ['Earthquake'], 'Mold Breaker'), GENGAR(['Shadow Ball'], {ability: 'Levitate'}),
		'Earthquake', [], {ally: CHOMP()});
	A('ab_levitate_immune', 'Levitate: a Ground move does not affect it', CHOMP(['Earthquake']), GENGAR(['Shadow Ball'], {ability: 'Levitate'}), 'Earthquake');
	A('ab_eelevate_immune', 'Eelevate (Champions): a Ground move does not affect it', CHOMP(['Earthquake']), set('Eelektross', ['Thunderbolt'], {ability: 'Eelevate'}), 'Earthquake');
	A('ab_moldbreaker_thickfat', 'Mold Breaker ignores Thick Fat', phys('Excadrill', ['Rock Slide', 'Iron Head'], 'Mold Breaker'), tgt('Thick Fat'), 'Rock Slide');
	A('ab_moldbreaker_multiscale', 'Mold Breaker ignores Multiscale', phys('Excadrill', ['Rock Slide'], 'Mold Breaker'),
		set('Dragonite', ['Extreme Speed'], {ability: 'Multiscale', evs: BULKY}), 'Rock Slide');
	A('ab_moldbreaker_own_ability_kept', 'Mold Breaker does not suppress an ally\'s or its own: Fairy Aura on its ally still boosts',
		CLEFABLE(['Moonblast'], {ability: 'Mold Breaker', evs: SPECIAL, nature: 'Modest'}), CHOMP(), 'Moonblast', [], {ally: set('Gardevoir', ['Moonblast'], {ability: 'Fairy Aura'})});
	A('ab_infiltrator_reflect', 'Infiltrator: Reflect does not reduce the damage', phys('Garchomp', ['Dragon Claw'], 'Infiltrator'), tgt('Run Away'), 'Dragon Claw',
		[{op: 'side', side: 'p2', id: 'reflect'}]);
	A('ab_longreach_fluffy', 'Long Reach: no contact, so Fluffy does not halve', phys('Decidueye', ['Brave Bird'], 'Long Reach'), tgt('Fluffy'), 'Brave Bird');
	A('ab_scrappy_ghost', 'Scrappy: a Normal move hits a Ghost type', phys('Kangaskhan', ['Body Slam'], 'Scrappy'), GENGAR(), 'Body Slam');
	A('ab_scrappy_fighting_ghost', 'Scrappy: a Fighting move hits a Ghost type', phys('Kangaskhan', ['Close Combat'], 'Scrappy'), GENGAR(), 'Close Combat');
	A('ab_stalwart_values', 'Stalwart: the values are the plain ones (it only lets the move pass a Substitute)', phys('Metagross', ['Iron Head'], 'Stalwart'), tgt('Run Away'), 'Iron Head');
	A('ab_stancechange_blade', 'Stance Change: Aegislash attacks in its Blade forme\'s stats', phys('Aegislash', ['Iron Head'], 'Stance Change'), tgt('Run Away'), 'Iron Head');
	A('ab_stancechange_special', 'Stance Change: a special move from the Blade forme', spec('Aegislash', ['Shadow Ball'], 'Stance Change'), METAGROSS(), 'Shadow Ball');
	A('ab_protean_gains_stab', 'Protean: the attacker becomes the move\'s type first (same-type bonus)', phys('Greninja', ['Ice Punch'], 'Protean'), CHOMP(), 'Ice Punch');
	A('ab_protean_used', 'Protean already used this time in: the type stays', phys('Greninja', ['Ice Punch', 'Waterfall'], 'Protean'), CHOMP(), 'Ice Punch',
		[{op: 'types', slot: 'p1a', types: ['Water', 'Dark']}]);
	A('ab_libero_gains_stab', 'Libero: the attacker becomes the move\'s type first', phys('Cinderace', ['Bounce', 'Brick Break', 'Gunk Shot'], 'Libero'), tgt('Run Away'), 'Gunk Shot');
	A('ab_parentalbond_first_hit', 'Parental Bond, first hit: the full values', phys('Kangaskhan', ['Body Slam'], 'Parental Bond'), METAGROSS(), 'Body Slam');
	A('ab_parentalbond_second_hit', 'Parental Bond, second hit: 0.25x', phys('Kangaskhan', ['Body Slam'], 'Parental Bond'), METAGROSS(), 'Body Slam', [], {hit: 2});
	A('ab_parentalbond_spread_second_hit', 'Parental Bond with a spread move: no second hit (hit 2 is the plain value)', phys('Kangaskhan', ['Rock Slide'], 'Parental Bond'),
		METAGROSS(), 'Rock Slide', [], {hit: 2});
	A('ab_skilllink_values', 'Skill Link on a single-hit move: the values are the plain ones', phys('Snorlax', ['Body Slam'], 'Skill Link'), tgt('Run Away'), 'Body Slam');
	A('ab_stench_values', 'Stench: adds a flinch chance only', phys('Garbodor', ['Gunk Shot'], 'Stench'), tgt('Run Away'), 'Gunk Shot');
	A('ab_battlebond_values', 'Battle Bond on Greninja: the values are the plain ones', phys('Greninja', ['Waterfall'], 'Battle Bond'), tgt('Run Away'), 'Waterfall');
	A('ab_klutz_values', 'Klutz holding an item with no damage effect: the values are the plain ones', phys('Lopunny', ['Body Slam'], 'Klutz', {item: 'Leftovers'}),
		METAGROSS(), 'Body Slam');

	// TryHit: the reference ignores TryHit's result; the values are the move's and the side effects stay
	A('ab_voltabsorb_values', 'Volt Absorb (heals): the values are the move\'s', spec('Raichu', ['Thunderbolt'], 'Run Away'), tgt('Volt Absorb'), 'Thunderbolt',
		[{op: 'hp', slot: 'p2a', hp: 120}]);
	A('ab_waterabsorb_values', 'Water Absorb: the values are the move\'s', BLASTOISE(), tgt('Water Absorb'), 'Surf');
	A('ab_eartheater_values', 'Earth Eater: the values are the move\'s', CHOMP(['Earthquake']), tgt('Earth Eater'), 'Earthquake');
	A('ab_lightningrod_values', 'Lightning Rod (Sp. Atk +1 on the target): the values are the move\'s', spec('Raichu', ['Thunderbolt'], 'Run Away'), tgt('Lightning Rod'), 'Thunderbolt');
	A('ab_stormdrain_values', 'Storm Drain: the values are the move\'s', BLASTOISE(), tgt('Storm Drain'), 'Surf');
	// found by the clean formal run formal-r4 (3.14d, differential seed 17562698, situation 153265): the TryHit heal
	// runs Battle.heal, whose TryHeal event Heal Block's volatile (Psychic Noise) stops, so the HP cap of the dealt
	// values is the HP before the hit; the calculator had healed anyway. At low HP, so the cap shows in the values.
	A('ab_voltabsorb_low_hp_heal', 'Volt Absorb at low HP: the heal (1/4) raises the HP cap of the dealt values',
		spec('Raichu', ['Thunderbolt'], 'Run Away'), tgt('Volt Absorb'), 'Thunderbolt', [{op: 'hp', slot: 'p2a', hp: 30}]);
	A('found_r4_voltabsorb_heal_block', 'Volt Absorb under Heal Block at low HP: no heal, so the dealt values are capped at the HP before the hit',
		spec('Raichu', ['Thunderbolt'], 'Run Away'), tgt('Volt Absorb'), 'Thunderbolt',
		[{op: 'hp', slot: 'p2a', hp: 30}, {op: 'volatile', slot: 'p2a', id: 'healblock'}]);
	A('found_r4_waterabsorb_heal_block', 'Water Absorb under Heal Block at low HP: no heal, the HP cap is the HP before the hit',
		BLASTOISE(), tgt('Water Absorb'), 'Surf', [{op: 'hp', slot: 'p2a', hp: 30}, {op: 'volatile', slot: 'p2a', id: 'healblock'}]);
	A('found_r4_eartheater_heal_block', 'Earth Eater under Heal Block at low HP: no heal, the HP cap is the HP before the hit',
		CHOMP(['Earthquake']), tgt('Earth Eater'), 'Earthquake', [{op: 'hp', slot: 'p2a', hp: 30}, {op: 'volatile', slot: 'p2a', id: 'healblock'}]);
	A('found_r4_dryskin_heal_block', 'Dry Skin under Heal Block at low HP: no heal from a Water move, the HP cap is the HP before the hit',
		BLASTOISE(), tgt('Dry Skin'), 'Surf', [{op: 'hp', slot: 'p2a', hp: 30}, {op: 'volatile', slot: 'p2a', id: 'healblock'}]);
	// found by formal run formal-r5 (3.14a, differential seed 554975074, situation 738252): a Spiky Shield whose 1/8
	// knocks the contact attacker out in the TryHit step takes the attacker's No Guard (onAnyAccuracy) and Unaware
	// (onAnyModifyBoost) out of the accuracy step (Side.allies keeps only Pokémon with HP); the calculator had read
	// the accuracy before the shield's effect. In a spread move, another foe's shield does this in Showdown's real order.
	A('found_r5_noguard_spiky_shield_faints', 'No Guard attacker at 10 HP into Spiky Shield: the shield knocks it out, so Cross Chop keeps its 80% roll',
		phys('Machamp', ['Cross Chop'], 'No Guard'), tgt('Run Away'), 'Cross Chop',
		[{op: 'hp', slot: 'p1a', hp: 10}, {op: 'volatile', slot: 'p2a', id: 'spikyshield'}]);
	A('found_r5_noguard_spread_other_spiky_shield', 'No Guard attacker at 10 HP, Breaking Swipe into two foes: the other foe\'s Spiky Shield knocks it out before accuracy (100% roll)',
		phys('Machamp', ['Breaking Swipe'], 'No Guard'), tgt('Run Away'), 'Breaking Swipe',
		[{op: 'hp', slot: 'p1a', hp: 10}, {op: 'volatile', slot: 'p2b', id: 'spikyshield'}]);
	A('found_r5_unaware_spiky_shield_faints', 'Unaware attacker at 10 HP into Spiky Shield with the target\'s evasion +2: the shield knocks it out, so the evasion counts (90 to 54)',
		phys('Clefable', ['Play Rough'], 'Unaware'), tgt('Run Away'), 'Play Rough',
		[{op: 'hp', slot: 'p1a', hp: 10}, {op: 'boosts', slot: 'p2a', boosts: {evasion: 2}}, {op: 'volatile', slot: 'p2a', id: 'spikyshield'}]);
	A('ab_noguard_spiky_shield_survives', 'No Guard attacker at full HP into Spiky Shield: it keeps HP, so the move always hits',
		phys('Machamp', ['Cross Chop'], 'No Guard'), tgt('Run Away'), 'Cross Chop', [{op: 'volatile', slot: 'p2a', id: 'spikyshield'}]);
	A('ab_sapsipper_values', 'Sap Sipper (Attack +1 on the target): the values are the move\'s', spec('Meganium', ['Energy Ball'], 'Run Away'), tgt('Sap Sipper'), 'Energy Ball');
	A('ab_motordrive_values', 'Motor Drive: the values are the move\'s', spec('Raichu', ['Thunderbolt'], 'Run Away'), tgt('Motor Drive'), 'Thunderbolt');
	A('ab_magicbounce_defog', 'Magic Bounce reflects Defog (it never misses): no damage, the move always hits', set('Corviknight', ['Defog']), tgt('Magic Bounce'), 'Defog');
	A('ab_bulletproof_values', 'Bulletproof: the values are the move\'s', GENGAR(), tgt('Bulletproof'), 'Sludge Bomb');
	A('ab_soundproof_values', 'Soundproof: the values are the move\'s', spec('Sylveon', ['Hyper Voice'], 'Run Away'), tgt('Soundproof'), 'Hyper Voice');
	A('ab_goodasgold_status_move', 'Good as Gold: a status move (no damage)', set('Gengar', ['Will-O-Wisp']), tgt('Good as Gold'), 'Will-O-Wisp');
	A('ab_overcoat_powder', 'Overcoat: a powder move (no damage, accuracy as usual)', set('Meganium', ['Spore']), tgt('Overcoat'), 'Spore');
	A('ab_oblivious_taunt', 'Oblivious: Taunt (no damage)', GENGAR(['Taunt']), tgt('Oblivious'), 'Taunt');
	A('ab_telepathy_ally', 'Telepathy on the attacker\'s ally: the values are the move\'s', CHOMP(['Dragon Claw']), METAGROSS(), 'Dragon Claw', [],
		{ally: SNORLAX(['Body Slam'], {ability: 'Telepathy'}), target: 'p1b'});
	A('ab_sturdy_values', 'Sturdy at full HP: the values are the move\'s', CHOMP(['Dragon Claw']), tgt('Sturdy'), 'Dragon Claw');
	A('ab_flashfire_moldbreaker', 'Mold Breaker: Flash Fire is ignored (Fire Blast keeps its 85%)', phys('Excadrill', ['Fire Blast'], 'Mold Breaker'), tgt('Flash Fire'), 'Fire Blast');
	return out;
}

// ---- U8: moves (base-power and damage callbacks, fixed damage and one-hit KOs, multi-hit moves hit by hit, moves
// whose power or stats depend on the battle, the moves' own type and accuracy changes, move volatiles). The core
// categories (boosts, critical_hits, stab, type_immunities, spread_reduction) take no handler-table row, so move
// rows of those kinds go to the nearest non-core category (decisions.md, "Made during build", U8 scenario
// categories) ----

const WEAVILE = (moves, o) => set('Weavile', moves, {evs: {hp: 2, atk: 32, spe: 32}, nature: 'Jolly', ...o});
const RILLA = (moves, o) => set('Rillaboom', moves, {evs: {hp: 2, atk: 32, spe: 32}, nature: 'Adamant', ...o});
const LUCARIO = (moves, o) => set('Lucario', moves, {evs: {hp: 2, atk: 32, spe: 32}, nature: 'Adamant', ...o});
const HAWLUCHA = (moves, o) => set('Hawlucha', moves, {evs: {hp: 2, atk: 32, spe: 32}, nature: 'Adamant', ...o});
const KINGAMBIT = (moves, o) => set('Kingambit', moves, {evs: {hp: 32, atk: 32, def: 2}, nature: 'Adamant', ...o});
const TOXAPEX = (moves = ['Toxic'], o) => set('Toxapex', moves, {evs: {hp: 32, def: 17, spd: 17}, nature: 'Bold', ...o});

function moveRows() {
	const out = [];
	const m = (category, name, description, attacker, move, target, steps = [], o = {}) =>
		out.push(def(category, name, description, teams(attacker, o.ally || GENGAR(), target, o.foe2 || SNORLAX(), steps, o.seed || 1),
			move, {attacker: o.attacker || 'p1a', target: o.target || 'p2a', hit: o.hit || 1}));
	const hp = (slot, value) => ({op: 'hp', slot, hp: value});

	// ---- multi_hit: each hit on its own (move.hit), the data rows present ----
	for (const hit of [1, 2, 3]) {
		m('multi_hit', `multihit_triple_axel_hit${hit}`, `Triple Axel, hit ${hit}: base power 20 x ${hit}`,
			WEAVILE(['Triple Axel']), 'Triple Axel', SNORLAX(), [], {hit});
	}
	for (const [move, mon, hit] of [['Bullet Seed', RILLA, 1], ['Bullet Seed', RILLA, 5], ['Icicle Spear', WEAVILE, 3],
		['Pin Missile', HAWLUCHA, 2], ['Rock Blast', CHOMP, 4], ['Bone Rush', LUCARIO, 2],
		['Double Hit', WEAVILE, 2], ['Dual Wingbeat', HAWLUCHA, 2], ['Tail Slap', RILLA, 5], ['Population Bomb', WEAVILE, 7]]) {
		m('multi_hit', `multihit_${toID(move)}_hit${hit}`, `${move}, hit ${hit}`, mon([move]), move, CLEFABLE(), [], {hit});
	}
	m('multi_hit', 'multihit_scaleshot_hit3', 'Scale Shot, hit 3', CHOMP(['Scale Shot']), 'Scale Shot', SNORLAX(), [], {hit: 3});
	m('multi_hit', 'multihit_water_shuriken_hit2', 'Water Shuriken from Greninja (not Ash): 15, hit 2',
		set('Greninja', ['Water Shuriken'], {evs: SPECIAL, nature: 'Timid'}), 'Water Shuriken', CLEFABLE(), [], {hit: 2});
	m('multi_hit', 'multihit_twin_beam_hit2', 'Twin Beam (special, two hits), hit 2', GENGAR(['Twin Beam']), 'Twin Beam', SNORLAX(),
		[], {hit: 2, ally: CHOMP()});
	m('multi_hit', 'multihit_dragon_darts_one_target', 'Dragon Darts into one of two foes: smartTarget, no spread reduction',
		DRAGONITE(['Dragon Darts']), 'Dragon Darts', CHOMP(), [], {hit: 1});
	m('multi_hit', 'multihit_dragon_darts_second_foe', 'Dragon Darts into the second foe, hit 2', DRAGONITE(['Dragon Darts']),
		'Dragon Darts', SNORLAX(), [], {hit: 2, target: 'p2b', foe2: CHOMP()});
	m('multi_hit', 'multihit_beat_up_hit1', 'Beat Up, hit 1: the user itself (5 + base Attack / 10)',
		WEAVILE(['Beat Up']), 'Beat Up', SNORLAX(), [], {hit: 1});
	m('multi_hit', 'multihit_beat_up_hit2', 'Beat Up, hit 2: the active ally (Gengar)', WEAVILE(['Beat Up']), 'Beat Up', SNORLAX(), [], {hit: 2});
	// found by the U6-U8 merge's full check (seed 900): Beat Up's own ModifyMove sets move.multihit, so Parental Bond
	// does not act
	m('multi_hit', 'found_900_beat_up_parental_bond_hit2', 'Beat Up from a Parental Bond user, hit 2: the ally\'s hit, not a second half-power hit',
		WEAVILE(['Beat Up'], {ability: 'Parental Bond'}), 'Beat Up', SNORLAX(), [], {hit: 2});
	m('multi_hit', 'found_900_beat_up_parental_bond_hit1', 'Beat Up from a Parental Bond user, hit 1',
		WEAVILE(['Beat Up'], {ability: 'Parental Bond'}), 'Beat Up', SNORLAX(), [], {hit: 1});
	m('multi_hit', 'multihit_beat_up_user_statused', 'Beat Up, hit 1, from a burned user: the user always joins',
		WEAVILE(['Beat Up']), 'Beat Up', SNORLAX(), [{op: 'status', slot: 'p1a', status: 'brn'}], {hit: 1});
	// found by the bug hunt, round 2 (seed 3312909329, situation 12871): into a Substitute, hit k still comes from
	// ally k-1 (Substitute's own getDamage is that hit; the reference had read the next ally)
	m('multi_hit', 'found_hunt2_beat_up_substitute_hit1', 'Beat Up into a Substitute, hit 1: the user\'s own hit',
		WEAVILE(['Beat Up']), 'Beat Up', SNORLAX(), [{op: 'volatile', slot: 'p2a', id: 'substitute'}], {hit: 1});
	m('multi_hit', 'found_hunt2_beat_up_substitute_hit2', 'Beat Up into a Substitute, hit 2: the active ally\'s hit',
		WEAVILE(['Beat Up']), 'Beat Up', SNORLAX(), [{op: 'volatile', slot: 'p2a', id: 'substitute'}], {hit: 2});

	// ---- fixed_damage: damage callbacks, level damage, one-hit KOs, Endure ----
	m('fixed_damage', 'fixed_seismic_toss', 'Seismic Toss: the user\'s level (50)', CHOMP(['Seismic Toss']), 'Seismic Toss', SNORLAX());
	m('fixed_damage', 'fixed_night_shade_low_level', 'Night Shade from a level 37 user', GENGAR(['Night Shade'], {level: 37}),
		'Night Shade', METAGROSS(), [], {ally: CHOMP()});
	m('fixed_damage', 'fixed_seismic_toss_into_ghost', 'Seismic Toss into a Ghost type: immune', CHOMP(['Seismic Toss']),
		'Seismic Toss', GENGAR(), [], {ally: SNORLAX()});
	m('fixed_damage', 'fixed_super_fang_odd_hp', 'Super Fang at 151 HP: half rounded down', CHOMP(['Super Fang']), 'Super Fang',
		SNORLAX(), [hp('p2a', 151)]);
	m('fixed_damage', 'fixed_super_fang_one_hp', 'Super Fang at 1 HP: at least 1', CHOMP(['Super Fang']), 'Super Fang',
		SNORLAX(), [hp('p2a', 1)]);
	m('fixed_damage', 'fixed_endeavor', 'Endeavor at 23 HP into a full target', CHOMP(['Endeavor']), 'Endeavor', SNORLAX(), [hp('p1a', 23)]);
	m('fixed_damage', 'fixed_endeavor_higher_hp', 'Endeavor with more HP than the target: target HP minus user HP (negative)',
		CHOMP(['Endeavor']), 'Endeavor', SNORLAX(), [hp('p2a', 40)]);
	m('fixed_damage', 'fixed_final_gambit', 'Final Gambit at 99 HP', CHOMP(['Final Gambit']), 'Final Gambit', SNORLAX(), [hp('p1a', 99)]);
	m('fixed_damage', 'fixed_counter_nothing_taken', 'Counter with nothing taken: 0', CHOMP(['Counter']), 'Counter', SNORLAX());
	m('fixed_damage', 'fixed_mirror_coat_nothing_taken', 'Mirror Coat with nothing taken: 0', CHOMP(['Mirror Coat']), 'Mirror Coat', SNORLAX());
	m('fixed_damage', 'fixed_metal_burst_nothing_taken', 'Metal Burst with nothing taken: 0', METAGROSS(['Metal Burst']), 'Metal Burst', SNORLAX());
	m('fixed_damage', 'fixed_comeuppance_nothing_taken', 'Comeuppance with nothing taken: 0', KINGAMBIT(['Comeuppance']), 'Comeuppance', SNORLAX());
	for (const move of ['Fissure', 'Guillotine', 'Horn Drill', 'Sheer Cold']) {
		m('fixed_damage', `ohko_${toID(move)}`, `${move}: the target's max HP, 30% (Sheer Cold 20% from a non-Ice user)`,
			CHOMP([move]), move, SNORLAX());
	}
	m('fixed_damage', 'ohko_higher_level', 'Fissure from a higher level: 30 + the level difference', CHOMP(['Fissure'], {level: 60}),
		'Fissure', SNORLAX());
	m('fixed_damage', 'ohko_lower_level', 'Fissure from a lower level: cannot hit', CHOMP(['Fissure'], {level: 40}), 'Fissure', SNORLAX());
	m('fixed_damage', 'ohko_sheer_cold_ice_user', 'Sheer Cold from an Ice type: 30%', WEAVILE(['Sheer Cold']), 'Sheer Cold', SNORLAX());
	m('fixed_damage', 'ohko_sheer_cold_into_ice', 'Sheer Cold into an Ice type: never hits', CHOMP(['Sheer Cold']), 'Sheer Cold',
		WEAVILE(['Ice Shard']));
	m('fixed_damage', 'ohko_fissure_into_flying', 'Fissure into a Flying type: immune', CHOMP(['Fissure']), 'Fissure', HAWLUCHA(['Close Combat']));
	m('fixed_damage', 'fixed_endure_ohko', 'Endure: a one-hit KO leaves the target at 1 HP', CHOMP(['Fissure']), 'Fissure', SNORLAX(),
		[{op: 'volatile', slot: 'p2a', id: 'endure'}]);
	// merge of U6, U7 and U8: the Damage event in Showdown's priority order (Disguise 1, Endure -10, Sturdy -30, Focus
	// Sash -40; a 0 ends it)
	m('fixed_damage', 'fixed_sturdy_full_hp_ko', 'Sturdy at full HP against a hit that would KO: the dealt values stop at 1 HP',
		CHOMP(['Earthquake'], {item: 'Choice Band'}), 'Earthquake', set('Raichu', ['Thunderbolt'], {ability: 'Sturdy'}));
	m('fixed_damage', 'fixed_sturdy_endure_full_hp', 'Endure and Sturdy at full HP: Endure leaves 1 HP first',
		CHOMP(['Earthquake'], {item: 'Choice Band'}), 'Earthquake', set('Raichu', ['Thunderbolt'], {ability: 'Sturdy'}),
		[{op: 'volatile', slot: 'p2a', id: 'endure'}]);
	m('fixed_damage', 'fixed_sturdy_focussash', 'Sturdy and Focus Sash at full HP: Sturdy acts first, the Sash sees a value below the HP',
		CHOMP(['Earthquake'], {item: 'Choice Band'}), 'Earthquake', set('Raichu', ['Thunderbolt'], {ability: 'Sturdy', item: 'Focus Sash'}));
	m('fixed_damage', 'fixed_endure_focussash_low_hp', 'Endure below full HP with a Focus Sash: Endure leaves 1 HP, the Sash cannot act',
		CHOMP(['Earthquake']), 'Earthquake', set('Raichu', ['Thunderbolt'], {item: 'Focus Sash'}),
		[hp('p2a', 50), {op: 'volatile', slot: 'p2a', id: 'endure'}]);
	m('fixed_damage', 'fixed_disguise_endure', 'Disguise on Mimikyu with Endure: Disguise ends the Damage event at 0',
		CHOMP(['Earthquake'], {item: 'Choice Band'}), 'Earthquake', set('Mimikyu', ['Play Rough'], {ability: 'Disguise'}),
		[{op: 'volatile', slot: 'p2a', id: 'endure'}]);
	m('fixed_damage', 'fixed_sturdy_ohko_move', 'Sturdy against a one-hit-KO move: the move fails (TryHit)', CHOMP(['Fissure']), 'Fissure',
		set('Raichu', ['Thunderbolt'], {ability: 'Sturdy'}));
	m('fixed_damage', 'fixed_endure_big_hit', 'Endure: a strong hit at low HP leaves 1 HP; weak values pass', CHOMP(['Earthquake']),
		'Earthquake', SNORLAX(), [hp('p2a', 60), {op: 'volatile', slot: 'p2a', id: 'endure'}]);
	m('fixed_damage', 'fixed_dealt_capped_by_hp', 'Values above the HP left are capped at it after the damage step', CHOMP(['Earthquake']),
		'Earthquake', SNORLAX(), [hp('p2a', 70)]);
	m('fixed_damage', 'fixed_substitute_final_gambit', 'Final Gambit into a Substitute: Substitute\'s own hit makes the user faint first, so the value is 0',
		CHOMP(['Final Gambit']), 'Final Gambit', SNORLAX(), [{op: 'volatile', slot: 'p2a', id: 'substitute'}]);

	// ---- stat_dependent: power from HP, weight, status, stages, history; stat overrides; the move's own type and
	// effectiveness changes; the Protect family's effects; move volatiles ----
	const sd = (name, description, attacker, move, target, steps, o) => m('stat_dependent', name, description, attacker, move, target, steps, o);
	sd('acrobatics_no_item', 'Acrobatics with no item: 2x', HAWLUCHA(['Acrobatics']), 'Acrobatics', SNORLAX());
	sd('acrobatics_with_item', 'Acrobatics holding an item: 1x', HAWLUCHA(['Acrobatics'], {item: 'Rocky Helmet'}), 'Acrobatics', SNORLAX());
	sd('assurance_plain', 'Assurance into a target not hurt this turn', KINGAMBIT(['Assurance']), 'Assurance', SNORLAX());
	sd('avalanche_plain', 'Avalanche, not hit by the target this turn', WEAVILE(['Avalanche']), 'Avalanche', SNORLAX());
	for (const [name, h] of [['full', null], ['half', 90], ['low', 17], ['one', 1]]) {
		sd(`crush_grip_${name}`, `Crush Grip into a target at ${h || 'full'} HP`, SNORLAX(['Crush Grip'], {evs: {hp: 2, atk: 32}}), 'Crush Grip',
			CHOMP(), h === null ? [] : [hp('p2a', h)]);
		sd(`hard_press_${name}`, `Hard Press into a target at ${h || 'full'} HP`, METAGROSS(['Hard Press']), 'Hard Press', CHOMP(),
			h === null ? [] : [hp('p2a', h)]);
		sd(`eruption_${name}`, `Eruption at ${h || 'full'} HP`, ARCANINE(['Eruption']), 'Eruption', SNORLAX(), h === null ? [] : [hp('p1a', h)]);
	}
	sd('water_spout_odd_hp', 'Water Spout at 97 of its HP', BLASTOISE(['Water Spout']), 'Water Spout', SNORLAX(), [hp('p1a', 97)]);
	sd('eruption_odd_hp_into_weak', 'Eruption at 101 HP into a Grass type: 150 x 101 / max HP is not whole (floored)', ARCANINE(['Eruption']),
		'Eruption', RILLA(['Wood Hammer']), [hp('p1a', 101)]);
	sd('dragon_energy_low', 'Dragon Energy at 33 HP', DRAGONITE(['Dragon Energy']), 'Dragon Energy', SNORLAX(), [hp('p1a', 33)]);
	for (const h of [1, 4, 8, 15, 30, 60, 120, null]) {
		sd(`flail_hp_${h || 'full'}`, `Flail at ${h || 'full'} HP (the 48ths thresholds)`, CHOMP(['Flail']), 'Flail', SNORLAX(), h ? [hp('p1a', h)] : []);
	}
	sd('reversal_low', 'Reversal at 10 HP', LUCARIO(['Reversal']), 'Reversal', SNORLAX(), [hp('p1a', 10)]);
	sd('grass_knot_heavy', 'Grass Knot into Snorlax (460 kg): 120', RILLA(['Grass Knot']), 'Grass Knot', SNORLAX());
	sd('grass_knot_light', 'Grass Knot into Gengar (40.5 kg): 60', RILLA(['Grass Knot']), 'Grass Knot', GENGAR(), [], {ally: CHOMP()});
	sd('low_kick_mid', 'Low Kick into Garchomp (95 kg): 60', LUCARIO(['Low Kick']), 'Low Kick', CHOMP());
	sd('low_kick_metagross', 'Low Kick into Metagross (550 kg): 120', LUCARIO(['Low Kick']), 'Low Kick', METAGROSS());
	sd('heavy_slam_heavy_user', 'Heavy Slam from Snorlax into Gengar: 5x the weight, 120', SNORLAX(['Heavy Slam'], {evs: {hp: 2, atk: 32}}),
		'Heavy Slam', GENGAR(), [], {ally: CHOMP()});
	// merge of U7 and U8: Heavy Metal and Light Metal change the weight the weight-based moves read (ModifyWeight)
	sd('heavy_slam_heavy_metal_user', 'Heavy Slam from a Heavy Metal Metagross into Snorlax: the user\'s weight doubled',
		METAGROSS(['Heavy Slam'], {ability: 'Heavy Metal'}), 'Heavy Slam', SNORLAX());
	sd('heavy_slam_light_metal_target', 'Heavy Slam into a Light Metal Metagross: the target\'s weight halved',
		SNORLAX(['Heavy Slam'], {evs: {hp: 2, atk: 32}}), 'Heavy Slam', METAGROSS(['Iron Head'], {ability: 'Light Metal'}));
	sd('low_kick_light_metal', 'Low Kick into a Light Metal Metagross (275 kg): 100', LUCARIO(['Low Kick']), 'Low Kick',
		METAGROSS(['Iron Head'], {ability: 'Light Metal'}));
	sd('grass_knot_heavy_metal_moldbreaker', 'Grass Knot from a Mold Breaker user into a Heavy Metal target: the weight is not doubled',
		RILLA(['Grass Knot'], {ability: 'Mold Breaker'}), 'Grass Knot', set('Garchomp', ['Dragon Claw'], {ability: 'Heavy Metal'}));
	sd('grass_knot_heavy_metal', 'Grass Knot into a Heavy Metal Garchomp (190 kg): 100',
		RILLA(['Grass Knot']), 'Grass Knot', set('Garchomp', ['Dragon Claw'], {ability: 'Heavy Metal'}));
	// U9: Gyro Ball and Electro Ball read both Pokémon's Speed (getStat('spe'): stages, items, abilities, Tailwind,
	// paralysis)
	sd('gyro_ball_slow_into_fast', 'Gyro Ball from Metagross into Gengar: 25 x the Speed ratio + 1', METAGROSS(['Gyro Ball']),
		'Gyro Ball', GENGAR());
	sd('gyro_ball_iron_ball_capped', 'Gyro Ball from an Iron Ball Snorlax at -6 into a Choice Scarf Gengar: capped at 150',
		SNORLAX(['Gyro Ball'], {item: 'Iron Ball', evs: {hp: 2, atk: 32}}), 'Gyro Ball', GENGAR(['Shadow Ball'], {item: 'Choice Scarf'}),
		[{op: 'boosts', slot: 'p1a', boosts: {spe: -6}}]);
	sd('gyro_ball_tailwind_paralysis', 'Gyro Ball under the target\'s Tailwind into a paralysed target', METAGROSS(['Gyro Ball']),
		'Gyro Ball', GENGAR(), [{op: 'side', side: 'p2', id: 'tailwind'}, {op: 'status', slot: 'p2a', status: 'par'}]);
	sd('gyro_ball_trick_room', 'Gyro Ball under Trick Room: the Speed, not the action speed', METAGROSS(['Gyro Ball']),
		'Gyro Ball', GENGAR(), [{op: 'pseudo', id: 'trickroom'}]);
	sd('electro_ball_ratio_two', 'Electro Ball from Gengar into Metagross', GENGAR(['Electro Ball']), 'Electro Ball', METAGROSS());
	sd('electro_ball_ratio_four', 'Electro Ball from a Choice Scarf Gengar into an Iron Ball Snorlax: 150',
		GENGAR(['Electro Ball'], {item: 'Choice Scarf'}), 'Electro Ball', SNORLAX(['Body Slam'], {item: 'Iron Ball'}));
	sd('electro_ball_slower', 'Electro Ball from a slower user: 40', SNORLAX(['Electro Ball'], {evs: {hp: 2, spa: 32}}), 'Electro Ball',
		GENGAR());
	sd('electro_ball_swift_swim_rain', 'Electro Ball from a Swift Swim user in rain', set('Basculegion', ['Electro Ball'],
		{ability: 'Swift Swim', evs: {hp: 2, spa: 32, spe: 32}}), 'Electro Ball', METAGROSS(), [{op: 'weather', id: 'raindance'}]);
	sd('heat_crash_light_user', 'Heat Crash from Arcanine into Snorlax: lighter, 40', ARCANINE(['Heat Crash']), 'Heat Crash', SNORLAX());
	sd('heavy_slam_twice', 'Heavy Slam from Metagross into Garchomp: 5.8x, 120', METAGROSS(['Heavy Slam']), 'Heavy Slam', CHOMP());
	sd('heat_crash_three_times', 'Heat Crash from Snorlax into Garchomp: 4.8x, 100', SNORLAX(['Heat Crash'], {evs: {hp: 2, atk: 32}}),
		'Heat Crash', CHOMP());
	sd('hex_statused', 'Hex into a poisoned target: 2x', GENGAR(['Hex']), 'Hex', METAGROSS(), [{op: 'status', slot: 'p2a', status: 'psn'}], {ally: CHOMP()});
	sd('hex_plain', 'Hex into a healthy target', GENGAR(['Hex']), 'Hex', METAGROSS(), [], {ally: CHOMP()});
	sd('infernal_parade_burned', 'Infernal Parade into a burned target: 2x', GENGAR(['Infernal Parade']), 'Infernal Parade', METAGROSS(),
		[{op: 'status', slot: 'p2a', status: 'brn'}], {ally: CHOMP()});
	sd('last_respects_none', 'Last Respects with no fainted ally: 50', GENGAR(['Last Respects']), 'Last Respects', METAGROSS(), [], {ally: CHOMP()});
	sd('last_respects_one', 'Last Respects with one fainted ally: 100', GENGAR(['Last Respects']), 'Last Respects', METAGROSS(),
		[{op: 'faint', slot: 'p1b'}], {ally: CHOMP()});
	sd('payback_plain', 'Payback at the start of the turn', KINGAMBIT(['Payback']), 'Payback', SNORLAX());
	sd('stored_power_boosts', 'Stored Power with +2 Sp. Atk and +1 Speed and -1 Defense: 20 + 20 x 3', GENGAR(['Stored Power']),
		'Stored Power', SNORLAX(), [{op: 'boosts', slot: 'p1a', boosts: {spa: 2, spe: 1, def: -1}}], {ally: CHOMP()});
	sd('power_trip_evasion', 'Power Trip with +6 evasion and +1 accuracy: all seven stats count', WEAVILE(['Power Trip']), 'Power Trip',
		SNORLAX(), [{op: 'boosts', slot: 'p1a', boosts: {evasion: 6, accuracy: 1}}]);
	sd('rage_fist_plain', 'Rage Fist not hit yet: 50', set('Annihilape', ['Rage Fist'], {evs: {hp: 2, atk: 32, spe: 32}}), 'Rage Fist', METAGROSS());
	sd('round_plain', 'Round with no other Round user on the field', GENGAR(['Round']), 'Round', SNORLAX(), [], {ally: CHOMP()});
	sd('spit_up_one', 'Spit Up with one Stockpile: 100', SNORLAX(['Spit Up']), 'Spit Up', CHOMP(), [{op: 'volatile', slot: 'p1a', id: 'stockpile'}]);
	sd('spit_up_three', 'Spit Up with three Stockpiles: 300', SNORLAX(['Spit Up']), 'Spit Up', CHOMP(),
		[{op: 'volatile', slot: 'p1a', id: 'stockpile'}, {op: 'volatile', slot: 'p1a', id: 'stockpile'}, {op: 'volatile', slot: 'p1a', id: 'stockpile'}]);
	sd('spit_up_none', 'Spit Up with no Stockpile: no damage', SNORLAX(['Spit Up']), 'Spit Up', CHOMP());
	sd('stomping_tantrum_plain', 'Stomping Tantrum, nothing failed last turn', CHOMP(['Stomping Tantrum']), 'Stomping Tantrum', SNORLAX());
	sd('temper_flare_plain', 'Temper Flare, nothing failed last turn', ARCANINE(['Temper Flare']), 'Temper Flare', SNORLAX());
	sd('barb_barrage_poisoned', 'Barb Barrage into a poisoned target: 2x', set('Overqwil', ['Barb Barrage']), 'Barb Barrage', SNORLAX(),
		[{op: 'status', slot: 'p2a', status: 'psn'}]);
	sd('venoshock_badly_poisoned', 'Venoshock into a badly poisoned target: 2x', GENGAR(['Venoshock']), 'Venoshock', SNORLAX(),
		[{op: 'status', slot: 'p2a', status: 'tox'}], {ally: CHOMP()});
	sd('venoshock_plain', 'Venoshock into a healthy target', GENGAR(['Venoshock']), 'Venoshock', SNORLAX(), [], {ally: CHOMP()});
	sd('facade_burned', 'Facade while burned: 2x and no burn halving', SNORLAX(['Facade'], {evs: {hp: 2, atk: 32}}), 'Facade', CHOMP(),
		[{op: 'status', slot: 'p1a', status: 'brn'}]);
	sd('facade_paralyzed', 'Facade while paralyzed: 2x', SNORLAX(['Facade'], {evs: {hp: 2, atk: 32}}), 'Facade', CHOMP(),
		[{op: 'status', slot: 'p1a', status: 'par'}]);
	sd('facade_asleep', 'Facade while asleep: 1x', SNORLAX(['Facade'], {evs: {hp: 2, atk: 32}}), 'Facade', CHOMP(),
		[{op: 'status', slot: 'p1a', status: 'slp'}]);
	sd('grav_apple_gravity', 'Grav Apple under Gravity: 1.5x', RILLA(['Grav Apple']), 'Grav Apple', SNORLAX(), [{op: 'pseudo', id: 'gravity'}]);
	sd('grav_apple_plain', 'Grav Apple without Gravity', RILLA(['Grav Apple']), 'Grav Apple', SNORLAX());
	sd('knock_off_item', 'Knock Off into a held item: 1.5x', WEAVILE(['Knock Off']), 'Knock Off', SNORLAX(undefined, {item: 'Leftovers'}));
	sd('knock_off_no_item', 'Knock Off into no item', WEAVILE(['Knock Off']), 'Knock Off', SNORLAX());
	sd('knock_off_own_mega_stone', 'Knock Off into Garchomp holding Garchompite: the stone cannot be taken, 1x', WEAVILE(['Knock Off']),
		'Knock Off', CHOMP(undefined, {item: 'Garchompite'}));
	sd('knock_off_other_mega_stone', 'Knock Off into Snorlax holding Garchompite: 1.5x', WEAVILE(['Knock Off']), 'Knock Off',
		SNORLAX(undefined, {item: 'Garchompite'}));
	sd('knock_off_meowsticite', 'Knock Off into Meowstic holding Meowsticite (the stone that compares names): 1x', WEAVILE(['Knock Off']),
		'Knock Off', set('Meowstic', ['Psychic'], {item: 'Meowsticite'}));
	sd('knock_off_meowsticite_other', 'Knock Off into Snorlax holding Meowsticite: 1.5x', WEAVILE(['Knock Off']),
		'Knock Off', SNORLAX(undefined, {item: 'Meowsticite'}));
	sd('knock_off_tatsugirinite', 'Knock Off into Tatsugiri holding Tatsugirinite: 1x', WEAVILE(['Knock Off']),
		'Knock Off', set('Tatsugiri', ['Muddy Water'], {item: 'Tatsugirinite'}));
	sd('lash_out_plain', 'Lash Out, no stats lowered this turn', WEAVILE(['Lash Out']), 'Lash Out', SNORLAX());
	sd('body_press', 'Body Press: the user\'s Defense and its stage', METAGROSS(['Body Press']), 'Body Press', SNORLAX(),
		[{op: 'boosts', slot: 'p1a', boosts: {def: 2, atk: -2}}]);
	sd('body_press_wonder_room', 'Body Press under Wonder Room: Sp. Def is used', METAGROSS(['Body Press']), 'Body Press', SNORLAX(),
		[{op: 'pseudo', id: 'wonderroom'}, {op: 'boosts', slot: 'p1a', boosts: {spd: 1}}]);
	sd('foul_play', 'Foul Play: the target\'s Attack and stage', KINGAMBIT(['Foul Play']), 'Foul Play', CHOMP(),
		[{op: 'boosts', slot: 'p2a', boosts: {atk: 2}}]);
	sd('foul_play_crit_negative', 'Foul Play into a target at Attack -2', KINGAMBIT(['Foul Play']), 'Foul Play', CHOMP(),
		[{op: 'boosts', slot: 'p2a', boosts: {atk: -2}}]);
	sd('psyshock', 'Psyshock: the target\'s Defense', GENGAR(['Psyshock']), 'Psyshock', SNORLAX(),
		[{op: 'boosts', slot: 'p2a', boosts: {def: 1, spd: -1}}], {ally: CHOMP()});
	sd('darkest_lariat_defense_up', 'Darkest Lariat ignores Defense +4 and evasion +2', set('Incineroar', ['Darkest Lariat']),
		'Darkest Lariat', SNORLAX(), [{op: 'boosts', slot: 'p2a', boosts: {def: 4, evasion: 2}}]);
	sd('sacred_sword_defense_down', 'Sacred Sword ignores Defense -2', set('Gallade', ['Sacred Sword']), 'Sacred Sword', SNORLAX(),
		[{op: 'boosts', slot: 'p2a', boosts: {def: -2}}]);
	sd('shell_side_arm_special', 'Shell Side Arm from a special Slowbro into Snorlax (the estimate decides the category)',
		set('Slowbro', ['Shell Side Arm'], {evs: SPECIAL, nature: 'Modest'}), 'Shell Side Arm', SNORLAX());
	sd('shell_side_arm_physical', 'Shell Side Arm becomes physical into a high Sp. Def target', set('Slowbro', ['Shell Side Arm'],
		{evs: {hp: 2, atk: 32, spe: 32}, nature: 'Adamant'}), 'Shell Side Arm', set('Goodra', ['Draco Meteor']));
	sd('shell_side_arm_physical_reflect', 'Shell Side Arm turned physical is cut by Reflect (the screen reads the ActiveMove\'s category)',
		set('Slowbro', ['Shell Side Arm'], {evs: {hp: 2, atk: 32, spe: 32}, nature: 'Adamant'}), 'Shell Side Arm', set('Goodra', ['Draco Meteor']),
		[{op: 'side', side: 'p2', id: 'reflect'}]);
	for (const [item, label] of [['Rocky Helmet', '60'], ['Sitrus Berry', 'a berry, 10'], ['Weakness Policy', '80'],
		['Garchompite', 'a Mega Stone, 80'], ['Icy Rock', '40']]) {
		sd(`fling_${toID(item)}`, `Fling holding ${item}: ${label}`, WEAVILE(['Fling'], {item}), 'Fling', SNORLAX());
	}
	sd('fling_own_mega_stone', 'Fling with its own Mega Stone (Garchomp, Garchompite): the stone cannot be thrown, no damage',
		CHOMP(['Fling'], {item: 'Garchompite'}), 'Fling', SNORLAX());
	sd('fling_no_item', 'Fling with no item: no damage', WEAVILE(['Fling']), 'Fling', SNORLAX());
	sd('fling_magic_room', 'Fling under Magic Room: no damage', WEAVILE(['Fling'], {item: 'Rocky Helmet'}), 'Fling', SNORLAX(),
		[{op: 'pseudo', id: 'magicroom'}]);
	sd('pollen_puff_foe', 'Pollen Puff into a foe', set('Vivillon', ['Pollen Puff'], {evs: SPECIAL}), 'Pollen Puff', SNORLAX());
	sd('pollen_puff_ally', 'Pollen Puff into an ally: no damage', set('Vivillon', ['Pollen Puff'], {evs: SPECIAL}), 'Pollen Puff', SNORLAX(),
		[], {target: 'p1b'});
	sd('uproar_wakes_target', 'Uproar into a sleeping target (it wakes before the hit)', SNORLAX(['Uproar'], {evs: SPECIAL}), 'Uproar', CHOMP(),
		[{op: 'status', slot: 'p2a', status: 'slp'}]);
	sd('aura_wheel_full_belly', 'Aura Wheel from Morpeko: Electric', set('Morpeko', ['Aura Wheel']), 'Aura Wheel', GYARADOS());
	for (const form of ['Combat', 'Blaze', 'Aqua']) {
		sd(`raging_bull_${toID(form)}`, `Raging Bull from Tauros-Paldea-${form}`, set(`Tauros-Paldea-${form}`, ['Raging Bull']),
			'Raging Bull', SNORLAX());
	}
	sd('flying_press_into_fighting', 'Flying Press into a Fighting type (Fighting and Flying matchups added)', HAWLUCHA(['Flying Press']),
		'Flying Press', LUCARIO(['Close Combat']));
	sd('flying_press_into_grass', 'Flying Press into a Grass type', HAWLUCHA(['Flying Press']), 'Flying Press', RILLA(['Wood Hammer']));
	sd('flying_press_into_ghost', 'Flying Press into a Ghost type: immune', HAWLUCHA(['Flying Press']), 'Flying Press', GENGAR(), [], {ally: CHOMP()});
	sd('freeze_dry_into_water', 'Freeze-Dry into a Water type: super effective', set('Glaceon', ['Freeze-Dry'], {evs: SPECIAL}),
		'Freeze-Dry', GYARADOS());
	sd('freeze_dry_into_water_steel', 'Freeze-Dry into Water/Steel (Empoleon)', set('Glaceon', ['Freeze-Dry'], {evs: SPECIAL}),
		'Freeze-Dry', set('Empoleon', ['Surf']));
	sd('struggle_typeless', 'Struggle: typeless, hits a Ghost type', CHOMP(['Struggle']), 'Struggle', GENGAR(), [], {ally: SNORLAX()});
	sd('curse_status', 'Curse (a status move): no damage', SNORLAX(['Curse']), 'Curse', CHOMP());
	sd('curse_ghost', 'Curse from a Ghost type: no damage', GENGAR(['Curse']), 'Curse', SNORLAX(), [], {ally: CHOMP()});
	sd('toxic_poison_user', 'Toxic from a Poison type never misses', TOXAPEX(), 'Toxic', SNORLAX());
	sd('toxic_other_user', 'Toxic from a non-Poison type: 90%', SNORLAX(['Toxic']), 'Toxic', CHOMP());
	sd('future_sight_into_dark', 'Future Sight', GENGAR(['Future Sight']), 'Future Sight', KINGAMBIT(['Kowtow Cleave']), [], {ally: CHOMP()});
	sd('explosion_plain', 'Explosion (no defense halving)', SNORLAX(['Explosion'], {evs: {hp: 2, atk: 32}}), 'Explosion', CHOMP());
	sd('self_destruct_plain', 'Self-Destruct', SNORLAX(['Self-Destruct'], {evs: {hp: 2, atk: 32}}), 'Self-Destruct', CHOMP());
	for (const move of ['Stone Edge', 'Leaf Blade', 'Night Slash', 'Psycho Cut', 'Shadow Claw', 'Slash', 'Cross Chop', 'Cross Poison',
		'Drill Run', 'Aqua Cutter', 'Air Cutter', 'Blaze Kick', 'Crabhammer', 'Snipe Shot', 'Sky Attack', 'Triple Arrows', 'Flower Trick',
		'Frost Breath', 'Storm Throw']) {
		sd(`crit_move_${toID(move)}`, `${move}: its critical-hit chance changes no value`, CHOMP([move]), move, SNORLAX());
	}
	// the Protect family
	sd('kings_shield_contact', 'A contact move into King\'s Shield: the attacker drops to Attack -1 before the value',
		CHOMP(['Dragon Claw']), 'Dragon Claw', SNORLAX(), [{op: 'volatile', slot: 'p2a', id: 'kingsshield'}]);
	// found by the U6-U8 merge's full check (seed 900): the drop sets statsLoweredThisTurn, which Lash Out reads
	sd('found_900_kings_shield_lash_out', 'Lash Out into King\'s Shield: the Attack drop also doubles Lash Out',
		WEAVILE(['Lash Out']), 'Lash Out', SNORLAX(), [{op: 'volatile', slot: 'p2a', id: 'kingsshield'}]);
	sd('found_900_kings_shield_lash_out_at_minus6', 'Lash Out into King\'s Shield at Attack -6: no drop, so no doubling',
		WEAVILE(['Lash Out']), 'Lash Out', SNORLAX(), [{op: 'boosts', slot: 'p1a', boosts: {atk: -6}}, {op: 'volatile', slot: 'p2a', id: 'kingsshield'}]);
	// found by the U6-U8 merge's real-game check 3.5d (seeds 904, 907, 908): a spread move's other targets run the
	// TryHit event too; another target's Flash Fire makes the shared move always hit, another target's shield
	// changes a contact attacker
	const FIREFOE = o => set('Arcanine', ['Flamethrower'], {ability: 'Flash Fire', ...o});
	sd('found_904_heat_wave_other_target_flash_fire', 'Heat Wave into two foes, the other one with Flash Fire: this target\'s accuracy is true',
		ARCANINE(['Heat Wave']), 'Heat Wave', SNORLAX(), [], {foe2: FIREFOE()});
	sd('found_904_eruption_other_target_flash_fire', 'Eruption into two foes, the other one with Flash Fire: no accuracy roll',
		set('Typhlosion', ['Eruption'], {evs: SPECIAL, nature: 'Modest'}), 'Eruption', SNORLAX(), [], {foe2: FIREFOE()});
	sd('found_904_heat_wave_other_flash_fire_moldbreaker', 'Heat Wave from a Mold Breaker user: the other target\'s Flash Fire is ignored, 90% as usual',
		ARCANINE(['Heat Wave'], {ability: 'Mold Breaker'}), 'Heat Wave', SNORLAX(), [], {foe2: FIREFOE()});
	sd('found_904_heat_wave_other_flash_fire_protected', 'Heat Wave, the other target with Flash Fire behind Protect: its TryHit stops first, 90%',
		ARCANINE(['Heat Wave']), 'Heat Wave', SNORLAX(), [{op: 'volatile', slot: 'p2b', id: 'protect'}], {foe2: FIREFOE()});
	sd('found_904_heat_wave_other_flash_fire_fainted', 'Heat Wave, the other foe with Flash Fire fainted: a single target, 90%',
		ARCANINE(['Heat Wave']), 'Heat Wave', SNORLAX(), [{op: 'faint', slot: 'p2b'}], {foe2: FIREFOE()});
	sd('found_904_lava_plume_ally_flash_fire', 'Lava Plume (it hits the ally too) with Flash Fire on the user\'s ally: no accuracy roll on the foe',
		ARCANINE(['Lava Plume']), 'Lava Plume', SNORLAX(), [], {ally: FIREFOE()});
	sd('found_904_breaking_swipe_other_kings_shield', 'Breaking Swipe into two foes, the other one behind King\'s Shield: the attacker drops to Attack -1 first',
		CHOMP(['Breaking Swipe']), 'Breaking Swipe', SNORLAX(), [{op: 'volatile', slot: 'p2b', id: 'kingsshield'}]);
	sd('found_904_brutal_swing_other_spiky_shield', 'Brutal Swing into two foes, the other one behind Spiky Shield: no change to this hit\'s values',
		set('Kingambit', ['Brutal Swing'], {evs: {hp: 32, atk: 32, def: 2}, nature: 'Adamant'}), 'Brutal Swing', SNORLAX(),
		[{op: 'volatile', slot: 'p2b', id: 'spikyshield'}]);
	sd('kings_shield_noncontact', 'A non-contact move into King\'s Shield: nothing changes', CHOMP(['Earthquake']), 'Earthquake', SNORLAX(),
		[{op: 'volatile', slot: 'p2a', id: 'kingsshield'}]);
	sd('spiky_shield_flail', 'Flail into Spiky Shield: the attacker loses 1/8 of its HP first', CHOMP(['Flail']), 'Flail', SNORLAX(),
		[hp('p1a', 40), {op: 'volatile', slot: 'p2a', id: 'spikyshield'}]);
	sd('baneful_bunker_facade', 'Facade into Baneful Bunker: the attacker is poisoned first, then Facade doubles',
		SNORLAX(['Facade'], {evs: {hp: 2, atk: 32}}), 'Facade', CHOMP(), [{op: 'volatile', slot: 'p2a', id: 'banefulbunker'}]);
	sd('baneful_bunker_steel_attacker', 'Facade from a Steel type into Baneful Bunker: no poison', METAGROSS(['Facade']), 'Facade', CHOMP(),
		[{op: 'volatile', slot: 'p2a', id: 'banefulbunker'}]);
	sd('protect_plain', 'A move into Protect: the value is still given', CHOMP(['Dragon Claw']), 'Dragon Claw', SNORLAX(),
		[{op: 'volatile', slot: 'p2a', id: 'protect'}]);
	for (const move of ['Protect', 'Detect', 'King\'s Shield', 'Spiky Shield', 'Baneful Bunker', 'Endure']) {
		sd(`status_${toID(move)}`, `${move} used: no damage`, CHOMP([move]), move, CHOMP(), [], {target: 'p1a'});
	}
	for (const move of ['Ally Switch', 'Destiny Bond', 'Clangorous Soul', 'Healing Wish', 'Revival Blessing', 'Shed Tail']) {
		sd(`status_${toID(move)}`, `${move} used: no damage`, CHOMP([move]), move, SNORLAX(), [], {target: 'p1a'});
	}
	for (const move of ['Disable', 'Entrainment', 'Role Play', 'Simple Beam', 'Worry Seed', 'Yawn', 'Lock-On', 'Electrify', 'Gastro Acid',
		'Substitute', 'Attract', 'Block', 'Mean Look', 'Octolock', 'Switcheroo', 'Trick', 'Leech Seed', 'Minimize', 'Growth', 'Ingrain',
		'Magnet Rise', 'Roost']) {
		const self = ['Substitute', 'Minimize', 'Growth', 'Ingrain', 'Magnet Rise', 'Roost', 'Clangorous Soul'].includes(move);
		sd(`status_${toID(move)}`, `${move} used: no damage`, CHOMP([move]), move, SNORLAX(), [], {target: self ? 'p1a' : 'p2a'});
	}
	sd('poltergeist_item', 'Poltergeist into a held item', GENGAR(['Poltergeist']), 'Poltergeist', METAGROSS(undefined, {item: 'Leftovers'}),
		[], {ally: CHOMP()});
	// move volatiles on the field
	sd('dig_earthquake', 'Earthquake into a Pokemon underground (Dig): 2x', CHOMP(['Earthquake']), 'Earthquake', SNORLAX(),
		[{op: 'volatile', slot: 'p2a', id: 'dig'}]);
	sd('dive_surf', 'Surf into a Pokemon underwater (Dive): 2x', BLASTOISE(['Surf']), 'Surf', SNORLAX(), [{op: 'volatile', slot: 'p2a', id: 'dive'}]);
	sd('dive_whirlpool', 'Whirlpool into Dive: 2x', BLASTOISE(['Whirlpool']), 'Whirlpool', SNORLAX(), [{op: 'volatile', slot: 'p2a', id: 'dive'}]);
	sd('fly_hurricane', 'Hurricane into a Pokemon in the air (Fly): no change', set('Pelipper', ['Hurricane'], {evs: SPECIAL}), 'Hurricane',
		SNORLAX(), [{op: 'volatile', slot: 'p2a', id: 'fly'}]);
	sd('bounce_thunder', 'Thunder into Bounce: no change', set('Raichu', ['Thunder'], {evs: SPECIAL}), 'Thunder', SNORLAX(),
		[{op: 'volatile', slot: 'p2a', id: 'bounce'}]);
	sd('glaive_rush_target', 'A hit into a Pokemon after Glaive Rush: 2x, never misses', CHOMP(['Rock Slide']), 'Rock Slide', SNORLAX(),
		[{op: 'volatile', slot: 'p2a', id: 'glaiverush'}]);
	sd('minimize_body_slam', 'Body Slam into a Minimized target: 2x, never misses', SNORLAX(['Body Slam'], {evs: {hp: 2, atk: 32}}), 'Body Slam',
		CHOMP(), [{op: 'volatile', slot: 'p2a', id: 'minimize'}, {op: 'boosts', slot: 'p2a', boosts: {evasion: 2}}]);
	sd('minimize_other_move', 'Rock Slide into a Minimized target at evasion +2: no change', CHOMP(['Rock Slide']), 'Rock Slide', SNORLAX(),
		[{op: 'volatile', slot: 'p2a', id: 'minimize'}, {op: 'boosts', slot: 'p2a', boosts: {evasion: 2}}]);
	sd('electrify_attacker', 'An Electrified attacker: Dragon Claw becomes Electric', CHOMP(['Dragon Claw']), 'Dragon Claw', GYARADOS(),
		[{op: 'volatile', slot: 'p1a', id: 'electrify'}]);
	sd('electrify_struggle', 'An Electrified attacker using Struggle: stays typeless', CHOMP(['Struggle']), 'Struggle', GYARADOS(),
		[{op: 'volatile', slot: 'p1a', id: 'electrify'}]);
	sd('throat_chop_sound', 'A sound move under Throat Chop: cannot be used', SNORLAX(['Hyper Voice'], {evs: SPECIAL}), 'Hyper Voice', CHOMP(),
		[{op: 'volatile', slot: 'p1a', id: 'throatchop'}]);
	sd('throat_chop_other', 'A non-sound move under Throat Chop: no change', CHOMP(['Dragon Claw']), 'Dragon Claw', SNORLAX(),
		[{op: 'volatile', slot: 'p1a', id: 'throatchop'}]);
	// Heal Block's volatile (Moves.healblock.condition.onModifyMove): the Heal Block move is not in the Champions
	// data, but Psychic Noise (in it) gives the volatile; found by formal run 2 (3.2 seed 2212249900, game cg8 turn 2:
	// Toxapex's Recover after a Psychic Noise, reference 'cannot', calculator 'nodamage')
	sd('heal_block_recover', 'Recover under Heal Block (from Psychic Noise): cannot be used', TOXAPEX(['Recover']), 'Recover', CHOMP(),
		[{op: 'volatile', slot: 'p1a', id: 'healblock'}]);
	sd('heal_block_drain_punch', 'Drain Punch (a damaging heal-flag move) under Heal Block: cannot be used', LUCARIO(['Drain Punch']),
		'Drain Punch', SNORLAX(), [{op: 'volatile', slot: 'p1a', id: 'healblock'}]);
	sd('heal_block_other', 'A move without the heal flag under Heal Block: no change', LUCARIO(['Close Combat']), 'Close Combat', SNORLAX(),
		[{op: 'volatile', slot: 'p1a', id: 'healblock'}]);
	sd('substitute_sound', 'A sound move into a Substitute', SNORLAX(['Hyper Voice'], {evs: SPECIAL}), 'Hyper Voice', CHOMP(),
		[{op: 'volatile', slot: 'p2a', id: 'substitute'}]);
	sd('roost_earthquake', 'Earthquake into a Flying type that used Roost: hits', CHOMP(['Earthquake']), 'Earthquake', DRAGONITE(['Roost']),
		[{op: 'volatile', slot: 'p2a', id: 'roost'}]);
	sd('roost_pure_flying', 'A pure Flying type after Roost becomes Normal: Close Combat is super effective', LUCARIO(['Close Combat']),
		'Close Combat', set('Pelipper', ['Hurricane']), [{op: 'types', slot: 'p2a', types: ['Flying']}, {op: 'volatile', slot: 'p2a', id: 'roost'}]);
	sd('magnet_rise_earthquake', 'Earthquake into Magnet Rise: immune', CHOMP(['Earthquake']), 'Earthquake', METAGROSS(),
		[{op: 'volatile', slot: 'p2a', id: 'magnetrise'}]);
	sd('smack_down_earthquake', 'Earthquake into a Smacked Down Flying type: hits', CHOMP(['Earthquake']), 'Earthquake', GYARADOS(),
		[{op: 'volatile', slot: 'p2a', id: 'smackdown'}]);
	sd('ingrain_earthquake', 'Earthquake into a rooted Flying type: hits', CHOMP(['Earthquake']), 'Earthquake', GYARADOS(),
		[{op: 'volatile', slot: 'p2a', id: 'ingrain'}]);
	sd('gastro_acid_attacker', 'An attacker whose ability is suppressed', CHOMP(['Dragon Claw']), 'Dragon Claw', SNORLAX(),
		[{op: 'volatile', slot: 'p1a', id: 'gastroacid'}]);

	// ---- weather: the moves that read it ----
	const w = (name, description, weatherId, attacker, move, target, extra = []) =>
		m('weather', name, description, attacker, move, target, [...(weatherId ? [{op: 'weather', id: weatherId}] : []), ...extra]);
	for (const [wid, label] of [['sunnyday', 'Fire'], ['raindance', 'Water'], ['sandstorm', 'Rock'], ['snowscape', 'Ice'], [null, 'Normal']]) {
		w(`weather_ball_${wid || 'none'}`, `Weather Ball in ${wid || 'no weather'}: ${label}${wid ? ', 100' : ''}`, wid,
			set('Pelipper', ['Weather Ball'], {evs: SPECIAL}), 'Weather Ball', SNORLAX());
	}
	w('weather_ball_primordial', 'Weather Ball in heavy rain: Water, 100', 'primordialsea', set('Pelipper', ['Weather Ball'], {evs: SPECIAL}),
		'Weather Ball', SNORLAX());
	w('solar_beam_rain', 'Solar Beam in rain: 0.5x', 'raindance', set('Venusaur', ['Solar Beam'], {evs: SPECIAL}), 'Solar Beam', SNORLAX());
	w('solar_blade_sand', 'Solar Blade in sand: 0.5x', 'sandstorm', RILLA(['Solar Blade']), 'Solar Blade', SNORLAX());
	w('solar_beam_sun', 'Solar Beam in sun: 1x', 'sunnyday', set('Venusaur', ['Solar Beam'], {evs: SPECIAL}), 'Solar Beam', SNORLAX());
	const ARCHA = () => set('Archaludon', ['Electro Shot'], {evs: SPECIAL});
	w('electro_shot_rain', 'Electro Shot in rain: hits in the same action, after its own Sp. Atk +1', 'raindance', ARCHA(), 'Electro Shot', SNORLAX());
	w('electro_shot_rain_contrary', 'Electro Shot in rain under Contrary: hits after Sp. Atk -1', 'raindance', ARCHA(), 'Electro Shot', SNORLAX(),
		[{op: 'ability', slot: 'p1a', ability: 'contrary'}]);
	w('electro_shot_rain_simple_cap', 'Electro Shot in rain under Simple at +5: the cap at +6', 'raindance', ARCHA(), 'Electro Shot', SNORLAX(),
		[{op: 'ability', slot: 'p1a', ability: 'simple'}, {op: 'boosts', slot: 'p1a', boosts: {spa: 5}}]);
	const charged = move => ({op: 'volatile', slot: 'p1a', id: 'twoturnmove', move, target: 'p2a'});
	w('electro_shot_rain_second_turn', 'Electro Shot charged before the rain: the second turn is not raised again', 'raindance', ARCHA(), 'Electro Shot',
		SNORLAX(), [{op: 'boosts', slot: 'p1a', boosts: {spa: 1}}, charged('electroshot')]);
	w('sky_attack_second_turn', 'Sky Attack on its second turn', null, set('Pelipper', ['Sky Attack'], {evs: SPECIAL}), 'Sky Attack', SNORLAX(), [charged('skyattack')]);
	w('electro_shot_plain', 'Electro Shot, no weather: the hit from the stages as they are', null, ARCHA(), 'Electro Shot', SNORLAX());
	w('thunder_rain', 'Thunder in rain: never misses', 'raindance', set('Raichu', ['Thunder'], {evs: SPECIAL}), 'Thunder', SNORLAX());
	w('thunder_sun', 'Thunder in sun: 50%', 'sunnyday', set('Raichu', ['Thunder'], {evs: SPECIAL}), 'Thunder', SNORLAX());
	w('hurricane_rain', 'Hurricane in rain: never misses', 'raindance', set('Pelipper', ['Hurricane'], {evs: SPECIAL}), 'Hurricane', SNORLAX());
	w('hurricane_sun', 'Hurricane in sun: 50%', 'sunnyday', set('Pelipper', ['Hurricane'], {evs: SPECIAL}), 'Hurricane', SNORLAX());
	w('hurricane_plain', 'Hurricane, no weather: 70%', null, set('Pelipper', ['Hurricane'], {evs: SPECIAL}), 'Hurricane', SNORLAX());
	w('blizzard_snow', 'Blizzard in snow: never misses', 'snowscape', set('Glaceon', ['Blizzard'], {evs: SPECIAL}), 'Blizzard', SNORLAX());
	w('blizzard_plain', 'Blizzard, no weather: 70%', null, set('Glaceon', ['Blizzard'], {evs: SPECIAL}), 'Blizzard', SNORLAX());

	// ---- terrain ----
	const t = (name, description, terrainId, attacker, move, target, extra = [], o = {}) =>
		m('terrain', name, description, attacker, move, target, [...(terrainId ? [{op: 'terrain', id: terrainId}] : []), ...extra], o);
	for (const tid of ['electricterrain', 'grassyterrain', 'mistyterrain', 'psychicterrain', null]) {
		t(`terrain_pulse_${tid || 'none'}`, `Terrain Pulse in ${tid || 'no terrain'}`, tid, set('Indeedee-F', ['Terrain Pulse'], {evs: SPECIAL}),
			'Terrain Pulse', SNORLAX());
	}
	t('terrain_pulse_airborne', 'Terrain Pulse from a Flying type in Electric Terrain: Normal, 50', 'electricterrain',
		set('Pelipper', ['Terrain Pulse'], {evs: SPECIAL}), 'Terrain Pulse', SNORLAX());
	t('expanding_force_psychic', 'Expanding Force in Psychic Terrain: 1.5x and spread to both foes', 'psychicterrain',
		set('Indeedee-F', ['Expanding Force'], {evs: SPECIAL}), 'Expanding Force', SNORLAX());
	t('expanding_force_plain', 'Expanding Force with no terrain: single target', null, set('Indeedee-F', ['Expanding Force'], {evs: SPECIAL}),
		'Expanding Force', SNORLAX());
	t('expanding_force_wide_guard', 'Expanding Force spread in Psychic Terrain into Wide Guard', 'psychicterrain',
		set('Indeedee-F', ['Expanding Force'], {evs: SPECIAL}), 'Expanding Force', SNORLAX(), [{op: 'side', side: 'p2', id: 'wideguard'}]);
	t('misty_explosion_misty', 'Misty Explosion in Misty Terrain: 1.5x', 'mistyterrain', CLEFABLE(['Misty Explosion']), 'Misty Explosion', CHOMP());
	t('rising_voltage_grounded', 'Rising Voltage in Electric Terrain into a grounded target: 2x', 'electricterrain',
		set('Raichu', ['Rising Voltage'], {evs: SPECIAL}), 'Rising Voltage', SNORLAX());
	t('rising_voltage_airborne', 'Rising Voltage in Electric Terrain into a Flying type: 1x', 'electricterrain',
		set('Raichu', ['Rising Voltage'], {evs: SPECIAL}), 'Rising Voltage', set('Pelipper', ['Hurricane']));

	// ---- screens ----
	for (const [move, mon] of [['Brick Break', LUCARIO], ['Psychic Fangs', CHOMP]]) {
		for (const sc of ['reflect', 'lightscreen', 'auroraveil']) {
			m('screens', `${toID(move)}_breaks_${sc}`, `${move} breaks ${sc} before the hit`, mon([move]), move, SNORLAX(),
				[{op: 'side', side: 'p2', id: sc}]);
		}
	}
	m('screens', 'raging_bull_breaks_reflect', 'Raging Bull breaks Reflect', set('Tauros-Paldea-Blaze', ['Raging Bull']), 'Raging Bull', SNORLAX(),
		[{op: 'side', side: 'p2', id: 'reflect'}]);
	m('screens', 'brick_break_own_side_reflect', 'Brick Break into an ally with Reflect on their own side', LUCARIO(['Brick Break']), 'Brick Break',
		CHOMP(), [{op: 'side', side: 'p1', id: 'reflect'}], {target: 'p1b', ally: SNORLAX()});
	return out;
}

function DEFINITIONS() {
	return [...boosts(), ...criticalHits(), ...stab(), ...typeImmunities(), ...spreadReduction(),
		...weather(), ...terrain(), ...screens(), ...burn(), ...allySupport(),
		...damageItems(), ...damageAbilities(), ...moveRows()];
}

// Categories in which no handler-table row may be present: the core formula alone (U4).
const CORE = new Set(['boosts', 'critical_hits', 'stab', 'type_immunities', 'spread_reduction']);

function rowKeys() {
	const rows = JSON.parse(fs.readFileSync(path.join(__dirname, '..', '..', 'calc/data/handler-rows.json'), 'utf8')).rows;
	return new Set(rows.map(r => `${r.kind}:${r.id}`));
}

const {Dex} = require('pokemon-showdown');
const DEX = Dex.mod('champions');
const inData = x => x.exists && !x.isNonstandard;

/** Refuses a set with anything outside the Champions data (the calculator's data has only what the format uses). */
function checkSets(d) {
	for (const s of [...d.setup.p1, ...d.setup.p2]) {
		const bad = [];
		if (!inData(DEX.species.get(s.species))) bad.push(`species ${s.species}`);
		if (!inData(DEX.abilities.get(s.ability))) bad.push(`ability ${s.ability}`);
		if (s.item && !inData(DEX.items.get(s.item))) bad.push(`item ${s.item}`);
		for (const m of s.moves) if (!inData(DEX.moves.get(m))) bad.push(`move ${m}`);
		if (bad.length) throw new Error(`scenario ${d.name}: not in the Champions data: ${bad.join(', ')}`);
	}
}

function make(d) {
	checkSets(d);
	const s = scen.makeScenario(d);
	if (CORE.has(d.category)) {
		const rows = rowKeys();
		const {rowKeyOf} = require('../src/harness/calc_coverage');
		const ran = s.expected.handlers.map(rowKeyOf).filter(h => rows.has(h));
		if (ran.length) throw new Error(`scenario ${d.name}: a core scenario ran handler-table rows ${ran.join(', ')}`);
		const present = [`move:${d.move}`];
		for (const m of [...d.setup.p1, ...d.setup.p2]) present.push(`ability:${toID(m.ability)}`, `item:${toID(m.item)}`);
		const rowsPresent = present.filter(k => rows.has(k));
		if (rowsPresent.length) throw new Error(`scenario ${d.name}: a core scenario has handler-table rows ${rowsPresent.join(', ')}`);
	}
	return s;
}

function write(categories) {
	const defs = DEFINITIONS().filter(d => !categories.length || categories.includes(d.category));
	const names = new Set();
	for (const d of defs) {
		if (names.has(d.name)) throw new Error(`duplicate scenario name ${d.name}`);
		names.add(d.name);
	}
	let n = 0;
	for (const d of defs) {
		scen.writeScenario(make(d));
		n++;
	}
	return n;
}

function fromFile(s) {
	return {name: s.name, category: s.category, description: s.description, setup: s.setup, attacker: s.attacker,
		target: s.target, move: s.move, hit: s.hit};
}

function check() {
	const bad = [];
	for (const s of scen.loadAll()) {
		const fresh = scen.makeScenario(fromFile(s));
		if (scen.format(fresh) !== scen.format(s)) bad.push(s.name);
	}
	return bad;
}

function main(argv) {
	const [cmd, ...rest] = argv;
	if (cmd === 'write') {
		process.stdout.write(`wrote ${write(rest)} scenarios\n`);
		return 0;
	}
	if (cmd === 'refresh') {
		let n = 0;
		for (const s of scen.loadAll()) {
			scen.writeScenario(make(fromFile(s)));
			n++;
		}
		process.stdout.write(`refreshed ${n} scenarios\n`);
		return 0;
	}
	if (cmd === 'check') {
		const bad = check();
		if (bad.length) {
			process.stderr.write(`calc_scenarios check: ${bad.length} scenario files differ from a fresh run: ${bad.join(', ')}\n`);
			return 1;
		}
		process.stdout.write('calc_scenarios check: every scenario equals a fresh run of the reference\n');
		return 0;
	}
	if (cmd === 'add-situation') {
		const o = JSON.parse(rest[0] || '{}');
		const {makeSituation} = require('../src/calc/gen/differential');
		const sit = makeSituation({seed: o.seed, index: o.index, mode: o.mode || 'damage', plain: !!o.plain, ported: !!o.ported});
		const p = scen.writeScenario(make({name: o.name, category: o.category,
			description: o.description || `differential situation seed ${o.seed} index ${o.index}`,
			setup: sit.setup, attacker: sit.attacker, target: sit.target, move: sit.move, hit: sit.hit || 1}));
		process.stdout.write(`wrote ${path.relative(process.cwd(), p)}\n`);
		return 0;
	}
	process.stderr.write('usage: node engine/tools/calc_scenarios.js write [category...] | refresh | check | add-situation <json>\n');
	return 2;
}

module.exports = {DEFINITIONS, set, teams, def, CORE, check};

if (require.main === module) process.exitCode = main(process.argv.slice(2));
