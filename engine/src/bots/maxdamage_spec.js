'use strict';
// Check 3.8: an independent statement of the max-damage bot's choice rule [C3] from the verified calculator's
// output. Written from the rule text in docs/verification/phase-1.md, section "Max-damage bot: tie-breaks and
// readings" (and the calculator readings the bot's v1 header lists), NOT from engine/src/bots/maxdamage.js: it
// calls none of the bot's code and shares none of its helpers. It is verification code: the bot never loads it.
//
//   judge({calc, input, request, legal, spreads, choice}) -> {judged, agree, acceptable: [choice], why}
//     One turn decision of the player whose calculator input is `input` (Game.factInput(side)), with its request
//     and legal list (no option refused yet). `acceptable` is every joint choice the rule allows: the rule's
//     best, or, where the rule leaves a tie to the bot's random shuffle (options scoring zero or less), every
//     option in that tie. agree: `choice` is one of them. Preview and forced switches are random by rule and are
//     not judged (judged false).
//   check({positions, calc?, spreads?, seed?}) -> {decisions, agree, disagreements: [...]}
//     The fixture positions (engine/test/fixtures/maxdamage_positions.js), each built at turn 1 as the 1.6b test
//     builds it; both players' turn decisions are made by the bot (engine/src/bots/maxdamage.js, through the
//     same inputs decide.js gives it) and judged here. spreads: the assumed-spread provider both use (default:
//     the production provider, engine/src/spreads.js).
//
// The rule, as written there (numbers are the phase-1.md points):
//   value of one Pokémon's option: status moves 0; Fake Out / First Impression 0 once the user has made a move
//   action since it came in (Showdown's count, activeMoveActions); a chosen foe target: that foe (0 if the slot is
//   empty); the partner as target: minus the partner; a spread move: every live foe (and minus the partner for
//   allAdjacent); a move with no chosen target (locked, random target): the average over the live foes; any other
//   target type 0 (3, 4). Expected damage = mean of the 16 rolls, summed over the hits; share = expected / remaining
//   HP, capped at 1 (the uncapped sum kept too); x the listed accuracy (1, 2). Remaining HP of a foe = shown % x
//   max HP of the assumed spread; the partner's is exact (5, 6). Certain knockout on a foe: accuracy 100, lowest
//   total roll >= the most HP it can have with that percentage, not (full HP and Focus Sash or Sturdy); for an
//   average move only if one on every live foe (7).
//   Order of one Pokémon's options: certain KO, score, uncapped score, then (both above 0) first in the legal
//   list, else random. Leader: the stronger best option (KO, score, uncapped), equal: slot a. Overkill: a
//   follower option aimed at a target the leader's option certainly knocks out counts as 0 while the follower
//   has another option above 0 not aimed at it. Joint order: Mega Evolving options first (if any), the leader's
//   option, the follower's option.

const {Dex} = require('pokemon-showdown/dist/sim/dex');
const pack = require('../calc/pack');
const {megaEvolve} = require('../calc/whatif');

const DEX = Dex.mod('champions');
const STAT_NAMES = ['hp', 'atk', 'def', 'spa', 'spd', 'spe'];
const FOE_SPREAD_TYPES = new Set(['allAdjacentFoes', 'allAdjacent']);
const NO_TARGET_AVERAGE = new Set(['randomNormal', 'normal', 'any', 'adjacentFoe', 'adjacentAlly', 'adjacentAllyOrSelf']);
const LETTER = ['a', 'b', 'c'];
const SERIOUS_ZERO = {nature: 'Serious', evs: {hp: 0, atk: 0, def: 0, spa: 0, spd: 0, spe: 0}};

const flip = s => (s === 'p1' ? 'p2' : 'p1');
const up = m => !!m && !m.fainted && (m.hp === null ? m.hpPercent > 0 : m.hp > 0);
const keyOf = o => `${o.type}|${o.id || ''}|${o.to || ''}|${o.target === undefined ? '' : o.target}|${o.mega ? 'M' : ''}`;

/** The assumed spread of an opponent (point 6): asked with the shown species, then its base species, then the default. */
function assumedSpread(spreads, speciesId) {
	const sp = DEX.species.get(speciesId);
	const first = spreads(sp.exists ? sp.name : speciesId);
	if (first) return first;
	if (sp.exists && sp.baseSpecies && sp.baseSpecies !== sp.name) {
		const second = spreads(sp.baseSpecies);
		if (second) return second;
	}
	return SERIOUS_ZERO;
}

