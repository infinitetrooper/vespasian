'use strict';
// Look-ahead, package LA1: what a player's own view lines fix about counters and history that the calculator's input
// (engine/src/calc/state.js SCHEMA) does not hold and a battle that is to be played on needs. Pure: lines and a plain
// input in, plain JSON out; no battle, no clock, no random numbers. Both producers of the root text call it
// (docs/think-ahead-plan.md section 4.4), so the same lines and input give the same bytes.
//
//   readTimers(viewLines, side, input) -> timers
//     viewLines  every line this player has been shown so far, in order (array, or one string joined with '\n')
//     side       the player ('p1' | 'p2'); checked only, the lines are read the same way for both sides
//     input      the calculator's input of the same moment (names, sheet abilities and items are read from it)
//
//   timers = {
//     v: 1,
//     mons: {p1: {<sheet index>: MON}, p2: {...}},     only Pokémon the lines have shown on the field
//     sides: {p1: {conditions: {<id>: {seq, by}}, faints: [turn, ...],
//                  shiny: [<sheet index>, ...], shown: n}, p2: ...},   standing side conditions as started; the shiny
//                                                      Pokémon and the number of Pokémon shown at team preview
//     field: {weather: {by} | null, terrain: {by} | null, pseudo: {<id>: {seq, by}}},
//     slots: [<name>, ...]                             pending effects of a slot nothing in the input shows (Wish, Future
//                                                      Sight, Healing Wish ...); the builder refuses them by name
//     raised: ['p1' | 'p2', ...]                       sides with a Pokémon whose stats rose after the end of the last turn and
//                                                      that no Opportunist or Mirror Herb has copied since
//     statsMixed: bool                                 Power Split, Guard Split or Speed Swap made the stats of a Pokémon in
//                                                      play from another's. The player is told no number, so the builder
//                                                      refuses it (`stats`)
//   }
//   MON = {
//     came: seq,                                       when its ability last started (switch-in, Mega Evolution, a new
//                                                      ability): the order Showdown settles equal-Speed redirections by
//     pp: {<move id>: uses},                           PP spent as shown: 1 per own move line, more for a foe's Pressure
//     used: [<move id>, ...],                          moves it has spent PP on in this stay (Last Resort)
//     lastMove: '<move id>' | '',                      the last move it used itself in this stay ('' none)
//     lastAim: -2 | -1 | 1 | 2,                        the place that move was shown to aim at, counted as Showdown does
//                                                      from the user (own side negative); 1 when none was shown. A
//                                                      move that goes on by itself (recharge, a rampage) keeps it.
//     lastAbility: '<ability id>' | '',                an ability shown since the sheet's (Mega, Trace, ...)
//     bond: true                                       its Battle Bond has worked (only then; for the whole game)
//     status: null | {id, seen, fixed, stage, by},     seen: turns it could not move because of this sleep / freeze;
//                                                      fixed: a sleep of known length (Rest: 3) or null;
//                                                      stage: badly poisoned: the residual ticks in this stay
//     vol: {<volatile id>: {seq, left, ticks, by, slot, effect, count, hits, move}}
//   }                                                  volatiles as started by a line (the input says which still stand):
//     seq     order in which it started (Showdown keeps volatiles in that order)
//     left    turns left where the view fixes them, else null
//     ticks   ends of turn it has lasted
//     by      [side, sheet index] of the Pokémon that caused it, or null;  slot: the slot that one stood in ('p1a')
//     effect  the move that caused it ('' unknown)
//     count   stall: consecutive successes (Showdown's counter is 3^count); else null
//     hits    confusion: turns it has already acted confused; substitute: hits it has taken
//     move    a charging move's id, else ''
//   by is null when the lines do not say.
//
// What stays hidden after this (sampled by world.js): how long a sleep, a confusion, a partial trap or a rampage lasts,
// the HP a Substitute has left once hit, and where a charging move is aimed (Showdown blanks the target of that line).

const {Dex} = require('pokemon-showdown/dist/sim/dex');

