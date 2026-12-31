'use strict';
// Look-ahead at team preview: a fresh Showdown battle standing at both players' team preview, made from the root text's
// object and one draw of the opponent's spreads. It never sees the real battle.
//
//   previewWorld(root, rng, seed, table, {spreads = null} = {}) -> {battle, spreads}
//     root     the parsed root text of a team-preview decision (open sheets: both sheets are shown, the spreads are not)
//     rng      engine/src/rng.js Rng: draws one spread for each of the opponent's six, as world.js does for a turn
//     seed     a Showdown seed string: the world's only source of luck
//     spreads  TEST ONLY: the six spreads to take in place of the draws (the fidelity check gives the true ones)
//   The battle is made as a real game is (engine/src/game.js): Showdown's own constructor and setPlayer, so the requests,
//   the switch-ins after both choices and their abilities are Showdown's. `battle.log.length` right after building is
//   where the simulated lines begin: the lines before it are the ones the player was sent before this decision.

const {Teams} = require('pokemon-showdown/dist/sim/teams');
const {Battle} = require('pokemon-showdown/dist/sim/battle');
const {Dex} = require('pokemon-showdown/dist/sim/dex');
const {FORMAT_SPEC} = require('../config');
const {sampleSpread} = require('./world');

const DEX = Dex.mod('champions');
const NAMES = {p1: 'P1', p2: 'P2'}; // the real game's
const OPP = {p1: 'p2', p2: 'p1'};
const FULL_IVS = Object.freeze({hp: 31, atk: 31, def: 31, spa: 31, spd: 31, spe: 31});

function previewWorld(root, rng, seed, table, {spreads: given = null} = {}) {
	const me = root.side, opp = OPP[me];
	const theirs = root.input.sides[opp].mons;
	const spreads = given || theirs.map((m, k) => sampleSpread(m.sheetSpecies, root.remaining ? root.remaining[k] : null, rng, table));
	const sets = {
		[me]: Teams.unpack(root.team).map((set, k) => ({...set, gender: root.input.sides[me].mons[k].gender || 'N'})), // (a gender the team leaves open was drawn and shown)
		[opp]: theirs.map((m, k) => ({
			name: m.name, species: DEX.species.get(m.sheetSpecies).name, item: m.sheetItem, ability: m.sheetAbility, moves: m.moves.slice(),
			nature: spreads[k].nature, evs: {...spreads[k].evs}, ivs: {...FULL_IVS}, level: m.level, gender: m.gender || 'N',
		})),
	};
	const battle = new Battle({formatid: FORMAT_SPEC, seed, send: () => {}});
	for (const s of ['p1', 'p2']) battle.setPlayer(s, {name: NAMES[s], team: Teams.pack(sets[s])});
	if (battle.requestState !== 'teampreview') throw new Error(`look-ahead: a preview world stands at ${battle.requestState || 'nothing'}`);
	return {battle, spreads};
}

module.exports = {previewWorld};
