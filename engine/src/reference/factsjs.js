'use strict';
// TEST ONLY (U12). The U10/U11 JavaScript fact path, kept unchanged as the form the Rust fact assembly
// (calc/core/src/facts.rs and whatif.rs, called through engine/src/calc/index.js) is compared with: the same facts,
// value for value and cause for cause, on every decision of real games (engine/test/calc_rustfacts.test.js and the
// dev comparison engine/src/harness/calc_rustfacts.js). Production never loads it. Two changes since U10, made in
// both forms: koFlags reads the range's values after the damage step only when the target's exact HP is known (a
// hidden target's HP is not: see decisions.md, "Made during build", row "Phase 3 U12 KO flags of a hidden target
// with an HP-dependent move"), and the exports below.
//
// Was: the production fact path [C10, C11, C12] (U10; decisions.md, "Made during build", rows "Phase 3 U10 ..."). It
// reads the battle once through the state reader (a read only: no copy, no event, no random draw; 3.6a) and
// computes every fact from that plain input with the Rust calculator. It loads no reference, no Smogon
// calculator and none of Showdown's battle code (3.0e): Showdown's Dex (data only) is all it uses of Showdown.
//
//   openCalculator({mode = 'production' | 'verify', ...}) -> calc        binding.load with its manifest checks
//   computeFacts(calc, battle, side, opts) -> facts                      readState, then factsFromInput
//   factsFromInput(calc, input, opts) -> facts
//     opts: trueSpreads (TEST ONLY: the exact facts with every spread known), narrowing (the viewer's
//     Narrowing, engine/src/calc/narrow.js: the remaining buckets of each opponent entry), table (the bucket
//     table), teamSize (the number of Pokémon each player brings; read from the format when not given), packed
//     (U12: pack.packState(input), when the caller has already packed this input; each input of one call is
//     packed once and nothing is kept after the call)
//   facts: {side, turn, preview, groups: {active, theirToMyBench, myToTheirNonActive, preview, ownMega, theirMega}}
//     a group that does not apply now is null (see the group rules below); otherwise a list of facts.
//   pairFact(calc, input, pair, opts) -> fact     one fact (exported for the harnesses: 3.5a/b compute the flags at
//     the move action through it)
//   koFlags(...)  the certain / possible KO rule (see below)
//
// Groups [C10] (side = the viewer, opp = the other player; "standing" = on the field and not fainted):
//   active              each of my standing actives' damaging moves against each of their standing actives, and
//                       theirs against mine
//   theirToMyBench      each of their standing actives' damaging moves against each of my brought, not fainted,
//                       not active Pokémon, placed in my active position (whatif.choosePos: the first empty or
//                       fainted one, else the first)
//   myToTheirNonActive  each of my standing actives' damaging moves against each of their not fainted, not active
//                       sheet entries, placed in their active position the same way; targetStatus 'seen' (it has
//                       been on the field), 'brought' (the brought count shows every unseen entry must have been
//                       brought) or 'unseen'
//   preview             at team preview only: each of my six against each of their six, both directions, each
//                       placed in its side's first position
//   ownMega / theirMega while that side's Mega is unused: its stone holder (alive; mine: brought) Mega Evolved in
//                       its position (placed first when not active), its damaging moves against the other side's
//                       standing actives and theirs against it
//   At team preview only `preview` applies; in turns every group but `preview`. A what-if (placing, Mega
//   Evolving: engine/src/calc/whatif.js) that cannot be made exact makes its facts 'not computed' with its cause.
//
// One fact: identity {attacker, target, move, group, targetStatus, whatIf} (attacker / target: the slot, e.g. 'p1a',
// for a Pokémon on the field as it is; 'p1:3' (side and sheet index) for the what-if Pokémon), the marker
// notComputed (false, or {cause} with every value field neutral, facts.js NEUTRAL), and the values:
//   kind        the calculator's kind (damage, immune, nodamage, cannot, mixed)
//   range       {lo, hi, critLo, critHi, dealt: {lo, hi, critLo, critHi} | null}: the guaranteed range over every
//               legal spread of the opponent's hidden Pokémon [C11] (exact facts: the lowest and highest of the
//               16 rolls); dealt: after Showdown's damage step, when the target's exact HP is known
//   rolls, critRolls, dealt, critDealt   the 16 values each, when every spread involved is known (the test-only
//               trueSpreads mode); null otherwise
//   certainKO, possibleKO   (koFlags) certain: the move's hit faints the target in every roll, critical or not, for
//               every legal spread; possible: some roll of some legal spread can faint it (a multi-hit move: always,
//               its later hits are not computed one by one). Both false for a move that cannot damage.
//   prob        {certainKO, possibleKO}: the usage-weighted probability over the remaining buckets [C11] (exact
//               facts: 1 or 0), or {notComputed: {cause}}
//   accuracy, typeMod   the calculator's
//   faster      {faster, slower}: the probability that the attacker moves before / after the target by Speed alone
//               (Trick Room counted; an exact tie is neither), or {notComputed: {cause}}
//   multiHit    whether the move hits more than once (a multi-hit move, or Parental Bond)
// Illusion [C12]: while the opponent's sheet holds an Illusion user not known to have fainted, every fact (each
// involves one of their Pokémon) is 'not computed' with the cause 'illusion'.

