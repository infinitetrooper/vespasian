'use strict';
// TEST ONLY. Check 3.9a (U10), plus 3.12a-c on real positions: deterministic positions from seeded games (the
// phase's provisional teams, random and max-damage bots in turn), each a decision of one player: the two team
// previews of every game and every `every`-th decision after them. At each position the facts of that player are
// computed twice, with the true spreads (exact) and from the player's own view (production), and checked:
//   groups    which groups are present follows the C10 rules, worked out here from the battle itself: the preview
//             table at team preview only (and then no other group); in turns every other group; ownMega only
//             while the player's side has not Mega Evolved and a brought stone holder that can Mega Evolve is
//             alive; theirMega only while the opponent has not Mega Evolved (as the player saw: the '-mega' lines of
//             the log) and a stone holder of their sheet is not known to have fainted
//   targets   the Pokémon each group covers: theirToMyBench every brought, not fainted, not active Pokémon of
//             mine; myToTheirNonActive every not-active sheet entry of theirs not seen fainted, with its status
//             (seen: it has been on the field; brought: the brought count shows every unseen entry must have
//             been brought; unseen); the preview table every pair of the 6 x 6 in both directions
//   values    every exact fact equals Showdown's own result: on the battle itself for the active group (the
//             reference: kind, 16 + 16 values, the values after the damage step, type multiplier, accuracy;
//             faster / slower from Showdown's action speeds), on a copy with the what-if carried out for the
//             others (engine/src/harness/calc_whatif.js, which also checks the what-if input field by field)
//   view      every production fact agrees with the exact one: same kind, type multiplier and accuracy; its range
//             contains every roll and critical-hit roll; a certain KO in the view is certain in truth, and a KO
//             possible in truth is possible in the view
//   marker    every fact carries the marker, a marked one carries its cause and only neutral values
//             (facts.js markerProblems), and with an Illusion user possibly disguised every fact is marked 'illusion'
//   once      the facts computed a second time are identical (the preview table is computed once and is the same)
//
//   positions({positions, seed, every = 5, onProgress}) -> {positions, preview, turns, illusion, problems: {kind: n},
//     examples, facts: {exact, view, compared, notComputed, noCopy}, groupsSeen: {group: n}, passed}

const {Teams3} = require('../calc/teams3');
const {Rng} = require('../rng');
const factPath = require('../calc/index');
const {markerProblems, NEUTRAL, IDENTITY_FIELDS, FACT_GROUPS} = require('../calc/facts');
const {Reference} = require('../reference/damage');
const {referenceSpeeds} = require('../reference/speed');
const {compareDamage} = require('../calc/compare');
const {WhatIfChecker} = require('./calc_whatif');
const {gamePlans, play} = require('./calc_purity');
const {readState} = require('../calc/state');
const {Dex} = require('pokemon-showdown/dist/sim/dex');

const DEX = Dex.mod('champions');
const opposite = s => (s === 'p1' ? 'p2' : 'p1');

function sheetCanMega(set) {
	const item = DEX.items.get(set.item);
	const sp = DEX.species.get(set.species);
	return !!(item.megaStone && item.megaStone[sp.name]);
}

/** The groups the C10 rules call for at this position, from the battle (see the header). */
function expectedGroups(battle, side) {
	const opp = opposite(side);
	if (battle.requestState === 'teampreview' || battle.turn === 0) {
		return {active: false, theirToMyBench: false, myToTheirNonActive: false, preview: true, ownMega: false, theirMega: false};
	}
	const mine = battle[side];
	const ownMega = !mine.pokemon.some(p => p.species.isMega) && mine.pokemon.some(p => p.canMegaEvo && !p.fainted && p.hp > 0);
	const oppMegaSeen = battle[opp].pokemon.some(p => p.species.isMega); // Mega Evolution is shown to both players
	const faintedSeen = new Set();
	for (const p of battle[opp].pokemon) if (p.fainted) faintedSeen.add(battle[opp].team.indexOf(p.set));
	const theirMega = !oppMegaSeen && battle[opp].team.some((set, k) => {
		if (faintedSeen.has(k)) return false;
		const p = battle[opp].pokemon.find(x => x.set === set);
		return p ? p.canMegaEvo : sheetCanMega(set);
	});
	return {active: true, theirToMyBench: true, myToTheirNonActive: true, preview: false, ownMega, theirMega};
}

