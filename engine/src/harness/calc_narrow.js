'use strict';
// TEST ONLY. The narrowing harness of checks 3.11a-g, 3.16a and 3.16c (and the samples of 3.10b / 3.16b)
// (U11; decisions.md, "Made during build", rows "Phase 3 bucket statements and ruling out" and "Phase 3 hidden
// spreads: the guesses, the guaranteed range and narrowing (U11)").
//
// Games use the phase's provisional teams (engine/src/calc/teams3.js), driven through the engine's own Game.
// Both players narrow (one Narrowing each, engine/src/calc/narrow.js), from the player's view only: the state
// reader's view (Game.factInput(viewer), no true spreads) at the start of each move action, and the player's own
// log lines (engine/src/view.js viewLines) of that action. Observations:
//   hit   one move action's first HP line for a target (a '-damage' with no '[from]'; for a multi-hit move the
//         action's first damage line only; the same rule as 3.2b), when one of the attacker / target is the
//         viewer's and the other the opponent's: the hidden Pokémon hit mine (my exact HP loss), or mine hit the
//         hidden Pokémon (its shown percentage before and after). The action's first '|move|' line must be the
//         attacker's, name the action's move and carry no '[from]' (a called move is not observed).
//   order two move actions of equal order and priority, one the viewer's and one the opponent's Pokémon, ran one
//         after the other (the second's '|move|' line seen, naming its queued move with no '[from]'); committed at
//         the end of the turn, and a turn with a move-order effect anywhere in the player's log of it (After You,
//         Quash, Instruct, Round, the Pledges, Dancer, a Quick Claw / Custap Berry / Quick Draw activation) gives
//         none. A pair whose queued move the viewer was never shown is not observed (user decision 2026-12-18 on
//         check 8.4c's leaks): the opponent's first mover showed no move line of its own naming its queued move
//         (it could not move), or the opponent's second mover was shown encored before it moved (Champions'
//         Encore re-queues its action). The speeds come from the speed
//         interface (engine/src/calc/speedsource.js CalcSpeedSource: the speed unit's port, U9, from the viewer's
//         own view); the reference (ReferenceSpeedSource, Showdown's own queue keys on a copy) only checks it.
// Neither is made when one of the two Pokémon is transformed at the action's start (MD V2; the rule of calc/ingame.js):
// it has the stats of the one it copied, not those of its own spread. Counted: hitSkipped[TRANSFORMED], orderSkippedCopied.
// Checks, at every observation (both seats):
//   3.11a truthRuledOut   the true spread is a listed spread of the row and its bucket was ruled out
//   3.11b unusual         the true spread is not listed (C17): the guaranteed range contains Showdown's values
//                         with the true spread (rolls, critical-hit rolls, kind)
//   3.11c resets          every reset gives the prior (every bucket): never empty, never non-finite odds
//   3.11f rangeChanged    the pair's guaranteed range with the narrowed set differs from the one with the prior
//   3.16a bucketValues    each remaining bucket representative's values (the calculator's) equal the reference's
//                         with that spread set (engine/src/reference/spread.js SpreadReference), at every HP
//                         the shown percentage allows; and its Speed through the speed interface equals the
//                         reference's
//   3.16a/c orders        (merge 2) at every order observation: each distinct Speed's action speeds from the
//                         calculator equal the reference's (speedValues), the calculator's move priorities equal
//                         the live queue's (orderPriority), and the buckets kept equal those kept with the
//                         reference's keys (orderRef; kept only through 'not computed' answers: counted apart)
//   3.16c refMismatch     the buckets the calculator rules out are the buckets ruled out with the reference's
//                         values (every member tried at every allowed HP, each distinct case once: cases equal on
//                         every field the reference read give the same answer). Members the calculator could not
//                         compute are kept by both (C12) and counted (notComputedMembers).
//   3.10b / 3.16b         every probability in [0, 1]; 1 where the guaranteed range says certain, 0 where it
//                         says impossible; equal to the probability recomputed from the reference's values (also
//                         dumped to `dumpPath` for vespasian/calc/probcheck.py, the independent recompute)
//   3.11g                 average buckets remaining by turn (information only)
//
// TOPICS                    the plan's 17 named topics for 3.11d
// run({games, seed, calculator = 'verify', sources, progressPath?, dumpPath?, refCheck = true}) -> summary
// runNamed(scenario) -> {passed, details}   one named scenario (calc/scenarios/narrowing/<name>.json)
// makeNarrowingScenario({name, topic, description, setup, choices, expect}) -> scenario (Showdown's own values)
// viewPairs({pairs, seed, plant = null}) -> {pairs, identical, ...}   (3.11e); plant 'peek' (self-test of the
//   check): the player's narrowing reads the opponent's true spreads (keeps only the true bucket); pairs differ

const fs = require('node:fs');
const path = require('node:path');
const {Game} = require('../game');
const {Teams3} = require('../calc/teams3');
const {IllusionPairs, IllusionEvents, bringIllusion} = require('./illusion_teams');
const {RandomBot} = require('../bots/random');
const {MaxDamageBot} = require('../bots/maxdamage');
const {forBots} = require('./bot_calc');
const {spreads} = require('../spreads');
const {decide} = require('../decide');
const {Rng} = require('../rng');
const {viewLines} = require('../view');
const {ProgressWriter} = require('../calc/progress');
const odds = require('../calc/odds');
const {Narrowing} = require('../calc/narrow');
const {CalcSpeedSource} = require('../calc/speedsource');

const TOPICS = ['tailwind', 'trick_room', 'paralysis', 'speed_items', 'speed_abilities', 'stat_changes', 'priority',
	'speed_ties', 'move_order_effects', 'damage_rolls', 'critical_hits', 'spread_reduction', 'screens', 'weather',
	'terrain', 'damage_items_abilities', 'multi_hit'];

const ORDER_MOVES = new Set(['afteryou', 'quash', 'instruct', 'round', 'firepledge', 'waterpledge', 'grasspledge']);
const ORDER_EFFECTS = /quickclaw|custapberry|quickdraw|Quick Claw|Custap Berry|Quick Draw|ability: Dancer/;
const SLOTS = 'abcdef';
const toID = s => String(s || '').toLowerCase().replace(/[^a-z0-9]+/g, '');
const slotOf = p => p.side.id + SLOTS[p.position];
const STATS = ['hp', 'atk', 'def', 'spa', 'spd', 'spe'];

function loadCalculator(calculator) {
	if (calculator && typeof calculator === 'object') return calculator;
	if (calculator === 'verify') return require('../calc/binding').load({mode: 'verify'});
	throw new Error(`calc_narrow: unknown calculator ${JSON.stringify(calculator)}`);
}

function spreadText(set) {
	return `${set.nature}:${STATS.map(s => set.evs[s] || 0).join('/')}`;
}

const memberIndex = new Map();
function bucketOfText(table, row, text) {
	let m = memberIndex.get(row);
	if (!m) {
		m = new Map();
		table.rows[row].forEach((b, i) => b.members.forEach(t => m.set(t, i)));
		memberIndex.set(row, m);
	}
	return m.has(text) ? m.get(text) : null;
}

function parseSpreadText(text) {
	const [nature, rest] = text.split(':');
	const v = rest.split('/').map(Number);
	const evs = {};
	STATS.forEach((s, i) => { evs[s] = v[i]; });
	return {nature, evs, sp: v};
}

function parseShown(hp) {
	if (/^0( |$)/.test(hp)) return [0, ''];
	const m = /^(\d+)\/100([yrg]?)/.exec(hp);
	return m ? [Number(m[1]), m[2]] : null;
}

/** hitSkipped's name for a hit whose HP line may not be the first hit's (_hits) */
const SUBSTITUTE_FIRST = 'a Substitute took an earlier hit of the move';
/** hitSkipped's name for a hit by or on a transformed Pokémon */
const TRANSFORMED = 'one of the two was transformed';
const copied = (input, slots) => slots.some(slot => {
	const m = odds.slotMonOf(input, slot);
	return !!m && m.transformed;
});

function parseExact(hp) {
	if (/^0( |$)/.test(hp)) return 0;
	const m = /^(\d+)\/(\d+)/.exec(hp);
	return m ? Number(m[1]) : null;
}

/** The view lines of one action parsed into HP lines, crit lines, hits a Substitute took and move lines. */
function parseAction(lines) {
	const out = {hp: [], crit: [], sub: [], moves: [], raw: lines};
	lines.forEach((line, i) => {
		const parts = line.split('|');
		const slot = /^(p[12][a-f]): /.exec(parts[2] || '');
		if (['-damage', '-heal', '-sethp'].includes(parts[1]) && slot) {
			out.hp.push({i, slot: slot[1], kind: parts[1], hp: parts[3], from: parts.slice(4).some(x => x.startsWith('[from]'))});
		} else if (parts[1] === '-crit' && slot) {
			out.crit.push({i, slot: slot[1]});
		} else if (slot && (parts[1] === '-end' || (parts[1] === '-activate' && parts[4] === '[damage]')) &&
			/^(move: )?Substitute$/.test(parts[3] || '')) {
			out.sub.push({i, slot: slot[1]});
		} else if (parts[1] === 'move' && slot) {
			out.moves.push({i, slot: slot[1], move: parts[3], from: parts.slice(4).some(x => x.startsWith('[from]'))});
		}
	});
	return out;
}

