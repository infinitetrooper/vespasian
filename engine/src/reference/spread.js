'use strict';
// TEST ONLY. Never loaded by the fact path (check 3.0e). The reference for the hidden-spread checks (3.3, 3.11,
// 3.16; U11): Showdown's own damage function (engine/src/reference/damage.js) and Showdown's own speed, run on
// copies of the battle in which one Pokémon's spread is replaced by a guess.
//
// Setting a spread on a copy (setSpread) is Showdown's own arithmetic: the Pokémon's set gets the nature and Stat
// Points, its stats are Battle.spreadModify(species.baseStats, set) (the Champions statModify), with
// species.maxHP when the species has one, written where Pokemon.setSpecies writes them (baseStoredStats,
// storedStats, speed), and its max HP is the new HP stat (baseMaxhp, maxhp), with the HP given (`hp`, default:
// the same HP lost as in the real battle, at least 1). A transformed Pokémon, or one with Power Trick or Power
// Shift, is refused (its stored stats are not its spread's; the calculator marks those 'not computed').
//
// SpreadReference(battle, {side, index}, guess, {hp, track}) extends Reference: every fresh copy it makes gets
// the guess. With track: true every read of the guessed Pokémon's spread-derived fields on the copies is
// recorded (`reads`: 'storedStats.atk', 'baseStoredStats.spe', 'hp', 'maxhp', 'baseMaxhp', 'speed',
// 'set.nature', 'set.evs.hp', ...): two guesses equal on every recorded field give the computation the same
// answer, because the copies differ in nothing else (the harnesses use this to compute each distinct case once).
// `readValues` (Map) keeps each field's value at its first read, so a harness can check that the values it keys a
// case by are the ones the copy read (a forme change rewrites the stored stats from another forme's base stats).
//
//   setSpread(battle, pokemon, {nature, evs} | {stats}, {hp}) -> the stats set (hp atk def spa spd spe)
//   spreadStats(battle, species, {nature, evs}) -> [6]   Showdown's own stats for a spread (no battle change)
//   monOf(battle, {side, index}) -> the Pokémon of a sheet entry (or null if it was not brought)
//   new SpreadReference(...).damage(q) / .values(q, {crit})   .reads (Set)
//   new ReferenceSpeedSource(battle)   the speed interface's reference stand-in (engine/src/calc/speedsource.js):
//     .speeds(input, guess) -> {speeds: {slot: {stat, actionSpeed}}, trickRoom}
//     .orderKeys(input, guess, slots) -> {slot: {order, priority, speed}}  the sort keys of the slots' queued move
//       actions, computed again with the guess set (Showdown's own updateSpeed and getActionSpeed)

const {Reference, snapshotString, slotOf} = require('./damage');
const {freshCopy} = require('./copies');

const STATS = ['hp', 'atk', 'def', 'spa', 'spd', 'spe'];
const SIDES = {p1: 0, p2: 1};

/**
 * The Pokémon a guess is about: {slot: 'p2a'} (an active slot), or {side, set: {species, name}} (matched by its set:
 * a copy's team lists only the Pokémon brought, so sheet indices do not carry over to copies), or {side, index} on
 * the live battle only (a sheet index).
 */
function monOf(battle, who) {
	if (who.slot) {
		const sd = battle.sides[Number(who.slot[1]) - 1];
		return sd.active['abcdef'.indexOf(who.slot[2])] || null;
	}
	const sd = battle.sides[typeof who.side === 'number' ? who.side : SIDES[who.side]];
	if (who.set) {
		const id = x => String(x || '').toLowerCase().replace(/[^a-z0-9]+/g, '');
		return sd.pokemon.find(p => id(p.set.species) === id(who.set.species) && p.set.name === who.set.name) || null;
	}
	const set = sd.team[who.index];
	return sd.pokemon.find(p => p.set === set) || null;
}

function spreadStats(battle, species, {nature, evs}) {
	const sp = battle.dex.species.get(species);
	const stats = battle.spreadModify(sp.baseStats, {nature, evs: {...evs}, ivs: {hp: 31, atk: 31, def: 31, spa: 31, spd: 31, spe: 31}, level: 50});
	if (sp.maxHP) stats.hp = sp.maxHP;
	return STATS.map(s => stats[s]);
}