const {Dex} = require('pokemon-showdown/dist/sim/dex');
const binding = require('../calc/binding');
const pack = require('../calc/pack');
const {readState} = require('../calc/state');
const {NEUTRAL, FACT_GROUPS} = require('../calc/facts');
const odds = require('../calc/odds');
const {CalcSpeedSource} = require('../calc/speedsource');
const W = require('../calc/whatif');
const {FORMAT_ID} = require('../config');

const DEX = Dex.mod('champions');
const LETTERS = 'abcdef';
const opposite = s => (s === 'p1' ? 'p2' : 'p1');

let pickedSize = null;
function formatTeamSize() {
	if (pickedSize === null) {
		const rt = Dex.formats.getRuleTable(Dex.formats.get(FORMAT_ID, true));
		pickedSize = rt.pickedTeamSize || 6;
	}
	return pickedSize;
}

function openCalculator(opts = {}) {
	return binding.load(opts);
}

function computeFacts(calc, battle, side, opts = {}) {
	const input = readState(battle, side, {trueSpreads: !!opts.trueSpreads});
	return factsFromInput(calc, input, opts);
}

const moveCache = new Map();
function moveInfo(id) {
	let m = moveCache.get(id);
	if (!m) {
		const d = DEX.moves.get(id);
		m = {id: d.id, exists: d.exists, damaging: d.exists && d.category !== 'Status', multi: !!d.multihit || d.id === 'beatup' ||
			!!d.smartTarget, ignoreAbility: !!d.ignoreAbility};
		moveCache.set(id, m);
	}
	return m;
}

const slotMon = (input, slot) => {
	const sd = input.sides[slot.slice(0, 2)];
	const k = sd.active[LETTERS.indexOf(slot[2])];
	return k === null || k === undefined ? null : sd.mons[k];
};

function standingSlots(input, s) {
	const out = [];
	input.sides[s].active.forEach((k, pos) => {
		if (k !== null && k !== undefined && W.standing(input.sides[s].mons[k])) out.push(s + LETTERS[pos]);
	});
	return out;
}

function marked(identity, cause) {
	return {...identity, notComputed: {cause}, ...NEUTRAL};
}

// ---- KO flags ----

const MOLD_BREAKERS = new Set(['moldbreaker', 'teravolt', 'turboblaze']);

function itemWorks(input, m) {
	if ((input.field.pseudoWeather || []).some(x => x.id === 'magicroom')) return false;
	if (m.volatiles.some(v => v.id === 'embargo')) return false;
	return m.ability !== 'klutz';
}

/**
 * The listed survive-at-1-HP effects of the damage step (the handler table's Damage rows: Focus Sash, Sturdy,
 * Endure, Disguise, Focus Band) and a substitute in the way. certain: a single hit cannot faint the target;
 * maybe: it might not (used to keep a certain KO false).
 */
