'use strict';
// A hit taken by a Substitute leaves no HP line for the Pokémon behind it. When a multi-hit move breaks a Substitute, the
// first HP line is a later hit's, and the lines before it (a critical hit) and the hit's number (Triple Axel's power rises)
// are another hit's, so nothing is observed. Written before the fix. Found by 4.20 on 2026-12-22 (run seed
// 916828096530957724, shard 10, game cn2918804479-36, turn 4): Population Bomb's first hit was critical and broke Pyroar's
// Substitute, the second took 28 HP and was read as a critical hit, and the true spread was ruled out.
// The same reading is in three places: the harness (harness/calc_narrow.js), the training path (calc/ingame.js) and the
// Showdown bot (bot/protocol_narrowing.js).

const test = require('node:test');
const assert = require('node:assert/strict');
const {buildSituation, slotMon} = require('../src/calc/gen/situation');
const {viewLines} = require('../src/view');
const odds = require('../src/calc/odds');
const harness = require('../src/harness/calc_narrow');
const ingame = require('../src/calc/ingame');
const bot = require('../src/bot/protocol_narrowing');
const calc = require('../src/calc/binding').load({mode: 'verify'});

const set = (species, moves, o = {}) => ({name: '', species, item: o.item || '', ability: o.ability || 'Run Away', moves,
	nature: o.nature || 'Serious', gender: '', evs: {hp: 0, atk: 0, def: 0, spa: 0, spd: 0, spe: 0, ...(o.evs || {})},
	ivs: {hp: 31, atk: 31, def: 31, spa: 31, spd: 31, spe: 31}, level: 50});
const FILL = [set('Pikachu', ['Protect']), set('Raichu', ['Protect'])];
const PYROAR = set('Pyroar', ['Protect'], {nature: 'Timid', evs: {hp: 2, spa: 32, spe: 32}}); // 163 HP, as in the game found
const MAUSHOLD = set('Maushold', ['Population Bomb'], {ability: 'Technician', nature: 'Impish', evs: {hp: 32, atk: 32, def: 2}});
const situation = () => buildSituation({seed: 1, p1: [MAUSHOLD, set('Gengar', ['Protect']), ...FILL],
	p2: [set('Indeedee-F', ['Protect']), PYROAR, ...FILL], steps: []});

/** What each reader observes for each viewer from one action of p1a's `move`: {harness: {p1: [...], p2: [...]}, ingame, bot}. */
function read(move, log) {
	const {game, battle} = situation();
	const inputs = {p1: game.factInput('p1'), p2: game.factInput('p2')};
	const slots = ['p1a', 'p1b', 'p2a', 'p2b'];
	const out = {skipped: {}};
	for (const [name, C, parse] of [['harness', harness.Watcher, harness.parseAction], ['ingame', ingame.InGameNarrowing, ingame.parseAction]]) {
		out[name] = {};
		for (const v of ['p1', 'p2']) {
			const seen = out[name][v] = [];
			const w = Object.assign(Object.create(C.prototype), {battle, t: {hitSkipped: out.skipped},
				_hitObservation: (viewer, pend, slot, o) => seen.push({slot, ...o})});
			w._hits(v, {aSlot: 'p1a', move, inputs, hp: new Map(slots.map(s => [s, slotMon(battle, s).hp]))}, parse(viewLines(log, v)));
		}
	}
	out.bot = {};
	for (const v of ['p1', 'p2']) {
		const seen = out.bot[v] = [];
		const w = Object.assign(Object.create(bot.ProtocolNarrowing.prototype), {viewer: v, fp: {odds}, _guard: fn => fn(),
			_hitObservation: (pend, slot, o) => seen.push({slot, ...o})});
		w._hits({slot: 'p1a', move, input: inputs[v], active: slots}, bot.parseAction(viewLines(log, v)), true);
	}
	return out;
}

const hp = (exact, shown, slot = 'p2b: Pyroar') => ['|split|p2', `|-damage|${slot}|${exact}`, `|-damage|${slot}|${shown}`];
const READERS = ['harness', 'ingame', 'bot'];
function all(r, want) {
	assert.deepEqual(Object.fromEntries(READERS.map(n => [n, r[n]])), Object.fromEntries(READERS.map(n => [n, want])));
}
const NOTHING = {p1: [], p2: []};
const seenAs = (after, loss, crit) => ({p1: [{slot: 'p2b', kind: 'shown', before: [100, ''], after, crit}], p2: [{slot: 'p2b', kind: 'exact', loss, crit}]});

test('the game found: the first hit, critical, breaks the Substitute; the second hit\'s HP line is not observed', () => {
	const r = read('populationbomb', ['|move|p1a: Maushold|Population Bomb|p2b: Pyroar', '|-crit|p2b: Pyroar', '|-end|p2b: Pyroar|Substitute',
		...hp('135/163', '82/100'), ...hp('110/163', '67/100'), ...hp('82/163', '50/100g'), '|-hitcount|p2: Pyroar|4']);
	all(r, NOTHING);
	assert.deepEqual(Object.values(r.skipped), [2], 'the harness counts them, one for each viewer');
});

test('a move whose power rises with each hit (Triple Axel), with no critical hit: not observed either', () => {
	all(read('tripleaxel', ['|move|p1a: Maushold|Triple Axel|p2b: Pyroar', '|-end|p2b: Pyroar|Substitute', ...hp('120/163', '74/100')]), NOTHING);
	all(read('tripleaxel', ['|move|p1a: Maushold|Triple Axel|p2b: Pyroar', '|-activate|p2b: Pyroar|move: Substitute|[damage]',
		'|-end|p2b: Pyroar|Substitute', ...hp('100/163', '62/100')]), NOTHING);
});

