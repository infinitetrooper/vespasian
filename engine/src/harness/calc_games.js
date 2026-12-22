'use strict';
// TEST ONLY. The real-game harness of checks 3.2-3.5 and 3.9b (U4: the skeleton and check 3.2a; the other parts
// are built by later units and are reported as not built until then).
//
// run({games, seed, sources = ['random', 'maxdamage'], calculator = 'verify', progressPath?, progressEveryS = 60,
//      check = '3.2', whatifPerGroup = 2, whatifMega = 6, whatifPreview = 12}) -> Promise<summary>
//   Plays `games` games with the phase's provisional teams (engine/src/calc/teams3.js: Showdown's Champions
//   random-doubles sets for pool species, spreads from the stats table, 10% unusual [C17]) between two bots of
//   one source (alternating over `sources`), driven through the engine's own Game (engine/src/game.js).
//   3.2a: at the start of every move action (Showdown's battle.runAction for a 'move' action, as Phase 0's
//   inv08_facts.js hooked it), the attacker's move against every other standing active Pokémon is computed by the
//   calculator (production path: the state reader for the attacker's player with true spreads known, pack, the
//   napi-rs binding) and by the reference (Showdown's own damage function on a copy), and compared exactly (16
//   values + 16 critical-hit values, kind, type multiplier, accuracy). Reading the battle must not change it
//   (the battle JSON and the random-number state are checked before and after; a change is an error).
//   summary: {games, attacks: {compared, mismatches, actualAmong, notComputed, uncounted, errors, notComputedCauses,
//     examples}, dealt, ranges, speed, order, ko, accuracy, whatif, whatifErrors, pool: {asAttacker, asTarget}, notComputedShare,
//     notComputedIllusionOnly, notComputedIllusionAlsoOther: {count, causes}, notComputedCapShare (added at the U6-U8
//     merge: the share toward the 1% cap, Illusion-only attacks left out, C12 Illusion outside the 1% cap),
//     notBuilt: [...], passed}
//   passed is true only when every part is built and passes (a part not built yet fails the run).
//   plain: true (development only, never a formal run): items taken away and abilities replaced by ones with no
//   handler-table row (Illusion excluded), so the core formula meets real game states before handlers exist.
//   plain: 'ported' (development only, added in U6): items and abilities kept when the calculator already handles
//   them (no row, or a row ported / reviewed not affecting in calc/data/handler-table.json), else the item is
//   taken away and the ability replaced as above, so the ported rows meet real game states.
//   3.2b (U8): after the move action, the damage the target actually lost to the move's hit, read from Showdown's
//   exact-HP battle log of the same game (the player's own '|split|' line of the first '-damage' line for that
//   target with no '[from]', against its HP at the start of the action), is one of the calculator's values
//   after Showdown's damage step (dealt or critDealt: the HP cap and the Damage event, so a hit that finishes
//   the target or meets Focus Sash still counts). Only attacks the calculator computed as damage and whose
//   target lost HP to the move itself are counted: a miss, a protection, a Substitute, a move that failed or
//   called another move, and a target whose HP changed earlier in the action are left out (counted as
//   notObserved). A multi-hit move (multihit, Beat Up, smartTarget) counts only the action's first damage line
//   (hit 1, the hit predicted). Summary: attacks.actual {compared, among, notObserved, examples}; attacks.actualAmong
//   is the number of computed attacks the game does not contradict (compared minus the observed hits not among).
//   3.2c (U8): the same attacks compared with the values after the damage step too (compareDamage {dealt: true}).
//   3.3 (U11): ranges {samples, notContained, notComputed, notComputedCauses, medianWidth}: at every compared attack
//   between the two sides, the guaranteed range each player's own view gives for the opponent's hidden spread
//   contains Showdown's values with the true spread (rangeSample below).
//   3.5d (U8): the accuracy Showdown's own hitStepAccuracy used in the game for the move against each target
//   (the number passed to its accuracy roll; true when it hit without a roll; false when it failed without one:
//   a one-hit-KO move into a higher level), read live by wrapping hitStepAccuracy, equals the calculator's.
//   3.4a (U9): at the start of every move action, every standing active Pokémon's Speed, action speed and move
//   priorities from the calculator (calc.speeds, from each player's own view with true spreads known) equal the
//   reference's (engine/src/reference/speed.js: Showdown's getStat('spe'), getActionSpeed and the queue's
//   resolveAction on copies of the battle). Showdown sorts the queue again (updateSpeed, getActionSpeed,
//   queue.sort: gen >= 8) after every action that is followed by a move, so the state at the start of a move action
//   is the state its place in the queue was decided on. summary.speed: {compared (slot facts), mismatches,
//   notComputed, notComputedCauses, errors, turns, examples}.
//   3.4b (U9): the order. For the running move action A and every move action B still in the queue (both of
//   order 200, B's Pokémon standing), the calculator predicts which goes first: higher priority (the calculator's
//   priority of the move now, plus the fractional priority it gave when the action was chosen, read by wrapping
//   queue.resolveAction), then higher action speed. Showdown ran A first, so a prediction of B is a mismatch.
//   Left out, with counts (order.excluded): exact ties of priority and action speed (a random shuffle), a random
//   fractional priority (Quick Claw, Quick Draw), an action moved by After You / Quash and the like (order not
//   200), a move not in the Pokémon's move slots (Struggle), a slot the calculator did not compute. order:
//   {compared (pairs of one priority level, the plan's count), mismatches, priorityCompared, priorityMismatches
//   (pairs of different priority: an added check), live: {compared, mismatches} (an added check: the calculator's
//   priority and action speed equal the action's own priority and speed in Showdown's queue), fractional:
//   {compared, mismatches, random} (an added check: the fractional priority at choice time), excluded, examples}.
//   3.5a / 3.5b (U10): ko {hits, checked, certain, impossible, certainButSurvived, impossibleButFainted, notComputed,
//   byMode: {exact, view}, examples}. At the start of every move action, for every computed target, the KO flags of
//   the fact path (engine/src/calc/index.js koFlags / pairFact) are computed three ways: from the exact values (true
//   spreads) and from each player's own view (the guaranteed range of the opponent's hidden spread). For the move's
//   observed hit (the same first '-damage' line with no '[from]' as 3.2b; misses, protections, substitutes and later
//   hits of a multi-hit move are not hits), a certain KO whose target is still standing counts as
//   certainButSurvived, and a KO called impossible whose target fainted as impossibleButFainted; both must be 0.
//   3.9b (U10): whatif {bench, theirNonActive, ownMega, theirMega, preview: {facts, notComputed, noCopy, compared,
//   mismatches, otherRandom, speedNotComputed, notComputedCauses, examples}}. At every decision (Game.waiting) the
//   deciding player's facts are computed with the true spreads (index.js factsFromInput); every fact of each what-if
//   group is counted, and a seeded sample of the computed ones (whatifPerGroup for the two bench groups, whatifMega
//   for the Mega groups, whatifPreview at team preview) is compared with Showdown's own result on a copy of the
//   battle with the what-if carried out (engine/src/harness/calc_whatif.js: the 16 + 16 values, the values after the
//   damage step, kind, type multiplier, accuracy, faster / slower, and the what-if input itself). A fact about an
//   opponent's entry that is not in the battle (left behind at team preview) has no copy (noCopy, counted apart).
//   The sample uses its own random stream, so the games are the same with or without it.
// typechartCheck({calculator}) -> {pairs, mismatches, examples}   (3.5c, U8): every attacking type (one plain
//   damaging move per type, no handler-table row) against every pool Pokémon and every legal Mega form of one,
//   each with a plain ability and no item: the calculator's kind (immune or not) and type-effectiveness exponent
//   equal the reference's (Showdown's own damage function).