function survives(input, attacker, target, move) {
	const full = target.hp !== null && target.maxhp !== null ? target.hp === target.maxhp : target.hpPercent === 100;
	const sash = full && target.item === 'focussash' && itemWorks(input, target);
	const sturdy = full && target.ability === 'sturdy' && !W.abilitySuppressed(input, target) &&
		!MOLD_BREAKERS.has(attacker.ability) && !move.ignoreAbility;
	const maybe = ['focussash', 'focusband'].includes(target.item) || ['sturdy', 'disguise'].includes(target.ability) ||
		target.volatiles.some(v => ['substitute', 'endure'].includes(v.id));
	return {certain: sash || sturdy, maybe: maybe || sash || sturdy};
}

function legalHpBounds(target) {
	if (Number.isInteger(target.hp) && target.hp > 0) return {lo: target.hp, hi: target.hp};
	const sp = DEX.species.get(target.speciesId);
	if (!sp.exists || !(target.hpPercent > 0)) return null;
	let lo = Infinity, hi = -Infinity;
	for (let m = sp.baseStats.hp + 75; m <= sp.baseStats.hp + 107; m++) {
		for (const h of odds.band(m, target.hpPercent, target.hpMark || '')) {
			lo = Math.min(lo, h);
			hi = Math.max(hi, h);
		}
	}
	return Number.isFinite(lo) ? {lo, hi} : null;
}

/**
 * koFlags({kind, multi, dealt, critDealt, range, attacker, target, move, input}) -> {certainKO, possibleKO}
 *   exact (dealt lists known, the values after Showdown's damage step): certain = the lowest reaches the target's
 *   HP, possible = the highest does;
 *   a range with values after the damage step (the target's exact HP known): the same on the range's bounds;
 *   a range without them (the target's HP known only as the percentage shown): certain = the lowest roll reaches
 *   the highest HP the percentage allows for any legal max HP and no listed survive effect may apply; possible =
 *   the highest roll reaches the lowest such HP and no survive effect surely applies.
 *   A multi-hit move: certain from its first hit alone; possible whenever it can damage.
 */
function koFlags({kind, multi, dealt, critDealt, range, attacker, target, move, input}) {
	if (kind !== 'damage' && kind !== 'mixed') return {certainKO: false, possibleKO: false};
	if (dealt) {
		const all = [...dealt, ...(critDealt || [])];
		const hp = target.hp;
		return {certainKO: Math.min(...all) >= hp, possibleKO: multi || Math.max(...all) >= hp};
	}
	// (U12) only against an exact HP: a hidden target's range can carry values after the damage step (its HP guessed
	// for an HP-dependent move) while its own HP is not known
	if (range && range.dealt && Number.isInteger(target.hp)) {
		const d = range.dealt, hp = target.hp;
		return {certainKO: Math.min(d.lo, d.critLo) >= hp, possibleKO: multi || Math.max(d.hi, d.critHi) >= hp};
	}
	const hp = legalHpBounds(target);
	if (!range || !hp) return {certainKO: false, possibleKO: true};
	const sv = survives(input, attacker, target, move);
	return {
		certainKO: Math.min(range.lo, range.critLo) >= hp.hi && !sv.maybe,
		possibleKO: multi || (Math.max(range.hi, range.critHi) >= hp.lo && !sv.certain),
	};
}

// ---- one fact ----

