'use strict';
// Electro Shot in rain (user decision 2026-12-22, docs/decisions.md; written before the code). Showdown's
// electroshot.onTryMove raises the user's Sp. Atk by 1 and, in rain, lets the move hit in the same action, so the
// hit is made with a stage the battle did not hold when the action started. Found by 4.20's first full-size run.
//
// Every case plays a real Showdown battle, reads the calculator's answer at the start of the move's action (what the
// fact path and the narrowing read), and compares it with the HP the target really lost.

const test = require('node:test');
const assert = require('node:assert/strict');
const {Dex} = require('pokemon-showdown');
const {buildSituation, slotMon} = require('../src/calc/gen/situation');
const {Reference} = require('../src/reference/damage');
const {Narrowing} = require('../src/calc/narrow');
const odds = require('../src/calc/odds');
const binding = require('../src/calc/binding');

const calc = binding.load({mode: 'verify'});

const set = (species, moves, o = {}) => ({name: '', species, item: o.item || '', ability: o.ability || 'Run Away', moves,
	nature: o.nature || 'Serious', gender: '', evs: {hp: 0, atk: 0, def: 0, spa: 0, spd: 0, spe: 0, ...(o.evs || {})},
	ivs: {hp: 31, atk: 31, def: 31, spa: 31, spd: 31, spe: 31}, level: 50});
const BULKY = {hp: 32, spd: 32, spe: 2};
const FILL = [set('Pikachu', ['Protect']), set('Raichu', ['Protect'])];
const ARCH = (o = {}) => set('Archaludon', ['Electro Shot', 'Protect'], {ability: 'Sturdy', evs: {hp: 2, spa: 32, spe: 32}, ...o});
const DRIZZLE = set('Pelipper', ['Protect'], {ability: 'Drizzle', evs: BULKY});
const DRY = set('Snorlax', ['Protect'], {evs: BULKY});
const FOES = [set('Snorlax', ['Celebrate', 'Sleep Talk'], {evs: BULKY}), set('Blissey', ['Celebrate', 'Sleep Talk'], {evs: BULKY})];

const setup = (seed, {steps = [], partner = DRIZZLE, arch = ARCH(), foes = FOES} = {}) =>
	({seed, p1: [arch, partner, ...FILL], p2: [...foes, ...FILL], steps});

/**
 * Runs one turn; at the start of p1a's Electro Shot action reads the calculator, the reference and both players'
 * views, and afterwards what the target lost.
 */
function turn({game, battle}, {target = 'p2a', p1 = 'move electroshot +1, move protect', p2 = 'move sleeptalk, move sleeptalk'} = {}) {
	const q = {attacker: 'p1a', target, move: 'electroshot', hit: 1};
	const user = slotMon(battle, 'p1a'), tgt = slotMon(battle, target);
	let out = null;
	const run = battle.runAction;
	battle.runAction = function (action) {
		if (action.choice !== 'move' || action.pokemon !== user) return run.call(this, action);
		const input = game.factInput('p1', {trueSpreads: true});
		const views = {p1: game.factInput('p1'), p2: game.factInput('p2')};
		const answer = calc.damage(input, q), ref = new Reference(battle).damage(q);
		const from = battle.log.length, hp = tgt.hp, stage = user.boosts.spa;
		const r = run.call(this, action);
		const lines = battle.log.slice(from);
		out = {answer, ref, views, q, loss: hp - tgt.hp, stage: [stage, user.boosts.spa],
			crit: lines.some(l => l.startsWith('|-crit|')), charged: lines.some(l => l.startsWith('|-prepare|')), tgt};
		return r;
	};
	try {
		for (const [side, choice] of [['p1', p1], ['p2', p2]]) {
			const r = game.choose(side, choice);
			assert.ok(r.ok, `${side} ${choice}: ${r.message}`);
		}
	} finally {
		battle.runAction = run;
	}
	assert.ok(out, 'Electro Shot was not used');
	return out;
}

/** The calculator's answer equals the reference's, and the real loss is one of its values. */
function agrees(o, what) {
	assert.equal(o.answer.notComputed, false, `${what}: ${JSON.stringify(o.answer.notComputed)}`);
	const list = o.crit ? o.answer.critDealt : o.answer.dealt;
	assert.ok(list.includes(o.loss), `${what}: lost ${o.loss} (crit ${o.crit}), the calculator says ${list}`);
	for (const k of ['kind', 'rolls', 'critRolls', 'dealt', 'critDealt', 'typeMod', 'accuracy']) {
		assert.deepEqual(o.answer[k], o.ref[k], `${what}: ${k} against the reference`);
	}
}

