'use strict';
// Added after formal run 2 (runs/phase-3/formal-r2, stopped ~2 h in): one test per distinct cause of its 3.2
// mismatches and errors, each against the real game that showed it (calc_games.replayGame plays the formal batch's
// game again from its seed) and against a built situation of the same class (docs/verification/phase-3.md,
// "Formal run 2: causes of the 3.2 mismatches and errors").
//   1. Heal Block's volatile (from Psychic Noise) was not a handler-table row: the Heal Block move is not in the
//      Champions data, so the generator never saw the condition embedded in it (calc_gen.js givenConditionIds).
//   2. The speed reference read speeds outside the forced walk: two Unaware holders of equal Speed tie on the
//      ModifyBoost event and Showdown shuffles them (a random draw), which the reference counted as an error.
//   3. A hit between the viewer's own Pokémon under a possible opposing disguise was computed from the disguise.

const test = require('node:test');
const assert = require('node:assert/strict');
const {Dex} = require('pokemon-showdown');
const {replayGame} = require('../src/harness/calc_games');
const {Reference} = require('../src/reference/damage');
const {referenceSpeeds} = require('../src/reference/speed');
const {compareDamage} = require('../src/calc/compare');
const {buildSituation} = require('../src/calc/gen/situation');
const {set, teams} = require('../tools/calc_scenarios');
const gen = require('../tools/calc_gen');

const calc = () => require('../src/calc/binding').load({mode: 'verify'});

// ---------------------------------------------------------------------------------------------------------
// 1. Heal Block

test('cause 1 (real game): Recover after Psychic Noise, seed 2212249900 game cg8 turn 2, is "cannot" in both', () => {
	const c = calc();
	let seen = 0;
	replayGame(2212249900, 8, {onAction(battle, action, g) {
		if (action.choice !== 'move' || !action.move || action.move.id !== 'recover' || battle.turn !== 2) return;
		const p = action.pokemon;
		assert.ok(p.volatiles.healblock, 'the attacker is under Heal Block');
		const slot = p.side.id + 'ab'[p.position];
		for (const t of ['p2a', 'p2b']) {
			const ref = new Reference(battle).damage({attacker: slot, target: t, move: 'recover'});
			const out = c.damage(g.factInput(slot.slice(0, 2), {trueSpreads: true}), {attacker: slot, target: t, move: 'recover', hit: 1});
			assert.equal(ref.kind, 'cannot');
			const cmp = compareDamage(ref, out);
			assert.ok(cmp.counted && cmp.equal, JSON.stringify(cmp.diffs || cmp.reason));
			seen++;
		}
	}});
	assert.equal(seen, 2);
});

test('cause 1 (class): every condition an in-format entry gives has its handlers in the table, whoever owns it', () => {
	const rows = new Map(gen.handlerRows().map(r => [`${r.kind}:${r.id}`, r]));
	assert.deepEqual(rows.get('move:healblock') && rows.get('move:healblock').events, ['condition.onModifyMove']);
	const given = gen.givenConditionIds();
	assert.ok(given.has('healblock'), 'Psychic Noise gives Heal Block');
	const dex = Dex.mod('champions');
	const inData = x => x && x.exists && !x.isNonstandard;
	const events = new Set(gen.DAMAGE_SPEED_EVENTS);
	const relevant = raw => Object.keys(raw || {}).some(k => {
		const m = /^on(Ally|Foe|Source|Any)?([A-Z][A-Za-z]*)$/.exec(k);
		return m && events.has(m[2]);
	});
	// An independent, wider scan: every quoted id anywhere in an in-format entry's handler code. An embedded
	// condition with relevant handlers whose owner is not in the format must be a row, or named here only by code
	// that tests, copies or removes it (never adds it). Each such name is listed with where it is named.
	const NAMED_NOT_GIVEN = {
		grasspledge: 'Court Change swaps it if present', waterpledge: 'Court Change swaps it if present',
		luckychant: 'Court Change swaps it if present', skydrop: 'Gravity removes it if present',
		telekinesis: 'Gravity and Smack Down remove it if present', maxguard: 'Magnetic Flux tests it',
		gmaxchistrike: 'Psych Up and Costar copy it if present', laserfocus: 'Psych Up and Costar copy it if present',
		mefirst: 'Sucker Punch, Taunt and Assault Vest test the move id', snatch: 'tested as a sourceEffect id',
		powder: 'the powder immunity Rage Powder and Overcoat test, not the Powder move\'s volatile',
	};
	const named = new Map();
	const scan = (where, o, depth = 0) => {
		if (!o || typeof o !== 'object' || depth > 4) return;
		for (const [k, v] of Object.entries(o)) {
			if (typeof v === 'function') {
				for (const m of v.toString().matchAll(/'([^'\n]+)'|"([^"\n]+)"/g)) {
					const id = String(m[1] || m[2]).toLowerCase().replace(/[^a-z0-9]+/g, '');
					if (!named.has(id)) named.set(id, where);
				}
			} else if (v && typeof v === 'object') {
				scan(`${where}.${k}`, v, depth + 1);
			}
		}
	};
	for (const [table, list] of [['Moves', dex.moves.all()], ['Abilities', dex.abilities.all()], ['Items', dex.items.all()]]) {
		for (const x of list.filter(inData)) scan(`${table}.${x.id}`, dex.data[table][x.id]);
	}
	for (const [id, raw] of Object.entries(dex.data.Conditions)) scan(`Conditions.${id}`, raw);
	const missing = [];
	for (const [kind, table, list] of [['move', 'Moves', dex.moves.all()], ['ability', 'Abilities', dex.abilities.all()],
		['item', 'Items', dex.items.all()]]) {
		for (const x of list) {
			if (inData(x)) continue;
			const raw = dex.data[table][x.id];
			if (!raw || !relevant(raw.condition)) continue;
			if (!given.has(x.id) && !named.has(x.id)) continue;
			if (rows.has(`${kind}:${x.id}`)) continue;
			if (!given.has(x.id) && NAMED_NOT_GIVEN[x.id]) continue;
			missing.push(`${kind}:${x.id} (${given.has(x.id) ? 'given' : `named in ${named.get(x.id)}`})`);
		}
	}
	assert.deepEqual(missing, []);
});

