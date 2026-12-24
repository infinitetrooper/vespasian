'use strict';
// V2, package W8: training's in-game narrowing (engine/src/calc/ingame.js) makes no observation of a transformed Pokemon.
// Such a Pokemon has the stats of the one it copied, so its Speed and damage say nothing about its own spread, and the
// observations ruled true spreads out. The closed path follows the same rule (engine/src/bot/protocol_narrowing.js).

const test = require('node:test');
const assert = require('node:assert/strict');
const {Game} = require('../src/game');
const {Rng} = require('../src/rng');
const odds = require('../src/calc/odds');
const {InGameNarrowing} = require('../src/calc/ingame');
const {Watcher, Tally, TRANSFORMED} = require('../src/harness/calc_narrow');
const P = require('../src/harness/closed_play');

const kit = P.setup(), table = kit.table;
const spreadOf = set => `${set.nature}:${['hp', 'atk', 'def', 'spa', 'spd', 'spe'].map(s => set.evs[s] || 0).join('/')}`;
const copies = set => set.ability === 'Imposter' || set.moves.some(m => /^transform$/i.test(m));

/** Random games of pack teams with a Pokemon that transforms: every observation, and whether it ruled the truth out. */
function watched(count, seed) {
	const teams = P.packTeams(), withCopies = teams.filter(t => t.some(copies)), rng = new Rng(seed);
	const out = {observations: 0, transformed: 0, ruledOut: [], turnsTransformed: 0};
	for (let g = 0; g < count; g++) {
		const pick = list => list[rng.int(list.length)];
		const game = new Game({gameId: `t${g}`, seed: rng.u32(), teams: {p1: pick(withCopies), p2: pick(teams)}});
		const ing = new InGameNarrowing(game, {calc: kit.calc, table});
		for (const v of ['p1', 'p2']) {
			const foe = v === 'p1' ? 'p2' : 'p1', n = ing.narrow[v];
			for (const name of ['observeHit', 'observeOrder']) {
				const real = n[name].bind(n);
				n[name] = o => {
					const slots = o.request ? [o.request.attacker, o.request.target] : [o.order.hiddenSlot, o.order.mySlot];
					const k = o.request ? odds.findHidden(o.input, o.request).hidden.index : o.hiddenIndex;
					const set = game.battle[foe].team[k];
					const s = n.sets.get(k), bucket = table.rows[s.row].findIndex(b => b.members.includes(spreadOf(set)));
					const before = s.remaining.includes(bucket);
					const r = real(o);
					out.observations++;
					if (slots.some(x => odds.slotMonOf(o.input, x).transformed)) out.transformed++;
					const disguise = game.battle[foe].pokemon.some(p => !p.fainted && p.baseAbility === 'illusion');
					if (before && !disguise && !n.sets.get(k).remaining.includes(bucket)) out.ruledOut.push(`t${g} turn ${game.battle.turn} ${set.species} ${name}`);
					return r;
				};
			}
		}
		while (!game.ended) {
			const side = game.waiting()[0], list = game.legal(side).actions;
			if (game.battle.getAllActive().some(p => p.transformed)) out.turnsTransformed++;
			game.choose(side, list[rng.int(list.length)].choice);
		}
		assert.equal(ing.errors, 0, ing.lastError);
	}
	return out;
}

test('no observation of a transformed Pokemon, and none that rules the true spread out', () => {
	const r = watched(150, 8701);
	assert.ok(r.turnsTransformed > 200 && r.observations > 3000, JSON.stringify(r));
	assert.deepEqual(r.ruledOut, []);
	assert.equal(r.transformed, 0);
});

test("the narrowing harness (Phase 3's check 3.11) follows the same rule: the same buckets, no true spread ruled out", () => {
	const teams = P.packTeams(), withCopies = teams.filter(t => t.some(copies)), rng = new Rng(8703);
	const pick = list => list[rng.int(list.length)];
	const t = new Tally();
	let compared = 0;
	for (let g = 0; g < 60; g++) {
		const game = new Game({gameId: `w${g}`, seed: rng.u32(), teams: {p1: pick(withCopies), p2: pick(teams)}});
		const w = new Watcher(game, {calc: kit.calc, table, checks: false, refCheck: false, tally: t});
		const ing = new InGameNarrowing(game, {calc: kit.calc, table});
		while (!game.ended) {
			const side = game.waiting()[0], list = game.legal(side).actions;
			game.choose(side, list[rng.int(list.length)].choice);
			for (const v of ['p1', 'p2']) for (const k of ing.narrow[v].sets.keys()) {
				assert.deepEqual(w.narrow[v].remaining(k), ing.narrow[v].remaining(k), `game ${g} turn ${game.battle.turn} ${v} ${k}`);
				compared++;
			}
		}
	}
	assert.equal(t.errors, 0, JSON.stringify(t.errorExamples));
	assert.equal(t.truthRuledOut, 0, JSON.stringify(t.examples.truthRuledOut));
	assert.ok(compared > 2000 && t.truthChecked > 1000, `${compared} ${t.truthChecked}`);
	assert.ok(t.hitSkipped[TRANSFORMED] > 50 && t.orderSkippedCopied > 20, JSON.stringify([t.hitSkipped, t.orderSkippedCopied]));
});