const {Game} = require('../game');
const {Teams3, poolEntry} = require('../calc/teams3');
const {RandomBot} = require('../bots/random');
const {MaxDamageBot} = require('../bots/maxdamage');
const {forBots} = require('./bot_calc');
const {spreads} = require('../spreads');
const {decide} = require('../decide');
const {Rng} = require('../rng');
const {compareDamage, Tally} = require('../calc/compare');
const {ProgressWriter} = require('../calc/progress');

const NOT_BUILT = [];

function makeBots(source, rng, calc) {
	if (source === 'maxdamage') {
		return {p1: new MaxDamageBot({seed: rng.u32(), spreads, calc}), p2: new MaxDamageBot({seed: rng.u32(), spreads, calc})};
	}
	return {p1: new RandomBot({seed: rng.u32()}), p2: new RandomBot({seed: rng.u32()})};
}

function loadCalculator(calculator) {
	if (calculator && typeof calculator === 'object') return calculator;
	if (calculator === 'verify') return require('../calc/binding').load({mode: 'verify'});
	throw new Error(`calc_games: unknown calculator ${JSON.stringify(calculator)}`);
}

const slotOf = p => p.side.id + 'abcdef'[p.position];

function run({games, seed, sources = ['random', 'maxdamage'], calculator = 'verify', progressPath = null, progressEveryS = 60,
	check = '3.2', plain = false, whatifPerGroup = 2, whatifMega = 6, whatifPreview = 12} = {}) {
	return Promise.resolve().then(() => runSync({games, seed, sources, calculator, progressPath, progressEveryS, check, plain,
		whatifPerGroup, whatifMega, whatifPreview}));
}

/** Development only (plain: true): the same sets with every item taken away and every ability replaced by one
 * with no handler-table row, so the core formula is compared through real game states before handlers exist. */
function plainTeam(team, rng, ported = false) {
	const fs = require('node:fs');
	const path = require('node:path');
	const {Dex} = require('pokemon-showdown');
	const rows = new Set(JSON.parse(fs.readFileSync(path.resolve(__dirname, '..', '..', '..', 'calc/data/handler-rows.json'), 'utf8'))
		.rows.map(r => `${r.kind}:${r.id}`));
	const dex = Dex.mod('champions');
	const plainAbilities = dex.abilities.all().filter(a => a.exists && !a.isNonstandard && a.id !== 'noability' &&
		!rows.has(`ability:${a.id}`) && a.id !== 'illusion').map(a => a.name).sort();
	if (!ported) return team.map(set => ({...set, item: '', ability: plainAbilities[rng.int(plainAbilities.length)]}));
	const handled = new Set(JSON.parse(fs.readFileSync(path.resolve(__dirname, '..', '..', '..', 'calc/data/handler-table.json'), 'utf8'))
		.rows.filter(r => r.status === 'ported' || r.status === 'not_affecting').map(r => `${r.kind}:${r.id}`));
	const ok = (kind, name) => {
		const key = `${kind}:${String(name || '').toLowerCase().replace(/[^a-z0-9]+/g, '')}`;
		return !rows.has(key) || handled.has(key);
	};
	return team.map(set => {
		const ability = ok('ability', set.ability) && dex.abilities.get(set.ability).id !== 'illusion' ? set.ability :
			plainAbilities[rng.int(plainAbilities.length)];
		return {...set, item: ok('item', set.item) ? set.item : '', ability};
	});
}

