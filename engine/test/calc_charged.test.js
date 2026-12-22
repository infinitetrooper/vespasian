'use strict';
// The second calculator bug (user decision 2026-12-22, docs/decisions.md "Four approvals after the overnight run";
// written before the code). Showdown's onTryMove of Fly, Dig, Dive, Bounce and Phantom Force starts with
// `if (attacker.removeVolatile(move.id)) return;`: on the second turn the user is no longer semi-invulnerable when the
// move hits, so Electric Terrain (`!attacker.isSemiInvulnerable()`) boosts the move if Electrify made it Electric.
// Electrify lasts for one turn, so it is used on the user while it is semi-invulnerable: No Guard lets it hit.
//
// Every case plays both turns in a real Showdown battle, reads the calculator's and the reference's answers at the
// start of the second turn's action, and compares them with the HP the target really lost.

const test = require('node:test');
const assert = require('node:assert/strict');
const {Dex} = require('pokemon-showdown');
const {buildSituation, slotMon} = require('../src/calc/gen/situation');
const {Reference, snapshotString} = require('../src/reference/damage');
const {direct} = require('../src/harness/calc_reference');
const {problems, RainTeams} = require('../src/harness/electroshot_check');
const binding = require('../src/calc/binding');

const calc = binding.load({mode: 'verify'});
const MOVES = [['Fly', 'fly'], ['Dig', 'dig'], ['Dive', 'dive'], ['Bounce', 'bounce'], ['Phantom Force', 'phantomforce']];

const set = (species, moves, o = {}) => ({name: '', species, item: '', ability: o.ability || 'Run Away', moves,
	nature: 'Serious', gender: '', evs: {hp: 0, atk: 0, def: 0, spa: 0, spd: 0, spe: 0, ...(o.evs || {})},
	ivs: {hp: 31, atk: 31, def: 31, spa: 31, spd: 31, spe: 31}, level: 50});
const BULKY = {hp: 32, def: 32, spe: 2};
const FILL = [set('Pikachu', ['Protect']), set('Raichu', ['Protect'])];
// Machamp: grounded, and slower than Heliolisk, so Electrify comes before its second turn; Clefable takes the hit
const setup = (seed, name, {user = 'Machamp', ability = 'No Guard', electrify = true, terrain = 'electricterrain', steps = []} = {}) => ({
	seed,
	p1: [set(user, [name, 'Protect'], {ability, evs: {hp: 2, atk: 32}}), set('Snorlax', ['Celebrate'], {evs: BULKY}), ...FILL],
	p2: [set('Clefable', ['Celebrate'], {evs: BULKY}), set('Heliolisk', [electrify ? 'Electrify' : 'Sleep Talk', 'Celebrate'], {evs: {spe: 32}}), ...FILL],
	steps: [...(terrain ? [{op: 'terrain', id: terrain}] : []), ...steps],
});

/** Plays the charge turn and the hitting turn; what the calculator and the reference said before the hit, and the loss. */
function twoTurns({game, battle}, id) {
	const q = {attacker: 'p1a', target: 'p2a', move: id, hit: 1};
	const user = slotMon(battle, 'p1a'), tgt = slotMon(battle, 'p2a');
	const seen = [];
	const run = battle.runAction;
	battle.runAction = function (action) {
		if (action.choice !== 'move' || action.pokemon !== user) return run.call(this, action);
		const answer = calc.damage(game.factInput('p1', {trueSpreads: true}), q), ref = new Reference(battle).damage(q);
		const before = {hp: tgt.hp, semi: !!user.volatiles[id], electrified: !!user.volatiles.electrify, from: battle.log.length};
		const r = run.call(this, action);
		const lines = battle.log.slice(before.from);
		seen.push({answer, ref, ...before, loss: before.hp - tgt.hp, crit: lines.some(l => l.startsWith('|-crit|')),
			charged: lines.some(l => l.startsWith('|-prepare|'))});
		return r;
	};
	const choose = (side, choice) => {
		const r = game.choose(side, choice);
		assert.ok(r.ok, `${side} ${choice}: ${r.message}`);
	};
	try {
		choose('p1', 'move 1 +1, move 1');
		choose('p2', 'move 1, move celebrate');
		choose('p1', 'move 1, move 1');
		choose('p2', game.battle.sides[1].active[1].moves.includes('electrify') ? 'move 1, move electrify +1' : 'move 1, move celebrate');
	} finally {
		battle.runAction = run;
	}
	assert.equal(seen.length, 2, `${id}: two actions`);
	return seen;
}