const spa = n => ({op: 'boosts', slot: 'p1a', boosts: {spa: n}});
const ability = (slot, a) => ({op: 'ability', slot, ability: a});
// [name, steps, the user's Sp. Atk stage before and after]
const FIRES = [
	['stage 0', [], [0, 1]],
	['stage +5', [spa(5)], [5, 6]],
	['stage +6 (the cap)', [spa(6)], [6, 6]],
	['stage -2', [spa(-2)], [-2, -1]],
	['stage -1 (up to 0)', [spa(-1)], [-1, 0]],
	['stage -6', [spa(-6)], [-6, -5]],
	['Contrary', [ability('p1a', 'contrary')], [0, -1]],
	['Contrary at -6', [ability('p1a', 'contrary'), spa(-6)], [-6, -6]],
	['Contrary at +1 (down to 0)', [ability('p1a', 'contrary'), spa(1)], [1, 0]],
	['Simple', [ability('p1a', 'simple')], [0, 2]],
	['Simple at +5', [ability('p1a', 'simple'), spa(5)], [5, 6]],
	['Contrary under Gastro Acid', [ability('p1a', 'contrary'), {op: 'volatile', slot: 'p1a', id: 'gastroacid'}], [0, 1]],
	['Unaware target', [ability('p2a', 'unaware')], [0, 1]],
	['Assault Vest target, raised Sp. Def', [{op: 'item', slot: 'p2a', item: 'assaultvest'}, {op: 'boosts', slot: 'p2a', boosts: {spd: 2}}], [0, 1]],
	['Opportunist target', [ability('p2a', 'opportunist')], [0, 1]],
	['Primordial Sea', [{op: 'weather', id: 'primordialsea'}], [0, 1]],
];

for (const [name, steps, stages] of FIRES) {
	test(`Electro Shot fires at once in rain: ${name}`, () => {
		const seen = {crit: 0, plain: 0};
		// Focus Energy on half the seeds, so critical hits are seen too
		for (let seed = 1; seed <= 12; seed++) {
			const focus = seed % 2 ? [] : [{op: 'volatile', slot: 'p1a', id: 'focusenergy'}];
			const o = turn(buildSituation(setup(seed, {steps: [...steps, ...focus]})));
			assert.ok(o.charged && o.loss > 0, `${name}: the move did not hit in its first action`);
			assert.deepEqual(o.stage, stages, name);
			agrees(o, `${name}, seed ${seed}`);
			seen[o.crit ? 'crit' : 'plain']++;
		}
		assert.ok(seen.crit && seen.plain, `${name}: ${JSON.stringify(seen)}`);
	});
}

test('Electro Shot in rain: the other foe, and the ally', () => {
	agrees(turn(buildSituation(setup(3)), {target: 'p2b', p1: 'move electroshot +2, move protect'}), 'p2b');
	const ally = set('Snorlax', ['Celebrate'], {evs: BULKY});
	const s = buildSituation(setup(4, {partner: ally, steps: [{op: 'weather', id: 'raindance'}]}));
	agrees(turn(s, {target: 'p1b', p1: 'move electroshot -2, move celebrate'}), 'the ally');
});

// weather that does not let the move fire at once: nothing is dealt in the first action, and the second turn's hit
// has the raise already in the battle's state (it must not be added again), in rain or not
const WAITS = [
	['no weather', DRY, [], []],
	['no weather, rain comes before the second turn', DRY, [], [{op: 'weather', id: 'raindance'}]],
	['Cloud Nine', DRIZZLE, [ability('p2b', 'cloudnine')], []],
	['Cloud Nine gone by the second turn', DRIZZLE, [ability('p2b', 'cloudnine')], [ability('p2b', 'runaway')]],
	['sun', DRY, [{op: 'weather', id: 'sunnyday'}], []],
	['Mega Sol user in rain', DRIZZLE, [ability('p1a', 'megasol')], []],
];
for (const [name, partner, steps, later] of WAITS) {
	test(`Electro Shot charges first: ${name}`, () => {
		const {applyStep} = require('../src/calc/gen/situation');
		for (let seed = 1; seed <= 4; seed++) {
			const s = buildSituation(setup(seed, {partner, steps}));
			const first = turn(s);
			assert.ok(first.charged);
			assert.equal(first.loss, 0, `${name}: the charge turn dealt damage`);
			assert.deepEqual(first.stage, [0, 1]);
			assert.deepEqual(first.answer.rolls, first.ref.rolls, `${name}: charge turn against the reference`);
			for (const step of later) applyStep(s.battle, step);
			const second = turn(s, {p1: 'move 1, move protect'});
			assert.deepEqual(second.stage, [1, 1], `${name}: raised again`);
			assert.ok(!second.charged && second.loss > 0, `${name}: no hit on the second turn`);
			agrees(second, `${name}, second turn, seed ${seed}`);
		}
	});
}