function positions({positions: want, seed, every = 5, calculator = null, onProgress = null}) {
	const calc = calculator || factPath.openCalculator({mode: 'verify'});
	const checker = new WhatIfChecker(calc);
	const out = {positions: 0, preview: 0, turns: 0, illusion: 0, problems: {}, examples: [],
		facts: {exact: 0, view: 0, compared: 0, notComputed: 0, noCopy: 0}, groupsSeen: {}};
	const problem = (kind, detail) => {
		out.problems[kind] = (out.problems[kind] || 0) + 1;
		if (out.examples.length < 30) out.examples.push({kind, ...detail});
	};
	const rng = new Rng(seed >>> 0);
	let gi = 0;
	while (out.positions < want) {
		const [plan] = gamePlans(rng.u32(), 1);
		plan.gameId = `fx${gi++}`;
		let decision = 0;
		play(plan, (g, side) => {
			if (out.positions >= want) return;
			const battle = g.battle;
			const atPreview = battle.requestState === 'teampreview';
			if (!atPreview && decision++ % every !== 0) return;
			out.positions++;
			if (atPreview) out.preview++;
			else out.turns++;
			const ctx = {gameId: plan.gameId, turn: battle.turn, side};
			checkPosition(calc, checker, battle, side, out, problem, ctx);
		});
		// onProgress returns true to stop at a checkpoint (formal calls and hunt slices: calc_verify.js, progress.js)
		if (onProgress && onProgress(out.positions, out) === true) break;
	}
	out.passed = out.positions >= want && Object.keys(out.problems).length === 0 && out.facts.compared > 0;
	return out;
}