// ---------------------------------------------------------------------------------------------------------
// The reference narrowing (3.16c; also writes the scenarios' expected sets): every member at every allowed HP,
// with Showdown's own values, each distinct case once (keys from the fields the reference read)

class RefCases {
	/** speedKey(stats) -> the guessed Pokémon's Speed ordered against every other Pokémon's (see trackReads) */
	constructor(speedKey = null) {
		this.entries = []; // [{fields: [...], map: Map(key -> result)}]
		this.evaluations = 0;
		this.otherRandomExplored = 0; // evaluations whose other draws were explored (all outcomes agreed)
		this.speedKey = speedKey;
	}
	fieldValue(f, c) {
		if (f === 'speed') {
			if (!this.speedKey) throw new Error('RefCases: a speed read with no speed key');
			return this.speedKey(c.stats);
		}
		return RefCases.fieldValue(f, c);
	}
	static fieldValue(f, c) {
		if (f === 'hp>0') return c.hp > 0 ? 1 : 0;
		if (f === 'hp') return c.hp;
		if (f === 'maxhp' || f === 'baseMaxhp' || f === 'baseStoredStats.hp') return c.stats[0];
		let m = /^(?:storedStats|baseStoredStats)\.(\w+)$/.exec(f);
		if (m) return c.stats[STATS.indexOf(m[1])];
		m = /^set\.evs\.(\w+)$/.exec(f);
		if (m) return c.sp[STATS.indexOf(m[1])];
		if (f === 'set.nature') return c.nature;
		return `?${f}`;
	}
	lookup(c) {
		for (const e of this.entries) {
			const k = e.fields.map(f => this.fieldValue(f, c)).join(',');
			if (e.map.has(k)) return e.map.get(k);
		}
		return undefined;
	}
	/**
	 * values: each read field's value at its first read (SpreadReference.readValues). The key is sound only when the
	 * values it is made of are the ones the copy read; when one differs (the guessed Pokémon changed forme during the
	 * computation, which writes its stored stats again from the new forme's base stats, or the key's stats were made
	 * for another forme), the case is keyed by the whole spread as well (nature and every Stat Point), which decides
	 * every value the copy can read.
	 */
	store(c, reads, result, values = null) {
		let fields = [...reads];
		if (values && fields.some(f => f !== 'speed' && values.has(f) && values.get(f) !== this.fieldValue(f, c))) {
			this.widened = (this.widened || 0) + 1;
			fields = [...new Set([...fields, 'set.nature', ...STATS.map(s => `set.evs.${s}`)])];
		}
		fields.sort();
		const fk = fields.join(',');
		let e = this.entries.find(x => x.fk === fk);
		if (!e) {
			e = {fk, fields, map: new Map()};
			this.entries.push(e);
		}
		e.map.set(fields.map(f => this.fieldValue(f, c)).join(','), result);
	}
}

/** The order of the guessed Pokémon's Pokemon.speed against every other Pokémon's (and 0), on a scratch copy. */
function speedKeyOf(ctx) {
	const {freshCopy} = require('../reference/copies');
	const {setSpread, monOf} = require('../reference/spread');
	let scratch = null, p = null, others = null;
	const memo = new Map();
	return stats => {
		const id = stats.join(',');
		if (memo.has(id)) return memo.get(id);
		if (!scratch) {
			scratch = freshCopy(ctx.snap); // = Battle.fromJSON(ctx.snap), object for object (reference/copies.js)
			scratch.send = () => {};
			p = monOf(scratch, ctx.who);
			others = [0];
			for (const side of scratch.sides) for (const q of side.pokemon) if (q !== p) others.push(q.speed);
		}
		setSpread(scratch, p, {stats});
		const key = others.map(x => Math.sign(p.speed - x)).join('');
		memo.set(id, key);
		return key;
	};
}

/**
 * The guard on referenceKept's keys: the stats a case is keyed by (spreadStats of ctx.species) must equal the stats the
 * reference's copy set for the guessed Pokémon at its start, and the forme must be the copy's. Throws a harness error
 * (not 'other random draws', so the game job records an error) when they differ.
 */
function checkKeyStats(ctx, s, stats, start) {
	if (!start) throw new Error('reference narrowing: harness: the reference made no copy of the guessed Pokémon');
	if (start.species !== ctx.species || start.stats.join('/') !== stats.join('/')) {
		throw new Error(`reference narrowing: harness: key stats ${ctx.species} ${stats.join('/')} for ${s.nature} ` +
			`${s.sp.join('/')} differ from the copy's ${start.species} ${start.stats.join('/')}`);
	}
}

function agreesRef(obs, dealt, h, M) {
	if (!dealt) return false;
	if (obs.kind === 'exact') return dealt.includes(obs.loss);
	return dealt.some(v => typeof v === 'number' && v >= 0 && v <= h && sameShown(odds.shown(h - v, M), obs.after));
}
const sameShown = (a, b) => a[0] === b[0] && (a[1] || '') === (b[1] || '');

/**
 * The reference's verdict per bucket of `remaining` for one hit observation. ctx: {snap, battle (for spreadModify),
 * who: {side, index}, species, role, q: {attacker, target, move, hit}, pct, mark, obs, table, row}. onlyBuckets:
 * the buckets to decide (all of remaining by default). Returns {kept: {b: bool}, evaluations}.
 */
function referenceKept(ctx, remaining, {skip = new Set()} = {}) {
	const {SpreadReference, spreadStats} = require('../reference/spread');
	const cases = ctx.cases || (ctx.cases = new RefCases(speedKeyOf(ctx)));
	const kept = {};
	for (const b of remaining) {
		if (skip.has(b)) continue;
		const bucket = ctx.table.rows[ctx.row][b];
		const order = [bucket.rep, ...bucket.members.filter(t => t !== bucket.rep)];
		let keep = false;
		for (const text of order) {
			const s = parseSpreadText(text);
			const stats = spreadStats(ctx.battle, ctx.species, s);
			const M = stats[0];
			for (const h of odds.band(M, ctx.pct, ctx.mark)) {
				const c = {stats, sp: s.sp, nature: s.nature, hp: h};
				let res = cases.lookup(c);
				if (res === undefined) {
					const ref = new SpreadReference(ctx.snap, ctx.who, {nature: s.nature, evs: s.evs},
						{hp: ctx.role === 'attacker' ? h : undefined, track: true});
					const v = ref.values({...ctx.q, targetHp: ctx.role === 'target' ? h : undefined}, {crit: !!ctx.obs.crit});
					cases.evaluations++;
					// the key's stats were made here from ctx.species; they must be the copy's own for the guessed Pokémon
					// as it starts (a forme or key drift is a harness fault, loud, never a quiet wrong verdict)
					checkKeyStats(ctx, s, stats, ref.start);
					// other draws were answered with every outcome (SpreadReference._every); only a value that differs
					// between them has no exact reference answer
					if (v.undetermined) throw new Error(`reference narrowing: other random draws: ${v.undetermined}`);
					if (v.otherRandom) cases.otherRandomExplored++;
					res = v.kind === 'damage' ? v.dealt : null;
					cases.store(c, ref.reads, res, ref.readValues);
				}
				if (agreesRef(ctx.obs, res, h, M)) { keep = true; break; }
			}
			if (keep) break;
		}
		kept[b] = keep;
	}
	return {kept, evaluations: cases.evaluations};
}

// ---------------------------------------------------------------------------------------------------------
// Watching one game: the observations of both players, and the checks

class Watcher {
	constructor(game, {calc, table, checks = true, refCheck = true, mode = 'calc', record = null, tally}) {
		this.game = game;
		this.battle = game.battle;
		this.calc = calc;
		this.table = table;
		this.checks = checks;
		this.refCheck = refCheck;
		this.mode = mode; // 'calc' (the calculator narrows) or 'reference' (the reference narrows: scenarios)
		this.record = record;
		this.t = tally;
		this.narrow = {p1: new Narrowing({calc, viewer: 'p1', table}), p2: new Narrowing({calc, viewer: 'p2', table})};
		// the fact path's speed source: U9's port (engine/src/calc/speedsource.js); the reference only checks it
		this.speedSource = new CalcSpeedSource(calc);
		this.pendingOrder = [];
		this.turnLines = {p1: [], p2: []};
		this.turnSeen = -1;
		this.events = [];
		this.install();
	}