const DEX = Dex.mod('champions');
const toID = s => String(s || '').toLowerCase().replace(/[^a-z0-9]+/g, '');
const SIDES = ['p1', 'p2'];
const PROTECT_LIKE = new Set(['protect', 'endure']); // '-singleturn' names of the stalling moves
const GUARDS = new Set(['wideguard', 'quickguard', 'craftyshield', 'matblock']);
const GUARDS_STALL = new Set(['wideguard', 'quickguard']);
const STAT_MIXES = /^move: (Power Split|Guard Split|Speed Swap)$/;
const SLOT_EFFECTS = {wish: 'wish', futuresight: 'futuremove', doomdesire: 'futuremove', healingwish: 'healingwish',
	lunardance: 'lunardance'};

function effectId(name) {
	return toID(String(name || '').replace(/^(move|ability|item):\s*/i, ''));
}

function tagsOf(parts, from) {
	const t = {};
	for (let i = from; i < parts.length; i++) {
		const m = /^\[(\w+)\]\s?(.*)$/.exec(parts[i]);
		if (m) t[m[1]] = m[2];
	}
	return t;
}

const conditionCache = new Map();
function durationOf(id) {
	if (!conditionCache.has(id)) {
		const c = DEX.conditions.get(id);
		conditionCache.set(id, c && c.exists && Number.isInteger(c.duration) ? c.duration : null);
	}
	return conditionCache.get(id);
}

function newMon(ability) {
	return {came: 0, pp: {}, used: new Set(), lastMove: '', lastAim: 1, lastAbility: '', status: null, vol: {}, ability, on: false, slot: '',
		mixed: false, turnsIn: 0, cameTurn: -1};
}

class Reader {
	constructor(input) {
		this.input = input;
		this.seq = 0;
		this.turn = 0;
		this.at = {}; // slot -> [side, index]
		this.acted = new Set(); // slots with no action left this turn
		this.mover = null; // {who: [side, index], slot, move}
		this.names = {p1: new Map(), p2: new Map()};
		this.mons = {p1: new Map(), p2: new Map()};
		this.sides = {p1: {conditions: {}, faints: [], shiny: [], shown: 0}, p2: {conditions: {}, faints: [], shiny: [], shown: 0}};
		this.field = {weather: null, terrain: null, pseudo: {}};
		this.slots = [];
		this.raised = new Set();
		for (const s of SIDES) input.sides[s].mons.forEach((m, k) => this.names[s].set(m.name.slice(0, 20), k));
	}

	who(ident) {
		const m = /^(p[12])([ab]?): (.*)$/.exec(ident || '');
		if (!m) return null;
		if (m[2] && this.at[m[1] + m[2]]) return this.at[m[1] + m[2]];
		const k = this.names[m[1]].get(m[3]);
		return k === undefined ? null : [m[1], k];
	}

	mon(who) {
		if (!who) return null;
		let r = this.mons[who[0]].get(who[1]);
		if (!r) {
			r = newMon(this.input.sides[who[0]].mons[who[1]].sheetAbility);
			this.mons[who[0]].set(who[1], r);
		}
		return r;
	}

	/** Starts a volatile's record on a Pokémon. */
	vol(who, id, extra = {}) {
		const m = this.mon(who);
		if (!m) return null;
		const by = extra.by !== undefined ? extra.by : this.mover ? this.mover.who : null;
		const v = {seq: ++this.seq, left: durationOf(id), ticks: 0, by, slot: by ? this.mon(by).slot : '',
			effect: this.mover ? this.mover.move : '', count: null, hits: 0, move: '', ...extra};
		m.vol[id] = v;
		return v;
	}

	/** A stalling move worked: Showdown's counter starts at 3 and is tripled while the last success was last turn. */
	stall(who) {
		const m = this.mon(who);
		if (!m) return;
		const cur = m.vol.stall;
		if (cur && cur.left > 0) {
			cur.count = Math.min(6, cur.count + 1);
			cur.left = 2;
		} else this.vol(who, 'stall', {count: 1, left: 2});
	}