test('controls: no Substitute, and a later hit\'s critical hit, are read as before', () => {
	const move = '|move|p1a: Maushold|Population Bomb|p2b: Pyroar';
	const plain = read('populationbomb', [move, '|-crit|p2b: Pyroar', ...hp('123/163', '75/100'), ...hp('95/163', '58/100')]);
	all(plain, seenAs([75, ''], 40, true));
	all(read('populationbomb', [move, ...hp('135/163', '82/100'), '|-crit|p2b: Pyroar', ...hp('95/163', '58/100')]), seenAs([82, ''], 28, false));
	all(read('bodyslam', ['|move|p1a: Maushold|Body Slam|p2b: Pyroar', ...hp('135/163', '82/100')]), seenAs([82, ''], 28, false));
	assert.deepEqual(plain.skipped, {});
	// a Substitute of the other target, in a spread move, says nothing about this one; the hit it took has no HP line
	all(read('hypervoice', ['|move|p1a: Maushold|Hyper Voice|p2a: Indeedee|[spread] p2a,p2b', '|-activate|p2a: Indeedee|move: Substitute|[damage]',
		...hp('135/163', '82/100')]), seenAs([82, ''], 28, false));
});

/** One real turn with the harness's watcher and the training path's narrowing on it. */
function real({attacker, target, steps, choice, seed}) {
	const table = odds.loadTable();
	odds.attach(calc, table);
	const {game, battle} = buildSituation({seed, p1: [attacker, set('Gengar', ['Protect']), ...FILL], p2: [target, set('Clefable', ['Protect']), ...FILL], steps});
	const ing = new ingame.InGameNarrowing(game, {calc, table});
	let ingHits = 0;
	const observe = ing._hitObservation.bind(ing);
	ing._hitObservation = (...a) => { ingHits++; return observe(...a); };
	const tally = new harness.Tally();
	const w = new harness.Watcher(game, {calc, table, checks: false, refCheck: false, tally, record: null});
	const from = battle.log.length;
	for (const [side, c] of [['p1', choice], ['p2', 'move 1, move 1']]) {
		const r = game.choose(side, c);
		assert.ok(r.ok, r.message);
	}
	const hits = w.events.filter(e => e.type === 'hit');
	return {tally, hits, ing, ingHits, log: viewLines(battle.log.slice(from), 'p2')};
}

test('real battles: a multi-hit move through a Substitute is not observed; without one it is, and the truth stays', () => {
	const target = set('Pyroar', ['Sleep Talk'], {nature: 'Timid', evs: {hp: 32, spa: 2, spe: 32}});
	for (const [species, move] of [['Weavile', 'Triple Axel'], ['Maushold', 'Population Bomb']]) {
		const seen = {sub: 0, plain: 0};
		for (let seed = 1; seed <= 12; seed++) {
			const attacker = set(species, [move], {nature: 'Jolly', evs: {hp: 2, atk: 32, spe: 32}});
			for (const sub of [true, false]) {
				const r = real({attacker, target, seed, choice: 'move 1 1, move 1',
					steps: sub ? [{op: 'volatile', slot: 'p2a', id: 'substitute', state: {hp: 1}}] : []});
				assert.equal(r.tally.truthRuledOut + r.tally.errors + r.ing.errors, 0, `${move}, seed ${seed}`);
				if (!r.log.some(l => l.startsWith('|-damage|p2a: '))) continue; // missed, or only the Substitute was hit
				seen[sub ? 'sub' : 'plain']++;
				assert.equal(r.hits.length > 0, !sub, `${move}, seed ${seed}, Substitute ${sub}: ${r.log.join('\n')}`);
				assert.equal(r.ingHits, r.hits.length, `${move}, seed ${seed}: the training path`);
			}
		}
		assert.ok(seen.sub >= 3 && seen.plain >= 3, `${move}: ${JSON.stringify(seen)}`);
	}
});

test('Disguise is not the same case: the hit it takes has an HP line of its own (nothing lost), read as that hit\'s', () => {
	const mimikyu = set('Mimikyu', ['Sleep Talk'], {ability: 'Disguise', evs: {hp: 32, def: 32, spe: 2}});
	for (const [species, move] of [['Weavile', 'Triple Axel'], ['Garchomp', 'Rock Blast']]) {
		let seen = 0;
		for (let seed = 1; seed <= 6; seed++) {
			const r = real({attacker: set(species, [move], {nature: 'Jolly', evs: {hp: 2, atk: 32, spe: 32}}), target: mimikyu, seed, choice: 'move 1 1, move 1', steps: []});
			assert.equal(r.tally.truthRuledOut + r.tally.errors + r.ing.errors, 0, `${move}, seed ${seed}`);
			const at = r.log.findIndex(l => l.startsWith('|-activate|p2a: Mimikyu|ability: Disguise'));
			if (at < 0) continue; // missed
			seen++;
			const full = slotHp(r.log[at + 1]);
			assert.equal(full[0], full[1], `the line after Disguise: ${r.log[at + 1]}`);
		}
		assert.ok(seen >= 3, `${move}: ${seen}`);
	}
});

function slotHp(line) {
	const m = /^\|-damage\|p2a: Mimikyu\|(\d+)\/(\d+)/.exec(line);
	assert.ok(m, `no HP line after Disguise: ${line}`);
	return [m[1], m[2]];
}