// ---------------------------------------------------------------------------------------------------------
// 2. The speed reference under a tie between handlers

test('cause 2 (class): two Unaware holders of equal Speed: the speed reference walks the tie and agrees with the calculator', () => {
	const clef = () => set('Clefable', ['Moonblast'], {ability: 'Unaware', evs: {hp: 32, def: 2, spe: 32}});
	const st = teams(clef(), set('Garchomp', ['Dragon Claw']), clef(), set('Snorlax', ['Body Slam']));
	const {game, battle} = buildSituation(st);
	assert.equal(battle.p1.active[0].getStat('spe'), battle.p2.active[0].getStat('spe'), 'the two Clefable tie on Speed');
	const ref = referenceSpeeds(battle); // threw "random draws while reading speeds" before the fix
	const c = calc();
	for (const side of ['p1', 'p2']) {
		const out = c.speeds(game.factInput(side, {trueSpreads: true}));
		for (const slot of Object.keys(ref.speeds)) {
			assert.equal(out.speeds[slot].stat, ref.speeds[slot].stat, `${side} ${slot} stat`);
			assert.equal(out.speeds[slot].actionSpeed, ref.speeds[slot].actionSpeed, `${side} ${slot} action speed`);
		}
	}
});

test('cause 2 (real game): seed 1078490747 game cg16, the Clefable mirror: speeds read at every move action', () => {
	let reads = 0;
	replayGame(1078490747, 16, {onAction(battle, action) {
		if (action.choice !== 'move' || battle.turn > 2) return;
		const r = referenceSpeeds(battle);
		assert.ok(Object.keys(r.speeds).length > 0);
		reads++;
	}});
	assert.ok(reads > 0);
});

// ---------------------------------------------------------------------------------------------------------
// 3. A hit between the viewer's own Pokémon under a possible disguise

test('cause 3 (real game): seed 2952512504 game cg36 turn 6, Icy Wind into the own partner beside a disguised Zoroark-Hisui', () => {
	const c = calc();
	let seen = 0;
	replayGame(2952512504, 36, {onAction(battle, action, g) {
		if (action.choice !== 'move' || !action.move || action.move.id !== 'icywind' || battle.turn !== 6) return;
		const input = g.factInput('p1', {trueSpreads: true});
		// an attack had knocked out the real Alakazam while the other one stood beside it, so the player knows the one still
		// standing is Zoroark-Hisui (state.js, 2026-12-22; before that the input named Alakazam in both slots)
		const [z, a] = battle.p2.active;
		assert.ok(z.illusion && !z.fainted && a.fainted, 'Zoroark still under its Illusion, Alakazam fainted beside it');
		assert.equal(input.sides.p2.illusion, true);
		assert.deepEqual(input.sides.p2.active, [z, a].map(p => battle.p2.team.indexOf(p.set)), 'each slot names who is really there');
		assert.deepEqual(input.sides.p2.active.map(k => battle.p2.team[k].species), ['Zoroark-Hisui', 'Alakazam']);
		const out = c.damage(input, {attacker: 'p1b', target: 'p1a', move: 'icywind', hit: 1});
		assert.match(String(out.notComputed && out.notComputed.cause), /Illusion/);
		// Showdown, with one foe standing, applies no spread reduction; the disguised input gave the 0.75x
		const ref = new Reference(battle).damage({attacker: 'p1b', target: 'p1a', move: 'icywind'});
		assert.equal(ref.kind, 'damage');
		seen++;
	}});
	assert.equal(seen, 1);
});

test('cause 3 (built): while the disguise holds both slots name the imitated Pokémon, and the hit is not computed', () => {
	const wait = o => ['Protect', 'Celebrate', ...(o || [])];
	const {game, battle} = buildSituation({seed: 1, steps: [],
		p1: [set('Snorlax', wait()), set('Milotic', wait(['Icy Wind'])), set('Pikachu', wait()), set('Raichu', wait())],
		p2: [set('Zoroark-Hisui', wait(), {ability: 'Illusion'}), set('Pikachu', wait()), set('Raichu', wait()), set('Gardevoir', wait())]});
	// Gardevoir, the one Zoroark imitates, comes in beside it
	for (const [side, choice] of [['p1', 'move 1, move 1'], ['p2', 'move 1, switch 4']]) {
		const r = game.choose(side, choice);
		assert.ok(r.ok, r.message);
	}
	assert.equal(battle.p2.active[0].illusion, battle.p2.active[1]);
	const input = game.factInput('p1', {trueSpreads: true});
	assert.equal(input.sides.p2.illusion, true);
	assert.deepEqual(input.sides.p2.active, [3, 3], 'both slots point at the imitated entry');
	const out = calc().damage(input, {attacker: 'p1b', target: 'p1a', move: 'icywind', hit: 1});
	assert.match(String(out.notComputed && out.notComputed.cause), /Illusion/);
});