	install() {
		const self = this;
		const battle = this.battle;
		const orig = battle.runAction;
		battle.runAction = function (action) {
			if (action.choice === 'residual') {
				try {
					self.commitOrders();
				} catch (e) {
					self.t.error(e, {turn: battle.turn, where: 'orders'});
				}
			}
			let pend = null;
			if (action.choice === 'move' && action.pokemon && !action.pokemon.fainted && action.pokemon.isActive && action.move) {
				try {
					pend = self.before(action);
				} catch (e) {
					self.t.error(e, {turn: battle.turn, where: 'before'});
				}
			}
			const r = orig.call(this, action);
			if (pend) {
				try {
					self.after(pend);
				} catch (e) {
					self.t.error(e, {turn: battle.turn, where: 'after'});
				}
			}
			return r;
		};
	}

	_newTurn() {
		if (this.battle.turn !== this.turnSeen) {
			this.turnSeen = this.battle.turn;
			this.pendingOrder = []; // a turn that ended without a residual action (the game ended) commits nothing
			this.turnStart = this.battle.log.length;
			for (const v of ['p1', 'p2']) {
				// 3.11g: buckets remaining by turn (information only)
				const n = this.narrow[v];
				let sum = 0, cnt = 0;
				for (const k of n.sets.keys()) {
					const r = n.remaining(k);
					if (r) { sum += r.length; cnt++; }
				}
				if (cnt) this.t.byTurn(this.battle.turn, sum / cnt);
			}
		}
	}

	before(action) {
		this._newTurn();
		const battle = this.battle;
		const A = action.pokemon;
		const aSlot = slotOf(A);
		const inputs = {p1: this.game.factInput('p1'), p2: this.game.factInput('p2')};
		for (const v of ['p1', 'p2']) this.narrow[v]._rows(inputs[v]);
		const snap = JSON.stringify({...battle.toJSON(), log: []});
		const pend = {action, A, aSlot, move: action.move.id, logStart: battle.log.length, inputs, snap,
			hp: new Map(), turn: battle.turn};
		// the forme each active Pokémon has at the action's start: the one the reference's copy (snap) evaluates. The live
		// battle's after the action can differ (a fainted Pokémon reverts to its base forme: Showdown's faintMessages
		// calls clearVolatile, which calls setSpecies(baseSpecies); Stance Change switches forme inside a move)
		pend.species = new Map();
		// the Pokémon in each active slot at the action's start: the one a hit observation is about. After the action
		// the slot can hold another Pokémon (the hit forced a switch: Red Card on the target, Dragon Tail, Circle Throw,
		// Roar), while the narrowing judges the start-of-action input's Pokémon (4.20 shard 9, game 48, 2026-12-22)
		pend.monAt = new Map();
		// an Illusion user disguised at the action's start: the team index of the Pokémon it is shown as. The player's
		// input shows that one in the slot (engine/src/calc/state.js; user decision 2026-12-20, "treat the illusion
		// Pokemon as what Pokemon shown"), so the narrowing judges the disguise's index for a hit it makes or takes.
		// Unless the player has been shown who it is (state.js: the real one of two same-named Pokémon knocked out by an
		// attack): its input then names the Pokémon that really stands there, and that one is judged like any other. The
		// input is believed only when it is right; naming a third one leaves the disguise's index, an error below
		pend.shownAt = new Map();
		pend.identified = new Set();
		for (const side of battle.sides) {
			for (const p of side.active) {
				if (!p) continue;
				pend.hp.set(slotOf(p), p.hp);
				pend.species.set(slotOf(p), {name: p.species.name, id: p.species.id});
				pend.monAt.set(slotOf(p), p);
				if (!p.illusion) continue;
				const named = inputs[side.id === 'p1' ? 'p2' : 'p1'].sides[side.id].active[p.position];
				if (named === p.side.team.indexOf(p.set)) pend.identified.add(slotOf(p));
				else pend.shownAt.set(slotOf(p), p.side.team.indexOf(p.illusion.set));
			}
		}
		// order: queued move actions of equal order and priority on the other side
		let standIn = null, running = null;
		for (const Y of battle.queue.list) {
			if (Y.choice !== 'move' || !Y.pokemon || Y.pokemon.fainted || !Y.pokemon.isActive || Y.pokemon.side === A.side) continue;
			if (Y.order !== action.order || Y.priority !== action.priority) continue;
			if (!standIn) {
				const {ReferenceSpeedSource} = require('../reference/spread');
				standIn = new ReferenceSpeedSource(battle);
				// the stand-in with the true spreads gives the live queue's keys (a check of the stand-in itself)
				running = {slot: aSlot, move: action.move.id, fractionalPriority: action.fractionalPriority, order: action.order,
					targetLoc: action.targetLoc};
				const live = standIn.orderKeys(null, null, [aSlot, slotOf(Y.pokemon)], running);
				if (live.notComputed || live[aSlot].speed !== action.speed || live[slotOf(Y.pokemon)].speed !== Y.speed) {
					this.t.error(new Error(`speed stand-in: the copy's keys ${JSON.stringify(live)} are not the live queue's`),
						{turn: battle.turn});
					standIn = null;
					break;
				}
			}
			for (const v of ['p1', 'p2']) {
				const hiddenFirst = A.side.id !== v;
				const H = hiddenFirst ? A : Y.pokemon;
				const mine = hiddenFirst ? Y.pokemon : A;
				this.pendingOrder.push({v, Y: Y.pokemon, yMove: Y.move.id, hiddenFirst, H, mine, standIn, running,
					input: inputs[v], hiddenIndex: H.side.team.indexOf(H.set), hSlot: slotOf(H), mSlot: slotOf(mine),
					moves: {[aSlot]: action.move.id, [slotOf(Y.pokemon)]: Y.move.id},
					livePriority: {[aSlot]: action.priority, [slotOf(Y.pokemon)]: Y.priority},
					firstAction: pend, secondSlot: slotOf(Y.pokemon)});
			}
		}
		return pend;
	}

	after(pend) {
		const battle = this.battle;
		const slice = battle.log.slice(pend.logStart);
		for (const v of ['p1', 'p2']) {
			const lines = viewLines(slice, v);
			const act = parseAction(lines);
			this.turnLines[v].push(...lines);
			this._shownQueued(v, pend, act);
			this._orders(v, pend, act);
			this._hits(v, pend, act);
		}
	}

	_validMove(pend, act) {
		const first = act.moves[0];
		const name = this.battle.dex.moves.get(pend.move).name;
		return first && first.slot === pend.aSlot && first.move === name && !first.from &&
			act.moves.filter(m => m.slot === pend.aSlot).length === 1;
	}

	/** 8.4c decision: which queued moves of the pending pairs this action showed the viewer (see the header). */
	_shownQueued(v, pend, act) {
		const moveName = this.battle.dex.moves.get(pend.move).name;
		const ownLine = act.moves.find(m => m.slot === pend.aSlot && m.move === moveName);
		const encoredSlots = act.raw.map(l => /^\|-start\|(p[12][a-f]): [^|]*\|(?:move: )?Encore(?:\||$)/.exec(l))
			.filter(Boolean).map(m => m[1]);
		for (const o of this.pendingOrder) {
			if (o.v !== v) continue;
			if (o.firstAction === pend) o.firstMoveShown = !!ownLine;
			if (o.seen === undefined && encoredSlots.includes(o.secondSlot)) o.secondEncored = true;
		}
	}

	_orders(v, pend, act) {
		// the pending order observations whose second Pokémon is this action's attacker: seen when its move line
		// names its queued move (committed at the end of the turn, commitOrders)
		for (const o of this.pendingOrder) {
			if (o.v !== v || o.Y !== pend.A || o.seen !== undefined) continue;
			o.seen = this._validMove(pend, act) && pend.move === o.yMove;
		}
	}

	/** At the end of the turn (its residual action): the order observations of the turn, unless the player saw a
	 * move-order effect in it. */
	commitOrders() {
		const pending = this.pendingOrder;
		this.pendingOrder = [];
		if (!pending.length) return;
		const excluded = {};
		for (const v of ['p1', 'p2']) {
			excluded[v] = viewLines(this.battle.log.slice(this.turnStart), v).some(l => {
				const p = l.split('|');
				return (p[1] === 'move' && ORDER_MOVES.has(toID(p[3]))) || ORDER_EFFECTS.test(l);
			});
		}
		for (const o of pending) {
			if (!o.seen || !o.standIn) { this.t.orderSkipped++; continue; }
			if (excluded[o.v]) { this.t.orderExcluded++; continue; }
			if (o.hiddenFirst ? !o.firstMoveShown : o.secondEncored) { this.t.orderSkipped++; continue; }
			this._orderObservation(o.v, o);
		}
	}

