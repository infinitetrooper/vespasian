'use strict';
// Test helper: turns a fixture position (fixtures/maxdamage_positions.js) into a real Showdown battle
// at turn 1, with the opponent's HP set before team preview so the switch-in lines show it.

const {RawBattle} = require('./showdown');
const {SUPPORT, P1_BENCH, P2_BENCH} = require('../fixtures/maxdamage_positions');

function fullSet(s) {
	return {
		name: '', species: s.species, item: s.item || '', ability: s.ability, moves: s.moves.slice(),
		nature: s.nature || 'Serious', gender: '', evs: {...s.evs},
		ivs: {hp: 31, atk: 31, def: 31, spa: 31, spd: 31, spe: 31}, level: 50,
	};
}

function fill(actives, bench) {
	const species = new Set(actives.map(s => s.species));
	const items = new Set(actives.map(s => s.item));
	const team = actives.slice();
	for (const b of bench) {
		if (team.length === 6) break;
		if (species.has(b.species) || items.has(b.item)) continue;
		team.push(b);
		species.add(b.species);
		items.add(b.item);
	}
	if (team.length !== 6) throw new Error('cannot fill a 6-member fixture team');
	return team.map(fullSet);
}

/**
 * @param {object} pos a fixture position
 * @param {number} seed battle seed
 * @param {{p1Slot2?: object}} [opts]
 * @returns {RawBattle} at the turn-1 move request
 */
function buildPosition(pos, seed = 1, opts = {}) {
	const p1 = fill([pos.attacker, opts.p1Slot2 || SUPPORT], P1_BENCH);
	const p2 = fill(pos.foes, P2_BENCH);
	const b = new RawBattle({p1, p2, seed});
	(pos.foeHp || [100, 100]).forEach((pct, i) => {
		const p = b.battle.p2.pokemon[i];
		p.hp = Math.max(1, Math.floor(p.maxhp * pct / 100));
	});
	(pos.ownHp || [100, 100]).forEach((pct, i) => {
		const p = b.battle.p1.pokemon[i];
		p.hp = Math.max(1, Math.floor(p.maxhp * pct / 100));
	});
	b.turn('team 1234', 'team 1234');
	return b;
}

module.exports = {buildPosition, fullSet, fill};