function agrees(o, what) {
	assert.equal(o.answer.notComputed, false, `${what}: ${JSON.stringify(o.answer.notComputed)}`);
	const list = o.crit ? o.answer.critDealt : o.answer.dealt;
	assert.ok(list.includes(o.loss), `${what}: lost ${o.loss} (crit ${o.crit}), the calculator says ${list}`);
	const refList = o.crit ? o.ref.critDealt : o.ref.dealt;
	assert.ok(refList.includes(o.loss), `${what}: lost ${o.loss} (crit ${o.crit}), the reference says ${refList}`);
	for (const k of ['kind', 'rolls', 'critRolls', 'dealt', 'critDealt', 'typeMod', 'accuracy']) {
		assert.deepEqual(o.answer[k], o.ref[k], `${what}: ${k} against the reference`);
	}
}

/** One case over several seeds; `boost`: whether the hit takes Electric Terrain's 5325/4096 over the same hit without it. */
function check(name, id, o, {boost, electrified = true}) {
	const top = [];
	let hits = 0;
	for (const terrain of ['electricterrain', null]) {
		for (let seed = 1; seed <= 6; seed++) {
			const [first, second] = twoTurns(buildSituation(setup(seed, name, {...o, terrain})), id);
			const what = `${name}, ${terrain || 'no terrain'}, seed ${seed}`;
			assert.ok(first.charged && first.loss === 0 && !first.semi, `${what}: the first turn only charges`);
			assert.deepEqual(first.answer.rolls, first.ref.rolls, `${what}: the charge turn against the reference`);
			assert.ok(second.semi, `${what}: semi-invulnerable when the second turn's action starts`);
			assert.equal(second.electrified, electrified, what);
			agrees(second, what);
			if (second.loss) hits++;
			top[terrain ? 0 : 1] = second.answer.rolls[15];
		}
	}
	assert.ok(hits >= 8, `${name}: only ${hits} hits`);
	if (boost) assert.ok(top[0] > top[1] * 1.2 && top[0] < top[1] * 1.4, `${name}: ${top[0]} with the terrain, ${top[1]} without`);
	else assert.equal(top[0], top[1], `${name}: the terrain changed the hit`);
}

for (const [name, id] of MOVES) {
	test(`${name}, Electrified between its two turns, takes Electric Terrain's boost`, () => {
		check(name, id, {}, {boost: true});
	});
}

test('no boost: not Electrified, or a user that is not grounded', () => {
	check('Dig', 'dig', {electrify: false}, {boost: false, electrified: false});
	check('Fly', 'fly', {user: 'Corviknight'}, {boost: false});
});

test('without No Guard Electrify misses the semi-invulnerable user', () => {
	const [, second] = twoTurns(buildSituation(setup(1, 'Dig', {ability: 'Guts'})), 'dig');
	assert.ok(second.semi && !second.electrified);
	agrees(second, 'Dig without No Guard');
});

test('a user still between its turns is semi-invulnerable to everything else: only its own move ends it', () => {
	// the foes' hits into the user, and the user's own other moves, keep the volatile
	const s = buildSituation(setup(1, 'Dig', {steps: [{op: 'volatile', slot: 'p1a', id: 'twoturnmove', move: 'dig', target: 'p2a'},
		{op: 'volatile', slot: 'p1a', id: 'electrify'}]}));
	const input = s.game.factInput('p1', {trueSpreads: true});
	for (const move of ['thunderpunch', 'fly']) { // not the move that was charged: no boost, as in Showdown
		const q = {attacker: 'p1a', target: 'p2a', move, hit: 1};
		const a = calc.damage(input, q), r = new Reference(s.battle).damage(q);
		assert.deepEqual(a.rolls, r.rolls, move);
	}
	const eq = {attacker: 'p2a', target: 'p1a', move: 'earthquake', hit: 1};
	assert.deepEqual(calc.damage(input, eq).rolls, new Reference(s.battle).damage(eq).rolls, 'Earthquake into Dig, 2x');
});

test('the five moves are every semi-invulnerable two-turn move in the Champions data', () => {
	const dex = Dex.mod('champions');
	const found = dex.moves.all().filter(m => m.exists && !m.isNonstandard && m.condition && 'onInvulnerability' in m.condition).map(m => m.id).sort();
	assert.deepEqual(found, MOVES.map(m => m[1]).sort());
	for (const id of found) assert.match(String(dex.moves.get(id).onTryMove), /attacker\.removeVolatile\(move\.id\)/, id);
	for (const id of ['shadowforce', 'skydrop']) assert.ok(dex.moves.get(id).isNonstandard, `${id} is in the Champions data now: port it`);
});

