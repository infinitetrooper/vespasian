'use strict';
// Test helper (not product code) for Phase 3's fact-calculator tests: fixed, validator-checked teams and a
// few ways to put a real Showdown battle into a known state. Expected values in Phase 3 tests always come
// from running Showdown itself (never typed by hand); this file only builds the battles.

const {mon, RawBattle, Battle, validated, FORMAT} = require('./showdown');

// p1: no damage-changing item on the first two (Leftovers, Sitrus Berry); a Mega Stone holder (Charizard);
// a Focus Sash holder (Whimsicott). Item Clause: no item twice on one team.
const P1 = [
	mon('Garchomp', {item: 'Leftovers', ability: 'Rough Skin', moves: ['Dragon Claw', 'Earthquake', 'Protect', 'Rock Slide']}),
	mon('Rotom-Wash', {item: 'Sitrus Berry', ability: 'Levitate', moves: ['Thunderbolt', 'Hydro Pump', 'Protect', 'Volt Switch']}),
	mon('Kingambit', {item: 'Lum Berry', ability: 'Defiant', moves: ['Protect', 'Kowtow Cleave', 'Sucker Punch', 'Iron Head']}),
	mon('Charizard', {item: 'Charizardite Y', ability: 'Blaze', moves: ['Heat Wave', 'Protect', 'Flamethrower', 'Air Slash']}),
	mon('Farigiraf', {item: 'Mental Herb', ability: 'Armor Tail', moves: ['Protect', 'Psychic', 'Trick Room', 'Hyper Voice']}),
	mon('Whimsicott', {item: 'Focus Sash', ability: 'Infiltrator', moves: ['Protect', 'Tailwind', 'Moonblast', 'Helping Hand']}),
];
// p2: a Focus Sash holder (Milotic) and a Mega Stone holder (Gengar). No Illusion user: while one is on
// the opponent's sheet, every fact against the opponent's actives is 'not computed' [C12].
const P2 = [
	mon('Farigiraf', {item: 'Sitrus Berry', ability: 'Armor Tail', moves: ['Protect', 'Psychic', 'Trick Room', 'Hyper Voice']}),
	mon('Milotic', {item: 'Focus Sash', ability: 'Competitive', moves: ['Protect', 'Scald', 'Recover', 'Ice Beam']}),
	mon('Garchomp', {item: 'Life Orb', ability: 'Rough Skin', moves: ['Earthquake', 'Dragon Claw', 'Protect', 'Rock Slide']}),
	mon('Incineroar', {item: 'Shuca Berry', ability: 'Intimidate', moves: ['Fake Out', 'Flare Blitz', 'Parting Shot', 'Darkest Lariat']}),
	mon('Gengar', {item: 'Gengarite', ability: 'Cursed Body', moves: ['Protect', 'Shadow Ball', 'Sludge Bomb', 'Imprison']}),
	mon('Sylveon', {item: 'Leftovers', ability: 'Pixilate', moves: ['Protect', 'Hyper Voice', 'Moonblast', 'Quick Attack']}),
];
// p2 with an Illusion user leading: Zoroark-Hisui (disguised as the last Pokémon it brings) and Milotic.
const P2_ILLUSION = [
	mon('Zoroark-Hisui', {item: 'Choice Specs', ability: 'Illusion', moves: ['Shadow Ball', 'Hyper Voice', 'Focus Blast', 'Flamethrower']}),
	P2[1], P2[2], P2[3], P2[4], P2[0],
];

/** A deep copy of a team with every member's Stat Points / nature replaced (for hidden-spread pairs). */
function withSpread(team, {evs, nature}) {
	return team.map(s => ({...JSON.parse(JSON.stringify(s)), ...(evs ? {evs: {...evs}} : {}), ...(nature ? {nature} : {})}));
}

/**
 * A battle at the start of turn 1. Team preview is done: by default both sides bring their first four, in
 * order, so p1 leads Garchomp + Rotom-Wash and p2 leads Farigiraf + Milotic. bring / bring2 are p1's / p2's
 * preview choices.
 */
function turnOne({p1 = P1, p2 = P2, seed = 3, bring = 'team 1234', bring2 = 'team 1234'} = {}) {
	const b = new RawBattle({p1, p2, seed});
	b.turn(bring, bring2);
	return b;
}

/** A battle still at team preview (nothing chosen yet). */
function preview({p1 = P1, p2 = P2, seed = 3} = {}) {
	return new RawBattle({p1, p2, seed});
}

/** JSON of the whole battle (Showdown's own serializer, random-number state included). */
function snapshot(battle) {
	return JSON.stringify(battle.toJSON());
}

module.exports = {P1, P2, P2_ILLUSION, withSpread, turnOne, preview, snapshot, mon, RawBattle, Battle, validated, FORMAT};