function runSync({games, seed, sources, calculator, progressPath, progressEveryS, check, plain, whatifPerGroup = 2,
	whatifMega = 6, whatifPreview = 12}) {
	if (!(Number.isInteger(games) && games >= 1)) throw new Error(`calc_games: bad games ${games}`);
	if (!Number.isFinite(seed)) throw new Error('calc_games: a numeric seed is required');
	if (typeof sources === 'string') sources = sources.split(',');
	const {Reference} = require('../reference/damage');
	const calc = loadCalculator(calculator);
	const botCalc = forBots(calculator !== 'verify', calc);
	const rng = new Rng(seed);
	const teams = new Teams3({seed: rng.u32()});
	const tally = new Tally();
	const illusion = {only: 0, alsoOther: 0, otherCauses: {}};
	const dealtTally = new Tally();
	const among = {compared: 0, among: 0, notObserved: 0, examples: []};
	const acc = {compared: 0, mismatches: 0, examples: []};
	const pool = {asAttacker: {}, asTarget: {}};
	// 3.5a / 3.5b (U10)
	const factPath = require('../calc/index');
	const ko = {hits: 0, checked: 0, certain: 0, impossible: 0, certainButSurvived: 0, impossibleButFainted: 0,
		notComputed: 0, byMode: {exact: 0, view: 0}, examples: []};
	// 3.9b (U10)
	const {WhatIfChecker} = require('./calc_whatif');
	const wiRng = new Rng((seed ^ 0x5bd1e995) >>> 0);
	const WI_GROUPS = {theirToMyBench: 'bench', myToTheirNonActive: 'theirNonActive', ownMega: 'ownMega', theirMega: 'theirMega',
		preview: 'preview'};
	const whatif = Object.fromEntries(Object.values(WI_GROUPS).map(g => [g, {facts: 0, notComputed: 0, noCopy: 0, compared: 0,
		mismatches: 0, otherRandom: 0, speedNotComputed: 0, notComputedCauses: {}, examples: []}]));
	const wiChecker = new WhatIfChecker(calc);
	let wiErrors = 0;
	const prog = progressPath ? new ProgressWriter(progressPath, {check, runSeed: seed, target: games,
		buildHash: calc.buildHash ? calc.buildHash() : null, everyS: progressEveryS}) : null;
	const count = (m, k) => { m[k] = (m[k] || 0) + 1; };
	// 3.4a / 3.4b (U9)
	const {referenceSpeeds} = require('../reference/speed');
	const sp = {compared: 0, mismatches: 0, notComputed: 0, notComputedCauses: {}, errors: 0, turns: new Set(), examples: []};
	const ord = {compared: 0, mismatches: 0, priorityCompared: 0, priorityMismatches: 0, live: {compared: 0, mismatches: 0},
		fractional: {compared: 0, mismatches: 0, random: 0}, excluded: {tie: 0, random: 0, prioritized: 0, noRecord: 0,
			moveNotInSet: 0, notComputed: 0}, examples: []};
	const spExample = x => { if (sp.examples.length < 20) sp.examples.push(x); };
	const ordExample = x => { if (ord.examples.length < 20) ord.examples.push(x); };
	const samePriority = (a, b) => !!a && !!b && a.priority === b.priority && a.fractional === b.fractional;

	/** 3.4a and 3.4b at the start of the move action `action` (see the header). */
	function onSpeed(battle, action, gameId, fractionalOf) {
		const context = {gameId, turn: battle.turn, slot: slotOf(action.pokemon), move: action.move && action.move.id};
		const before = JSON.stringify(battle.toJSON());
		const seedBefore = battle.prng.getSeed().toString();
		const own = {};
		try {
			const ref = referenceSpeeds(battle);
			for (const side of ['p1', 'p2']) {
				const out = calc.speeds(readInput(battle, side));
				for (const slot of Object.keys(ref.speeds)) {
					const c = out.speeds[slot];
					const pc = out.priority[slot];
					if (!c || c.notComputed || !pc || pc.notComputed) {
						sp.notComputed++;
						const cause = String((c && c.notComputed && c.notComputed.cause) || (pc && pc.notComputed && pc.notComputed.cause) ||
							'no answer for the slot');
						sp.notComputedCauses[cause] = (sp.notComputedCauses[cause] || 0) + 1;
						continue;
					}
					sp.compared++;
					sp.turns.add(`${gameId}:${battle.turn}`);
					const rp = ref.priority[slot];
					const keys = new Set([...Object.keys(rp), ...Object.keys(pc)]);
					const bad = c.stat !== ref.speeds[slot].stat || c.actionSpeed !== ref.speeds[slot].actionSpeed ||
						[...keys].some(k => !samePriority(rp[k], pc[k]));
					if (bad) {
						sp.mismatches++;
						spExample({...context, viewer: side, of: slot, ref: {speed: ref.speeds[slot], priority: rp}, calc: {speed: c, priority: pc}});
					}
					if (slot.startsWith(side)) own[slot] = {speed: c, priority: pc};
				}
			}
		} catch (e) {
			sp.errors++;
			spExample({...context, error: String(e && e.message)});
			return;
		} finally {
			if (JSON.stringify(battle.toJSON()) !== before || battle.prng.getSeed().toString() !== seedBefore) {
				sp.errors++;
				spExample({...context, error: 'reading the battle for the speed comparison changed it'});
			}
		}
		// 3.4b: the running action against every move action still queued
		const predicted = (a) => {
			const o = own[slotOf(a.pokemon)];
			if (!o) return {excluded: 'notComputed'};
			const id = a.move && a.move.id;
			if (!id || !o.priority[id]) return {excluded: 'moveNotInSet'};
			const frac = fractionalOf(a);
			if (frac === undefined) return {excluded: 'noRecord'};
			if (frac === 'random' || o.priority[id].fractional === 'random') return {excluded: 'random'};
			return {priority: o.priority[id].priority + frac, speed: o.speed.actionSpeed};
		};
		const pa = predicted(action);
		if (!pa.excluded) {
			// an added check: the running action's own priority and speed in Showdown's queue
			ord.live.compared++;
			if (Math.abs(action.priority - pa.priority) > 1e-9 || action.speed !== pa.speed) {
				ord.live.mismatches++;
				ordExample({...context, kind: 'live', game: {priority: action.priority, speed: action.speed}, calc: pa});
			}
		}
		for (const b of battle.queue.list) {
			if (b.choice !== 'move' || !b.pokemon || !b.pokemon.isActive || b.pokemon.fainted) continue;
			if (action.order !== 200 || b.order !== 200) { ord.excluded.prioritized++; continue; }
			const pb = predicted(b);
			const ex = pa.excluded || pb.excluded;
			if (ex) { ord.excluded[ex]++; continue; }
			const pair = {...context, other: slotOf(b.pokemon), otherMove: b.move.id, ran: pa, waiting: pb};
			if (pa.priority !== pb.priority) {
				ord.priorityCompared++;
				if (pb.priority > pa.priority) { ord.priorityMismatches++; ordExample({...pair, kind: 'priority'}); }
			} else if (pa.speed === pb.speed) {
				ord.excluded.tie++;
			} else {
				ord.compared++;
				if (pb.speed > pa.speed) { ord.mismatches++; ordExample({...pair, kind: 'order'}); }
			}
		}
	}

	/** The calculator's fractional priority for a move action when it is chosen (BattleQueue.resolveAction, not
	 * mid-turn), checked against the one Showdown gave it; kept for 3.4b. */
	function onResolve(battle, a, store) {
		const slot = slotOf(a.pokemon);
		const context = {gameId: store.gameId, turn: battle.turn, slot, move: a.move && a.move.id};
		try {
			const out = calc.speeds(readInput(battle, a.pokemon.side.id));
			const pc = out.priority[slot];
			const id = a.move && a.move.id;
			if (!pc || pc.notComputed || !pc[id]) return;
			const f = pc[id].fractional;
			if (f === 'random') {
				ord.fractional.random++;
			} else {
				ord.fractional.compared++;
				if (f !== a.fractionalPriority) {
					ord.fractional.mismatches++;
					ordExample({...context, kind: 'fractional', game: a.fractionalPriority, calc: f});
				}
			}
			store.map.set(a, f);
		} catch (e) {
			sp.errors++;
			spExample({...context, error: String(e && e.message)});
		}
	}

	function onMoveAction(battle, action, gameId) {
		const attacker = action.pokemon;
		const move = action.move && action.move.id;
		if (!move) return null;
		const pending = {attacker, move, logStart: battle.log.length, targets: [], accuracy: null};
		views = new Map();
		const before = JSON.stringify(battle.toJSON());
		const seedBefore = battle.prng.getSeed().toString();
		const aSlot = slotOf(attacker);
		const input = readInput(battle, aSlot.slice(0, 2));
		for (const side of battle.sides) {
			for (const t of side.active) {
				if (!t || t === attacker || t.fainted || !t.hp) continue;
				const tSlot = slotOf(t);
				const context = {gameId, turn: battle.turn, attacker: aSlot, target: tSlot, move};
				try {
					const ref = new Reference(battle).damage({attacker: aSlot, target: tSlot, move});
					const out = calc.damage(input, {attacker: aSlot, target: tSlot, move, hit: 1});
					const cmp = compareDamage(ref, out);
					tally.add(cmp, cmp.counted && cmp.equal ? null : context);
					// C12 Illusion outside the 1% cap (added at the U6-U8 merge): an attack marked only because of a
					// possibly disguised Pokemon is counted apart; the calculator checks Illusion first, so the same
					// input with the Illusion flag cleared tells whether another cause marks it too (it then counts)
					if (cmp.notComputed && /Illusion/.test(cmp.notComputed)) {
						const plain = JSON.parse(JSON.stringify(input));
						for (const sd of Object.values(plain.sides)) sd.illusion = false;
						const again = calc.damage(plain, {attacker: aSlot, target: tSlot, move, hit: 1});
						if (again.notComputed) {
							illusion.alsoOther++;
							const c = String(again.notComputed.cause || 'no cause given');
							illusion.otherCauses[c] = (illusion.otherCauses[c] || 0) + 1;
						} else {
							illusion.only++;
						}
					}
					rangeSample(battle, aSlot, tSlot, move, ref, context); // 3.3 (U11)
					const cmpDealt = compareDamage(ref, out, {dealt: true});
					dealtTally.add(cmpDealt, cmpDealt.counted && cmpDealt.equal ? null : context);
					if (!cmp.notComputed) pending.targets.push({t, tSlot, hp: t.hp, out, context, ko: koSets(input, aSlot, tSlot, move, out, t.hp)});
					if (!cmp.notComputed) {
						count(pool.asAttacker, poolEntry(attacker.species.name) || attacker.species.name);
						count(pool.asTarget, poolEntry(t.species.name) || t.species.name);
					}
				} catch (e) {
					tally.error(e, context);
				}
			}
		}
		if (JSON.stringify(battle.toJSON()) !== before || battle.prng.getSeed().toString() !== seedBefore) {
			tally.error(new Error('reading the battle for the comparison changed it'), {gameId, turn: battle.turn});
		}
		return pending;
	}

	/**
	 * 3.5a / 3.5b (U10): the KO flags the fact path gives for this hit, from the exact values (true spreads) and from
	 * each player's own view (the guaranteed range of the opponent's hidden spread): [{mode, certainKO, possibleKO}].
	 */
	function koSets(input, aSlot, tSlot, move, out, hp) {
		const sets = [];
		const a = factPath.moveInfo(move);
		const am = input.sides[aSlot.slice(0, 2)].mons[input.sides[aSlot.slice(0, 2)].active['abcdef'.indexOf(aSlot[2])]];
		const multi = a.multi || am.ability === 'parentalbond';
		sets.push({mode: 'exact', ...factPath.koFlags(calc, {kind: out.kind, multi, dealt: out.dealt, critDealt: out.critDealt, target: {hp}})});
		const viewers = aSlot.slice(0, 2) === tSlot.slice(0, 2) ? [aSlot.slice(0, 2)] : [aSlot.slice(0, 2), tSlot.slice(0, 2)];
		for (const viewer of viewers) {
			if (!views.has(viewer)) views.set(viewer, readView(viewer));
			const f = factPath.pairFact(calc, views.get(viewer), {attacker: aSlot, target: tSlot, move, identity: {}}, viewer, {koOnly: true});
			if (f.notComputed) {
				ko.notComputed++;
				continue;
			}
			sets.push({mode: viewer, certainKO: f.certainKO, possibleKO: f.possibleKO, range: f.range});
		}
		return sets;
	}

	/** 3.2b and 3.5d, after the move action has run (see the header). */
	function afterMoveAction(battle, pending) {
		const lines = battle.log.slice(pending.logStart);
		const secret = [];
		for (let i = 0; i < lines.length; i++) {
			if (lines[i].startsWith('|split|')) {
				secret.push(lines[i + 1]);
				i += 2;
			} else {
				secret.push(lines[i]);
			}
		}
		const m = battle.dex.moves.get(pending.move);
		const multi = !!m.multihit || m.id === 'beatup' || !!m.smartTarget;
		const seen = new Set();
		const hpLines = [];
		for (const line of secret) {
			const parts = line.split('|');
			if (!['-damage', '-heal', '-sethp'].includes(parts[1])) continue;
			const slot = /^(p[1-4][a-f]): /.exec(parts[2] || '');
			if (!slot) continue;
			hpLines.push({slot: slot[1], kind: parts[1], hp: parts[3], from: parts.slice(4).some(x => x.startsWith('[from]'))});
		}
		for (const pt of pending.targets) {
			if (pt.out.kind !== 'damage') continue;
			const first = hpLines.find(x => x.slot === pt.tSlot);
			const isMoveHit = first && first.kind === '-damage' && !first.from;
			const damageIndex = isMoveHit ? hpLines.filter(x => x.kind === '-damage' && !x.from).indexOf(first) : -1;
			if (!isMoveHit || (multi && damageIndex !== 0) || seen.has(pt.tSlot)) {
				among.notObserved++;
				continue;
			}
			seen.add(pt.tSlot);
			const after = first.hp.startsWith('0') ? 0 : Number(first.hp.split('/')[0]);
			if (!Number.isInteger(after)) throw new Error(`calc_games: cannot read the HP in ${JSON.stringify(first)}`);
			const lost = pt.hp - after;
			// 3.5a / 3.5b (U10): the move's hit, checked against every KO flag computed for it
			ko.hits++;
			for (const k of pt.ko || []) {
				ko.checked++;
				ko.byMode[k.mode === 'exact' ? 'exact' : 'view']++;
				if (k.certainKO) ko.certain++;
				if (!k.possibleKO) ko.impossible++;
				const bad = (k.certainKO && after > 0) ? 'certainButSurvived' : (!k.possibleKO && after === 0) ? 'impossibleButFainted' : null;
				if (bad) {
					ko[bad]++;
					if (ko.examples.length < 20) ko.examples.push({...pt.context, kind: bad, mode: k.mode, hpBefore: pt.hp, after, range: k.range || null, dealt: pt.out.dealt, critDealt: pt.out.critDealt});
				}
			}
			among.compared++;
			const values = [...(pt.out.dealt || []), ...(pt.out.critDealt || [])];
			if (values.includes(lost)) among.among++;
			else if (among.examples.length < 20) among.examples.push({...pt.context, lost, dealt: pt.out.dealt, critDealt: pt.out.critDealt});
		}
		// 3.5d
		if (pending.accuracy) {
			for (const pt of pending.targets) {
				const live = pending.accuracy.get(pt.t);
				if (live === undefined) continue;
				acc.compared++;
				if (live !== pt.out.accuracy) {
					acc.mismatches++;
					if (acc.examples.length < 20) acc.examples.push({...pt.context, game: live, calc: pt.out.accuracy});
				}
			}
		}
	}

	// 3.3 (U11): the guaranteed range for the opponent's hidden spread, from each player's own view (no true
	// spreads): the range the attacker's player gets for a hidden target, and the one the target's player gets for
	// a hidden attacker, must contain Showdown's values with the true spread (every roll and critical-hit roll, the
	// kind; and the values after the damage step when the target is the viewer's own). Ranges the calculator marks
	// 'not computed' are counted apart.
	const ranges = {samples: 0, notContained: 0, notComputed: 0, widths: [], examples: [], notComputedCauses: {}, notComputedExamples: []};
	let views = null;
	function rangeSample(battle, aSlot, tSlot, move, ref, context) {
		if (aSlot.slice(0, 2) === tSlot.slice(0, 2)) return;
		for (const viewer of [aSlot.slice(0, 2), tSlot.slice(0, 2)]) {
			if (!views.has(viewer)) views.set(viewer, readView(viewer));
			const pair = calc.hiddenPair(views.get(viewer), {attacker: aSlot, target: tSlot, move, hit: 1}, {row: null, range: true});
			if (!pair.hidden) continue;
			const r = pair.range;
			if (!r || r.notComputed) {
				ranges.notComputed++;
				const c = String((r && r.notComputed && r.notComputed.cause) || (pair.notComputed && pair.notComputed.cause) || 'no range');
				ranges.notComputedCauses[c] = (ranges.notComputedCauses[c] || 0) + 1;
				if (ranges.notComputedExamples.length < 20) ranges.notComputedExamples.push({...context, viewer, cause: c, hidden: pair.hidden || null});
				continue;
			}
			ranges.samples++;
			let ok = r.kind === ref.kind;
			if (ok && ref.kind === 'damage') {
				ok = ref.rolls.every(x => x >= r.lo && x <= r.hi) && ref.critRolls.every(x => x >= r.critLo && x <= r.critHi);
				if (ok && r.dealt && ref.dealt) {
					ok = ref.dealt.every(x => x >= r.dealt.lo && x <= r.dealt.hi) &&
						ref.critDealt.every(x => x >= r.dealt.critLo && x <= r.dealt.critHi);
				}
				ranges.widths.push(r.hi - r.lo);
			}
			if (!ok) {
				ranges.notContained++;
				if (ranges.examples.length < 20) ranges.examples.push({...context, viewer, range: r, ref: {kind: ref.kind, rolls: ref.rolls, critRolls: ref.critRolls}});
			}
		}
	}

	let readInput = null, readView = null;
	for (let gi = 0; gi < games; gi++) {
		const gameSeed = rng.u32();
		let t1 = teams.next(), t2 = teams.next();
		if (plain) {
			const prng = new Rng(gameSeed ^ 0x9e3779b9);
			t1 = plainTeam(t1, prng, plain === 'ported');
			t2 = plainTeam(t2, prng, plain === 'ported');
		}
		const source = sources[gi % sources.length];
		const bots = makeBots(source, new Rng(rng.u32()), botCalc);
		const g = new Game({gameId: `cg${gi}`, seed: gameSeed, teams: {p1: t1, p2: t2}});
		readInput = (battle, side) => g.factInput(side, {trueSpreads: true});
		readView = side => g.factInput(side);
		const battle = g.battle;
		const orig = battle.runAction;
		let current = null;
		// 3.4b: the calculator's fractional priority of each move action when it is chosen
		const fractional = {gameId: g.gameId, map: new WeakMap()};
		const origResolve = battle.queue.resolveAction;
		battle.queue.resolveAction = function (choice, midTurn = false) {
			const out = origResolve.call(this, choice, midTurn);
			if (!midTurn) for (const a of out) if (a.choice === 'move' && a.pokemon) onResolve(battle, a, fractional);
			return out;
		};
		battle.runAction = function (action) {
			let pending = null;
			if (action.choice === 'move' && action.pokemon && !action.pokemon.fainted && action.pokemon.isActive) {
				onSpeed(this, action, g.gameId, a => fractional.map.get(a));
				pending = onMoveAction(this, action, g.gameId);
			}
			current = pending;
			const r = orig.call(this, action);
			current = null;
			if (pending) {
				try {
					afterMoveAction(this, pending);
				} catch (e) {
					tally.error(e, {gameId: g.gameId, turn: this.turn});
				}
			}
			return r;
		};
		// 3.5d: the accuracy Showdown used, per target, for the action's own move by its own user
		const origAcc = battle.actions.hitStepAccuracy;
		battle.actions.hitStepAccuracy = function (targets, pokemon, move) {
			const p = current;
			if (!p || p.accuracy || pokemon !== p.attacker || move.id !== p.move) return origAcc.call(this, targets, pokemon, move);
			const rolls = new Map();
			const origChance = battle.randomChance;
			battle.randomChance = function (num, den) {
				if (den === 100 && battle.activeTarget && !rolls.has(battle.activeTarget)) rolls.set(battle.activeTarget, num);
				return origChance.call(this, num, den);
			};
			let results;
			try {
				results = origAcc.call(this, targets, pokemon, move);
			} finally {
				battle.randomChance = origChance;
			}
			p.accuracy = new Map();
			targets.forEach((t, i) => p.accuracy.set(t, rolls.has(t) ? rolls.get(t) : results[i] === true));
			return results;
		};
		while (!g.ended) {
			for (const side of g.waiting()) {
				try {
					whatIfSample(g, side);
				} catch (e) {
					wiErrors++;
					tally.error(e, {gameId: g.gameId, turn: g.battle.turn, part: '3.9b'});
				}
				decide(g, side, bots[side]);
				if (g.ended) break;
			}
		}
		if (prog) {
			prog.update(gi + 1, progressCounts());
			if (prog.stopped) break; // checkpoint stop (formal calls and hunt slices): the summary below covers the games played
		}
	}
	/** The progress line's counts: every quantity a zero-tolerance check of this run needs at 0 (3.2a-c, 3.3,
	 *  3.4a/b, 3.5a/b/d, 3.9b), so a watcher sees the first one at once, and `situations`: the attacks compared or
	 *  marked so far (the formal call's 100,000-situation checkpoints count these, not games). */
	function progressCounts() {
		const s = tally.summary;
		const d = dealtTally.summary;
		const wi = Object.values(whatif).reduce((n, w) => n + w.mismatches, 0);
		return {mismatches: s.mismatches + speedMismatches() + d.mismatches + (among.compared - among.among) + acc.mismatches +
			ranges.notContained + ko.certainButSurvived + ko.impossibleButFainted + wi,
		errors: s.errors + s.uncounted + sp.errors + d.uncounted, situations: s.compared + s.notComputed};
	}
	/** 3.9b (U10): at a decision, the deciding player's what-if facts (exact: true spreads), a sample compared. */
	function whatIfSample(g, side) {
		const input = g.factInput(side, {trueSpreads: true});
		const f = factPath.factsFromInput(calc, input, {trueSpreads: true});
		wiChecker.position(g.battle, side, input);
		for (const [grp, name] of Object.entries(WI_GROUPS)) {
			const list = f.groups[grp];
			if (!list) continue;
			const w = whatif[name];
			const computed = [];
			for (const x of list) {
				w.facts++;
				if (x.notComputed) {
					w.notComputed++;
					w.notComputedCauses[x.notComputed.cause] = (w.notComputedCauses[x.notComputed.cause] || 0) + 1;
				} else {
					computed.push(x);
				}
			}
			// a seeded sample of the computed facts; a fact about an opponent's entry not in the battle (noCopy: no copy
			// can carry it out) is counted and does not use up the sample
			const want = grp === 'preview' ? whatifPreview : grp.endsWith('Mega') ? whatifMega : whatifPerGroup;
			let done = 0;
			while (done < want && computed.length) {
				const x = computed.splice(wiRng.int(computed.length), 1)[0];
				const r = wiChecker.check(x);
				if (r.status === 'noCopy') { w.noCopy++; continue; }
				done++;
				w.compared++;
				if (r.otherRandom) w.otherRandom++;
				if (r.speedNotComputed) w.speedNotComputed++;
				if (r.status !== 'equal') {
					w.mismatches++;
					if (w.examples.length < 10) {
						w.examples.push({gameId: g.gameId, turn: g.battle.turn, side, attacker: x.attacker, target: x.target, move: x.move,
							whatIf: x.whatIf, diffs: r.diffs});
					}
				}
			}
		}
	}

	function speedMismatches() {
		return sp.mismatches + ord.mismatches + ord.priorityMismatches + ord.live.mismatches + ord.fractional.mismatches;
	}
	const s = tally.summary;
	const played = prog && prog.stopped ? prog.stopped.done : games;
	if (prog) prog.close(played, progressCounts());
	const speed = {compared: sp.compared, mismatches: sp.mismatches, notComputed: sp.notComputed, notComputedCauses: sp.notComputedCauses,
		errors: sp.errors, turns: sp.turns.size, examples: sp.examples};
	const speedPassed = sp.compared > 0 && sp.errors === 0 && speedMismatches() === 0;
	const d = dealtTally.summary;
	// actualAmong: the computed attacks the game does not contradict (the target lost HP to the move's hit and
	// that amount is one of the values, or the game shows no such hit for that target: a miss, a target the move
	// was not aimed at, a protection...); `actual` gives the strict counts of 3.2b (decisions.md, "Made during
	// build", U8 "3.2b counts")
	const attacks = {compared: s.compared, mismatches: s.mismatches, actualAmong: s.compared - (among.compared - among.among),
		actual: {compared: among.compared, among: among.among, notObserved: among.notObserved, examples: among.examples},
		notComputed: s.notComputed,
		uncounted: s.uncounted, errors: s.errors, notComputedCauses: s.notComputedCauses, examples: s.examples};
	const total = s.compared + s.notComputed;
	const attacksPassed = s.passed && among.among === among.compared && d.passed && acc.mismatches === 0;
	const koPassed = ko.checked > 0 && ko.certainButSurvived === 0 && ko.impossibleButFainted === 0;
	const whatifPassed = wiErrors === 0 && Object.values(whatif).every(w => w.mismatches === 0) &&
		Object.values(whatif).some(w => w.compared > 0);
	return {
		games: played, attacks, attacksPassed,
		dealt: {compared: d.compared, mismatches: d.mismatches, uncounted: d.uncounted, examples: d.examples},
		ranges: rangeSummary(ranges), speed, order: ord, speedPassed, ko,
		accuracy: {compared: acc.compared, mismatches: acc.mismatches, examples: acc.examples}, whatif, whatifErrors: wiErrors, pool,
		notComputedShare: total ? s.notComputed / total : 0,
		// 3.12 with the user decision "C12 Illusion outside the 1% cap": the share that counts toward the cap
		// (every 'not computed' attack except those marked only for Illusion), and the Illusion-only count apart
		notComputedIllusionOnly: illusion.only,
		notComputedIllusionAlsoOther: {count: illusion.alsoOther, causes: illusion.otherCauses},
		notComputedCapShare: total ? (s.notComputed - illusion.only) / total : 0,
		notBuilt: NOT_BUILT.slice(),
		koPassed, whatifPassed,
		passed: attacksPassed && speedPassed && ranges.notContained === 0 && ranges.samples > 0 && koPassed && whatifPassed &&
			NOT_BUILT.length === 0,
		teams: teams.stats,
	};
}