const BLOCKING_VOLATILES = ['powertrick', 'powershift'];

function setSpread(battle, p, guess, {hp} = {}) {
	if (p.transformed) throw new Error('setSpread: the Pokémon is transformed');
	for (const v of BLOCKING_VOLATILES) if (p.volatiles[v]) throw new Error(`setSpread: the Pokémon has ${v}`);
	let stats;
	if (guess.stats) {
		stats = {};
		STATS.forEach((s, i) => { stats[s] = guess.stats[i]; });
	} else {
		p.set.nature = guess.nature;
		p.set.evs = {...guess.evs};
		stats = battle.spreadModify(p.species.baseStats, p.set);
		if (p.species.maxHP) stats.hp = p.species.maxHP;
	}
	const lost = p.maxhp - p.hp;
	// Pokemon.speed is what Showdown's last updateSpeed wrote (getActionSpeed), or setSpecies' storedStats.spe if no
	// update ran since; the guess keeps whichever the battle has (a copy taken at a move action's start has the first)
	// update ran since; the guess keeps whichever the battle has (a copy taken at a move action's start has the first).
	// A battle whose Pokemon.speed is neither (a constructed situation whose boosts or status were set after the last
	// update) cannot say what the field would hold with the guess: the field then throws when read, until Showdown
	// writes it again, so no value is ever made from it.
	const fresh = p.speed === p.getActionSpeed();
	const stale = p.speed === p.storedStats.spe;
	p.baseStoredStats = {...stats};
	for (const s of STATS.slice(1)) p.storedStats[s] = stats[s];
	if (fresh || stale) {
		p.speed = fresh ? p.getActionSpeed() : p.storedStats.spe;
	} else {
		Object.defineProperty(p, 'speed', {
			get() { throw new Error('setSpread: Pokemon.speed read, but the battle\'s value was out of date when the guess was set'); },
			set(x) { Object.defineProperty(p, 'speed', {value: x, writable: true, enumerable: true, configurable: true}); },
			enumerable: true, configurable: true,
		});
	}
	p.baseMaxhp = stats.hp;
	p.maxhp = stats.hp;
	if (p.hp > 0) p.hp = hp !== undefined && hp !== null ? hp : Math.max(1, stats.hp - lost);
	return STATS.map(s => stats[s]);
}

/**
 * Records reads of the guessed Pokémon's spread-derived fields (own-property getters on the copy's objects). Two
 * kinds of read are recorded by what they can tell apart, not by value (each use was checked in the pinned
 * Showdown): an HP read inside Side.allies / Side.foes is a truthiness test ('hp>0'); `Pokemon.speed` is only ever
 * compared with other Speeds (handler order: resolvePriority, speedSort, comparePriority), so its read is recorded
 * as 'speed' and keyed by its order against every other Pokémon's (RefCases).
 */
function trackReads(p, reads, battle = null, values = null) {
	let truth = 0, logging = 0;
	if (battle) {
		// battle.add / addSplit only write log lines (the copy has no log and sends nothing): reads made while a line
		// is built (getHealth, getDetails) cannot reach a value, so they are not recorded
		for (const name of ['add', 'addSplit']) {
			const fn = battle[name];
			battle[name] = function (...args) {
				logging++;
				try {
					return fn.apply(this, args);
				} finally {
					logging--;
				}
			};
		}
		for (const side of battle.sides) {
			for (const name of ['allies', 'foes']) {
				const fn = side[name];
				side[name] = function (...args) {
					truth++;
					try {
						return fn.apply(this, args);
					} finally {
						truth--;
					}
				};
			}
		}
	}
	// values: the value each field had when it was first read (RefCases checks its key against them)
	const note = (f, v) => {
		reads.add(f);
		if (values && !values.has(f)) values.set(f, v);
	};
	const watchObj = (obj, prefix) => {
		for (const k of Object.keys(obj)) {
			let v = obj[k];
			Object.defineProperty(obj, k, {
				get() { if (!logging) note(`${prefix}.${k}`, v); return v; },
				set(x) { v = x; },
				enumerable: true, configurable: true,
			});
		}
	};
	watchObj(p.storedStats, 'storedStats');
	watchObj(p.baseStoredStats, 'baseStoredStats');
	watchObj(p.set.evs, 'set.evs');
	for (const k of ['hp', 'maxhp', 'baseMaxhp', 'speed']) {
		const d = Object.getOwnPropertyDescriptor(p, k);
		if (d && d.get) continue; // Pokemon.speed out of date (setSpread): any read throws already
		let v = p[k];
		Object.defineProperty(p, k, {
			get() {
				if (!logging) {
					const f = k === 'hp' && truth > 0 ? 'hp>0' : k;
					note(f, f === 'hp>0' ? (v > 0 ? 1 : 0) : v);
				}
				return v;
			},
			set(x) { v = x; },
			enumerable: true, configurable: true,
		});
	}
	// a new stats object written over the watched one (Pokemon.setSpecies) is itself a change the copy makes;
	// its reads are not of the guess any more, so it is left unwatched
	let nature = p.set.nature;
	Object.defineProperty(p.set, 'nature', {
		get() { if (!logging) note('set.nature', nature); return nature; },
		set(x) { nature = x; },
		enumerable: true, configurable: true,
	});
}