	_orderObservation(v, o) {
		const n = this.narrow[v];
		const truthText = spreadText(o.H.set);
		const row = n.rowOf(o.hiddenIndex);
		if (!row) return;
		if (copied(o.input, [o.hSlot, o.mSlot])) { this.t.orderSkippedCopied++; return; }
		const guess = stats => ({slot: o.hSlot, side: o.H.side.id, index: o.hiddenIndex, stats});
		const slots = [o.hSlot, o.mSlot];
		// the reference's keys (Showdown's own queue keys on a copy with the guess set; TEST ONLY)
		const refKeys = stats => {
			const k = o.standIn.orderKeys(o.input, guess(stats), slots, o.running);
			if (k.notComputed) return k;
			return {hidden: k[o.hSlot].speed, mine: k[o.mSlot].speed};
		};
		// the calculator's keys (the fact path: U9's speed port through the speed interface, from the viewer's own
		// view); a 'not computed' answer rules nothing out [C12]
		const calcAnswers = new Map();
		const calcKeys = stats => {
			const k = this.speedSource.orderKeys(o.input, guess(stats), slots, null, o.moves);
			calcAnswers.set(stats[5], k);
			if (k.notComputed) return k;
			return {hidden: k[o.hSlot].speed, mine: k[o.mSlot].speed};
		};
		const ev = n.observeOrder({input: o.input, hiddenIndex: o.hiddenIndex, hiddenFirst: o.hiddenFirst,
			keys: this.mode === 'reference' ? refKeys : calcKeys});
		if (ev.skipped) return;
		this.t.observations++;
		this.t.orders++;
		this._truth(v, ev, row, truthText, {type: 'order'});
		this._reset(v, ev);
		this.events.push({viewer: v, type: 'order', k: ev.k, before: ev.before, after: ev.after, reset: ev.reset,
			hiddenFirst: o.hiddenFirst});
		if (!this.checks || !this.refCheck || this.mode !== 'calc') return;
		this._orderAgainstReference(v, o, ev, row, calcAnswers, refKeys);
	}

	/**
	 * 3.16a (Speed, on real games) and 3.16c (order observations): every distinct Speed the calculator was asked
	 * for gives the same action speeds as the reference with that Speed set, the move priorities equal the live
	 * queue's, and the buckets ruled out equal those ruled out with the reference's keys (a bucket kept only
	 * through a 'not computed' answer is not a mismatch [C12]).
	 */
	_orderAgainstReference(v, o, ev, row, calcAnswers, refKeys) {
		const species = o.input.sides[this.narrow[v].opp].mons[o.hiddenIndex].speciesId;
		const members = this.calc.bucketMemberStats(row, species);
		const refBySpe = new Map();
		const allStats = members.flatMap(m => m.members);
		const refFor = spe => {
			if (!refBySpe.has(spe)) {
				const k = refKeys(allStats.find(x => x[5] === spe));
				if (!k || k.notComputed) throw new Error(`order reference: ${JSON.stringify(k)}`);
				refBySpe.set(spe, k);
			}
			return refBySpe.get(spe);
		};
		const refConsistent = stats => {
			const k = refFor(stats[5]);
			return o.hiddenFirst ? k.hidden >= k.mine : k.mine >= k.hidden;
		};
		const refKept = ev.before.filter(b => members[b].members.some(refConsistent));
		let calcNc = false;
		for (const [spe, a] of calcAnswers) {
			const r = refFor(spe);
			if (a.notComputed) { calcNc = true; this.t.speedValues.notComputed++; continue; }
			this.t.speedValues.compared++;
			if (a[o.hSlot].speed !== r.hidden || a[o.mSlot].speed !== r.mine) {
				this.t.speedValues.mismatches++;
				this.t.example('speedValues', {type: 'order', viewer: v, turn: this.battle.turn, slots: [o.hSlot, o.mSlot], spe,
					calc: [a[o.hSlot].speed, a[o.mSlot].speed], ref: [r.hidden, r.mine]});
			}
			for (const slot of [o.hSlot, o.mSlot]) {
				if (a[slot].fractional === 'random') continue;
				this.t.orderPriority.compared++;
				if (a[slot].priority !== o.livePriority[slot]) {
					this.t.orderPriority.mismatches++;
					this.t.example('orderPriority', {viewer: v, turn: this.battle.turn, slot, move: o.moves[slot],
						calc: a[slot].priority, live: o.livePriority[slot]});
				}
			}
		}
		const calcKept = ev.before.filter(b => ev.kept.includes(b));
		this.t.orderRef.compared++;
		if (JSON.stringify(refKept) !== JSON.stringify(calcKept)) {
			const onlyNc = calcNc && refKept.every(b => calcKept.includes(b));
			if (onlyNc) this.t.orderRef.notComputed++;
			else {
				this.t.orderRef.mismatches++;
				this.t.example('orderRef', {viewer: v, turn: this.battle.turn, row, hiddenFirst: o.hiddenFirst, calcKept, refKept,
					slots: [o.hSlot, o.mSlot]});
			}
		}
	}

	_hits(v, pend, act) {
		if (!this._validMove(pend, act)) return;
		const m = this.battle.dex.moves.get(pend.move);
		const multi = !!m.multihit || m.id === 'beatup' || !!m.smartTarget;
		const seen = new Set();
		const damageLines = act.hp.filter(x => x.kind === '-damage' && !x.from);
		const input = pend.inputs[v];
		for (const [tSlot] of pend.hp) {
			if (tSlot === pend.aSlot) continue;
			const aMine = pend.aSlot.startsWith(v), tMine = tSlot.startsWith(v);
			if (aMine === tMine) continue; // one must be mine and the other the opponent's
			const first = act.hp.find(x => x.slot === tSlot);
			if (!first || first.kind !== '-damage' || first.from) continue;
			if (multi && damageLines.indexOf(first) !== 0) continue;
			if (seen.has(tSlot)) continue;
			seen.add(tSlot);
			// a Substitute took an earlier hit of this move: the first HP line is a later hit's, and the critical hit before it
			// and the hit's number are not known to be its own
			if (act.sub.some(x => x.slot === tSlot && x.i < first.i)) {
				this.t.hitSkipped[SUBSTITUTE_FIRST] = (this.t.hitSkipped[SUBSTITUTE_FIRST] || 0) + 1;
				continue;
			}
			const crit = act.crit.some(c => c.slot === tSlot && c.i < first.i);
			let observation;
			if (tMine) {
				const after = parseExact(first.hp);
				const before = odds.slotMonOf(input, tSlot).hp;
				if (after === null || !Number.isInteger(before)) continue;
				observation = {kind: 'exact', loss: before - after, crit};
			} else {
				const after = parseShown(first.hp);
				const tm = odds.slotMonOf(input, tSlot);
				if (!after || !tm) continue;
				observation = {kind: 'shown', before: [tm.hpPercent, tm.hpMark || ''], after, crit};

			}
			this._hitObservation(v, pend, tSlot, observation);
		}
	}