class Ctx {
	constructor(calc, opts) {
		this.calc = calc;
		this.trueSpreads = !!opts.trueSpreads;
		this.koOnly = !!opts.koOnly; // harness use (3.5a/b at the move action): the KO flags without faster / slower
		this.narrowing = opts.narrowing || null;
		this.table = opts.table || null;
		this.speedSource = new CalcSpeedSource(calc);
		// (U12) the bucket speeds of one hidden Pokémon on one input are the same whichever of my Pokémon they are
		// compared with: asked once per call (the same answers; nothing kept after the call)
		const src = this.speedSource;
		const manyMemo = new WeakMap();
		this.callSpeedSource = {
			speeds: (...a) => src.speeds(...a),
			speedsMany(input, side, index, statsList, packed = null) {
				let m = manyMemo.get(input);
				if (!m) {
					m = new Map();
					manyMemo.set(input, m);
				}
				const key = `${side}|${index}|${statsList.map(x => x.join(',')).join(';')}`;
				let r = m.get(key);
				if (!r) {
					r = src.speedsMany(input, side, index, statsList, packed);
					m.set(key, r);
				}
				return r;
			},
		};
		this.speedCache = new WeakMap();
		this.fasterCache = new WeakMap(); // input -> Map('mine|theirs' -> speed odds): shared by every move of a pair
		// (U12) each input of this call packed once (the state as read, and each what-if input); lives only as long as
		// this call, so nothing is carried from one decision to the next (3.7 is measured uncached)
		this.packs = new Map();
	}

	packed(input) {
		let p = this.packs.get(input);
		if (!p) {
			p = pack.packState(input);
			this.packs.set(input, p);
		}
		return p;
	}

	tbl() {
		if (!this.table) this.table = odds.loadTable();
		return this.table;
	}

	speeds(input) {
		let s = this.speedCache.get(input);
		if (!s) {
			s = this.calc.speedsPacked(this.packed(input));
			this.speedCache.set(input, s);
		}
		return s;
	}

	members(row, species) {
		return odds.memberStats(this.calc, row, species);
	}
}


const known = m => !!m.stats && Number.isInteger(m.maxhp);

/** faster / slower of `aSlot` against `tSlot` (see the header). */
function speedFact(ctx, input, aSlot, tSlot, side) {
	if (ctx.koOnly) return null;
	const a = slotMon(input, aSlot), t = slotMon(input, tSlot);
	if (known(a) && known(t)) {
		const s = ctx.speeds(input);
		if (!s || s.notComputed) return {notComputed: (s && s.notComputed) || {cause: 'speed'}};
		const x = s.speeds[aSlot], y = s.speeds[tSlot];
		if (!x || !y) return {notComputed: {cause: 'speed: slot not read'}};
		if (x.notComputed || y.notComputed) return {notComputed: x.notComputed || y.notComputed};
		return {faster: x.actionSpeed > y.actionSpeed ? 1 : 0, slower: x.actionSpeed < y.actionSpeed ? 1 : 0};
	}
	// one of them is the opponent's Pokémon with its spread hidden: the bucket odds [C11]
	const theirs = aSlot.slice(0, 2) === side ? tSlot : aSlot;
	const mine = theirs === aSlot ? tSlot : aSlot;
	const hm = slotMon(input, theirs);
	const k = input.sides[theirs.slice(0, 2)].active[LETTERS.indexOf(theirs[2])];
	const row = odds.rowOf(hm.sheetSpecies, ctx.tbl());
	if (!row) return {notComputed: {cause: `no usage statistics row for ${hm.sheetSpecies}`}};
	const remaining = ctx.narrowing ? ctx.narrowing.remaining(k) : null;
	let cache = ctx.fasterCache.get(input);
	if (!cache) {
		cache = new Map();
		ctx.fasterCache.set(input, cache);
	}
	const key = `${mine}|${theirs}|${remaining ? remaining.join(',') : ''}`;
	let so = cache.get(key);
	if (!so) {
		so = odds.speedOdds(ctx.callSpeedSource, input, {mine, theirs, row, remaining, table: ctx.tbl(),
			memberStats: ctx.members(row, hm.speciesId), packed: ctx.packed(input)});
		cache.set(key, so);
	}
	if (so.notComputed) return {notComputed: so.notComputed};
	return theirs === aSlot ? {faster: so.slower, slower: so.faster} : {faster: so.faster, slower: so.slower};
}

/**
 * The fact of one pair on `input`: pair = {attacker: slot, target: slot, move, identity}. side: the viewer.
 */
