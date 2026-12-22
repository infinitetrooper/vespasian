'use strict';
// TEST MACHINERY (not the fact path; engine/src/calc/index.js never loads it). Builds a real Showdown battle in a
// known state from a plain "setup", through the engine's own Game (engine/src/game.js) and Showdown's own
// functions. One setup format is shared by the scenario suite (engine/src/calc/scenarios.js, files in
// calc/scenarios/) and the differential generator (engine/src/calc/gen/differential.js), so any generated
// situation can be kept as a named scenario exactly as it was generated.
//
//   setup = {seed, p1: [4 sets], p2: [4 sets], steps: [step, ...]}
//     The teams are full Showdown sets (species, item, ability, moves, nature, evs (Stat Points), ivs, level,
//     gender). Both players bring all four in order at team preview ('team 1234'), so p1a / p1b and p2a / p2b
//     are the first two of each team at the start of turn 1. Teams are not run through the validator: a
//     situation is a constructed state, and the battle itself never validates.
//   steps (each applied with Showdown's own function and checked afterwards; anything that did not take effect
//   exactly is refused with SetupError, never ignored):
//     {op: 'mega', slot}                       battle.actions.runMegaEvo (Showdown's own Mega Evolution)
//     {op: 'boosts', slot, boosts: {atk: 2}}   pokemon.setBoost
//     {op: 'hp', slot, hp}                     pokemon.sethp
//     {op: 'status', slot, status}             pokemon.setStatus (immunities ignored, as a setup)
//     {op: 'faint', slot}                      pokemon.faint + battle.resolveFaints (stays in its slot)
//     {op: 'ability', slot, ability}           pokemon.setAbility
//     {op: 'item', slot, item}                 pokemon.setItem ('' takes it away: pokemon.takeItem)
//     {op: 'useItem', slot}                    pokemon.useItem (the item is used up: Showdown's own effects run)
//     {op: 'addType', slot, type}              pokemon.addType (Forest's Curse / Trick-or-Treat's change)
//     {op: 'types', slot, types: [..]}         pokemon.setType
//     {op: 'volatile', slot, id}               pokemon.addVolatile
//       (state?: {key: value} written into the volatile's effect state after it is added, e.g. the Metronome
//       item's {lastMove, numConsecutive}; added in U6)
//       (move, target?: given by that move at that slot, as Showdown gives a charging move's 'twoturnmove', which adds
//       the move's own volatile: a move charged last turn; added 2026-12-22)
//     {op: 'moveResult', slot, value}          pokemon.moveLastTurnResult (added in U6)
//     {op: 'weather', id}                      field.setWeather
//     {op: 'terrain', id}                      field.setTerrain
//     {op: 'pseudo', id}                       field.addPseudoWeather
//     {op: 'side', side: 'p1', id}             side.addSideCondition
//
// buildSituation(setup) -> {game, battle}
// slotMon(battle, slot) -> the Pokémon in an active slot ('p1a'...)

const {Game} = require('../../game');

class SetupError extends Error {
	constructor(message) {
		super(`situation setup: ${message}`);
		this.name = 'SetupError';
	}
}

const toID = s => String(s || '').toLowerCase().replace(/[^a-z0-9]+/g, '');

function slotMon(battle, slot) {
	const m = /^p([12])([ab])$/.exec(String(slot || ''));
	if (!m) throw new SetupError(`bad slot ${JSON.stringify(slot)}`);
	const p = battle.sides[Number(m[1]) - 1].active[m[2].charCodeAt(0) - 97];
	if (!p) throw new SetupError(`slot ${slot} is empty`);
	return p;
}

function same(a, b) {
	return JSON.stringify(a) === JSON.stringify(b);
}

function mustExist(battle, table, id, what) {
	const x = battle.dex[table].get(id);
	if (!x || !x.exists) throw new SetupError(`unknown ${what} ${JSON.stringify(id)}`);
}