	_hitObservation(v, pend, tSlot, observation) {
		const n = this.narrow[v];
		const request = {attacker: pend.aSlot, target: tSlot, move: pend.move, hit: 1};
		const input = pend.inputs[v];
		const hiddenSlot = observation.kind === 'exact' ? pend.aSlot : tSlot;
		// the hidden Pokémon as it was at the action's start (pend.monAt), never the slot's Pokémon after the action
		const H = pend.monAt.get(hiddenSlot) || null;
		if (!H) return;
		// disguised at the action's start: the narrowing works on the Pokémon shown (its index k); the hit was made or
		// taken by the real one (H), so it says nothing about the shown Pokémon's true spread
		const disguised = pend.shownAt.has(hiddenSlot);
		const k = disguised ? pend.shownAt.get(hiddenSlot) : H.side.team.indexOf(H.set);
		const row = n.rowOf(k);
		const before = n.remaining(k);
		if (!row) { this.t.noRow++; return; }
		if (copied(input, [pend.aSlot, tSlot])) {
			this.t.hitSkipped[TRANSFORMED] = (this.t.hitSkipped[TRANSFORMED] || 0) + 1;
			return;
		}
		// the pair's odds with the remaining set before the observation (3.10b, 3.16a, 3.11f)
		let pairBefore = null;
		if (this.checks && this.mode === 'calc') pairBefore = odds.pairOdds(this.calc, input, request, {table: this.table, remaining: before});
		let ev;
		if (this.mode === 'reference') {
			ev = this._referenceObservation(v, pend, request, observation, k, row, before);
		} else {
			ev = n.observeHit({input, request, observation});
		}
		if (ev.skipped) { this.t.hitSkipped[ev.skipped] = (this.t.hitSkipped[ev.skipped] || 0) + 1; return; }
		// the narrowing's hidden Pokémon must be the one judged here: a different index would compare one Pokémon's
		// true spread with another's narrowing
		if (ev.k !== k) {
			this.t.error(new Error(`hit observation: the narrowing judged team index ${ev.k}, the harness ${k} (${hiddenSlot})`),
				{turn: this.battle.turn, request});
			return;
		}
		this.t.observations++;
		this.t.hits++;
		if (disguised) {
			// left out of the truth check and of the checks below that compare with the true spread (range contains the
			// truth, the reference's values: those would be the real Pokémon's); counted, and whether the shown
			// Pokémon's own true spread was ruled out is reported (information: the shown rule's cost, not a fault)
			const shownSet = H.side.team[k];
			const tb = bucketOfText(this.table, row, spreadText(shownSet));
			this.t.illusionHits.observations++;
			this.t.illusionHits.leftOut++;
			if (tb !== null && ev.before.includes(tb) && !ev.kept.includes(tb)) {
				this.t.illusionHits.shownTruthRuledOut++;
				this.t.example('illusionShownRuledOut', {viewer: v, turn: this.battle.turn, slot: hiddenSlot, shown: shownSet.species,
					real: H.species.name, request, observation, before: ev.before, kept: ev.kept, gameId: this.game.gameId});
			}
			this._reset(v, ev);
			this.events.push({viewer: v, type: 'hit', k, before: ev.before, after: ev.after, reset: ev.reset, request, observation});
			if (this.checks && this.mode === 'calc') this._rangeUnchanged(input, request, pairBefore, ev); // 3.11f reads no truth
			return;
		}
		if (pend.identified.has(hiddenSlot)) this.t.illusionHits.identified++;
		const truthText = spreadText(H.set);
		this._truth(v, ev, row, truthText, {type: 'hit', request, observation});
		this._reset(v, ev);
		this.events.push({viewer: v, type: 'hit', k, before: ev.before, after: ev.after, reset: ev.reset, request, observation});
		if (!this.checks || this.mode !== 'calc') return;
		this._rangeUnchanged(input, request, pairBefore, ev);
		// 3.11b (and 3.3 samples): the range contains Showdown's values with the true spread
		this._rangeContains(pend, request, pairBefore, row, truthText);
		if (!this.refCheck) return;
		const ctx = {snap: pend.snap, battle: this.battle, who: {slot: hiddenSlot}, index: k, species: pend.species.get(hiddenSlot).name,
			role: observation.kind === 'exact' ? 'attacker' : 'target', q: request, obs: observation, table: this.table, row,
			pct: observation.kind === 'shown' ? observation.before[0] : odds.slotMonOf(input, hiddenSlot).hpPercent,
			mark: observation.kind === 'shown' ? observation.before[1] : (odds.slotMonOf(input, hiddenSlot).hpMark || '')};
		// 3.16c
		if (ev.notComputedMembers) this.t.notComputedMemberObs++;
		let r;
		try {
			r = referenceKept(ctx, ev.before);
		} catch (e) {
			if (!/other random draws/.test(String(e.message))) throw e;
			// Showdown drew other random numbers inside the damage computation for a member spread: the reference
			// has no exact value (C12). Fine when the calculator marked members 'not computed' too; a fault if it
			// computed every member (it should have marked the case)
			this.t.refOtherRandom++;
			if (!ev.notComputedMembers) this.t.refOtherRandomComputed++;
			this.t.example('refOtherRandom', {request, observation, row, calcKept: ev.kept, notComputedMembers: ev.notComputedMembers,
				blocked: ev.blocked || null, turn: this.battle.turn, error: String(e.message), gameId: this.game.gameId,
				snapshot: this.t.refOtherRandom <= 2 ? pend.snap : undefined, who: {slot: hiddenSlot}, species: ctx.species});
			return;
		}
		this.t.refEvaluations += r.evaluations;
		const refAfter = ev.before.filter(b => r.kept[b]);
		const calcAfter = ev.before.filter(b => ev.kept.includes(b));
		const ncKept = ev.notComputedMembers > 0;
		if (JSON.stringify(refAfter) !== JSON.stringify(calcAfter)) {
			// a bucket the calculator kept only through a member it could not compute is not a mismatch (C12)
			const onlyNc = ncKept && refAfter.every(b => calcAfter.includes(b));
			if (onlyNc) this.t.refNotComputed++;
			else {
				this.t.refMismatch++;
				this.t.example('refMismatch', {request, observation, calcKept: calcAfter, refKept: refAfter, row});
			}
		}
		this.t.refCompared++;
		// 3.16a and the probabilities (3.10b, 3.16b) on the pair before the observation
		this._bucketValues(pend, ctx, pairBefore, request, input, H, row, before);
	}

	/** 3.11f: the guaranteed range does not change with narrowing */
	_rangeUnchanged(input, request, pairBefore, ev) {
		const pairAfter = odds.pairOdds(this.calc, input, request, {table: this.table, remaining: ev.after});
		if (JSON.stringify(pairBefore.range) !== JSON.stringify(pairAfter.range)) {
			this.t.rangeChanged++;
			this.t.example('rangeChanged', {request, before: pairBefore.range, after: pairAfter.range});
		}
	}

	_referenceObservation(v, pend, request, observation, k, row, before) {
		const n = this.narrow[v];
		const input = pend.inputs[v];
		const hiddenSlot = observation.kind === 'exact' ? pend.aSlot : request.target;
		const ctx = {snap: pend.snap, battle: this.battle, who: {slot: hiddenSlot}, index: k, species: pend.species.get(hiddenSlot).name,
			role: observation.kind === 'exact' ? 'attacker' : 'target', q: request, obs: observation, table: this.table, row,
			pct: observation.kind === 'shown' ? observation.before[0] : odds.slotMonOf(input, hiddenSlot).hpPercent,
			mark: observation.kind === 'shown' ? observation.before[1] : (odds.slotMonOf(input, hiddenSlot).hpMark || '')};
		const r = referenceKept(ctx, before);
		n.stats.observations++;
		return n._apply(k, before.map(b => r.kept[b]), {type: 'hit', role: ctx.role, evaluations: r.evaluations,
			notComputedMembers: 0});
	}

	_truth(v, ev, row, truthText, info) {
		const tb = bucketOfText(this.table, row, truthText);
		if (tb === null) { this.t.unusualObservations++; return; }
		this.t.truthChecked++;
		if (ev.before.includes(tb) && !ev.kept.includes(tb)) {
			this.t.truthRuledOut++;
			this.t.example('truthRuledOut', {viewer: v, row, truth: truthText, bucket: tb, ...info, before: ev.before, kept: ev.kept});
		}
	}

	_reset(v, ev) {
		if (!ev.reset) return;
		this.t.resets.events++;
		const w = odds.weightsOf(this.table, ev.row);
		if (!ev.after.length) this.t.resets.empty++;
		const sum = odds.fsum(ev.after.map(b => w[b]));
		if (!Number.isFinite(sum) || !(sum > 0)) this.t.resets.nonFinite++;
		if (JSON.stringify(ev.after) !== JSON.stringify(odds.prior(this.table, ev.row))) this.t.resets.notPrior++;
	}

	_rangeContains(pend, request, pair, row, truthText) {
		const {Reference} = require('../reference/damage');
		const r = pair && pair.range;
		if (!r || r.notComputed) { this.t.ranges.notComputed++; return; }
		const ref = new Reference({toJSON: () => JSON.parse(pend.snap)}).damage(request);
		const unusual = bucketOfText(this.table, row, truthText) === null;
		this.t.ranges.samples++;
		let ok = ref.kind === r.kind;
		if (ok && ref.kind === 'damage') {
			ok = ref.rolls.every(x => x >= r.lo && x <= r.hi) && ref.critRolls.every(x => x >= r.critLo && x <= r.critHi);
			this.t.ranges.widths.push(r.hi - r.lo);
		}
		if (unusual) this.t.unusual.checked++;
		if (!ok) {
			this.t.ranges.notContained++;
			if (unusual) this.t.unusual.notContained++;
			this.t.example('notContained', {request, range: r, ref: {kind: ref.kind, rolls: ref.rolls, critRolls: ref.critRolls}});
		}
	}