test('Baneful Bunker in Misty Terrain: the user of a second-turn Dig is grounded and hittable again, so it is not poisoned', () => {
	// source.trySetStatus('psn') is stopped by Misty Terrain only for a user that is not semi-invulnerable; Guts shows it
	const ask = (terrain, bunker) => {
		const s = buildSituation(setup(1, 'Dig', {ability: 'Guts', terrain, steps: [
			{op: 'volatile', slot: 'p1a', id: 'twoturnmove', move: 'dig', target: 'p2a'},
			...(bunker ? [{op: 'volatile', slot: 'p2a', id: 'banefulbunker'}] : [])]}));
		const q = {attacker: 'p1a', target: 'p2a', move: 'dig', hit: 1};
		const a = calc.damage(s.game.factInput('p1', {trueSpreads: true}), q), r = new Reference(s.battle).damage(q);
		assert.equal(a.notComputed, false);
		for (const k of ['rolls', 'critRolls', 'dealt', 'accuracy']) assert.deepEqual(a[k], r[k], `${terrain}, ${bunker}: ${k}`);
		return a.rolls[15];
	};
	assert.equal(ask('mistyterrain', true), ask('mistyterrain', false));
	assert.ok(ask(null, true) > 1.4 * ask(null, false), 'without the terrain the poison sets off Guts');
});

test('3.13c: the independent forcing runs the move\'s own TryMove when the reference does', () => {
	const cases = [
		['dig', buildSituation(setup(1, 'Dig', {steps: [{op: 'volatile', slot: 'p1a', id: 'twoturnmove', move: 'dig', target: 'p2a'},
			{op: 'volatile', slot: 'p1a', id: 'electrify'}]}))],
		['dig', buildSituation(setup(1, 'Dig'))], // the charge turn
		['electroshot', buildSituation({...setup(1, 'Electro Shot', {user: 'Archaludon', terrain: null}), steps: [{op: 'weather', id: 'raindance'}]})],
		['electroshot', buildSituation(setup(1, 'Electro Shot', {user: 'Archaludon', terrain: null}))],
	];
	for (const [move, s] of cases) {
		const r = new Reference(s.battle).damage({attacker: 'p1a', target: 'p2a', move, hit: 1});
		const snap = snapshotString(s.battle);
		assert.deepEqual(Array.from({length: 16}, (_, i) => direct(snap, 'p1a', 'p2a', move, 1, i, false)), r.rolls, move);
	}
});

test('the focused games fail on a cause that is not allowed, too few checked spreads, or a miss', () => {
	const g = o => ({hits: 1000, outside: 0, notComputed: {}, ...o});
	const t = o => ({truthChecked: 5000, truthRuledOut: 0, errors: 0, ...o});
	const illusion = "a possibly disguised Pokemon (Illusion) on the opponent's side [C12]";
	assert.deepEqual(problems([g({notComputed: {[illusion]: 3}}), g()], t(), 'electroshot'), []);
	for (const [group, tally] of [[g({notComputed: {'something else': 1}}), t()], [g({outside: 1}), t()], [g(), t({truthChecked: 4999})],
		[g(), t({truthRuledOut: 1})], [g(), t({errors: 1})]]) {
		assert.equal(problems([g(), group], tally, 'electroshot').length, 1);
	}
	// the cap: 5% of the watched hits
	assert.deepEqual(problems([g({hits: 950, notComputed: {[illusion]: 50}})], t(), 'electroshot'), []);
	assert.equal(problems([g({hits: 949, notComputed: {[illusion]: 51}})], t(), 'electroshot').length, 1);
});

test('the focused games\' teams hold no Focus Band', () => {
	const {ChargedTeams} = require('../src/harness/charged_check');
	for (const teams of [new RainTeams({seed: 41}), new ChargedTeams({seed: 42, arm: 'legal'}), new ChargedTeams({seed: 43, arm: 'given'})]) {
		for (let i = 0; i < 40; i++) assert.ok(teams.next().every(s => s.item !== 'Focus Band'));
	}
});

test('the focused games ask again without the Illusion flag only when nobody on the field is disguised', () => {
	const {ShotWatcher} = require('../src/harness/electroshot_check');
	const {Tally} = require('../src/harness/calc_narrow');
	const odds = require('../src/calc/odds');
	const table = odds.loadTable();
	odds.attach(calc, table);
	for (const [bench, disguised] of [[2, false], [1, true]]) {
		// Zoroark leads or waits on the bench; in front it is shown as the last of its team
		const zoroark = set('Zoroark', ['Sleep Talk'], {ability: 'Illusion', evs: BULKY});
		const s = setup(1, 'Dig', {terrain: null});
		s.p2 = [s.p2[0], disguised ? zoroark : s.p2[1], ...(disguised ? FILL : [zoroark, FILL[0]])];
		const {game, battle} = buildSituation(s);
		const w = new ShotWatcher(game, {calc, table, checks: false, refCheck: false, tally: new Tally(), record: null, out: {}, moves: new Set(['dig'])});
		const user = slotMon(battle, 'p1a');
		const pend = w.before({pokemon: user, move: battle.dex.getActiveMove('dig'), order: 200, priority: 0});
		const a = pend.shots.get('p2a');
		assert.equal(!!slotMon(battle, 'p2b').illusion, disguised, `bench ${bench}`);
		if (disguised) assert.match(a.notComputed.cause, /Illusion/);
		else assert.ok(a.flagCleared && !a.notComputed && a.dealt.length === 16);
	}
});