/** How many hits are summed (the bot's documented reading; Smogon's calculator's defaults in Phase 1). */
function hitsOf(move, ability, spreadHit) {
	const mh = move.multihit;
	if (Array.isArray(mh)) return ability === 'skilllink' ? mh[1] : mh[0] + 1;
	if (Number.isInteger(mh)) return mh;
	const pb = ability === 'parentalbond' && move.category !== 'Status' && !spreadHit &&
		!move.flags.noparentalbond && !move.flags.charge && !move.flags.futuremove;
	return pb ? 2 : 1;
}

class Board {
	constructor({calc, input, request, spreads}) {
		// C3 as amended 2026-12-20 ("Attack what's shown"): an opponent's possible Illusion is ignored, the Pokémon
		// shown is taken as real (written here on its own, not taken from the bot)
		const foeId = input.side === 'p1' ? 'p2' : 'p1';
		if (input.sides[foeId] && input.sides[foeId].illusion) {
			input = {...input, sides: {...input.sides, [foeId]: {...input.sides[foeId], illusion: false}}};
		}
		this.calc = calc;
		this.input = input;
		this.me = input.side;
		this.foe = flip(this.me);
		this.n = request.active.length;
		const mine = input.sides[this.me], theirs = input.sides[this.foe];
		this.own = [];
		this.foes = [];
		this.guess = [];
		for (let i = 0; i < this.n; i++) {
			const k = mine.active[i];
			const m = k === null || k === undefined ? null : mine.mons[k];
			this.own.push(up(m) ? {k, m, hp: m.hp, canMega: !!(request.active[i] &&
				(request.active[i].canMegaEvo || request.active[i].canMegaEvoX || request.active[i].canMegaEvoY))} : null);
		}
		for (let i = 0; i < this.n; i++) {
			const k = theirs.active[i];
			const m = k === null || k === undefined ? null : theirs.mons[k];
			if (!up(m)) { this.foes.push(null); continue; }
			const s = assumedSpread(spreads, m.speciesId);
			const st = calc.spreadStats(m.speciesId, s.nature || 'Serious', STAT_NAMES.map(x => (s.evs && s.evs[x]) || 0));
			if (!st) throw new Error(`spec: no stats for ${m.speciesId}`);
			const maxHp = st[0], pct = m.hpPercent;
			this.foes.push({
				k, maxHp, stats: st,
				remaining: Math.max(1, pct / 100 * maxHp),
				most: Math.max(1, pct >= 100 ? maxHp : Math.min(maxHp, Math.ceil((pct + 1) * maxHp / 100) - 1)),
				sashOrSturdy: pct >= 100 && (m.item === 'focussash' || m.ability === 'sturdy'),
			});
			this.guess.push({side: this.foe, index: k, stats: st});
		}
		this.base = this.withGuesses(input);
		this.megaInputs = new Map();
		this.cache = new Map();
	}

	withGuesses(input) {
		let p = pack.packState(input);
		for (const g of this.guess) p = pack.withGuessPacked(p, g);
		return p;
	}

	/** The packed input for slot i's Mega form: the Mega's own entry and side flags only; null if it cannot. */
	mega(i) {
		if (this.megaInputs.has(i)) return this.megaInputs.get(i);
		const o = this.own[i];
		const sd = this.input.sides[this.me];
		let res = null;
		if (o && o.canMega && o.m.canMega && !sd.megaUsed) {
			const w = megaEvolve(this.input, this.me, o.k, {spreadStats: this.calc.spreadStats});
			if (w.notComputed) {
				res = {notComputed: true};
			} else {
				const after = w.input.sides[this.me];
				const copy = JSON.parse(JSON.stringify(this.input));
				copy.sides[this.me].megaUsed = after.megaUsed;
				copy.sides[this.me].mons.forEach((m, k) => { m.canMega = after.mons[k].canMega; });
				// the Mega form (species, types, base stats, first listed ability) with the same status and boosts;
				// the field and every other Pokémon as shown
				const megaMon = JSON.parse(JSON.stringify(after.mons[o.k]));
				megaMon.ability = megaMon.baseAbility;
				megaMon.status = o.m.status;
				megaMon.boosts = {...o.m.boosts};
				copy.sides[this.me].mons[o.k] = megaMon;
				res = {packed: this.withGuesses(copy), ability: megaMon.ability};
			}
		}
		this.megaInputs.set(i, res);
		return res;
	}