	_bucketValues(pend, ctx, pair, request, input, H, row, remaining) {
		const {SpreadReference} = require('../reference/spread');
		if (!pair || !Array.isArray(pair.buckets)) return;
		const dealtRef = {};
		const bandRef = {};
		remaining.forEach((b, i) => {
			const bv = pair.buckets[i];
			if (!bv || !bv.values || bv.values.notComputed) { this.t.bucketValues.notComputed++; return; }
			const rep = parseSpreadText(this.table.rows[row][b].rep);
			const M = bv.stats[0];
			const hs = odds.band(M, ctx.pct, ctx.mark);
			for (const h of hs) {
				const ref = new SpreadReference(pend.snap, ctx.who, {nature: rep.nature, evs: rep.evs},
					{hp: ctx.role === 'attacker' ? h : undefined}).damage({...request, targetHp: ctx.role === 'target' ? h : undefined});
				const c = bv.values;
				const same = ref.kind === c.kind && JSON.stringify(ref.rolls) === JSON.stringify(c.rolls) &&
					JSON.stringify(ref.critRolls) === JSON.stringify(c.critRolls) && ref.typeMod === c.typeMod &&
					ref.accuracy === c.accuracy;
				let dealtSame = true;
				if (ctx.role === 'attacker') {
					dealtSame = c.kind !== 'damage' || (JSON.stringify(ref.dealt) === JSON.stringify(c.dealt) &&
						JSON.stringify(ref.critDealt) === JSON.stringify(c.critDealt));
					if (ref.kind === 'damage') dealtRef[b] = ref.dealt;
				} else if (c.kind === 'damage') {
					const e = (bv.band || []).find(x => x.hp === h);
					dealtSame = !!e && JSON.stringify(e.dealt) === JSON.stringify(ref.dealt) &&
						JSON.stringify(e.critDealt) === JSON.stringify(ref.critDealt);
					(bandRef[b] = bandRef[b] || {})[h] = ref.dealt;
				}
				this.t.bucketValues.compared++;
				if (!same || !dealtSame) {
					this.t.bucketValues.mismatches++;
					this.t.example('bucketValues', {request, bucket: b, rep: this.table.rows[row][b].rep, hp: h,
						calc: c, band: bv.band, ref: {kind: ref.kind, rolls: ref.rolls, critRolls: ref.critRolls, dealt: ref.dealt,
							critDealt: ref.critDealt, typeMod: ref.typeMod, accuracy: ref.accuracy}});
				}
			}
		});
		// the probabilities against the reference's values (3.10b, 3.16b)
		if (pair.notComputed || pair.certainKO === null) { this.t.probabilities.notComputed++; return; }
		const w = odds.weightsOf(this.table, row);
		for (const [statement, p] of [['certain_ko', pair.certainKO], ['possible_ko', pair.possibleKO]]) {
			let refRec;
			if (ctx.role === 'attacker') {
				const t = odds.slotMonOf(input, request.target);
				if (remaining.some(b => !dealtRef[b])) { this.t.probabilities.notComputed++; continue; }
				refRec = {kind: 'hp', hp: t.hp, dealt: dealtRef};
			} else {
				if (remaining.some(b => !bandRef[b])) { this.t.probabilities.notComputed++; continue; }
				refRec = {kind: 'band', dealt: bandRef};
			}
			const holds = {};
			for (const b of remaining) {
				if (refRec.kind === 'hp') {
					const d = refRec.dealt[b];
					holds[b] = statement === 'certain_ko' ? Math.min(...d) >= refRec.hp : Math.max(...d) >= refRec.hp;
				} else {
					const e = Object.entries(refRec.dealt[b]).map(([h, d]) => [Number(h), d]);
					holds[b] = statement === 'certain_ko' ? e.every(([h, d]) => Math.min(...d) >= h) : e.some(([h, d]) => Math.max(...d) >= h);
				}
			}
			const want = odds.probability(w, remaining, holds);
			this.t.probabilities.compared++;
			const says = pair.rangeSays || {};
			const bad = !(p >= 0 && p <= 1) || Math.abs(want - p) > 1e-6 ||
				(statement === 'certain_ko' && says.certain && p !== 1) || (says.impossible && p !== 0);
			if (bad) {
				this.t.probabilities.mismatches++;
				this.t.example('probabilities', {request, statement, calc: p, recomputed: want, rangeSays: says});
			}
			if (this.record) {
				this.record({id: `${this.game.gameId}:${this.battle.turn}:${request.attacker}>${request.target}:${request.move}`,
					statement, weights: Object.fromEntries(remaining.map(b => [b, w[b]])), remaining, ref: refRec, calc: p,
					range: {certain: statement === 'certain_ko' && !!says.certain, impossible: !!says.impossible}});
			}
		}
		// the bucket speeds through the speed interface (U9's port) against the reference (3.16a speed)
		this._speeds(pend, ctx, input, request, H, row, remaining);
	}

	_speeds(pend, ctx, input, request, H, row, remaining) {
		const {ReferenceSpeedSource} = require('../reference/spread');
		const source = this.speedSource; // the calculator's (U9's port), from the viewer's own view
		const refSource = new ReferenceSpeedSource(pend.snap);
		const mineSlot = ctx.role === 'attacker' ? request.target : request.attacker;
		const hSlot = ctx.role === 'attacker' ? request.attacker : request.target;
		const memberStats = this.calc.bucketMemberStats(row, pend.species.get(hSlot).id);
		const so = odds.speedOdds(source, input, {mine: mineSlot, theirs: hSlot, row, remaining, table: this.table, memberStats});
		if (so.notComputed) { this.t.speedValues.notComputed++; return; }
		const w = odds.weightsOf(this.table, row);
		const theirs = {};
		let my = null, tr = false;
		for (const b of remaining) {
			const r = refSource.speeds(null, {slot: hSlot, stats: memberStats[b].rep});
			theirs[b] = r.speeds[hSlot].stat;
			my = r.speeds[mineSlot].stat;
			tr = r.trickRoom;
			this.t.speedValues.compared++;
			if (r.speeds[hSlot].stat !== so.statements[b].theirs || r.speeds[mineSlot].stat !== so.statements[b].mine) {
				this.t.speedValues.mismatches++;
				this.t.example('speedValues', {request, bucket: b});
			}
		}
		for (const [statement, p] of [['faster', so.faster], ['slower', so.slower]]) {
			const holds = {};
			for (const b of remaining) holds[b] = statement === 'faster' ? (tr ? my < theirs[b] : my > theirs[b]) : (tr ? my > theirs[b] : my < theirs[b]);
			const want = odds.probability(w, remaining, holds);
			this.t.probabilities.compared++;
			if (!(p >= 0 && p <= 1) || Math.abs(want - p) > 1e-6) {
				this.t.probabilities.mismatches++;
				this.t.example('probabilities', {request, statement, calc: p, recomputed: want});
			}
			if (this.record) {
				this.record({id: `${this.game.gameId}:${this.battle.turn}:${mineSlot}~${hSlot}`, statement,
					weights: Object.fromEntries(remaining.map(b => [b, w[b]])), remaining,
					ref: {kind: 'speed', mine: my, theirs, trick_room: tr}, calc: p, range: null});
			}
		}
	}
}

class Tally {
	constructor() {
		this.observations = 0; this.hits = 0; this.orders = 0; this.orderSkipped = 0; this.orderExcluded = 0;
		this.orderSkippedCopied = 0;
		this.truthChecked = 0; this.truthRuledOut = 0; this.unusualObservations = 0; this.noRow = 0;
		// hits whose hidden Pokémon was a disguised Illusion user at the action's start: narrowed as the Pokémon shown,
		// left out of the truth check; shownTruthRuledOut: the shown Pokémon's own true spread ruled out (information).
		// identified: hits of one still under Illusion that the player had identified, judged as itself (not in the others)
		this.illusionHits = {observations: 0, leftOut: 0, shownTruthRuledOut: 0, identified: 0};
		this.hitSkipped = {};
		this.resets = {events: 0, nonFinite: 0, empty: 0, notPrior: 0};
		this.unusual = {checked: 0, notContained: 0};
		this.ranges = {samples: 0, notContained: 0, notComputed: 0, widths: []};
		this.rangeChanged = 0;
		this.refMismatch = 0; this.refCompared = 0; this.refNotComputed = 0; this.refEvaluations = 0; this.notComputedMemberObs = 0;
		this.refOtherRandom = 0; this.refOtherRandomComputed = 0;
		this.bucketValues = {compared: 0, mismatches: 0, notComputed: 0};
		this.speedValues = {compared: 0, mismatches: 0, notComputed: 0};
		this.orderRef = {compared: 0, mismatches: 0, notComputed: 0}; // 3.16c on order observations (merge 2)
		this.orderPriority = {compared: 0, mismatches: 0}; // the calculator's move priorities against the live queue's
		this.probabilities = {compared: 0, mismatches: 0, notComputed: 0};
		this.errors = 0; this.errorExamples = [];
		this.examples = {};
		this.turns = {};
	}
	error(e, ctx) {
		this.errors++;
		if (this.errorExamples.length < 10) this.errorExamples.push({...ctx, error: String(e && e.stack || e).slice(0, 600)});
	}
	example(kind, x) {
		const l = this.examples[kind] || (this.examples[kind] = []);
		if (l.length < 10) l.push(x);
	}
	byTurn(turn, avg) {
		const e = this.turns[turn] || (this.turns[turn] = {sum: 0, n: 0});
		e.sum += avg;
		e.n++;
	}
}

function makeBots(source, rng, calc) {
	if (source === 'maxdamage') return {p1: new MaxDamageBot({seed: rng.u32(), spreads, calc}), p2: new MaxDamageBot({seed: rng.u32(), spreads, calc})};
	return {p1: new RandomBot({seed: rng.u32()}), p2: new RandomBot({seed: rng.u32()})};
}

