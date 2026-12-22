'use strict';
// Formal run formal-r5 (run seed 1532361131847970746, build 4729ba008ab1...): a Spiky Shield that knocks the
// attacker out during the TryHit step takes the attacker's No Guard (and Unaware) out of the accuracy step.
//
// Found by check 3.14a at its 800,000-situation checkpoint (differential chunk 700000, seed 554975074, situation
// 738252): Absol (No Guard, 9/172 HP, accuracy +5) uses Raging Bull into Espathra (Snow Cloak) behind Spiky Shield.
// Reference accuracy 266 (100 x 8/3, no No Guard), calculator true (No Guard).
//
// Showdown (pinned): Moves.spikyshield.condition.onTryHit hurts a contact attacker by 1/8 of its max HP (21 HP:
// Absol goes to 0, faint queued, `fainted` not yet set). hitStepAccuracy then runs runEvent('Accuracy', target,
// attacker): Battle.findEventHandlers finds the onAny handlers of the target's foes through Side.foes() ->
// Side.allies(), which keeps only Pokémon with HP (`!!ally.hp`), so the attacker's No Guard (onAnyAccuracy) is not
// found and the move gets an accuracy roll of 266. The same filter drops the attacker's Unaware (onAnyModifyBoost)
// from the ModifyBoost event on the target's evasion. In a spread move this is Showdown's real move order, not only
// the reference's convention: Breaking Swipe into two foes, one behind Spiky Shield, runs TryHit on both, then
// hitStepAccuracy on the other foe with the attacker at 0 HP (shown below by Showdown's own trySpreadMoveHit).
//
// The calculator: damage.rs `compute` read the accuracy on the battle BEFORE the shield's effect (its comment said
// the shield changes nothing accuracy reads), while the damage values already used the battle after it. Fix: the
// accuracy reads the battle as the TryHit event left it, like the values. And for an attacker whose exact HP is not
// in the input (the opponent's), the shield's 1/8 now reaches its shown HP: at 11% or less it faints for every HP
// the percentage allows; at 12% it may or may not (not computed, the attacker's HP); from 13% it keeps HP, and the
// shown percentage is kept where the HP readers (a third of the HP: Blaze and the like) decide the same at every
// HP it allows, else made undecided.

const test = require('node:test');
const assert = require('node:assert/strict');
const path = require('node:path');
const fs = require('node:fs');
const odds = require('../src/calc/odds');
const FOUND = require('./fixtures/found_situations.json');
const {buildSituation} = require('../src/calc/gen/situation');
const {compareGuesses} = require('../src/harness/calc_guesses');
const {Reference, slotMon} = require('../src/reference/damage');
const {freshCopy} = require('../src/reference/copies');
const {snapshotString} = require('../src/reference/damage');
const {compareDamage} = require('../src/calc/compare');
const {set, teams} = require('../tools/calc_scenarios');
const calc = require('../src/calc/binding').load({mode: 'verify'});

const ROOT = path.resolve(__dirname, '..', '..');
/** The situation found, built from its own setup (fixtures/found_situations.json: a seed's situation changes with the
 * handler table's rows). */
const foundSituation = f => ({...f, ...buildSituation(f.setup)});
const found = () => foundSituation(FOUND.r5);
const reqOf = s => ({attacker: s.attacker, target: s.target, move: s.move, hit: s.hit});

const MACHAMP = (o = {}) => set('Machamp', ['Cross Chop', 'Breaking Swipe'], {ability: 'No Guard', nature: 'Adamant', ...o});
const CLEF = (o = {}) => set('Clefable', ['Moonblast'], {evs: {hp: 32, def: 17, spd: 17}, nature: 'Bold', ...o});
const SNOR = (o = {}) => set('Snorlax', ['Body Slam'], {evs: {hp: 32, def: 18, spd: 16}, ...o});
const hp = (slot, value) => ({op: 'hp', slot, hp: value});
const vol = (slot, id) => ({op: 'volatile', slot, id});