	leave(slot) {
		const who = this.at[slot];
		if (!who) return null;
		const m = this.mon(who);
		m.on = false;
		m.slot = '';
		m.mixed = false;
		const old = {vol: m.vol, who};
		m.vol = {};
		m.used = new Set();
		m.lastMove = '';
		if (m.status) m.status.stage = 0;
		return old;
	}

	line(line) {
		const p = line.split('|');
		const cmd = p[1];
		switch (cmd) {
		case 'clearpoke':
			for (const s of SIDES) Object.assign(this.sides[s], {shiny: [], shown: 0});
			break;
		case 'poke': { // in sheet order
			const s = this.sides[p[2]];
			if (/, shiny(,|$)/.test(p[3])) s.shiny.push(s.shown);
			s.shown++;
			break;
		}
		case 'switch': case 'drag': {
			const slot = p[2].slice(0, 3);
			const side = slot.slice(0, 2);
			const old = this.leave(slot);
			const k = this.names[side].get(p[2].slice(5));
			if (k === undefined) { this.at[slot] = null; break; }
			const who = [side, k];
			this.at[slot] = who;
			const m = this.mon(who);
			const base = this.input.sides[side].mons[k];
			m.on = true;
			m.slot = slot;
			m.came = ++this.seq;
			m.lastMove = '';
			m.vol = {};
			m.cameTurn = this.turn;
			m.ability = m.mega || base.sheetAbility;
			m.lastAbility = m.mega || '';
			if (m.status) m.status.stage = 0;
			this.acted.add(slot);
			const from = tagsOf(p, 5).from || '';
			if (old && /^(Baton Pass|Shed Tail)$/.test(from)) {
				for (const id of Object.keys(old.vol)) {
					if (from === 'Shed Tail' && id !== 'substitute') continue;
					if (DEX.conditions.get(id).noCopy) continue;
					m.vol[id] = {...old.vol[id], seq: ++this.seq};
				}
			}
			if (cmd === 'switch') this.mover = null;
			break;
		}
		case 'swap': {
			const a = p[2].slice(0, 3);
			const b = a.slice(0, 2) + 'ab'[Number(p[3])];
			if (a === b) break;
			[this.at[a], this.at[b]] = [this.at[b], this.at[a]];
			const [x, y] = [this.acted.delete(a), this.acted.delete(b)];
			if (x) this.acted.add(b);
			if (y) this.acted.add(a);
			for (const s of [a, b]) if (this.at[s]) this.mon(this.at[s]).slot = s;
			break;
		}
		case 'faint': {
			const slot = p[2].slice(0, 3);
			const who = this.who(p[2]);
			this.leave(slot);
			if (who) {
				this.mon(who).status = null;
				this.sides[who[0]].faints.push(this.turn);
			}
			break;
		}
		case 'turn':
			this.turn = Number(p[2]);
			this.acted.clear();
			this.mover = null;
			break;
		case 'upkeep': this.raised.clear(); this.upkeep(); break;
		case '': this.mover = null; break;
		case 'move': this.move(p); break;
		case 'cant': {
			const m = this.mon(this.who(p[2]));
			if (!m || /^ability: /.test(p[3])) break; // (the Pokémon named there is the one whose ability stopped the move)
			this.acted.add(p[2].slice(0, 3));
			if ((p[3] === 'slp' || p[3] === 'frz') && m.status) m.status.seen++;
			break;
		}
		case '-status': {
			const who = this.who(p[2]);
			const m = this.mon(who);
			if (!m) break;
			const t = tagsOf(p, 4);
			m.status = {id: p[3], seen: 0, fixed: t.from === 'move: Rest' ? 3 : null,
				stage: /^item: Toxic Orb/.test(t.from || '') ? -1 : 0,
				by: t.of ? this.who(t.of) : this.mover ? this.mover.who : null};
			break;
		}
		case '-curestatus': {
			const m = this.mon(this.who(p[2]));
			if (m) m.status = null;
			break;
		}
		case '-boost': {
			const s = p[2].slice(0, 2), from = tagsOf(p, 5).from || '';
			if (from === 'item: Mirror Herb') this.raised.delete(s === 'p1' ? 'p2' : 'p1');
			else if (Number(p[4]) > 0) this.raised.add(s);
			break;
		}
		case '-start': this.start(p); break;
		case '-end': {
			const m = this.mon(this.who(p[2]));
			if (!m) break;
			let id = effectId(p[3]);
			if (/^perish/.test(id)) id = 'perishsong';
			if (/^(protosynthesis|quarkdrive)/.test(id)) id = /^(protosynthesis|quarkdrive)/.exec(id)[1];
			delete m.vol[id];
			if (tagsOf(p, 4).partiallytrapped !== undefined) delete m.vol.partiallytrapped;
			break;
		}
		case '-activate': this.activate(p); break;
		case '-singleturn': {
			const who = this.who(p[2]);
			const id = effectId(p[3]);
			if (PROTECT_LIKE.has(id) || GUARDS_STALL.has(id)) this.stall(who);
			else if (!GUARDS.has(id)) this.vol(who, id);
			if (GUARDS.has(id)) this.condition(who[0], id);
			break;
		}
		case '-singlemove': this.vol(this.who(p[2]), effectId(p[3])); break;
		case '-prepare': {
			const id = toID(p[3]);
			const who = this.who(p[2]);
			this.vol(who, 'twoturnmove', {move: id, left: 2});
			this.vol(who, id, {move: id});
			break;
		}
		case '-mustrecharge': this.vol(this.who(p[2]), 'mustrecharge', {left: 2}); break;
		case '-enditem': {
			const who = this.who(p[2]);
			const m = this.mon(who);
			if (m && m.ability === 'unburden' && !m.vol.unburden) this.vol(who, 'unburden');
			break;
		}
		case '-mega': case 'detailschange': {
			const who = this.who(p[2]);
			const m = this.mon(who);
			if (!m) break;
			if (cmd === 'detailschange') m.mixed = false; // (another form: its own stats again)
			const sp = DEX.species.get(cmd === '-mega' ? this.input.sides[who[0]].mons[who[1]].baseSpeciesId : p[3].split(',')[0]);
			if (!sp.isMega) break;
			m.mega = toID(sp.abilities['0']);
			if (m.ability !== m.mega || m.lastAbility !== m.mega) {
				m.ability = m.lastAbility = m.mega;
				m.came = ++this.seq;
			}
			break;
		}
		case '-formechange': {
			const m = this.mon(this.who(p[2]));
			if (m) m.mixed = false;
			break;
		}
		case '-ability': {
			if (p[3] === 'Opportunist' && p[4] === 'boost') this.raised.delete(p[2].slice(0, 2) === 'p1' ? 'p2' : 'p1'); // (its copy)
			const m = this.mon(this.who(p[2]));
			if (!m || !/^(move|ability): /.test(tagsOf(p, 5).from || '')) break;
			m.ability = m.lastAbility = toID(p[3]);
			m.came = ++this.seq;
			break;
		}
		case '-weather':
			if (tagsOf(p, 3).upkeep !== undefined) break;
			this.field.weather = p[2] === 'none' ? null : {by: this.cause(p, 3)};
			break;
		case '-fieldstart': {
			const id = effectId(p[2]);
			if (/terrain$/.test(id)) this.field.terrain = {by: this.cause(p, 3)};
			else this.field.pseudo[id] = {seq: ++this.seq, by: this.cause(p, 3)};
			break;
		}
		case '-fieldend': {
			const id = effectId(p[2]);
			if (/terrain$/.test(id)) this.field.terrain = null;
			else delete this.field.pseudo[id];
			break;
		}
		case '-sidestart': this.condition(p[2].slice(0, 2), effectId(p[3])); break;
		case '-sideend': delete this.sides[p[2].slice(0, 2)].conditions[effectId(p[3])]; break;
		case '-swapsideconditions': {
			const c = this.sides.p1.conditions;
			this.sides.p1.conditions = this.sides.p2.conditions;
			this.sides.p2.conditions = c;
			break;
		}
		default:
		}
	}

