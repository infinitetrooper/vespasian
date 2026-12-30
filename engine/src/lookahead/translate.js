'use strict';
// Look-ahead's own Showdown battle (build.js) as the text the Rust engine starts from (battles/core/src/look/world.rs).
//
//   worldText(battle) -> JSON text      a battle that stands at a turn's choices, made by buildWorld. World.rs refuses what it has
//                                       no rule for, by its name
//   teamsOf(battle) -> [p1's, p2's]     both teams, packed

const {Teams} = require('pokemon-showdown/dist/sim/teams');

const STATS5 = ['atk', 'def', 'spa', 'spd', 'spe'];
const BOOSTS = [...STATS5, 'accuracy', 'evasion'];
const who = p => (p ? [p.side.n, p.side.team.indexOf(p.set)] : null);
const result = r => (r === undefined ? 0 : r === null ? 1 : r ? 3 : 2);

/** Of each volatile what its rule in build.js gives it, under one name: how long, the one number it has besides, a move, and who. */
function volatile(id, st) {
	const v = {id, turns: st.duration || 0};
	const n = {confusion: st.time, substitute: st.hp, lockedmove: st.trueDuration, partiallytrapped: st.boundDivisor, metronome: st.numConsecutive, stall: st.counter}[id];
	if (n !== undefined) v.n = n;
	const move = {partiallytrapped: st.sourceEffect && st.sourceEffect.id, metronome: st.lastMove}[id] || st.move;
	if (move) v.m = move;
	if (st.source) v.by = who(st.source);
	if (st.sourceSlot) v.slot = st.sourceSlot;
	if (st.targetLoc) v.aim = st.targetLoc;
	return v;
}

function mon(p) {
	const status = p.statusState, ability = p.abilityState;
	const last = p.lastMoveUsed;
	return {
		k: p.side.team.indexOf(p.set),
		species: p.species.id, base_species: p.baseSpecies.id, types: p.types, added_type: p.addedType || '',
		hp: p.hp, maxhp: p.maxhp, stats: STATS5.map(s => p.storedStats[s]), speed: p.speed,
		status: p.status, status_n: (p.status === 'tox' ? status.stage : status.time) || 0, status_by: who(status.source),
		boosts: BOOSTS.map(s => p.boosts[s]),
		item: p.item, last_item: p.lastItem || '', ability: p.ability, base_ability: p.baseAbility,
		pp: p.moveSlots.map(m => [m.pp, !!m.used]),
		vols: Object.entries(p.volatiles).map(([id, st]) => volatile(id, st)),
		active_turns: p.activeTurns, active_move_actions: p.activeMoveActions,
		last_move: last ? [last.id, last.type] : null, last_aim: p.lastMoveTargetLoc || 0, last_turn: result(p.moveLastTurnResult),
		times_attacked: p.timesAttacked, newly_switched: p.newlySwitched, raised: !!p.statsRaisedThisTurn, lowered: !!p.statsLoweredThisTurn,
		ate_berry: !!p.ateBerry, known_type: p.knownType, can_mega: p.canMegaEvo || null,
		hits: p.attackedBy.map(a => ({by: who(a.source), slot: a.slot, damage: typeof a.damageValue === 'number' ? a.damageValue : null})),
		ability_order: ability.effectOrder || 0, item_order: p.itemState.effectOrder || 0,
		protean: !!(ability.protean || ability.libero), fallen: ability.fallen || 0, counter: ability.counter || 0,
		berry_weaken: !!ability.berryWeaken, unnerved: !!ability.unnerved, seek: !!ability.seek, gluttony: !!ability.gluttony,
		syrup: !!p.syrupTriggered, hero: !!p.heroMessageDisplayed, bond: !!p.bondTriggered,
	};
}

const teamsOf = battle => battle.sides.map(s => Teams.pack(s.team));

function worldText(battle) {
	const {field} = battle;
	return JSON.stringify({
		teams: teamsOf(battle),
		turn: battle.turn,
		last_move: battle.lastMove ? battle.lastMove.id : null,
		sides: battle.sides.map(s => ({
			mons: s.pokemon.map(mon),
			conditions: Object.entries(s.sideConditions).map(([id, st]) => [id, st.layers || st.duration || 1]),
			fainted: s.totalFainted, fainted_last_turn: !!s.faintedLastTurn,
			mega_used: s.pokemon.some(p => p.canMegaEvo === false),
		})),
		weather: field.weather ? [field.weather, field.weatherState.duration || 0, who(field.weatherState.source)] : null,
		terrain: field.terrain ? [field.terrain, field.terrainState.duration || 0] : null,
		rooms: Object.entries(field.pseudoWeather).map(([id, st]) => [id, st.duration || 0, who(st.source)]),
	});
}

module.exports = {worldText, teamsOf};