function summarize(t, games, extra = {}) {
	const widths = t.ranges.widths.slice().sort((a, b) => a - b);
	const turns = Object.fromEntries(Object.entries(t.turns).map(([k, v]) => [k, v.sum / v.n]));
	const out = {
		games, observations: t.observations, hits: t.hits, orders: t.orders,
		orderSkipped: t.orderSkipped, orderSkippedCopied: t.orderSkippedCopied, orderExcluded: t.orderExcluded, hitSkipped: t.hitSkipped, noRow: t.noRow,
		truthChecked: t.truthChecked, truthRuledOut: t.truthRuledOut, unusualObservations: t.unusualObservations,
		illusionHits: t.illusionHits,
		unusual: t.unusual, resets: t.resets,
		ranges: {samples: t.ranges.samples, notContained: t.ranges.notContained, notComputed: t.ranges.notComputed,
			medianWidth: widths.length ? widths[widths.length >> 1] : null},
		rangeChanged: t.rangeChanged,
		refCompared: t.refCompared, refMismatch: t.refMismatch, refNotComputed: t.refNotComputed, refEvaluations: t.refEvaluations,
		refOtherRandom: t.refOtherRandom, refOtherRandomComputed: t.refOtherRandomComputed,
		bucketValues: t.bucketValues, speedValues: t.speedValues, probabilities: t.probabilities,
		orderRef: t.orderRef, orderPriority: t.orderPriority,
		bucketsByTurn: turns, errors: t.errors, errorExamples: t.errorExamples, examples: t.examples, ...extra,
	};
	out.passed = t.observations > 0 && t.truthRuledOut === 0 && t.unusual.notContained === 0 && t.resets.nonFinite === 0 &&
		t.resets.empty === 0 && t.resets.notPrior === 0 && t.rangeChanged === 0 && t.refMismatch === 0 &&
		t.bucketValues.mismatches === 0 && t.speedValues.mismatches === 0 && t.probabilities.mismatches === 0 &&
		t.ranges.notContained === 0 && t.refOtherRandomComputed === 0 && t.errors === 0 &&
		t.orderRef.mismatches === 0 && t.orderPriority.mismatches === 0;
	return out;
}

function run({games, seed, calculator = 'verify', sources = ['random', 'maxdamage'], progressPath = null, progressEveryS = 60,
	dumpPath = null, refCheck = true, check = '3.11', illusion = false} = {}) {
	return Promise.resolve().then(() => runSync({games, seed, calculator, sources, progressPath, progressEveryS, dumpPath, refCheck, check,
		illusion}));
}

function runSync({games, seed, calculator, sources, progressPath, progressEveryS, dumpPath, refCheck, check, illusion}) {
	if (!(Number.isInteger(games) && games >= 1)) throw new Error(`calc_narrow: bad games ${games}`);
	if (!Number.isFinite(seed)) throw new Error('calc_narrow: a numeric seed is required');
	if (typeof sources === 'string') sources = sources.split(',');
	const calc = loadCalculator(calculator);
	const botCalc = forBots(calculator !== 'verify', calc);
	const table = odds.loadTable();
	odds.attach(calc, table);
	const rng = new Rng(seed);
	const teams = new Teams3({seed: rng.u32()});
	// the focused Illusion re-check (2026-12-21): every game holds an Illusion user (harness/illusion_teams.js)
	const ill = illusion ? new IllusionPairs({seed, normal: teams}) : null;
	const events = illusion ? new IllusionEvents() : null;
	const t = new Tally();
	let dumpFd = null;
	if (dumpPath) {
		fs.mkdirSync(path.dirname(dumpPath), {recursive: true});
		dumpFd = fs.openSync(dumpPath, 'w');
	}
	const record = dumpFd === null ? null : rec => fs.writeSync(dumpFd, JSON.stringify(rec) + '\n');
	const prog = progressPath ? new ProgressWriter(progressPath, {check, runSeed: seed, target: games,
		buildHash: calc.buildHash ? calc.buildHash() : null, everyS: progressEveryS}) : null;
	const t0 = Date.now();
	const progressCounts = () => ({mismatches: t.truthRuledOut + t.refMismatch + t.bucketValues.mismatches + t.probabilities.mismatches +
		t.rangeChanged + t.unusual.notContained + t.speedValues.mismatches + t.orderRef.mismatches + t.orderPriority.mismatches,
		errors: t.errors, situations: t.observations});
	let played = games; // games played (fewer when stopped early)
	for (let gi = 0; gi < games; gi++) {
		const gameSeed = rng.u32();
		const pair = ill ? ill.pair(gi) : null;
		const t1 = pair ? pair.p1 : teams.next(), t2 = pair ? pair.p2 : teams.next();
		const source = sources[gi % sources.length];
		const bots = makeBots(source, new Rng(rng.u32()), botCalc);
		if (pair) bots[pair.forcedSide] = bringIllusion(bots[pair.forcedSide], pair[pair.forcedSide]);
		const g = new Game({gameId: `cn${seed}-${gi}`, seed: gameSeed, teams: {p1: t1, p2: t2}});
		new Watcher(g, {calc, table, checks: true, refCheck, tally: t, record});
		while (!g.ended) {
			for (const side of g.waiting()) {
				decide(g, side, bots[side]);
				if (g.ended) break;
			}
			if (events) events.step(g.battle);
			// 3.0c: a line at least every progressEveryS while a long game runs (done: the games finished so far); a
			// checkpoint stop is still taken between games (prog.update below), so no result changes
			if (prog && !g.ended) prog.beat(gi, progressCounts());
		}
		if (events) events.end(g.battle);
		if (prog) prog.update(gi + 1, progressCounts());
		if (prog && prog.stopped) { played = gi + 1; break; } // checkpoint stop (formal calls and hunt slices; progress.js)
	}
	if (dumpFd !== null) fs.closeSync(dumpFd);
	const out = summarize(t, played, {seconds: (Date.now() - t0) / 1000, teams: teams.stats,
		...(ill ? {illusion: {teams: ill.stats, forcedTeams: ill.forced.stats, events: events.counts}} : {})});
	if (prog) prog.close(played, progressCounts());
	return out;
}

// ---------------------------------------------------------------------------------------------------------
// Named scenarios (3.11d)

/**
 * Plays a scenario: the situation (engine/src/calc/gen/situation.js), then each turn's choices; both players
 * narrow. mode 'calc' (the calculator) or 'reference' (Showdown's own values: what the scenario file stores).
 */
function playScenario(scenario, {mode, calculator = 'verify'}) {
	const {buildSituation} = require('../calc/gen/situation');
	const calc = loadCalculator(calculator);
	const table = odds.loadTable();
	odds.attach(calc, table);
	const {game} = buildSituation(scenario.setup);
	const t = new Tally();
	const w = new Watcher(game, {calc, table, checks: mode === 'calc', refCheck: mode === 'calc', mode, tally: t});
	for (const turn of scenario.choices) {
		for (const side of ['p1', 'p2']) {
			if (!turn[side]) continue;
			const r = game.choose(side, turn[side]);
			if (!r.ok) throw new Error(`scenario ${scenario.name}: ${side} choice ${turn[side]} refused: ${JSON.stringify(r)}`);
		}
	}
	const events = w.events.map(e => ({viewer: e.viewer, type: e.type, k: e.k, before: e.before, after: e.after, reset: e.reset}));
	const truth = {};
	for (const side of game.battle.sides) {
		side.team.forEach((set, k) => {
			const row = odds.rowOf(set.species, table);
			truth[`${side.id}:${k}`] = row ? bucketOfText(table, row, spreadText(set)) : null;
		});
	}
	return {events, truth, tally: t, game};
}

const NAME_RE = /^[a-z0-9][a-z0-9_]*$/;

/**
 * A narrowing scenario file's object. expect: what the scenario is about, checked when it is written and when it
 * runs: {hits?: n (at least), orders?: n (at least), ruledOut?: true (something is ruled out), noOrder?: true
 * (no order observation: the pair is excluded), tieKept?: true (an order observation with an exact speed tie keeps
 * the truth), reset?: true}.
 */
function makeNarrowingScenario({name, topic, description = '', setup, choices, expect = {}}) {
	if (!NAME_RE.test(name)) throw new Error(`scenario name ${JSON.stringify(name)}`);
	if (!TOPICS.includes(topic)) throw new Error(`scenario ${name}: unknown topic ${topic}`);
	const {events, truth, tally} = playScenario({name, setup, choices}, {mode: 'reference'});
	if (tally.errors) throw new Error(`scenario ${name}: ${JSON.stringify(tally.errorExamples)}`);
	const scenario = {name, topic, description, setup, choices, observations: events.map(e => ({viewer: e.viewer, type: e.type, k: e.k})),
		expected: {events, truth, expect}};
	const problems = expectProblems(scenario, events, tally);
	if (problems.length) throw new Error(`scenario ${name}: ${problems.join('; ')}`);
	return scenario;
}