	cause(p, from) {
		const t = tagsOf(p, from);
		return t.of ? this.who(t.of) : this.mover ? this.mover.who : null;
	}

	condition(side, id) {
		const c = this.sides[side].conditions;
		if (!c[id]) c[id] = {seq: ++this.seq, by: this.mover ? this.mover.who : null};
	}

	move(p) {
		const who = this.who(p[2]);
		const m = this.mon(who);
		if (!m) return;
		const slot = p[2].slice(0, 3);
		const move = DEX.moves.get(p[3]);
		const tags = tagsOf(p, 4);
		// (a Round after another's Round: its user's own chosen move, made to come next)
		const from = move.id === 'round' && tags.from === 'move: Round' ? undefined : tags.from;
		const own = from === undefined || from === 'lockedmove';
		this.mover = {who, slot, move: move.id};
		if (!own) return; // called by another effect: no PP, and it is not the Pokémon's last move
		this.acted.add(slot);
		m.lastMove = move.id;
		if (from === undefined) {
			const aim = /^(p[12])([ab]): /.exec(p[4] || '');
			m.lastAim = aim ? (aim[2] === 'a' ? 1 : 2) * (aim[1] === who[0] ? -1 : 1) : 1;
		}
		if (from === undefined && move.id !== 'struggle') {
			m.used.add(move.id);
			m.pp[move.id] = (m.pp[move.id] || 0) + 1 + this.pressure(who, move, p[4], tags);
		}
		const item = this.input.sides[who[0]].mons[who[1]].item;
		if (/^choice(band|scarf|specs)$/.test(item) && !m.vol.choicelock) this.vol(who, 'choicelock', {move: move.id});
		const gives = move.self && move.self.volatileStatus;
		// (a rampage renews itself: how long it lasts is hidden, the input says whether it still stands)
		if (gives && (from === undefined || !m.vol[gives])) this.vol(who, gives, gives === 'lockedmove' ? {left: null} : {});
		const slotEffect = SLOT_EFFECTS[move.id];
		if (slotEffect) this.slots.push({name: slotEffect, turn: this.turn});
	}

