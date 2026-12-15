'use strict';
// The observation builder for the thin encoder (Phase 2, checks 2.0f and the encoder's input).
//
// Contract (engine/src/obs.js):
//   const ob = new Observer(side); ob.update(viewLines)   // the player's new view lines (as game.viewLines)
//   ob.observe(request) -> obs (plain JSON):
//     {side, turn, own: [6 mon], opp: [6 mon], field: {weather, terrain, trickRoom, tailwind: {own, opp},
//      screens: {own: [...], opp: [...]}}, megaUsed: {own, opp}}
//     own mon (from the request): {species, types, baseStats, hp, maxhp, hpFrac, status, boosts, item,
//       ability, moves: [{id, type, category, basePower, accuracy, priority, target, pp, maxpp, disabled}],
//       stats, position (0 | 1 | null), fainted, megaStone, isMega, counters: {protectStreak, turnsOnField,
//       lastMove, locked}}
//     opp mon (from the open sheet and the view only): {species, types, baseStats, hpFrac, status, boosts,
//       item, ability, moves: [{id, type, category, basePower, accuracy, priority, target}], position,
//       fainted, seen: 'field' | 'brought' | 'unseen', megaStone, isMega, counters}
//     Nothing about the opponent's spread: no nature, Stat Points, IVs or exact stats [B2, C11].
//   obs.js reads only the request and the view (no battle object), and leaves the request unchanged.

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('fs');
const path = require('path');

function playUntil(n, seed = 11) {
	const {Game} = require('../src/game');
	const {TeamSource} = require('../src/teams');
	const {RandomBot} = require('../src/bots/random');
	const {decide} = require('../src/decide');
	const {Observer} = require('../src/obs');
	const src = new TeamSource({seed});
	const g = new Game({gameId: 'obs', seed, teams: {p1: src.next(), p2: src.next()}});
	const bots = {p1: new RandomBot({seed: 1}), p2: new RandomBot({seed: 2})};
	const ob = new Observer('p1');
	let from = 0;
	const out = [];
	while (!g.ended && out.length < n) {
		for (const side of g.waiting()) {
			if (side === 'p1') {
				const lines = g.viewLines('p1', from);
				from += lines.length;
				ob.update(lines);
				const request = g.request('p1');
				out.push({request, obs: ob.observe(request)});
			}
			decide(g, side, bots[side]);
		}
	}
	return out;
}

test('observations have 6 own and 6 opponent Pokémon, own ones exactly as the request shows them', () => {
	const rows = playUntil(12);
	assert.ok(rows.length >= 5);
	for (const {request, obs} of rows) {
		assert.equal(obs.side, 'p1');
		assert.equal(obs.own.length, 6);
		assert.equal(obs.opp.length, 6);
		const team = request.side.pokemon;
		for (let i = 0; i < 6; i++) {
			const m = obs.own[i];
			assert.ok(m.species && Array.isArray(m.types) && m.baseStats && m.moves.length >= 1);
			assert.ok(m.hpFrac >= 0 && m.hpFrac <= 1);
			// After team preview Showdown's request lists only the 4 brought Pokémon; the 2 left behind come
			// from the player's own open sheet, marked not brought (fixed in U4: the test first read team[4]).
			if (i < team.length) {
				assert.equal(m.moves.length, team[i].moves.length);
				assert.equal(m.brought, true);
			} else {
				assert.equal(m.brought, false);
				assert.equal(m.position, null);
			}
		}
		assert.equal(team.length, request.teamPreview ? 6 : 4);
		for (const m of obs.opp) {
			assert.ok(m.species);
			assert.ok(['field', 'brought', 'unseen'].includes(m.seen));
			assert.ok(m.hpFrac >= 0 && m.hpFrac <= 1);
			assert.ok(m.moves.length >= 1 && m.moves.length <= 4); // open team sheets show the moves
		}
		assert.ok(obs.field && obs.megaUsed);
	}
});

test('no detail of the opponent\'s spread is in the observation [B2, C11]', () => {
	for (const {obs} of playUntil(12, 21)) {
		const text = JSON.stringify(obs.opp);
		for (const k of ['"nature"', '"evs"', '"ivs"', '"stats"', '"maxhp"']) assert.ok(!text.includes(k), k);
	}
});

test('obs.js reads only the request and the view (2.0f): no battle object, request unchanged', () => {
	const src = fs.readFileSync(path.resolve(__dirname, '../src/obs.js'), 'utf8');
	assert.ok(!/\.battle\b|activeRequest|new Battle\b|sim\/battle/.test(src));
	const rows = playUntil(6, 31);
	const {Observer} = require('../src/obs');
	for (const {request} of rows.slice(0, 3)) {
		const frozen = JSON.parse(JSON.stringify(request));
		const deepFreeze = o => { Object.freeze(o); for (const v of Object.values(o)) if (v && typeof v === 'object') deepFreeze(v); return o; };
		deepFreeze(frozen);
		const a = new Observer('p1').observe(request);
		const b = new Observer('p1').observe(frozen);
		assert.deepEqual(a, b);
		assert.deepEqual(request, JSON.parse(JSON.stringify(frozen)));
	}
});

test('positions that differ only in the opponent\'s hidden spread give identical observations at preview', () => {
	const {Game} = require('../src/game');
	const {TeamSource} = require('../src/teams');
	const {Observer} = require('../src/obs');
	const src = new TeamSource({seed: 41});
	const p1 = src.next();
	const p2 = src.next();
	const p2b = JSON.parse(JSON.stringify(p2));
	for (const set of p2b) {
		set.nature = set.nature === 'Modest' ? 'Jolly' : 'Modest';
		set.evs = {hp: 32, atk: 0, def: 32, spa: 0, spd: 2, spe: 0};
	}
	const obsAt = team2 => {
		const g = new Game({gameId: 'h', seed: 5, teams: {p1, p2: team2}});
		const ob = new Observer('p1');
		ob.update(g.viewLines('p1', 0));
		return ob.observe(g.request('p1'));
	};
	assert.deepEqual(obsAt(p2), obsAt(p2b));
});

test('active positions and the field follow the battle', () => {
	const rows = playUntil(10, 51);
	const turn = rows.find(r => !r.request.teamPreview && r.request.active);
	assert.ok(turn, 'a turn decision was reached');
	const pos = turn.obs.own.map(m => m.position).filter(p => p !== null).sort();
	assert.deepEqual(pos, [0, 1]);
	assert.equal(turn.obs.opp.filter(m => m.seen === 'field' && m.position !== null).length, 2);
	assert.ok(turn.obs.turn >= 1);
});