	/** {mean, low}: expected and lowest total damage of slot i's move into slot `target`. */
	hit(i, useMega, move, target, spreadHit) {
		const key = [i, useMega, move.id, target].join('/');
		if (this.cache.has(key)) return this.cache.get(key);
		let packed = this.base, ability = this.own[i].m.ability, answer = {mean: 0, low: 0};
		const mg = useMega ? this.mega(i) : null;
		if (mg && mg.notComputed) {
			this.cache.set(key, answer);
			return answer;
		}
		if (mg) ({packed, ability} = mg);
		let mean = 0, low = 0, marked = false;
		const total = hitsOf(move, ability, spreadHit);
		for (let h = 1; h <= total && !marked; h++) {
			const req = pack.packRequest({attacker: this.me + LETTER[i], target, move: move.id, hit: h}, packed);
			const r = this.calc.damagePacked(packed, req);
			if (r.notComputed) { marked = true; break; }
			if (r.kind !== 'damage' || !r.rolls) continue;
			let sum = 0, lo = Infinity;
			for (const x of r.rolls) { sum += x; if (x < lo) lo = x; }
			mean += sum / r.rolls.length;
			low += lo;
		}
		if (!marked) answer = {mean, low};
		this.cache.set(key, answer);
		return answer;
	}

	/** The value of slot i's option o: {ko, kos (set of foe positions), score, raw, aim (foe position or null)}. */
	value(i, o) {
		const nothing = {ko: false, kos: new Set(), score: 0, raw: 0, aim: null};
		if (o.type !== 'move' || !this.own[i]) return nothing;
		const move = DEX.moves.get(o.id);
		if (!move.exists || move.category === 'Status') return nothing;
		if ((move.id === 'fakeout' || move.id === 'firstimpression') && this.own[i].m.activeMoveActions > 0) return nothing;
		const acc = move.accuracy === true ? 1 : move.accuracy / 100;
		const partner = this.n > 1 ? 1 - i : -1;
		const partnerUp = partner >= 0 && !!this.own[partner];
		const live = [];
		for (let p = 0; p < this.n; p++) if (this.foes[p]) live.push(p);
		let hits = [], minusPartner = false, mean = false, aim = null;
		if (o.target !== null && o.target !== undefined) {
			if (o.target > 0) {
				aim = o.target - 1;
				if (this.foes[aim]) hits = [aim];
			} else if (-o.target - 1 === partner && partnerUp) {
				minusPartner = true;
			}
		} else if (FOE_SPREAD_TYPES.has(move.target)) {
			hits = live;
			minusPartner = move.target === 'allAdjacent' && partnerUp;
		} else if (NO_TARGET_AVERAGE.has(move.target)) {
			hits = live;
			mean = true;
		} else {
			return nothing;
		}
		const spreadHit = FOE_SPREAD_TYPES.has(move.target) && hits.length + (minusPartner ? 1 : 0) > 1;
		let score = 0, raw = 0, every = hits.length > 0;
		const kos = new Set();
		for (const p of hits) {
			const f = this.foes[p];
			const d = this.hit(i, !!o.mega, move, this.foe + LETTER[p], spreadHit);
			score += Math.min(1, d.mean / f.remaining);
			raw += d.mean / f.remaining;
			if (acc === 1 && !f.sashOrSturdy && d.low >= f.most) kos.add(p);
			else every = false;
		}
		if (mean && hits.length) {
			score /= hits.length;
			raw /= hits.length;
			if (!every) kos.clear();
		}
		if (minusPartner) {
			const d = this.hit(i, !!o.mega, move, this.me + LETTER[partner], spreadHit);
			score -= Math.min(1, d.mean / this.own[partner].hp);
			raw -= d.mean / this.own[partner].hp;
		}
		return {ko: kos.size > 0, kos, score: score * acc, raw: raw * acc, aim};
	}
}

/** Strength order (no tie-break): < 0 when a is stronger. */
function stronger(a, b) {
	if (a.ko !== b.ko) return a.ko ? -1 : 1;
	if (a.score !== b.score) return b.score - a.score;
	return b.raw - a.raw;
}

/** The rule's order without the random part: < 0 when a goes first; 0 = a tie the bot breaks at random. */
function before(a, b) {
	const s = stronger(a, b);
	if (s !== 0) return s;
	return a.score > 0 && b.score > 0 ? a.first - b.first : 0;
}