function pairFact(ctx, input, pair, side) {
	const {attacker: aSlot, target: tSlot, move, identity} = pair;
	const a = slotMon(input, aSlot), t = slotMon(input, tSlot);
	const mi = moveInfo(move);
	const multi = mi.multi || (a.ability === 'parentalbond');
	const req = {attacker: aSlot, target: tSlot, move, hit: 1};
	if (known(a) && known(t)) {
		const P = ctx.packed(input);
		const out = ctx.calc.damagePacked(P, pack.packRequest(req, P));
		if (out.notComputed) return marked(identity, out.notComputed.cause);
		const dmg = out.kind === 'damage' || out.kind === 'mixed';
		const ko = koFlags({kind: out.kind, multi, dealt: out.dealt, critDealt: out.critDealt, target: t, input});
		return {
			...identity, notComputed: false, kind: out.kind,
			range: dmg ? {lo: Math.min(...out.rolls), hi: Math.max(...out.rolls), critLo: Math.min(...out.critRolls),
				critHi: Math.max(...out.critRolls), dealt: out.dealt ? {lo: Math.min(...out.dealt), hi: Math.max(...out.dealt),
					critLo: Math.min(...out.critDealt), critHi: Math.max(...out.critDealt)} : null} : null,
			rolls: out.rolls, critRolls: out.critRolls, dealt: out.dealt, critDealt: out.critDealt,
			...ko, prob: {certainKO: ko.certainKO ? 1 : 0, possibleKO: ko.possibleKO ? 1 : 0},
			accuracy: out.accuracy, typeMod: out.typeMod, faster: speedFact(ctx, input, aSlot, tSlot, side), multiHit: multi,
		};
	}
	// the opponent's hidden spread: the guaranteed range and the bucket odds [C11]
	const hiddenSide = known(a) ? tSlot.slice(0, 2) : aSlot.slice(0, 2);
	const hiddenSlot = known(a) ? tSlot : aSlot;
	const k = input.sides[hiddenSide].active[LETTERS.indexOf(hiddenSlot[2])];
	const remaining = ctx.narrowing && hiddenSide !== side ? ctx.narrowing.remaining(k) : null;
	const od = odds.pairOdds(ctx.calc, input, req, {table: ctx.tbl(), remaining, packed: ctx.packed(input)});
	if (!od.hidden) return marked(identity, (od.notComputed && od.notComputed.cause) || 'no hidden Pokémon in the pair');
	const r = od.range;
	if (!r || r.notComputed) return marked(identity, (r && r.notComputed && r.notComputed.cause) || 'no guaranteed range');
	const dmg = r.kind === 'damage' || r.kind === 'mixed';
	const ko = koFlags({kind: r.kind, multi, range: dmg ? r : null, attacker: a, target: t, move: mi, input});
	return {
		...identity, notComputed: false, kind: r.kind,
		range: dmg ? {lo: r.lo, hi: r.hi, critLo: r.critLo, critHi: r.critHi, dealt: r.dealt || null} : null,
		rolls: null, critRolls: null, dealt: null, critDealt: null,
		...ko,
		prob: od.notComputed ? {notComputed: od.notComputed} : {certainKO: od.certainKO, possibleKO: od.possibleKO},
		accuracy: r.accuracy, typeMod: r.typeMod, faster: speedFact(ctx, input, aSlot, tSlot, side), multiHit: multi,
	};
}

// ---- groups ----

function damagingMoves(m) {
	return m.moves.filter(id => moveInfo(id).damaging);
}

/** Facts of `attackers` (slots) against `targets` (slots) on `input`, both directions when `both`. */
function pairsOn(ctx, input, side, {from, to, group, label = {}, targetStatus = null, whatIf = null, cause = null, mon = {}}) {
	const out = [];
	for (const aSlot of from) {
		const a = mon[aSlot] || slotMon(input, aSlot);
		for (const move of damagingMoves(a)) {
			for (const tSlot of to) {
				const identity = {attacker: label[aSlot] || aSlot, target: label[tSlot] || tSlot, move, group, targetStatus, whatIf};
				out.push(cause ? marked(identity, cause) : pairFact(ctx, input, {attacker: aSlot, target: tSlot, move, identity}, side));
			}
		}
	}
	return out;
}

