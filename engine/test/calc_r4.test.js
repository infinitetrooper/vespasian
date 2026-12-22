'use strict';
// Clean formal run formal-r4 (docs/verification/phase-3.md, "Verify round 2"): Heal Block stops the Volt Absorb
// family's heal.
//
// Found by check 3.14d (every batched spread guess compared with Showdown) in differential chunk 3.14a/150000,
// seed 17562698, situation 153265: Aggron-Mega's Double Shock (hit 1) into p2's Kangaskhan (106/200 HP, shown 53%;
// ability Volt Absorb; Heal Block's volatile, which Psychic Noise gives), in Delta Stream. 32 guesses mismatched:
// the calculator's critical-hit dealt values were not capped at the guessed HP (bucket 0 at 113 HP: 114..135),
// the reference capped them (113 each).
//
// Showdown (pinned): Abilities.voltabsorb.onTryHit calls `this.heal(target.baseMaxhp / 4)`; Battle.heal
// (sim/battle.ts) runs runEvent('TryHeal') first, and Moves.healblock.condition.onTryHeal returns false for any
// effect but Z-Power and Pollen Puff, so nothing is healed. The reference ignores TryHit's result (the values are
// the move's) but keeps its side effects, so the Damage step's HP cap is the HP before the hit. The calculator's
// heal (calc/core/src/handlers/abilities.rs try_hit) ignored Heal Block and raised the cap by a quarter of the max
// HP. The same heal serves Water Absorb, Dry Skin and Earth Eater. Fix: no heal under Heal Block, the rule Cheek
// Pouch's heal (damage.rs dealt_lists) already followed. The true-spread differential (3.14a) compares only the
// 16 + 16 rolls, which do not change; the dealt values are compared by 3.2c (real games) and 3.14d (guesses).

const test = require('node:test');
const assert = require('node:assert/strict');
const path = require('node:path');
const fs = require('node:fs');
const odds = require('../src/calc/odds');
const {buildSituation} = require('../src/calc/gen/situation');
const FOUND = require('./fixtures/found_situations.json');
const {compareGuesses} = require('../src/harness/calc_guesses');
const {Reference} = require('../src/reference/damage');
const {compareDamage} = require('../src/calc/compare');
const calc = require('../src/calc/binding').load({mode: 'verify'});

const ROOT = path.resolve(__dirname, '..', '..');
/** The situation found, built from its own setup (fixtures/found_situations.json: a seed's situation changes with the
 * handler table's rows). */
const foundSituation = f => ({...f, ...buildSituation(f.setup)});
const found = () => foundSituation(FOUND.r4);
const req = s => ({attacker: s.attacker, target: s.target, move: s.move, hit: s.hit});

test('r4: every batched guess of the found situation equals Showdown (was 32 mismatches)', () => {
	const sit = found();
	const g = compareGuesses({calc, table: odds.loadTable(), battle: sit.battle, input: sit.game.factInput(sit.viewer),
		request: req(sit), anyRow: true});
	assert.ok(g.compared >= 32, `compared ${g.compared}`);
	assert.equal(g.mismatches, 0, JSON.stringify(g.examples[0] || null).slice(0, 600));
});

test('r4: the found situation with the true spread, dealt values included, equals the reference', () => {
	const sit = found();
	const ref = new Reference(sit.battle).damage(req(sit));
	const out = calc.damage(sit.game.factInput(sit.viewer, {trueSpreads: true}), req(sit));
	const cmp = compareDamage(ref, out, {dealt: true});
	assert.ok(cmp.counted, cmp.reason);
	assert.ok(cmp.equal, JSON.stringify(cmp.diffs));
	assert.deepEqual(out.critDealt, Array(16).fill(106)); // capped at the HP before the hit: no heal
});

test('r4: Heal Block removes the heal, and without it the heal still raises the cap', () => {
	const sit = found();
	const tin = sit.game.factInput(sit.viewer, {trueSpreads: true});
	const at = (hp, healblock) => {
		const x = JSON.parse(JSON.stringify(tin));
		const m = odds.slotMonOf(x, sit.target);
		m.hp = hp;
		if (!healblock) m.volatiles = m.volatiles.filter(v => v.id !== 'healblock');
		return calc.damage(x, req(sit));
	};
	assert.deepEqual(at(50, true).critDealt, Array(16).fill(50));
	assert.deepEqual(at(50, false).critDealt, Array(16).fill(100)); // 50 + 200/4
});

test('r4: the named scenarios exist and name Heal Block among their handlers', () => {
	for (const name of ['found_r4_double_shock_volt_absorb_heal_block', 'found_r4_voltabsorb_heal_block',
		'found_r4_waterabsorb_heal_block', 'found_r4_eartheater_heal_block', 'found_r4_dryskin_heal_block']) {
		const s = JSON.parse(fs.readFileSync(path.join(ROOT, 'calc/scenarios/damage_abilities', `${name}.json`), 'utf8'));
		assert.ok(s.expected.handlers.includes('condition:healblock'), name);
		const out = calc.damage(s.input, s.request);
		for (const f of ['kind', 'rolls', 'critRolls', 'dealt', 'critDealt', 'typeMod', 'accuracy']) {
			assert.deepEqual(out[f], s.expected[f], `${name} ${f}`);
		}
	}
});