	/** Extra PP a foe's Pressure takes, from the targets as shown. */
	pressure(who, move, target, tags) {
		const foe = who[0] === 'p1' ? 'p2' : 'p1';
		const holds = slot => {
			const w = this.at[slot];
			const m = w && this.mon(w);
			return m && m.on && m.ability === 'pressure' ? 1 : 0;
		};
		if (move.target === 'foeSide' && !move.flags.mustpressure) return 0;
		if (move.flags.mustpressure || ['all', 'allAdjacent', 'allAdjacentFoes'].includes(move.target)) {
			return holds(foe + 'a') + holds(foe + 'b');
		}
		const slot = /^(p[12][ab]): /.exec(target || '');
		return slot && slot[1].startsWith(foe) ? holds(slot[1]) : 0;
	}

	start(p) {
		const who = this.who(p[2]);
		const m = this.mon(who);
		if (!m) return;
		const raw = p[3];
		const tags = tagsOf(p, 4);
		if (tags.upkeep !== undefined) return; // Uproar goes on
		if (raw === 'typechange' || raw === 'typeadd' || /^fallen\d$/.test(raw)) return;
		const perish = /^perish(\d)$/.exec(raw);
		if (perish) {
			if (!m.vol.perishsong) this.vol(who, 'perishsong');
			m.vol.perishsong.shown = Number(perish[1]);
			return;
		}
		const pq = /^(protosynthesis|quarkdrive)/.exec(raw);
		const id = pq ? pq[1] : effectId(raw);
		const by = tags.of ? this.who(tags.of) : undefined;
		const extra = by ? {by} : {};
		const acted = this.acted.has(p[2].slice(0, 3));
		if (id === 'encore') extra.left = 3 + (acted ? 1 : 0);
		else if (id === 'taunt') extra.left = 3 + (acted && m.cameTurn !== this.turn ? 1 : 0);
		else if (id === 'disable') {
			const moving = this.mover && this.mover.slot === p[2].slice(0, 3);
			extra.left = 5 - (!acted || moving ? 1 : 0);
		} else if (id === 'healblock') extra.left = this.mover && this.mover.move === 'psychicnoise' ? 2 : 5;
		if (/^stockpile\d$/.test(id)) return void this.vol(who, 'stockpile', extra);
		this.vol(who, id, extra);
	}