test('Electro Shot in rain: narrowing keeps the true spread, whoever is hidden', () => {
	const table = odds.loadTable();
	const row = odds.rowOf('archaludon', table), foeRow = odds.rowOf('incineroar', table);
	assert.ok(row && foeRow);
	odds.attach(calc, table);
	// true spreads: the first member of the four likeliest buckets of the usage table
	const likely = r => {
		const w = odds.weightsOf(table, r);
		return odds.prior(table, r).sort((x, y) => w[y] - w[x]).slice(0, 4);
	};
	const spread = (r, b) => {
		const [nature, sp] = table.rows[r][b].members[0].split(':');
		const v = sp.split('/').map(Number);
		return {nature, evs: Object.fromEntries(['hp', 'atk', 'def', 'spa', 'spd', 'spe'].map((k, i) => [k, v[i]]))};
	};
	// the HP the opponent is shown: '73/100 y'
	const shown = p => {
		const m = /^(\d+)(?:\/100([yrg]?))?/.exec(p.getHealth().shared);
		return [Number(m[1]), m[2] || ''];
	};
	let checked = 0;
	for (const [viewer, hiddenRow] of [['p2', row], ['p1', foeRow]]) {
		for (const b of likely(hiddenRow)) {
			const set0 = spread(hiddenRow, b);
			for (let seed = 1; seed <= 3; seed++) {
				const arch = viewer === 'p2' ? ARCH(set0) : ARCH();
				const foes = viewer === 'p1' ? [set('Incineroar', ['Sleep Talk'], {ability: 'Intimidate', ...set0}), FOES[1]] : FOES;
				const o = turn(buildSituation(setup(seed, {arch, foes})));
				assert.ok(o.loss > 0);
				const t = o.views[viewer].sides.p2.mons[0];
				const observation = viewer === 'p2' ? {kind: 'exact', loss: o.loss, crit: o.crit} :
					{kind: 'shown', before: [t.hpPercent, t.hpMark || ''], after: shown(o.tgt), crit: o.crit};
				const n = new Narrowing({calc, viewer, input: o.views[viewer], table});
				const ev = n.observeHit({input: o.views[viewer], request: o.q, observation});
				assert.ok(!ev.skipped, ev.skipped);
				assert.ok(!ev.reset && ev.kept.includes(b), `viewer ${viewer}, seed ${seed}: the true bucket ${b} was ruled out`);
				checked++;
			}
		}
	}
	assert.equal(checked, 24);
});

test('Electro Shot: the items and abilities left out cannot be in a Champions battle', () => {
	const dex = Dex.mod('champions');
	for (const [table, id] of [['items', 'utilityumbrella'], ['items', 'powerherb'], ['abilities', 'airlock']]) {
		assert.ok(dex[table].get(id).isNonstandard, `${id} is in the Champions data now: port it`);
	}
	// the abilities that change a raise the user gives itself (Battle.boost's ChangeBoost event), and Ripen (berries only)
	const change = dex.abilities.all().concat(dex.items.all()).filter(x => x.exists && !x.isNonstandard)
		.filter(x => Object.keys(x).some(k => /^on[A-Za-z]*ChangeBoost$/.test(k))).map(x => x.id).sort();
	assert.deepEqual(change, ['contrary', 'ripen', 'simple']);
	// the ChargeMove event (what lets a charging move hit at once) has no handler in the Champions data
	const charge = dex.abilities.all().concat(dex.items.all(), dex.moves.all()).filter(x => x.exists && !x.isNonstandard)
		.filter(x => Object.keys(x).some(k => /ChargeMove$/.test(k))).map(x => x.id);
	assert.deepEqual(charge, []);
});