function factsFromInput(calc, input, opts = {}) {
	const ctx = new Ctx(calc, opts);
	if (opts.packed) ctx.packs.set(input, opts.packed); // (U12) the caller's pack.packState(input)
	const side = input.side, opp = opposite(side);
	const illusion = input.sides[opp].illusion ? 'illusion' : null;
	const groups = Object.fromEntries(FACT_GROUPS.map(g => [g, null]));
	const teamSize = opts.teamSize || formatTeamSize();

	if (input.preview) {
		const list = [];
		input.sides[side].mons.forEach((mm, i) => {
			input.sides[opp].mons.forEach((tm, j) => {
				const whatIf = {side, index: i, pos: 0, mega: false, other: {side: opp, index: j, pos: 0}};
				const w = applyWhatIf(calc, input, whatIf);
				const label = {[side + 'a']: `${side}:${i}`, [opp + 'a']: `${opp}:${j}`};
				const cause = illusion || (w.notComputed && w.notComputed.cause) || null;
				const on = w.input || input;
				const mySlot = [side + 'a'], theirSlot = [opp + 'a'];
				const mon = {[side + 'a']: input.sides[side].mons[i], [opp + 'a']: input.sides[opp].mons[j]};
				list.push(...pairsOn(ctx, on, side, {from: mySlot, to: theirSlot, group: 'preview', label, whatIf, cause, mon}));
				list.push(...pairsOn(ctx, on, side, {from: theirSlot, to: mySlot, group: 'preview', label, whatIf, cause, mon}));
			});
		});
		groups.preview = list;
		return {side, turn: input.turn, preview: true, groups};
	}

	const mine = standingSlots(input, side), theirs = standingSlots(input, opp);
	groups.active = [
		...pairsOn(ctx, input, side, {from: mine, to: theirs, group: 'active', cause: illusion}),
		...pairsOn(ctx, input, side, {from: theirs, to: mine, group: 'active', cause: illusion}),
	];

	// their actives against my brought, benched Pokémon
	const bench = [];
	const myPos = W.choosePos(input, side);
	input.sides[side].mons.forEach((m, k) => {
		if (input.sides[side].active.includes(k) || !m.inPlay || !W.standing(m)) return;
		const whatIf = {side, index: k, pos: myPos, mega: false};
		const w = applyWhatIf(calc, input, whatIf);
		const slot = side + LETTERS[myPos];
		const on = w.input || input;
		const from = w.input ? standingSlots(on, opp) : theirs;
		bench.push(...pairsOn(ctx, on, side, {from, to: [slot], group: 'theirToMyBench', label: {[slot]: `${side}:${k}`},
			whatIf, cause: illusion || (w.notComputed && w.notComputed.cause)}));
	});
	groups.theirToMyBench = bench;

	// my actives against their not-active sheet entries
	const nonActive = [];
	const theirPos = W.choosePos(input, opp);
	const osd = input.sides[opp];
	const seenCount = osd.mons.filter(m => m.inPlay).length;
	const unseenCount = osd.mons.length - seenCount;
	const allBrought = unseenCount > 0 && teamSize - seenCount === unseenCount;
	osd.mons.forEach((m, k) => {
		if (osd.active.includes(k) || m.fainted || (m.inPlay && !W.standing(m))) return;
		const whatIf = {side: opp, index: k, pos: theirPos, mega: false};
		const w = applyWhatIf(calc, input, whatIf);
		const slot = opp + LETTERS[theirPos];
		const on = w.input || input;
		const from = w.input ? standingSlots(on, side) : mine;
		nonActive.push(...pairsOn(ctx, on, side, {from, to: [slot], group: 'myToTheirNonActive', label: {[slot]: `${opp}:${k}`},
			targetStatus: m.inPlay ? 'seen' : allBrought ? 'brought' : 'unseen', whatIf,
			cause: illusion || (w.notComputed && w.notComputed.cause)}));
	});
	groups.myToTheirNonActive = nonActive;

	groups.ownMega = megaGroup(ctx, input, side, side, 'ownMega', illusion);
	groups.theirMega = megaGroup(ctx, input, side, opp, 'theirMega', illusion);
	return {side, turn: input.turn, preview: false, groups};
}