/**
 * Debugging and tests (added after formal run 2): play game `gi` of a run with this seed again, exactly as runSync
 * plays it (the same teams, game seed and bots; the earlier games are skipped, their draws taken), with hooks:
 * onAction(battle, action, game) before each action Showdown runs, onDecision(game, side) before each decision.
 * Returns the finished Game. runSync's checks only read the battle (they verify it), so the game is the same.
 */
function replayGame(seed, gi, {onAction = null, onDecision = null} = {}) {
	const rng = new Rng(seed);
	const teams = new Teams3({seed: rng.u32()});
	const sources = ['random', 'maxdamage'];
	for (let i = 0; i <= gi; i++) {
		const gameSeed = rng.u32();
		const t1 = teams.next(), t2 = teams.next();
		const bots = makeBots(sources[i % sources.length], new Rng(rng.u32()), forBots(true));
		if (i < gi) continue;
		const g = new Game({gameId: `cg${i}`, seed: gameSeed, teams: {p1: t1, p2: t2}});
		const orig = g.battle.runAction;
		g.battle.runAction = function (action) {
			if (onAction) onAction(this, action, g);
			return orig.call(this, action);
		};
		while (!g.ended) {
			for (const side of g.waiting()) {
				if (onDecision) onDecision(g, side);
				decide(g, side, bots[side]);
				if (g.ended) break;
			}
		}
		return g;
	}
	return null;
}