	activate(p) {
		const who = this.who(p[2]);
		const m = this.mon(who);
		if (!m) return;
		const id = effectId(p[3]);
		const tags = tagsOf(p, 4);
		if (id === 'commander') { // (Order Up asks which Tatsugiri is inside)
			this.vol(who, 'commanding', {by: who, effect: ''});
			const host = this.who(tags.of);
			if (host) this.vol(host, 'commanded', {by: who, effect: ''});
			return;
		}
		if (p[3] === 'ability: Battle Bond') {
			m.bond = true;
			return;
		}
		if (STAT_MIXES.test(p[3])) {
			const other = this.mon(this.who(tags.of));
			if (other) m.mixed = other.mixed = true;
			return;
		}
		if (id === 'confusion') {
			if (m.vol.confusion) m.vol.confusion.hits++;
			this.acted.add(p[2].slice(0, 3));
		} else if (id === 'substitute') {
			if (m.vol.substitute) m.vol.substitute.hits++;
		} else if (id === 'spite' || id === 'eeriespell') {
			const move = toID(p[4]);
			m.pp[move] = (m.pp[move] || 0) + (Number(p[5]) || 0);
		} else if (id === 'leppaberry') {
			const move = toID(p[4]);
			m.pp[move] = Math.max(0, (m.pp[move] || 0) - 10);
		} else if (id === 'trapped') this.vol(who, 'trapped');
		else if (/^move: /.test(p[3]) && tags.of && DEX.moves.get(id).volatileStatus === 'partiallytrapped') {
			this.vol(who, 'partiallytrapped', {by: this.who(tags.of), effect: id, left: null});
		}
	}

	upkeep() {
		for (const slot of Object.keys(this.at)) {
			const who = this.at[slot];
			const m = who && this.mon(who);
			if (!m || !m.on) continue;
			for (const id of Object.keys(m.vol)) {
				const v = m.vol[id];
				v.ticks++;
				if (v.left !== null) {
					v.left--;
					if (v.left <= 0) delete m.vol[id];
				}
			}
			if (m.status && m.status.id === 'tox') m.status.stage = Math.min(15, m.status.stage + 1);
		}
	}

	result() {
		const mons = {p1: {}, p2: {}};
		for (const s of SIDES) {
			for (const k of [...this.mons[s].keys()].sort((a, b) => a - b)) {
				const m = this.mons[s].get(k);
				const vol = {};
				for (const id of Object.keys(m.vol).sort()) {
					const {shown, ...v} = m.vol[id];
					if (shown !== undefined) v.left = shown;
					vol[id] = v;
				}
				const pp = {};
				for (const id of Object.keys(m.pp).sort()) pp[id] = m.pp[id];
				mons[s][k] = {came: m.came, pp, used: [...m.used].sort(), lastMove: m.lastMove, lastAim: m.lastAim, lastAbility: m.lastAbility, status: m.status, vol,
					...(m.bond && {bond: true})};
			}
		}
		const slots = this.slots.filter(x => x.name !== 'wish' || x.turn >= this.turn - 1)
			.filter(x => x.name !== 'futuremove' || x.turn >= this.turn - 2).map(x => x.name);
		return {v: 1, mons, sides: this.sides, field: this.field, slots: [...new Set(slots)].sort(), raised: [...this.raised].sort(),
			statsMixed: SIDES.some(s => [...this.mons[s].values()].some(m => m.on && m.mixed))};
	}
}

function readTimers(viewLines, side, input) {
	if (!SIDES.includes(side)) throw new Error(`readTimers: unknown side ${side}`);
	const lines = typeof viewLines === 'string' ? viewLines.split('\n') : viewLines;
	const r = new Reader(input);
	for (const l of lines) r.line(l);
	return r.result();
}

module.exports = {readTimers};