/**
 * applyWhatIf(calc, input, whatIf) -> {input} | {notComputed: {cause}}: the input of a what-if fact (whatIf as in the
 * fact's identity): the sheet entry placed in its position (when it is not already there), Mega Evolved when
 * `mega`; at team preview (`other`) both entries placed, each in its side's position. The harnesses rebuild the
 * same input through this function to check it against Showdown's own copy (3.9a, 3.9b).
 */
function applyWhatIf(calc, input, whatIf) {
	if (whatIf.other) {
		const w = W.placeIn(clearActives(input), whatIf.side, whatIf.index, whatIf.pos, {spreadStats: calc.spreadStats});
		return w.input ? W.placeIn(w.input, whatIf.other.side, whatIf.other.index, whatIf.other.pos,
			{spreadStats: calc.spreadStats}) : w;
	}
	const sd = input.sides[whatIf.side];
	const w = sd.active[whatIf.pos] === whatIf.index ? {input}
		: W.placeIn(input, whatIf.side, whatIf.index, whatIf.pos, {spreadStats: calc.spreadStats});
	if (!whatIf.mega || !w.input) return w;
	return W.megaEvolve(w.input, whatIf.side, whatIf.index, {spreadStats: calc.spreadStats});
}

function clearActives(input) {
	const out = JSON.parse(JSON.stringify(input));
	for (const s of ['p1', 'p2']) {
		const a = out.sides[s].active;
		while (a.length < 2) a.push(null);
	}
	return out;
}

/** The Mega what-if group of side `s` (null while its Mega is used or no stone holder is alive). */
function megaGroup(ctx, input, side, s, group, illusion) {
	const sd = input.sides[s];
	if (sd.megaUsed) return null;
	const other = opposite(s);
	const list = [];
	let any = false;
	sd.mons.forEach((m, k) => {
		if (!m.canMega || m.fainted || (m.inPlay && !W.standing(m))) return;
		if (s === side && !m.inPlay) return; // mine: only a brought holder
		any = true;
		let pos = sd.active.indexOf(k);
		if (pos < 0) pos = W.choosePos(input, s);
		const whatIf = {side: s, index: k, pos, mega: true};
		const w = applyWhatIf(ctx.calc, input, whatIf);
		const slot = s + LETTERS[pos];
		const on = w.input || input;
		const others = standingSlots(on, other);
		const cause = illusion || (w.notComputed && w.notComputed.cause) || null;
		const label = {[slot]: `${s}:${k}`};
		if (cause) {
			// the holder's moves are its sheet moves; the other side's actives as they stand
			const holder = sd.mons[k];
			for (const move of damagingMoves(holder)) {
				for (const t of standingSlots(input, other)) list.push(marked({attacker: `${s}:${k}`, target: t, move, group, targetStatus: null, whatIf}, cause));
			}
			for (const t of standingSlots(input, other)) {
				const tm = slotMon(input, t);
				for (const move of damagingMoves(tm)) list.push(marked({attacker: t, target: `${s}:${k}`, move, group, targetStatus: null, whatIf}, cause));
			}
			return;
		}
		list.push(...pairsOn(ctx, on, side, {from: [slot], to: others, group, label, whatIf}));
		list.push(...pairsOn(ctx, on, side, {from: others, to: [slot], group, label, whatIf}));
	});
	return any ? list : null;
}

module.exports = {openCalculator, computeFacts, factsFromInput, pairFact: (calc, input, pair, side, opts = {}) =>
	pairFact(new Ctx(calc, opts), input, pair, side), applyWhatIf, koFlags, survives, moveInfo, Ctx};