function expectProblems(scenario, events, tally) {
	const ex = scenario.expected.expect || {};
	const out = [];
	const hits = events.filter(e => e.type === 'hit').length, orders = events.filter(e => e.type === 'order').length;
	if (ex.hits && hits < ex.hits) out.push(`${hits} hit observations, expected at least ${ex.hits}`);
	if (ex.orders && orders < ex.orders) out.push(`${orders} order observations, expected at least ${ex.orders}`);
	if (ex.noOrder && orders) out.push(`${orders} order observations, expected none`);
	if (ex.ruledOut && !events.some(e => !e.reset && e.after.length < e.before.length)) out.push('nothing was ruled out');
	if (ex.reset && !events.some(e => e.reset)) out.push('no reset');
	if (tally.truthRuledOut) out.push(`the truth was ruled out ${tally.truthRuledOut} times`);
	if (ex.tieKept && !events.some(e => e.type === 'order' && e.after.length === e.before.length)) out.push('no order observation kept everything');
	return out;
}

function runNamed(scenario, {calculator = 'verify'} = {}) {
	try {
		const {events, tally} = playScenario(scenario, {mode: 'calc', calculator});
		const want = scenario.expected.events;
		const problems = expectProblems(scenario, events, tally);
		if (JSON.stringify(events) !== JSON.stringify(want)) problems.push('the narrowed sets differ from the reference\'s');
		if (tally.errors) problems.push(`errors: ${JSON.stringify(tally.errorExamples)}`);
		for (const k of ['rangeChanged', 'refMismatch']) if (tally[k]) problems.push(`${k} ${tally[k]}`);
		if (tally.bucketValues.mismatches) problems.push(`bucket values ${tally.bucketValues.mismatches}`);
		if (tally.probabilities.mismatches) problems.push(`probabilities ${tally.probabilities.mismatches}`);
		if (tally.ranges.notContained) problems.push(`range not contained ${tally.ranges.notContained}`);
		if (tally.speedValues.mismatches) problems.push(`speed values ${tally.speedValues.mismatches}`);
		if (tally.orderRef.mismatches) problems.push(`order observations ${tally.orderRef.mismatches}`);
		if (tally.orderPriority.mismatches) problems.push(`move priorities ${tally.orderPriority.mismatches}`);
		return {passed: problems.length === 0, details: {problems, events, want}};
	} catch (e) {
		return {passed: false, details: {error: String(e.stack || e)}};
	}
}

function scenarioPath(s) {
	return path.join(path.resolve(__dirname, '..', '..', '..'), 'calc/scenarios/narrowing', `${s.name}.json`);
}

// ---------------------------------------------------------------------------------------------------------
// 3.11e: pairs of games that differ only in what the player has not observed

function respreadEntries(team, idx, rng) {
	const NATURES = ['Adamant', 'Bold', 'Brave', 'Calm', 'Careful', 'Gentle', 'Hasty', 'Impish', 'Jolly', 'Lax', 'Lonely',
		'Mild', 'Modest', 'Naive', 'Naughty', 'Quiet', 'Rash', 'Relaxed', 'Sassy', 'Timid', 'Serious'];
	return team.map((set, i) => {
		if (!idx.includes(i)) return set;
		const evs = {hp: 0, atk: 0, def: 0, spa: 0, spd: 0, spe: 0};
		let left = 66;
		while (left > 0) {
			const open = STATS.filter(s => evs[s] < 32);
			const s = open[rng.int(open.length)];
			const add = Math.min(left, 32 - evs[s], 1 + rng.int(16));
			evs[s] += add;
			left -= add;
		}
		return {...set, nature: NATURES[rng.int(NATURES.length)], evs};
	});
}

function playerData(game, side) {
	const {request, view} = game.playerInput(side);
	return JSON.stringify(request) + '\n' + view;
}

/**
 * Each pair: the same teams and seed, p2 brings the same four in the same order; in game b, p2's two sheet
 * entries left behind and its two brought last get other spreads. Both games are played with the same choices
 * (seeded random players in game a, replayed into b) while p1's view stays byte-identical; at every p1 decision
 * point p1's narrowed sets must be identical. A pair counts as identical when every compared point was.
 */
function viewPairs({pairs, seed, calculator = 'verify', maxTurns = 12, plant = null} = {}) {
	const calc = loadCalculator(calculator);
	const table = odds.loadTable();
	odds.attach(calc, table);
	const rng = new Rng(seed);
	const src = new Teams3({seed: rng.u32()});
	const out = {pairs: 0, identical: 0, differing: 0, points: 0, observations: 0, examples: [], skipped: 0};
	for (let k = 0; out.pairs < pairs; k++) {
		if (k > pairs * 20) throw new Error('viewPairs: too many candidates skipped');
		const t1 = src.next(), t2 = src.next();
		const gseed = rng.u32();
		const order = [0, 1, 2, 3, 4, 5];
		for (let i = 5; i > 0; i--) { const j = rng.int(i + 1); [order[i], order[j]] = [order[j], order[i]]; }
		const t2b = respreadEntries(t2, [order[2], order[3], order[4], order[5]], new Rng(rng.u32()));
		const a = new Game({gameId: `vpa${k}`, seed: gseed, teams: {p1: t1, p2: t2}});
		const b = new Game({gameId: `vpb${k}`, seed: gseed, teams: {p1: t1, p2: t2b}});
		const ta = new Tally(), tb = new Tally();
		const wa = new Watcher(a, {calc, table, checks: false, refCheck: false, tally: ta});
		const wb = new Watcher(b, {calc, table, checks: false, refCheck: false, tally: tb});
		// planted leak (self-test of this check): p1's narrowing reads p2's true spreads (keeps only the true bucket)
		const peek = (w, g, team) => {
			const n = w.narrow.p1;
			n._rows(g.factInput('p1'));
			for (const [i, st] of n.sets) {
				if (!st.row) continue;
				const tb = bucketOfText(table, st.row, spreadText(team[i]));
				if (tb !== null) st.remaining = [tb];
			}
		};
		const team = `team ${order.map(i => i + 1).join('')}`;
		if (!a.choose('p1', 'team 1234').ok || !b.choose('p1', 'team 1234').ok || !a.choose('p2', team).ok || !b.choose('p2', team).ok) {
			out.skipped++;
			continue;
		}
		const bots = {p1: new RandomBot({seed: rng.u32()}), p2: new RandomBot({seed: rng.u32()})};
		let same = true, points = 0;
		for (let step = 0; step < 4 * maxTurns && !a.ended && !b.ended; step++) {
			if (playerData(a, 'p1') !== playerData(b, 'p1')) break; // p1 has now seen a difference
			if (a.waiting().includes('p1')) {
				points++;
				if (plant === 'peek') { peek(wa, a, t2); peek(wb, b, t2b); }
				const x = JSON.stringify(wa.narrow.p1.snapshot()), y = JSON.stringify(wb.narrow.p1.snapshot());
				if (x !== y) {
					same = false;
					if (out.examples.length < 10) out.examples.push({pair: k, turn: a.battle.turn, a: x, b: y});
					break;
				}
			}
			const before = a.choices.length;
			for (const side of a.waiting()) decide(a, side, bots[side]);
			for (const c of a.choices.slice(before)) b.choose(c.side, c.choice);
			if (a.battle.turn > maxTurns) break;
		}
		if (points === 0) { out.skipped++; continue; }
		out.pairs++;
		out.points += points;
		out.observations += ta.observations;
		if (same) out.identical++;
		else out.differing++;
	}
	out.passed = out.identical === out.pairs;
	return out;
}

module.exports = {TOPICS, run, runNamed, viewPairs, makeNarrowingScenario, playScenario, scenarioPath, referenceKept,
	RefCases, parseAction, Watcher, Tally, TRANSFORMED};

if (require.main === module) {
	const args = Object.fromEntries(process.argv.slice(2).reduce((acc, x, i, all) => {
		if (x.startsWith('--')) acc.push([x.slice(2), all[i + 1] && !all[i + 1].startsWith('--') ? all[i + 1] : true]);
		return acc;
	}, []));
	const num = k => (args[k] === undefined ? undefined : Number(args[k]));
	const p = args.mode === 'pairs' ? Promise.resolve(viewPairs({pairs: num('pairs'), seed: num('seed')})) :
		run({games: num('games'), seed: num('seed'), progressPath: args.progress || null, dumpPath: args.dump || null,
			refCheck: args.refCheck !== 'false', progressEveryS: num('every') || 60});
	p.then(r => {
		const text = JSON.stringify(r);
		if (args.out) fs.writeFileSync(args.out, text + '\n');
		process.stdout.write(text + '\n');
		process.exit(r.passed ? 0 : 1);
	}, e => { console.error(e); process.exit(2); });
}