/** 3.3 (U11): the range samples' summary (median width: information only). */
function rangeSummary(r) {
	const w = r.widths.slice().sort((a, b) => a - b);
	return {samples: r.samples, notContained: r.notContained, notComputed: r.notComputed, notComputedCauses: r.notComputedCauses,
		medianWidth: w.length ? w[w.length >> 1] : null, examples: r.examples, notComputedExamples: r.notComputedExamples};
}

/** 3.5c (U8): see the header. */
function typechartCheck({calculator = 'verify'} = {}) {
	const fs = require('node:fs');
	const path = require('node:path');
	const {Dex} = require('pokemon-showdown');
	const {buildSituation} = require('../calc/gen/situation');
	const {Reference} = require('../reference/damage');
	const {loadTable} = require('../spreads');
	const calc = loadCalculator(calculator);
	const dex = Dex.mod('champions');
	const inData = x => x && x.exists && !x.isNonstandard;
	const rows = new Set(JSON.parse(fs.readFileSync(path.resolve(__dirname, '..', '..', '..', 'calc/data/handler-rows.json'), 'utf8'))
		.rows.map(r => `${r.kind}:${r.id}`));
	// one plain damaging move per type: single target, a base power, no handler-table row and no special data
	const moves = {};
	for (const m of dex.moves.all().filter(inData).sort((a, b) => (a.id < b.id ? -1 : 1))) {
		if (m.category === 'Status' || m.target !== 'normal' || !m.basePower || rows.has(`move:${m.id}`)) continue;
		if (m.multihit || m.ohko || m.damage || m.damageCallback || m.basePowerCallback || m.overrideOffensiveStat ||
			m.overrideDefensivePokemon || m.overrideOffensivePokemon || m.overrideDefensiveStat || m.ignoreImmunity ||
			m.selfdestruct || m.flags.charge || m.flags.recharge) continue;
		if (!moves[m.type]) moves[m.type] = m.id;
	}
	const types = dex.types.names().filter(t => t !== 'Stellar');
	for (const t of types) if (!moves[t]) throw new Error(`typechartCheck: no plain move of type ${t}`);
	const PLAIN = 'Run Away';
	const mk = (species, moveList, item = '') => ({name: '', species, item, ability: PLAIN, moves: moveList, nature: 'Serious', gender: '',
		evs: {hp: 2, atk: 32, def: 0, spa: 0, spd: 0, spe: 32}, ivs: {hp: 31, atk: 31, def: 31, spa: 31, spd: 31, spe: 31}, level: 50});
	const fill = [mk('Pikachu', ['Thunderbolt']), mk('Raichu', ['Thunderbolt'])];
	const attacker = mk('Snorlax', ['Body Slam']);
	const defenders = [];
	for (const name of [...loadTable().pool].sort()) {
		const sp = dex.species.get(name);
		defenders.push({label: sp.name, set: mk(sp.name, ['Protect']), steps: []});
		for (const f of sp.otherFormes || []) {
			const mega = dex.species.get(f);
			if (!inData(mega) || !mega.isMega || !mega.requiredItem || !inData(dex.items.get(mega.requiredItem))) continue;
			defenders.push({label: mega.name, set: mk(sp.name, ['Protect'], mega.requiredItem),
				steps: [{op: 'mega', slot: 'p2a'}, {op: 'ability', slot: 'p2a', ability: PLAIN}]});
		}
	}
	let pairs = 0, mismatches = 0;
	const examples = [];
	for (const dfd of defenders) {
		const {game, battle} = buildSituation({seed: 1, p1: [attacker, mk('Clefable', ['Moonblast']), ...fill],
			p2: [dfd.set, mk('Clefable', ['Moonblast']), ...fill], steps: dfd.steps});
		if (dfd.steps.length && !battle.sides[1].active[0].species.isMega) throw new Error(`typechartCheck: ${dfd.label} did not Mega Evolve`);
		const input = game.factInput('p1', {trueSpreads: true});
		for (const type of types) {
			const req = {attacker: 'p1a', target: 'p2a', move: moves[type], hit: 1};
			const ref = new Reference(battle).damage(req);
			const out = calc.damage(input, req);
			pairs++;
			const ok = !out.notComputed && out.kind === ref.kind && out.typeMod === ref.typeMod;
			if (!ok) {
				mismatches++;
				if (examples.length < 20) {
					examples.push({defender: dfd.label, type, move: moves[type], ref: {kind: ref.kind, typeMod: ref.typeMod},
						calc: {kind: out.kind, typeMod: out.typeMod, notComputed: out.notComputed}});
				}
			}
		}
	}
	return {pairs, mismatches, defenders: defenders.length, moves, examples};
}

module.exports = {run, typechartCheck, NOT_BUILT, replayGame};