/** One draw answered from a script (SpreadReference._every): PRNG.random's forms random(n) and random(m, n). */
function scriptedDraw(sc, from, to) {
	if (from === undefined) { sc.float = true; return 0; }
	const [lo, hi] = to === undefined ? [0, from] : [from, to];
	const pos = sc.taken.length;
	const c = pos < sc.seq.length ? sc.seq[pos] : 0;
	sc.taken.push(c);
	sc.ranges.push(hi - lo);
	return lo + c;
}

class SpreadReference extends Reference {
	constructor(battle, who, guess, {hp, track = false} = {}) {
		// `battle`: the live battle, or a snapshot string (snapshotString) taken earlier
		super(typeof battle === 'string' ? {toJSON: () => ({})} : battle);
		if (typeof battle === 'string') this.snapStr = battle;
		this.who = who;
		this.guess = guess;
		this.hp = hp;
		this.track = track;
		this.reads = new Set();
		this.readValues = new Map(); // field -> its value at its first read (track: true)
		this.start = null; // {species, stats}: the guessed Pokémon in the first copy, right after the guess was set
	}

	_copy(rec) {
		// always from the snapshot's text: Battle.fromJSON of a parsed object shares the object's parts (the sets)
		// with the copy, so a guess written on one copy would reach the next
		const copy = super._copy(rec);
		const p = monOf(copy, this.who);
		if (!p) throw new Error('SpreadReference: the guessed Pokémon is not in the battle');
		const stats = setSpread(copy, p, this.guess, {hp: this.hp});
		// the guessed Pokémon's forme and stats as the copy starts (before any of the move runs; every copy is the
		// same): a harness that keys cases by stats it made itself checks them against these (calc_narrow referenceKept)
		if (!this.start) this.start = {species: p.species.name, stats};
		if (this.track) trackReads(p, this.reads, copy, this.readValues);
		const sc = this.script;
		if (sc) {
			// values(): every other draw answers from the script (see _every), counted as before
			copy.prng.random = function (from, to) {
				rec.otherRandom++;
				return scriptedDraw(sc, from, to);
			};
		}
		return copy;
	}

	/**
	 * One forced computation (roll i) with every outcome of every other random draw Showdown makes in it (a speed
	 * tie between handlers shuffles them, for example): each draw is answered in turn with each value it can take,
	 * depth first. Returns the one answer they all give, or {undetermined: cause} when they differ (the value is
	 * itself random) or a draw has no finite set of outcomes.
	 */
	_every(rec, q, i, crit) {
		const LIMIT = 512;
		let seq = [];
		let first = null, firstKey = null;
		for (let leaves = 1; ; leaves++) {
			this.script = {seq, taken: [], ranges: [], float: false};
			let one;
			try {
				one = this._one(rec, q, i, crit);
			} finally {
				var sc = this.script; // eslint-disable-line no-var
				this.script = null;
			}
			if (sc.float) return {undetermined: 'a draw of a fraction'};
			const key = JSON.stringify([one.value, one.dealt, !!one.cannot, one.typeMod]);
			if (first === null) { first = one; firstKey = key; } else if (key !== firstKey) return {undetermined: 'the value depends on another random draw'};
			let k = sc.taken.length - 1;
			while (k >= 0 && sc.taken[k] + 1 >= sc.ranges[k]) k--;
			if (k < 0) return first;
			if (leaves >= LIMIT) return {undetermined: `more than ${LIMIT} outcomes of other random draws`};
			seq = sc.taken.slice(0, k).concat([sc.taken[k] + 1]);
		}
	}