/** The reference and the calculator (the attacker's side's view, true spreads) for p1a's move into `target`. */
function both(setup, move, target = 'p2a') {
	const sit = buildSituation(setup);
	const req = {attacker: 'p1a', target, move, hit: 1};
	const ref = new Reference(sit.battle).damage(req);
	const out = calc.damage(sit.game.factInput('p1', {trueSpreads: true}), req);
	return {sit, req, ref, out, cmp: compareDamage(ref, out, {dealt: true})};
}

/** Every batched guess of the hidden attacker (p2's view) compared with Showdown. */
function guesses(sit, req) {
	return compareGuesses({calc, table: odds.loadTable(), battle: sit.battle, input: sit.game.factInput('p2'), request: req,
		anyRow: true});
}

test('r5: the found situation with the true spread equals the reference (accuracy 266, was true)', () => {
	const sit = found();
	const ref = new Reference(sit.battle).damage(reqOf(sit));
	const out = calc.damage(sit.game.factInput(sit.viewer, {trueSpreads: true}), reqOf(sit));
	assert.equal(ref.accuracy, 266);
	const cmp = compareDamage(ref, out, {dealt: true});
	assert.ok(cmp.counted, cmp.reason);
	assert.ok(cmp.equal, JSON.stringify(cmp.diffs));
	assert.equal(out.accuracy, 266);
});

test('r5: every batched guess of the found situation equals Showdown (was 25 mismatches)', () => {
	const sit = found();
	const g = compareGuesses({calc, table: odds.loadTable(), battle: sit.battle, input: sit.game.factInput(sit.viewer),
		request: reqOf(sit), anyRow: true});
	assert.ok(g.compared >= 25, `compared ${g.compared}`);
	assert.equal(g.mismatches, 0, JSON.stringify(g.examples[0] || null).slice(0, 600));
});

test('r5: Showdown\'s own spread move order: another foe\'s Spiky Shield knocks the attacker out before accuracy', () => {
	const setup = teams(MACHAMP(), SNOR(), SNOR(), CLEF(), [hp('p1a', 10), vol('p2b', 'spikyshield')]);
	const {sit, ref, out, cmp} = both(setup, 'breakingswipe');
	// Showdown's own trySpreadMoveHit on a copy: the accuracy roll it makes for p2a
	const copy = freshCopy(snapshotString(sit.battle));
	const att = slotMon(copy, 'p1a'), tgt = slotMon(copy, 'p2a');
	const move = copy.dex.getActiveMove('breakingswipe');
	copy.setActiveMove(move, att, tgt);
	const rolls = [];
	copy.randomChance = (n, d) => {
		rolls.push([n, d]);
		return true;
	};
	const acc = copy.actions.hitStepAccuracy;
	let seen = null;
	copy.actions.hitStepAccuracy = function (ts, p, m) {
		const before = rolls.length;
		const r = acc.call(this, ts, p, m);
		seen = {hp: p.hp, rolls: rolls.slice(before)};
		return r;
	};
	copy.actions.trySpreadMoveHit(att.getMoveTargets(move, tgt).targets, att, move);
	assert.deepEqual(seen, {hp: 0, rolls: [[100, 100]]});
	assert.equal(ref.accuracy, 100);
	assert.ok(cmp.equal, JSON.stringify(cmp.diffs));
	assert.equal(out.accuracy, 100);
});

