'use strict';
// Fixture self-check for check 1.6b: every hand-built position still has its known answer under
// Smogon's calculator (the Phase 1 bot's calculator, B7 amended), with a >= 15% margin over the
// runner-up whether or not the score is capped at 100% of the target's remaining HP. This test reads
// only the fixture, Showdown and the calculator, so it passes before any product code exists; it
// guards against a fixture edit that quietly makes a position ambiguous.

const test = require('node:test');
const assert = require('node:assert/strict');
const calc = require('@smogon/calc');
const {calculateChampions} = require('@smogon/calc/dist/mechanics/champions');
const {POSITIONS} = require('./fixtures/maxdamage_positions');
const {buildPosition} = require('./helpers/positions');

const GEN0 = calc.Generations.get(0); // gen 0 = Champions in @smogon/calc 0.12.0

function calcMon(p) {
	return new calc.Pokemon(GEN0, p.species.name, {
		level: 50, ability: p.getAbility().name, item: p.getItem().name || undefined,
		nature: p.set.nature, evs: {...p.set.evs}, boosts: {...p.boosts}, curHP: p.hp,
	});
}

function avgDamage(att, def, moveName, spread) {
	const opts = {ability: att.getAbility().name, item: att.getItem().name, species: att.species.name};
	if (!spread) opts.overrides = {target: 'normal'};
	const move = new calc.Move(GEN0, moveName, opts);
	const res = calculateChampions(GEN0, calcMon(att), calcMon(def), move, new calc.Field({gameType: 'Doubles'}));
	const d = typeof res.damage === 'number' ? [res.damage] : res.damage;
	return d.reduce((a, b) => a + b, 0) / d.length;
}

for (const [k, pos] of POSITIONS.entries()) {
	test(`fixture position ${k + 1} keeps its answer under Smogon's calculator: ${pos.name}`, () => {
		const b = buildPosition(pos, 100 + k);
		const att = b.battle.p1.active[0], ally = b.battle.p1.active[1], foes = b.battle.p2.active;
		const scores = [];
		for (const ms of att.moveSlots) {
			const mv = b.battle.dex.moves.get(ms.id);
			if (mv.category === 'Status') continue;
			const acc = mv.accuracy === true ? 1 : mv.accuracy / 100;
			if (mv.target === 'allAdjacentFoes' || mv.target === 'allAdjacent') {
				let u = 0, c = 0;
				for (const f of foes) { const d = avgDamage(att, f, mv.name, true); u += d / f.hp; c += Math.min(1, d / f.hp); }
				if (mv.target === 'allAdjacent') {
					const d = avgDamage(att, ally, mv.name, true); u -= d / ally.hp; c -= Math.min(1, d / ally.hp);
				}
				scores.push({move: ms.id, target: null, u: u * acc, c: c * acc});
			} else {
				foes.forEach((f, i) => {
					const d = avgDamage(att, f, mv.name, false);
					scores.push({move: ms.id, target: i + 1, u: d / f.hp * acc, c: Math.min(1, d / f.hp) * acc});
				});
			}
		}
		for (const key of ['u', 'c']) {
			const s = scores.slice().sort((a, b) => b[key] - a[key]);
			assert.deepEqual([s[0].move, s[0].target], [pos.expect.move, pos.expect.target], `best (${key})`);
			const margin = (s[0][key] - s[1][key]) / s[0][key];
			assert.ok(margin >= 0.15, `margin (${key}) ${margin.toFixed(3)} < 0.15`);
		}
	});
}