function checkPosition(calc, checker, battle, side, out, problem, ctx) {
	const opp = opposite(side);
	const input = readState(battle, side, {trueSpreads: true});
	const exact = factPath.factsFromInput(calc, input, {trueSpreads: true});
	const view = factPath.computeFacts(calc, battle, side);
	const again = factPath.computeFacts(calc, battle, side);
	if (JSON.stringify(again) !== JSON.stringify(view)) problem('once', ctx);

	// groups
	const want = expectedGroups(battle, side);
	for (const f of [exact, view]) {
		for (const g of FACT_GROUPS) {
			const present = f.groups[g] !== null;
			if (present !== want[g]) problem('groups', {...ctx, group: g, present, want: want[g]});
			if (present) out.groupsSeen[g] = (out.groupsSeen[g] || 0) + 1;
		}
		for (const p of markerProblems(f)) problem('marker', {...ctx, p});
	}
	// Illusion
	const illusion = input.sides[opp].illusion;
	if (illusion) out.illusion++;
	for (const f of [exact, view]) {
		for (const x of Object.values(f.groups).filter(Boolean).flat()) {
			if (illusion && (!x.notComputed || x.notComputed.cause !== 'illusion')) problem('illusion', {...ctx, attacker: x.attacker, target: x.target, move: x.move});
			if (x.notComputed) {
				for (const [k, v] of Object.entries(x)) {
					if (IDENTITY_FIELDS.includes(k) || k === 'notComputed') continue;
					if (JSON.stringify(v) !== JSON.stringify(NEUTRAL[k])) problem('neutral', {...ctx, field: k});
				}
			}
		}
	}

	// targets and statuses (from the battle)
	if (!want.preview) {
		const mineBench = new Set();
		battle[side].pokemon.forEach(p => {
			if (!p.isActive && !p.fainted && p.hp > 0) mineBench.add(`${side}:${battle[side].team.indexOf(p.set)}`);
		});
		const sizeOf = battle.ruleTable.pickedTeamSize || 6;
		const seen = new Set();
		for (const p of battle[opp].pokemon) {
			if (p.previouslySwitchedIn > 0 || p.isActive) seen.add(battle[opp].team.indexOf(p.set));
		}
		const unseen = battle[opp].team.length - seen.size;
		const allBrought = unseen > 0 && sizeOf - seen.size === unseen;
		const theirNon = new Map();
		battle[opp].team.forEach((set, k) => {
			const p = battle[opp].pokemon.find(x => x.set === set);
			if (p && (p.isActive || (p.fainted && seen.has(k)))) return;
			theirNon.set(`${opp}:${k}`, seen.has(k) ? 'seen' : allBrought ? 'brought' : 'unseen');
		});
		for (const f of [exact, view]) {
			const benchTargets = new Set(f.groups.theirToMyBench.map(x => x.target));
			for (const t of benchTargets) if (!mineBench.has(t)) problem('benchTarget', {...ctx, target: t});
			const anyTheirs = battle[opp].active.some(p => p && !p.fainted && p.moveSlots.some(m => factPath.moveInfo(m.id).damaging));
			if (anyTheirs) for (const t of mineBench) if (!benchTargets.has(t)) problem('benchMissing', {...ctx, target: t});
			const nonTargets = new Map(f.groups.myToTheirNonActive.map(x => [x.target, x.targetStatus]));
			for (const [t, st] of nonTargets) {
				if (!theirNon.has(t)) problem('nonActiveTarget', {...ctx, target: t});
				else if (theirNon.get(t) !== st) problem('status', {...ctx, target: t, status: st, want: theirNon.get(t)});
			}
			const anyMine = battle[side].active.some(p => p && !p.fainted && p.moveSlots.some(m => factPath.moveInfo(m.id).damaging));
			if (anyMine) for (const t of theirNon.keys()) if (!nonTargets.has(t)) problem('nonActiveMissing', {...ctx, target: t});
		}
	} else {
		// the 6 x 6 table, both directions, every damaging move
		for (const f of [exact, view]) {
			const pairs = new Set(f.groups.preview.map(x => `${x.attacker}>${x.target}`));
			for (let i = 0; i < 6; i++) {
				for (let j = 0; j < 6; j++) {
					const mi = input.sides[side].mons[i], tj = input.sides[opp].mons[j];
					if (mi.moves.some(m => factPath.moveInfo(m).damaging) && !pairs.has(`${side}:${i}>${opp}:${j}`)) problem('previewPair', {...ctx, i, j});
					if (tj.moves.some(m => factPath.moveInfo(m).damaging) && !pairs.has(`${opp}:${j}>${side}:${i}`)) problem('previewPair', {...ctx, i, j, back: true});
				}
			}
		}
	}

	// values: every exact fact against Showdown
	checker.position(battle, side, input);
	let speeds = null;
	for (const x of Object.values(exact.groups).filter(Boolean).flat()) {
		out.facts.exact++;
		if (x.notComputed) { out.facts.notComputed++; continue; }
		if (x.whatIf) {
			const r = checker.check(x);
			if (r.status === 'noCopy') { out.facts.noCopy++; continue; }
			out.facts.compared++;
			if (r.status !== 'equal') problem('whatIfValues', {...ctx, group: x.group, attacker: x.attacker, target: x.target, move: x.move, diffs: r.diffs});
			continue;
		}
		const ref = new Reference(battle).damage({attacker: x.attacker, target: x.target, move: x.move});
		const cmp = compareDamage(ref, {kind: x.kind, rolls: x.rolls, critRolls: x.critRolls, dealt: x.dealt, critDealt: x.critDealt,
			typeMod: x.typeMod, accuracy: x.accuracy, notComputed: false}, {dealt: true});
		out.facts.compared++;
		if (!cmp.counted || !cmp.equal) problem('activeValues', {...ctx, attacker: x.attacker, target: x.target, move: x.move, reason: cmp.reason, diffs: (cmp.diffs || []).slice(0, 3)});
		if (x.faster && !x.faster.notComputed) {
			if (!speeds) speeds = referenceSpeeds(battle);
			const a = speeds.speeds[x.attacker], t = speeds.speeds[x.target];
			if ((a.actionSpeed > t.actionSpeed ? 1 : 0) !== x.faster.faster || (a.actionSpeed < t.actionSpeed ? 1 : 0) !== x.faster.slower) {
				problem('activeSpeed', {...ctx, attacker: x.attacker, target: x.target, faster: x.faster, a, t});
			}
		}
	}

	// the view against the truth
	const key = x => `${x.group}|${x.attacker}|${x.target}|${x.move}`;
	const truth = new Map(Object.values(exact.groups).filter(Boolean).flat().map(x => [key(x), x]));
	for (const v of Object.values(view.groups).filter(Boolean).flat()) {
		out.facts.view++;
		const t = truth.get(key(v));
		if (!t) { problem('viewWithoutExact', {...ctx, k: key(v)}); continue; }
		if (v.notComputed || t.notComputed || t.rolls === null) continue;
		const bad = [];
		if (v.kind !== t.kind) bad.push('kind');
		if (v.typeMod !== t.typeMod) bad.push('typeMod');
		if (v.accuracy !== t.accuracy) bad.push('accuracy');
		if (t.kind === 'damage' && v.range) {
			if (!t.rolls.every(r => r >= v.range.lo && r <= v.range.hi)) bad.push('range');
			if (!t.critRolls.every(r => r >= v.range.critLo && r <= v.range.critHi)) bad.push('critRange');
		}
		if (v.certainKO && !t.certainKO) bad.push('certainKO');
		if (t.possibleKO && !v.possibleKO) bad.push('possibleKO');
		if (bad.length) problem('view', {...ctx, k: key(v), bad, view: {range: v.range, certainKO: v.certainKO, possibleKO: v.possibleKO}, exact: {certainKO: t.certainKO, possibleKO: t.possibleKO}});
	}
}

module.exports = {positions, expectedGroups};