function judge({calc, input, request, legal, spreads, choice}) {
	if (!legal || legal.kind !== 'move') return {judged: false, agree: null, acceptable: [], why: 'not a turn decision'};
	const all = legal.actions;
	const plain = all.filter(a => !a.slots.some(s => s.type === 'switch'));
	if (!plain.length) {
		const acceptable = all.map(a => a.choice);
		return {judged: true, agree: acceptable.includes(choice), acceptable, why: 'every option switches: random'};
	}
	const board = new Board({calc, input, request, spreads: typeof spreads === 'function' ? spreads : () => null});
	const slots = plain[0].slots.length;
	// each slot's options in the order the legal list first lists them, valued once
	const vals = [];
	for (let i = 0; i < slots; i++) {
		const m = new Map();
		for (const a of all) {
			const o = a.slots[i];
			const key = keyOf(o);
			if (!m.has(key)) m.set(key, {o, first: m.size});
		}
		for (const e of m.values()) Object.assign(e, board.value(i, e.o));
		vals.push(m);
	}
	const valueIn = (i, a) => vals[i].get(keyOf(a.slots[i]));
	const bestOf = i => {
		let b = null;
		for (const a of plain) {
			const v = valueIn(i, a);
			if (!b || stronger(v, b) < 0) b = v;
		}
		return b;
	};
	const lead = slots > 1 && stronger(bestOf(1), bestOf(0)) < 0 ? 1 : 0;
	const follow = slots > 1 ? 1 - lead : -1;
	// the follower's options (in this decision's plain joint options)
	const followOpts = follow < 0 ? [] : [...new Set(plain.map(a => valueIn(follow, a)))];
	let joints = plain.map(a => {
		const L = valueIn(lead, a);
		let F = follow < 0 ? null : valueIn(follow, a);
		if (F && L.kos.size && F.aim !== null && L.kos.has(F.aim) &&
			followOpts.some(x => x.score > 0 && !(x.aim !== null && L.kos.has(x.aim)))) {
			F = {ko: false, kos: new Set(), score: 0, raw: 0, aim: F.aim, first: F.first, ignored: true};
		}
		return {choice: a.choice, mega: a.slots.some(s => s.type === 'move' && s.mega), leadKey: keyOf(a.slots[lead]), L, F};
	});
	if (joints.some(j => j.mega)) joints = joints.filter(j => j.mega);
	let topL = joints[0];
	for (const j of joints) if (before(j.L, topL.L) < 0) topL = j;
	const tied = joints.filter(j => before(j.L, topL.L) === 0);
	let acceptable;
	if (follow < 0) {
		acceptable = tied.map(j => j.choice);
	} else {
		acceptable = [];
		const groups = new Map();
		for (const j of tied) {
			if (!groups.has(j.leadKey)) groups.set(j.leadKey, []);
			groups.get(j.leadKey).push(j);
		}
		for (const g of groups.values()) {
			let topF = g[0];
			for (const j of g) if (before(j.F, topF.F) < 0) topF = j;
			for (const j of g) if (before(j.F, topF.F) === 0) acceptable.push(j.choice);
		}
	}
	return {judged: true, agree: acceptable.includes(choice), acceptable, why: acceptable.length > 1 ? 'random tie' : 'unique best'};
}

/** The fixture positions (see the header). */
function check({positions, calc = null, spreads = null} = {}) {
	const {buildPosition} = require('../../test/helpers/positions');
	const {legalActions} = require('../actions');
	const {playerView} = require('../view');
	const {readState} = require('../calc/state');
	const {MaxDamageBot, botCalculator} = require('./maxdamage');
	const c = calc || botCalculator();
	const sp = spreads || require('../spreads').spreads;
	const out = {decisions: 0, agree: 0, disagreements: []};
	positions.forEach((pos, k) => {
		for (const side of ['p1', 'p2']) {
			const b = buildPosition(pos, 100 + k);
			const request = b.request(side);
			const legal = legalActions(request);
			if (legal.kind !== 'move') continue;
			const bot = new MaxDamageBot({seed: 1000 + k, spreads: sp, calc: c});
			const factInput = () => readState(b.battle, side);
			const {choice} = bot.decide({request, view: playerView(b.log, side), legal, exclude: [], factInput});
			const j = judge({calc: c, input: factInput(), request, legal, spreads: sp, choice});
			out.decisions++;
			if (j.agree) out.agree++;
			else out.disagreements.push({position: k + 1, name: pos.name, side, choice, acceptable: j.acceptable});
		}
	});
	return out;
}

module.exports = {judge, check, hitsOf, assumedSpread};
