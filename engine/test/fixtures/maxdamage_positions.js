'use strict';
// Check 1.6: hand-built positions for the max-damage bot, each with a known best-damage answer.
//
// Every position is turn 1 of a real Showdown battle (Reg M-D, open sheets): p1 leads `attacker` in
// slot 1 and SUPPORT (no damaging move) in slot 2; p2 leads `foes`. `foeHp` (percent of max HP) is
// applied before team preview, so the switch-in lines the player receives already show it. The
// opponent's true spread is the fixture's (FOE_SPREAD); the test gives the bot the same spread as its
// assumed spread, so the answer does not depend on the usage-stats table.
//
// `expect` is slot 1's best option under the C3 rule (expected damage as % of the target's remaining
// HP x accuracy; spread moves sum the foes and subtract the partner). Every answer was checked with
// Smogon's calculator (the Phase 1 bot's own calculator) when the test was written: the expected
// option beats the runner-up by at least 15% of its score, whether or not the score is capped at 100%
// of remaining HP (the bot's reading of that is its own and is written in the phase report).
// Slot 2 has no damaging option, so the bot picks it at random; it is not checked here.

const FOE_SPREAD = {nature: 'Serious', evs: {hp: 2, atk: 0, def: 32, spa: 0, spd: 32, spe: 0}};
const PHYS = {nature: 'Adamant', evs: {hp: 2, atk: 32, def: 0, spa: 0, spd: 0, spe: 32}};
const SPEC = {nature: 'Modest', evs: {hp: 2, atk: 0, def: 0, spa: 32, spd: 0, spe: 32}};

function set(species, ability, moves, item, spread) {
	return {species, ability, moves, item, ...(spread || FOE_SPREAD)};
}

const SUPPORT = set('Indeedee-F', 'Own Tempo', ['Protect', 'Helping Hand', 'Follow Me', 'Trick Room'], 'Mental Herb');

// Bench members (not active on turn 1). Picked per position so species and items never clash.
const P1_BENCH = [
	set('Clefable', 'Magic Guard', ['Protect', 'Moonblast', 'Follow Me', 'Healing Wish'], 'Lum Berry'),
	set('Hatterene', 'Magic Bounce', ['Protect', 'Psychic', 'Dazzling Gleam', 'Healing Wish'], 'Leftovers'),
	set('Swampert', 'Torrent', ['Protect', 'Liquidation', 'Earthquake', 'Ice Punch'], 'Shuca Berry'),
	set('Golisopod', 'Emergency Exit', ['Protect', 'First Impression', 'Liquidation', 'Leech Life'], 'Rindo Berry'),
	set('Delphox', 'Blaze', ['Protect', 'Psychic', 'Flamethrower', 'Dazzling Gleam'], 'Wacan Berry'),
	set('Grimmsnarl', 'Frisk', ['Protect', 'Spirit Break', 'Reflect', 'Light Screen'], 'Light Clay'),
	set('Venusaur', 'Overgrow', ['Protect', 'Energy Ball', 'Sludge Bomb', 'Sleep Powder'], 'Coba Berry'),
	set('Froslass', 'Snow Cloak', ['Protect', 'Ice Beam', 'Shadow Ball', 'Will-O-Wisp'], 'Kasib Berry'),
];
const P2_BENCH = [
	set('Clefable', 'Magic Guard', ['Protect', 'Moonblast', 'Follow Me', 'Healing Wish'], 'Lum Berry'),
	set('Hatterene', 'Magic Bounce', ['Protect', 'Psychic', 'Dazzling Gleam', 'Healing Wish'], 'Mental Herb'),
	set('Swampert', 'Torrent', ['Protect', 'Liquidation', 'Earthquake', 'Ice Punch'], 'Shuca Berry'),
	set('Golisopod', 'Emergency Exit', ['Protect', 'First Impression', 'Liquidation', 'Leech Life'], 'Rindo Berry'),
	set('Delphox', 'Blaze', ['Protect', 'Psychic', 'Flamethrower', 'Dazzling Gleam'], 'Wacan Berry'),
	set('Grimmsnarl', 'Frisk', ['Protect', 'Spirit Break', 'Reflect', 'Light Screen'], 'Light Clay'),
	set('Venusaur', 'Overgrow', ['Protect', 'Energy Ball', 'Sludge Bomb', 'Sleep Powder'], 'Coba Berry'),
	set('Froslass', 'Snow Cloak', ['Protect', 'Ice Beam', 'Shadow Ball', 'Will-O-Wisp'], 'Kasib Berry'),
];