	/** Only the 16 values of one crit state (getDamage's and after the damage step), on 16 fresh copies. */
	values({attacker, target, move, hit = 1, targetHp}, {crit = false} = {}) {
		const {Recorder} = require('./damage');
		const rec = new Recorder();
		const q = {attacker, target, move, hit, targetHp};
		const raw = [], dealt = [];
		let cannot = 0;
		for (let i = 0; i < 16; i++) {
			const one = this._every(rec, q, i, crit);
			if (one.undetermined) return {kind: 'undetermined', undetermined: one.undetermined, rolls: null, dealt: null, otherRandom: rec.otherRandom};
			if (one.cannot) cannot++;
			raw.push(one.value);
			dealt.push(one.dealt);
		}
		let kind;
		if (cannot) kind = cannot === 16 ? 'cannot' : 'mixed';
		else if (raw.every(v => typeof v === 'number')) kind = 'damage';
		else if (raw.every(v => v === false)) kind = 'immune';
		else if (raw.every(v => v === undefined || v === null)) kind = 'nodamage';
		else kind = 'mixed';
		// otherRandom: the other draws made (each answered with every outcome, all giving these values)
		return {kind, rolls: kind === 'damage' ? raw : null, dealt: kind === 'damage' ? dealt : null, otherRandom: rec.otherRandom};
	}
}

/** The speed interface's reference stand-in (see the header; TEST ONLY: the fact path uses the speed unit's). */
class ReferenceSpeedSource {
	constructor(battle) {
		this.snapStr = typeof battle === 'string' ? battle : snapshotString(battle);
	}

	_fresh() {
		const c = freshCopy(this.snapStr); // = Battle.fromJSON(this.snapStr), object for object (copies.js)
		c.send = () => {};
		return c;
	}

	_withGuess(guess) {
		const c = this._fresh();
		if (guess) {
			const p = monOf(c, guess);
			if (!p) throw new Error('ReferenceSpeedSource: the guessed Pokémon is not in the battle');
			setSpread(c, p, guess.stats ? {stats: guess.stats} : guess);
		}
		c.updateSpeed();
		return c;
	}

	speeds(input, guess = null) {
		const c = this._withGuess(guess);
		const speeds = {};
		for (const side of c.sides) {
			for (const p of side.active) {
				if (!p || p.fainted) continue;
				speeds[slotOf(p)] = {stat: p.getStat('spe', false, false), actionSpeed: p.getActionSpeed()};
			}
		}
		return {speeds, trickRoom: !!c.field.getPseudoWeather('trickroom')};
	}

	/**
	 * running: the action that has just been taken off the queue (its move action is starting), as
	 * {slot, move, fractionalPriority, order}: it is put back as a move action on the copy for its keys.
	 */
	orderKeys(input, guess, slots, running = null) {
		const c = this._withGuess(guess);
		const out = {};
		for (const slot of slots) {
			let action = c.queue.list.find(a => a.choice === 'move' && a.pokemon && slotOf(a.pokemon) === slot);
			if (!action && running && running.slot === slot) {
				const p = monOf(c, {slot});
				action = {choice: 'move', order: running.order, pokemon: p, move: c.dex.getActiveMove(running.move),
					fractionalPriority: running.fractionalPriority || 0, targetLoc: running.targetLoc};
			}
			if (!action) return {notComputed: {cause: `no queued move action for ${slot}`}};
			c.getActionSpeed(action);
			out[slot] = {order: action.order, priority: action.priority, speed: action.speed};
		}
		return out;
	}
}

module.exports = {setSpread, spreadStats, monOf, trackReads, SpreadReference, ReferenceSpeedSource, STATS, scriptedDraw};