test('r5: No Guard and Unaware of an attacker the shield knocks out no longer act; every other case is unchanged', () => {
	const ko = [hp('p1a', 10), vol('p2a', 'spikyshield')];
	const rows = [
		// [setup, move, expected accuracy]
		[teams(MACHAMP(), SNOR(), CLEF(), SNOR(), ko), 'crosschop', 80],
		[teams(set('Clefable', ['Play Rough'], {ability: 'Unaware'}), SNOR(), CLEF(), SNOR(),
			[hp('p1a', 10), {op: 'boosts', slot: 'p2a', boosts: {evasion: 2}}, vol('p2a', 'spikyshield')]), 'playrough', 54],
		// controls: the attacker keeps HP; King's Shield and Baneful Bunker do not hurt it; the target's own No Guard
		[teams(MACHAMP(), SNOR(), CLEF(), SNOR(), [vol('p2a', 'spikyshield')]), 'crosschop', true],
		[teams(MACHAMP(), SNOR(), CLEF(), SNOR(), [hp('p1a', 10), vol('p2a', 'kingsshield')]), 'crosschop', true],
		[teams(MACHAMP(), SNOR(), CLEF(), SNOR(), [hp('p1a', 10), vol('p2a', 'banefulbunker')]), 'crosschop', true],
		[teams(set('Snorlax', ['Body Slam']), SNOR(), CLEF({ability: 'No Guard'}), SNOR(), ko), 'bodyslam', true],
	];
	for (const [setup, move, want] of rows) {
		const {ref, out, cmp} = both(setup, move);
		assert.equal(ref.accuracy, want, `${move}: reference`);
		assert.ok(cmp.counted && cmp.equal, `${move}: ${JSON.stringify(cmp.diffs)}`);
	}
});

test('r5: a hidden attacker\'s shown HP after the shield: every guess equals Showdown or is not computed', () => {
	const cases = [
		// 10/167 HP (shown 5%): it faints for every HP the percentage allows (No Guard, then Fairy Aura, drop out)
		[teams(MACHAMP(), SNOR(), CLEF(), SNOR(), [hp('p1a', 10), vol('p2a', 'spikyshield')]), 'crosschop', 'mismatch before'],
		[teams(set('Floette-Mega', ['Play Rough'], {ability: 'Fairy Aura'}), SNOR(), SNOR(), CLEF(),
			[hp('p1a', 10), vol('p2a', 'spikyshield')]), 'playrough', 'mismatch before'],
		// Blaze at 40%: about 27% after the shield, so Blaze may act; at 25% and 60% the percentage decides it
		[teams(set('Charizard', ['Flare Blitz'], {ability: 'Blaze'}), SNOR(), SNOR(), CLEF(),
			[hp('p1a', 62), vol('p2a', 'spikyshield')]), 'flareblitz', 'mismatch before'],
		[teams(set('Charizard', ['Flare Blitz'], {ability: 'Blaze'}), SNOR(), SNOR(), CLEF(),
			[hp('p1a', 39), vol('p2a', 'spikyshield')]), 'flareblitz', 'computed'],
		[teams(set('Charizard', ['Flare Blitz'], {ability: 'Blaze'}), SNOR(), SNOR(), CLEF(),
			[hp('p1a', 93), vol('p2a', 'spikyshield')]), 'flareblitz', 'computed'],
	];
	for (const [setup, move, note] of cases) {
		const sit = buildSituation(setup);
		const g = guesses(sit, {attacker: 'p1a', target: 'p2a', move, hit: 1});
		assert.ok(g.compared + g.notComputed > 0, move);
		assert.equal(g.mismatches, 0, `${move} (${note}): ${JSON.stringify(g.examples[0] || null).slice(0, 500)}`);
		if (note === 'computed') assert.ok(g.compared > 0 && g.notComputed === 0, `${move}: ${g.compared} / ${g.notComputed}`);
	}
});

test('r5: the named scenarios exist and the calculator equals them', () => {
	for (const name of ['found_r5_raging_bull_noguard_spiky_shield', 'found_r5_noguard_spiky_shield_faints',
		'found_r5_noguard_spread_other_spiky_shield', 'found_r5_unaware_spiky_shield_faints', 'ab_noguard_spiky_shield_survives']) {
		const s = JSON.parse(fs.readFileSync(path.join(ROOT, 'calc/scenarios/damage_abilities', `${name}.json`), 'utf8'));
		assert.ok(s.expected.handlers.includes('condition:spikyshield'), name);
		const out = calc.damage(s.input, s.request);
		for (const f of ['kind', 'rolls', 'critRolls', 'dealt', 'critDealt', 'typeMod', 'accuracy']) {
			assert.deepEqual(out[f], s.expected[f], `${name} ${f}`);
		}
	}
});