const POSITIONS = [
	{
		name: 'super-effective beats resisted',
		attacker: set('Charizard', 'Blaze', ['Flamethrower', 'Air Slash', 'Dragon Pulse', 'Protect'], 'Leftovers', SPEC),
		foes: [set('Kingambit', 'Defiant', ['Protect', 'Kowtow Cleave', 'Iron Head', 'Low Kick'], 'Leftovers'),
			set('Milotic', 'Competitive', ['Protect', 'Scald', 'Recover', 'Ice Beam'], 'Sitrus Berry')],
		foeHp: [100, 100], expect: {move: 'flamethrower', target: 1},
	},
	{
		name: '4x weakness',
		attacker: set('Milotic', 'Competitive', ['Scald', 'Ice Beam', 'Protect', 'Recover'], 'Leftovers', SPEC),
		foes: [set('Garchomp', 'Rough Skin', ['Protect', 'Dragon Claw', 'Earthquake', 'Rock Slide'], 'Leftovers'),
			set('Kingambit', 'Defiant', ['Protect', 'Kowtow Cleave', 'Iron Head', 'Low Kick'], 'Sitrus Berry')],
		foeHp: [100, 100], expect: {move: 'icebeam', target: 1},
	},
	{
		name: 'immune target skipped (Ghost vs Normal)',
		attacker: set('Gengar', 'Cursed Body', ['Shadow Ball', 'Sludge Bomb', 'Protect', 'Thunderbolt'], 'Leftovers', SPEC),
		foes: [set('Farigiraf', 'Armor Tail', ['Protect', 'Psychic', 'Hyper Voice', 'Trick Room'], 'Leftovers'),
			set('Sylveon', 'Pixilate', ['Protect', 'Hyper Voice', 'Moonblast', 'Quick Attack'], 'Sitrus Berry')],
		foeHp: [100, 100], expect: {move: 'sludgebomb', target: 2},
	},
	{
		name: 'steel 2x on Fairy over neutral priority',
		attacker: set('Lucario', 'Inner Focus', ['Bullet Punch', 'Extreme Speed', 'Meteor Mash', 'Protect'], 'Leftovers', PHYS),
		foes: [set('Sylveon', 'Pixilate', ['Protect', 'Hyper Voice', 'Moonblast', 'Quick Attack'], 'Leftovers'),
			set('Farigiraf', 'Armor Tail', ['Protect', 'Psychic', 'Hyper Voice', 'Trick Room'], 'Sitrus Berry')],
		foeHp: [100, 100], expect: {move: 'meteormash', target: 1},
	},
	{
		name: 'ground move into the Flying immunity is skipped',
		attacker: set('Garchomp', 'Rough Skin', ['Stomping Tantrum', 'Dragon Claw', 'Protect', 'Poison Jab'], 'Leftovers', PHYS),
		foes: [set('Charizard', 'Blaze', ['Protect', 'Flamethrower', 'Air Slash', 'Heat Wave'], 'Leftovers'),
			set('Gholdengo', 'Good as Gold', ['Protect', 'Make It Rain', 'Shadow Ball', 'Thunderbolt'], 'Sitrus Berry')],
		foeHp: [100, 100], expect: {move: 'stompingtantrum', target: 2},
	},
	{
		name: 'fairy into Dragon/Ground',
		attacker: set('Sylveon', 'Pixilate', ['Moonblast', 'Quick Attack', 'Psyshock', 'Protect'], 'Leftovers', SPEC),
		foes: [set('Garchomp', 'Rough Skin', ['Protect', 'Dragon Claw', 'Earthquake', 'Rock Slide'], 'Leftovers'),
			set('Kingambit', 'Defiant', ['Protect', 'Kowtow Cleave', 'Iron Head', 'Low Kick'], 'Sitrus Berry')],
		foeHp: [100, 100], expect: {move: 'moonblast', target: 1},
	},
	{
		name: 'grass into Water rather than Water/Flying',
		attacker: set('Rillaboom', 'Overgrow', ['Wood Hammer', 'High Horsepower', 'Protect', 'U-turn'], 'Leftovers', PHYS),
		foes: [set('Milotic', 'Competitive', ['Protect', 'Scald', 'Recover', 'Ice Beam'], 'Leftovers'),
			set('Pelipper', 'Keen Eye', ['Protect', 'Hurricane', 'Hydro Pump', 'Tailwind'], 'Sitrus Berry')],
		foeHp: [100, 100], expect: {move: 'woodhammer', target: 1},
	},
	{
		name: 'fairy 2x on Dragon/Ice over neutral ice',
		attacker: set('Primarina', 'Torrent', ['Moonblast', 'Ice Beam', 'Protect', 'Psychic'], 'Leftovers', SPEC),
		foes: [set('Baxcalibur', 'Thermal Exchange', ['Protect', 'Glaive Rush', 'Icicle Crash', 'Ice Shard'], 'Leftovers'),
			set('Gholdengo', 'Good as Gold', ['Protect', 'Make It Rain', 'Shadow Ball', 'Thunderbolt'], 'Sitrus Berry')],
		foeHp: [100, 100], expect: {move: 'moonblast', target: 1},
	},
	{
		name: 'poison 2x on Fairy while Steel/Ghost is immune',
		attacker: set('Toxtricity', 'Punk Rock', ['Sludge Bomb', 'Thunderbolt', 'Protect', 'Volt Switch'], 'Leftovers', SPEC),
		foes: [set('Gholdengo', 'Good as Gold', ['Protect', 'Make It Rain', 'Shadow Ball', 'Thunderbolt'], 'Leftovers'),
			set('Sylveon', 'Pixilate', ['Protect', 'Hyper Voice', 'Moonblast', 'Quick Attack'], 'Sitrus Berry')],
		foeHp: [100, 100], expect: {move: 'sludgebomb', target: 2},
	},
	{
		name: 'accuracy applied: Flamethrower over 50%-accurate Inferno',
		attacker: set('Charizard', 'Blaze', ['Inferno', 'Flamethrower', 'Air Slash', 'Protect'], 'Leftovers', SPEC),
		foes: [set('Kingambit', 'Defiant', ['Protect', 'Kowtow Cleave', 'Iron Head', 'Low Kick'], 'Leftovers'),
			set('Milotic', 'Competitive', ['Protect', 'Scald', 'Recover', 'Ice Beam'], 'Sitrus Berry')],
		foeHp: [100, 100], expect: {move: 'flamethrower', target: 1},
	},
	{
		name: 'ground 2x on Steel/Ghost while Dragon is resisted',
		attacker: set('Garchomp', 'Rough Skin', ['Dragon Claw', 'Stomping Tantrum', 'Protect', 'Rock Slide'], 'Leftovers', PHYS),
		foes: [set('Archaludon', 'Stamina', ['Protect', 'Flash Cannon', 'Draco Meteor', 'Electro Shot'], 'Leftovers'),
			set('Sylveon', 'Pixilate', ['Protect', 'Hyper Voice', 'Moonblast', 'Quick Attack'], 'Sitrus Berry')],
		foeHp: [100, 100], expect: {move: 'stompingtantrum', target: 1},
	},
	{
		name: 'damage as a share of remaining HP: the weakened foe',
		attacker: set('Charizard', 'Blaze', ['Dragon Pulse', 'Protect', 'Will-O-Wisp', 'Roost'], 'Leftovers', SPEC),
		foes: [set('Farigiraf', 'Armor Tail', ['Protect', 'Psychic', 'Hyper Voice', 'Trick Room'], 'Leftovers'),
			set('Milotic', 'Competitive', ['Protect', 'Scald', 'Recover', 'Ice Beam'], 'Sitrus Berry')],
		foeHp: [100, 55], expect: {move: 'dragonpulse', target: 2},
	},
	{
		name: 'spread move over a single-target neutral hit',
		attacker: set('Toxtricity', 'Punk Rock', ['Overdrive', 'Sludge Bomb', 'Protect', 'Taunt'], 'Leftovers', SPEC),
		foes: [set('Pelipper', 'Keen Eye', ['Protect', 'Hurricane', 'Hydro Pump', 'Tailwind'], 'Leftovers'),
			set('Milotic', 'Competitive', ['Protect', 'Scald', 'Recover', 'Ice Beam'], 'Sitrus Berry')],
		foeHp: [100, 100], expect: {move: 'overdrive', target: null},
	},
	{
		name: 'steel into Fairy',
		attacker: set('Lucario', 'Inner Focus', ['Flash Cannon', 'Aura Sphere', 'Protect', 'Vacuum Wave'], 'Leftovers', SPEC),
		foes: [set('Sylveon', 'Pixilate', ['Protect', 'Hyper Voice', 'Moonblast', 'Quick Attack'], 'Leftovers'),
			set('Gholdengo', 'Good as Gold', ['Protect', 'Make It Rain', 'Shadow Ball', 'Thunderbolt'], 'Sitrus Berry')],
		foeHp: [100, 100], expect: {move: 'flashcannon', target: 1},
	},
	{
		name: 'steel 2x on Psychic/Fairy over neutral dark',
		attacker: set('Kingambit', 'Defiant', ['Kowtow Cleave', 'Iron Head', 'Protect', 'Low Kick'], 'Leftovers', PHYS),
		foes: [set('Gardevoir', 'Synchronize', ['Protect', 'Moonblast', 'Psychic', 'Dazzling Gleam'], 'Leftovers'),
			set('Milotic', 'Competitive', ['Protect', 'Scald', 'Recover', 'Ice Beam'], 'Sitrus Berry')],
		foeHp: [100, 100], expect: {move: 'ironhead', target: 1},
	},
	{
		name: 'water 4x into Fire/Ground',
		attacker: set('Milotic', 'Competitive', ['Scald', 'Ice Beam', 'Protect', 'Recover'], 'Leftovers', SPEC),
		foes: [set('Camerupt', 'Solid Rock', ['Protect', 'Heat Wave', 'Earth Power', 'Will-O-Wisp'], 'Leftovers'),
			set('Kingambit', 'Defiant', ['Protect', 'Kowtow Cleave', 'Iron Head', 'Low Kick'], 'Sitrus Berry')],
		foeHp: [100, 100], expect: {move: 'scald', target: 1},
	},
	{
		name: 'ghost into Ghost/Poison over the Normal immunity',
		attacker: set('Gholdengo', 'Good as Gold', ['Shadow Ball', 'Thunderbolt', 'Protect', 'Nasty Plot'], 'Leftovers', SPEC),
		foes: [set('Gengar', 'Cursed Body', ['Protect', 'Shadow Ball', 'Sludge Bomb', 'Thunderbolt'], 'Leftovers'),
			set('Farigiraf', 'Armor Tail', ['Protect', 'Psychic', 'Hyper Voice', 'Trick Room'], 'Sitrus Berry')],
		foeHp: [100, 100], expect: {move: 'shadowball', target: 1},
	},
	{
		name: 'fire into Grass',
		attacker: set('Charizard', 'Blaze', ['Flamethrower', 'Air Slash', 'Protect', 'Roost'], 'Leftovers', SPEC),
		foes: [set('Rillaboom', 'Overgrow', ['Protect', 'Wood Hammer', 'Fake Out', 'High Horsepower'], 'Leftovers'),
			set('Farigiraf', 'Armor Tail', ['Protect', 'Psychic', 'Hyper Voice', 'Trick Room'], 'Sitrus Berry')],
		foeHp: [100, 100], expect: {move: 'flamethrower', target: 1},
	},
	{
		name: 'psychic into Fighting/Poison',
		attacker: set('Armarouge', 'Flash Fire', ['Psychic', 'Energy Ball', 'Protect', 'Will-O-Wisp'], 'Leftovers', SPEC),
		foes: [set('Sneasler', 'Unburden', ['Protect', 'Close Combat', 'Dire Claw', 'Fake Out'], 'Leftovers'),
			set('Kingambit', 'Defiant', ['Protect', 'Kowtow Cleave', 'Iron Head', 'Low Kick'], 'Sitrus Berry')],
		foeHp: [100, 100], expect: {move: 'psychic', target: 1},
	},
	{
		name: 'ice 4x into Dragon/Ground from a physical attacker',
		attacker: set('Tyranitar', 'Unnerve', ['Ice Punch', 'Crunch', 'Protect', 'Rock Slide'], 'Leftovers', PHYS),
		foes: [set('Garchomp', 'Rough Skin', ['Protect', 'Dragon Claw', 'Earthquake', 'Rock Slide'], 'Leftovers'),
			set('Kingambit', 'Defiant', ['Protect', 'Kowtow Cleave', 'Iron Head', 'Low Kick'], 'Sitrus Berry')],
		foeHp: [100, 100], expect: {move: 'icepunch', target: 1},
	},
];

module.exports = {POSITIONS, SUPPORT, P1_BENCH, P2_BENCH, FOE_SPREAD, PHYS, SPEC, set};