function applyStep(battle, step) {
	const p = step.slot ? slotMon(battle, step.slot) : null;
	if (step.op === 'item' && step.item) mustExist(battle, 'items', step.item, 'item');
	if (step.op === 'ability') mustExist(battle, 'abilities', step.ability, 'ability');
	if (['volatile', 'weather', 'terrain', 'pseudo', 'side', 'status'].includes(step.op)) {
		mustExist(battle, 'conditions', step.op === 'status' ? step.status : step.id, step.op);
	}
	switch (step.op) {
	case 'mega': {
		if (!p.canMegaEvo) throw new SetupError(`${step.slot} cannot Mega Evolve`);
		const before = p.species.id;
		if (!battle.actions.runMegaEvo(p) || p.species.id === before) throw new SetupError(`${step.slot} did not Mega Evolve`);
		return;
	}
	case 'boosts': {
		const b = {...step.boosts};
		p.setBoost(b);
		for (const [k, v] of Object.entries(b)) if (p.boosts[k] !== v) throw new SetupError(`${step.slot} ${k} is ${p.boosts[k]}, not ${v}`);
		return;
	}
	case 'hp': {
		p.sethp(step.hp);
		if (p.hp !== step.hp) throw new SetupError(`${step.slot} HP is ${p.hp}, not ${step.hp}`);
		return;
	}
	case 'status': {
		p.setStatus(step.status, null, null, true);
		if (p.status !== toID(step.status)) throw new SetupError(`${step.slot} status is '${p.status}', not '${step.status}'`);
		return;
	}
	case 'faint': {
		p.faint();
		battle.resolveFaints();
		if (!p.fainted) throw new SetupError(`${step.slot} did not faint`);
		return;
	}
	case 'ability': {
		p.setAbility(step.ability, null, null, true);
		if (p.ability !== toID(step.ability)) throw new SetupError(`${step.slot} ability is ${p.ability}, not ${step.ability}`);
		return;
	}
	case 'item': {
		if (!step.item) p.takeItem();
		else p.setItem(step.item);
		if (p.item !== toID(step.item)) throw new SetupError(`${step.slot} item is '${p.item}', not '${step.item}'`);
		return;
	}
	case 'useItem': {
		if (!p.item || !p.useItem() || p.item) throw new SetupError(`${step.slot} could not use up its item`);
		return;
	}
	case 'addType': {
		if (!p.addType(step.type) || p.addedType !== step.type) throw new SetupError(`${step.slot} added type is '${p.addedType}'`);
		return;
	}
	case 'types': {
		if (!p.setType(step.types, true) || !same(p.types, step.types)) throw new SetupError(`${step.slot} types are ${p.types}`);
		return;
	}
	case 'volatile': {
		if (step.move) p.addVolatile(step.id, slotMon(battle, step.target), battle.dex.getActiveMove(step.move));
		else p.addVolatile(step.id);
		if (!p.volatiles[toID(step.id)]) throw new SetupError(`${step.slot} has no volatile ${step.id}`);
		if (step.state) Object.assign(p.volatiles[toID(step.id)], step.state);
		return;
	}
	case 'moveResult': {
		p.moveLastTurnResult = step.value;
		return;
	}
	case 'weather': {
		battle.field.setWeather(step.id, 'debug');
		if (battle.field.weather !== toID(step.id)) throw new SetupError(`weather is '${battle.field.weather}', not ${step.id}`);
		return;
	}
	case 'terrain': {
		battle.field.setTerrain(step.id, 'debug');
		if (battle.field.terrain !== toID(step.id)) throw new SetupError(`terrain is '${battle.field.terrain}', not ${step.id}`);
		return;
	}
	case 'pseudo': {
		battle.field.addPseudoWeather(step.id, 'debug');
		if (!battle.field.pseudoWeather[toID(step.id)]) throw new SetupError(`no pseudo-weather ${step.id}`);
		return;
	}
	case 'side': {
		const side = battle[step.side];
		if (!side) throw new SetupError(`bad side ${step.side}`);
		side.addSideCondition(step.id, 'debug');
		if (!side.sideConditions[toID(step.id)]) throw new SetupError(`${step.side} has no side condition ${step.id}`);
		return;
	}
	default:
		throw new SetupError(`unknown step ${JSON.stringify(step.op)}`);
	}
}

/** A real battle at the start of turn 1 with every step applied. */
function buildSituation(setup) {
	if (!setup || !Array.isArray(setup.p1) || !Array.isArray(setup.p2)) throw new SetupError('p1 and p2 teams are required');
	if (setup.p1.length !== 4 || setup.p2.length !== 4) throw new SetupError('each team has exactly 4 Pokemon');
	const game = new Game({gameId: 'situation', seed: setup.seed >>> 0, teams: {p1: setup.p1, p2: setup.p2}});
	for (const s of ['p1', 'p2']) {
		const r = game.choose(s, 'team 1234');
		if (!r.ok) throw new SetupError(`${s} team preview refused: ${r.message}`);
	}
	const battle = game.battle;
	if (battle.turn !== 1) throw new SetupError(`the battle is at turn ${battle.turn}, not 1`);
	for (const slot of ['p1a', 'p1b', 'p2a', 'p2b']) slotMon(battle, slot);
	for (const step of setup.steps || []) applyStep(battle, step);
	return {game, battle};
}

module.exports = {buildSituation, applyStep, slotMon, SetupError};
