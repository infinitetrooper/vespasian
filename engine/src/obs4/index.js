'use strict';
// The Phase 4 observation: one player's view of the battle for the full encoder (vespasian/encoder/), built ONLY from
// what that player is shown: its own request, its own view lines (engine/src/view.js: the public log plus its own
// split lines, with the opponent's nature filtered out of the open sheet [B2]) and the facts the worker computes for
// it. It never sees a battle object. Plain JSON; the Python encoder turns it into numbers (decisions.md, "Phase 4
// encoder split: Node observes, Python encodes").
//
//   const {Observer4, OBS4_VERSION, options4} = require('./obs4');
//   const ob = new Observer4(side, {rules: 'open' | 'closed'});
//   ob.update(viewLines)               the player's new view lines, in order
//   ob.observe(request, {facts}) -> obs4
//   ob.snapshot() -> plain JSON        the observer's whole state, sharing nothing with it
//   Observer4.restore(snapshot) -> ob  an observer that goes on exactly as the one the snapshot was taken of
//   options4(legal) -> opts            the structured legal list (engine/src/opts.js's form) with each option's choice
//                                      string added as `choice`
//
// obs4 = {v, side, turn, preview, rules,
//   own: [6 Own], opp: [6 Opp], field, megaUsed: {own, opp}, megaAvailable: {own, opp},
//   megaAvailableKnown: {own: true, opp}, revealed: [6, one per opp entry, aligned with opp], history, counters, facts}
// Own (the request's Pokémon in request order, so request index i = own[i]; after team preview the two left behind
//   follow from the player's own sheet, brought: false):
//   {key, name, sheet, species, types, baseStats, hp, maxhp, hpFrac, status, boosts, item, ability,
//    moves: [{id, pp, maxpp, disabled}], stats, position (0 | 1 | null), fainted, brought, isMega, megaStone, canMega,
//    megaForm: {species, types, baseStats, ability} | null, volatiles: {id: n}, revealed: {item, ability, moves}}
//   revealed (own): what the opponent has been shown of this Pokémon (the same record as the opponent's).
// Opp (the opponent's open sheet, in sheet order, joined with the view):
//   {key, name, sheet, species, types, baseStats, hpFrac, status, boosts, item, ability, moves: [{id}], position,
//    fainted, seen: 'field' | 'brought' | 'unseen', isMega, megaStone, megaForm, volatiles}
//   Nothing about its spread (no nature, Stat Points, IVs, exact stats or max HP) [B2, C11].
//   Closed sheets: an item, ability or move not yet revealed is not in obs4 at all: item / ability null, moves only
//   the revealed ones, and everything computed from the item (megaStone, megaForm) null until the item is revealed.
// species: the current species' ID as the dictionary has it (a cosmetic form is its base species), with its types and base
//   stats: the form it is in now (Aegislash-Blade, Morpeko-Hangry, ...). A Pokémon that used Transform stays its own species.
//   stats: the request's, which are the current form's own, never those copied or swapped from another Pokémon.
// key: base species id (unique within a team, Species Clause); name: the species as the sheet writes it (the
//   encoder's token names); sheet: the index in that side's open sheet (the fact calculator's 'p1:3' names).
// field: {weather, terrain, pseudo: [ids], conditions: {own: {id: layers}, opp: {id: layers}}}
// history / counters: engine/src/obs4/history.js's snapshot (history = the whole snapshot {last, mons, field};
//   counters = {mons, field} of the same snapshot).
// facts: as given by the caller (the worker's fact frame, engine/src/calc/wire.js), passed through unchanged; the
//   encoder applies the closed-sheet rule to them.

const {Tracker, parseIdent, parseCondition, detailsSpecies} = require('../tracker');
const {speciesInfo, isMegaStone, megaForm} = require('../obs');
const {Revealed} = require('./revealed');
const {History} = require('./history');
const {DirectHits} = require('../direct_hits');

const OBS4_VERSION = 1;
const RULES = new Set(['open', 'closed']);
const BOOSTS = ['atk', 'def', 'spa', 'spd', 'spe', 'accuracy', 'evasion'];
const LAYERED = new Set(['spikes', 'toxicspikes']);
const toID = s => String(s || '').toLowerCase().replace(/[^a-z0-9]+/g, '');

const {Dex} = require('pokemon-showdown');
const DEX = Dex.mod('champions');

/** The species ID the dictionary uses: a cosmetic form (Furfrou-Dandy, Vivillon-Elegant...) is its base species. */
function dictSpecies(sp, name) {
	const d = DEX.species.get(name);
	return d.exists && d.isCosmeticForme ? toID(d.baseSpecies) : sp.id;
}

function zeroBoosts() {
	return Object.fromEntries(BOOSTS.map(b => [b, 0]));
}

/** {id: n} of a Pokémon's shown volatile effects (perish3 -> {perish: 3}). */
function volatilesOf(m) {
	const out = {};
	if (!m || !m.volatiles) return out;
	for (const v of m.volatiles) {
		const p = /^perish(\d)$/.exec(v);
		if (p) out.perish = Number(p[1]);
		else out[v] = 1;
	}
	return out;
}

// ---------------------------------------------------------------- an observer's state as plain JSON
// The state is a graph: the tracker, the revealed record and the history share Pokémon, sheet entries and actions. It is
// written as it stands, whatever fields it has: {$c: class, ...fields}, {$m: [[key, value], ...]} (Map), {$s: [...]}
// (Set), {$u: 1} (undefined), and an object met twice as {$d: number, $v: its form} the first time and {$r: number}
// after. Anything else that is not plain data (a function, a battle object, a number JSON cannot hold) is refused.
// classes {name: class}: which ones may be in it (the look-ahead writes a ProtocolState the same way).
const stateClasses = () => ({Observer4, Tracker, Revealed, History, DirectHits});

function encodeState(root, classes = stateClasses()) {
	const names = new Map(Object.entries(classes).map(([n, c]) => [c.prototype, n]));
	const seen = new Map(); // object -> met more than once
	const count = x => {
		if (x === null || typeof x !== 'object') return;
		if (seen.has(x)) {
			seen.set(x, true);
			return;
		}
		seen.set(x, false);
		if (x instanceof Map) for (const [k, v] of x) { count(k); count(v); }
		else if (x instanceof Set) for (const v of x) count(v);
		else for (const v of Object.values(x)) count(v);
	};
	count(root);
	const ids = new Map();
	const form = x => {
		if (Array.isArray(x)) return x.map(enc);
		if (x instanceof Map) return {$m: [...x].map(([k, v]) => [enc(k), enc(v)])};
		if (x instanceof Set) return {$s: [...x].map(enc)};
		const proto = Object.getPrototypeOf(x);
		const out = {};
		if (names.has(proto)) out.$c = names.get(proto);
		else if (proto !== Object.prototype && proto !== null) throw new Error(`observer state: a ${x.constructor && x.constructor.name} cannot be written`);
		for (const k of Object.keys(x)) {
			if (k[0] === '$') throw new Error(`observer state: field ${k} cannot be written`);
			out[k] = enc(x[k]);
		}
		return out;
	};
	const enc = x => {
		if (x === undefined) return {$u: 1};
		if (x === null || typeof x === 'string' || typeof x === 'boolean') return x;
		if (typeof x === 'number') {
			if (!Number.isFinite(x) || Object.is(x, -0)) throw new Error(`observer state: the number ${Object.is(x, -0) ? '-0' : x} cannot be written`);
			return x;
		}
		if (typeof x !== 'object') throw new Error(`observer state: a ${typeof x} cannot be written`);
		if (!seen.get(x)) return form(x);
		if (ids.has(x)) return {$r: ids.get(x)};
		const $d = ids.size;
		ids.set(x, $d);
		return {$d, $v: form(x)};
	};
	return enc(root);
}

function decodeState(data, classes = stateClasses()) {
	const made = [];
	const dec = (x, d = -1) => {
		if (x === null || typeof x !== 'object') return x;
		const keep = o => { if (d >= 0) made[d] = o; return o; }; // before its contents: they can refer back to it
		if (Array.isArray(x)) {
			const out = keep([]);
			for (const v of x) out.push(dec(v));
			return out;
		}
		if ('$u' in x) return undefined;
		if ('$r' in x) return made[x.$r];
		if ('$d' in x) return dec(x.$v, x.$d);
		if ('$m' in x) {
			const out = keep(new Map());
			for (const [k, v] of x.$m) out.set(dec(k), dec(v));
			return out;
		}
		if ('$s' in x) {
			const out = keep(new Set());
			for (const v of x.$s) out.add(dec(v));
			return out;
		}
		if ('$c' in x && !Object.hasOwn(classes, x.$c)) throw new Error(`observer state: unknown class ${x.$c}`);
		const out = keep('$c' in x ? Object.create(classes[x.$c].prototype) : {});
		for (const k of Object.keys(x)) if (k !== '$c') out[k] = dec(x[k]);
		return out;
	};
	return dec(data);
}

class Observer4 {
	/** @param {'p1'|'p2'} side  @param {{rules?: 'open'|'closed'}} opts */
	constructor(side, {rules = 'open'} = {}) {
		if (side !== 'p1' && side !== 'p2') throw new Error(`Observer4: unknown side ${side}`);
		if (!RULES.has(rules)) throw new Error(`Observer4: rules must be 'open' or 'closed', not ${rules}`);
		this.side = side;
		this.foe = side === 'p1' ? 'p2' : 'p1';
		this.rules = rules;
		this.t = new Tracker(side, {open: rules === 'open'});
		this.rev = new Revealed(this.t, {closed: rules === 'closed'});
		this.history = new History(side, {rules});
		this.teamSize = {p1: null, p2: null};
		this.layers = {p1: {}, p2: {}};
		this.pp = new Map(); // own ident -> {moveid: {pp, maxpp}} as last shown in a request
		this.shown = new Map(); // own key -> {stats, maxhp} as last shown in a request (kept for the Pokémon left behind)
		// Illusion beside its disguise (decisions.md, "Phase 4 Illusion beside its disguise"): an opponent slot whose
		// occupant is disguised as the teammate that came in beside it. slot -> its own Mon (as the Tracker's)
		this.shadows = {p1: {}, p2: {}};
		this.direct = new DirectHits();
		this.disguised = this.shadows[this.foe];
		this.faintedAs = new Map(); // 'p2:<name>' -> the one of two such Pokémon that fainted while the other stands
	}

	snapshot() {
		return encodeState(this);
	}

	static restore(snapshot) {
		const ob = decodeState(snapshot);
		if (!(ob instanceof Observer4)) throw new Error('Observer4.restore: not an observer\'s snapshot');
		return ob;
	}

	update(lines) {
		for (const line of lines) {
			if (!line) continue;
			this.direct.line(line);
			if (!this._disguise(line)) this.t.updateLines([line]);
			this.rev.line(line);
			this._extra(line);
		}
		this.history.update(lines.filter(Boolean));
		return this;
	}

	/**
	 * The opponent shows one name in both field slots only when an Illusion user is disguised as a teammate that is on
	 * the field beside it (decisions.md, "Phase 4 Illusion beside its disguise"). The Tracker reads lines by name and
	 * would merge the two Pokémon, leaving a field slot empty; this keeps the two slots apart. The view alone cannot
	 * always tell which of the two is the Illusion user, so the observer guesses from the view only: the Pokémon that was
	 * on the field first keeps a "shadow" record (a Tracker Mon of its own) and is shown as the side's Illusion user; the
	 * newcomer is read by the Tracker under the name. What the view later shows settles it: |replace| in a slot shows
	 * that slot's Pokémon is the Illusion user. When one of the two faints unrevealed (Memento, Curse, residual damage:
	 * Illusion's end is not shown) the one still standing is the live Pokémon of that name, as shown (user's rule), and
	 * nothing is said of the Illusion user; a later |replace| of it shows the one that fainted was the Pokémon named.
	 * But an attack's hit always ends Illusion, a knockout too (direct_hits.js): one that faints after such a hit without
	 * |replace| is shown to be the real one, and the one still standing (its shadow record `proven`) the Illusion user.
	 * A Pokémon shown fainting that comes in alive shows it was the Illusion user that fainted (the calculator's rule,
	 * calc/state.js byReturn). The viewer's own side is kept apart the same way (what its own lines show in each slot).
	 * Returns true when the line belongs to the shadow slot and is kept away from the Tracker's own record.
	 */
	_disguise(line) {
		const parts = line.split('|');
		const cmd = parts[1];
		if (cmd === '-clearallboost') {
			for (const sh of Object.values(this.shadows)) for (const d of Object.values(sh)) d.boosts = zeroBoosts();
		}
		const id = parseIdent(parts[2]);
		if (!id || !this.shadows[id.side] || id.position === null || id.position === undefined) return false;
		const side = this.t.sides[id.side];
		const shadows = this.shadows[id.side];
		const key = `${id.side}:${id.name}`;
		const p = id.position, other = 1 - p;
		// the shadow in the other slot is the Pokémon of that name from here on
		const takeName = () => {
			const d = shadows[other];
			delete shadows[other];
			d.position = other;
			side.mons.set(d.name, d);
			side.active[other] = d;
		};
		if (cmd === 'replace') {
			if (shadows[p]) { // the first of the two was the Illusion user
				side.active[p] = shadows[p];
				delete shadows[p];
				return false;
			}
			const was = side.active[p];
			if (shadows[other]) takeName(); // the newcomer was: the shadow's Pokémon is the real one
			else if (was && was.name !== id.name && this.faintedAs.has(`${id.side}:${was.name}`)) {
				// one shown under this name fainted, and the one that stood is the Illusion user: the real one fainted
				const f = this.faintedAs.get(`${id.side}:${was.name}`);
				this.faintedAs.delete(`${id.side}:${was.name}`);
				was.before = {hp: {now: 0, max: f.hp ? f.hp.max : null}, status: '', item: f.item, ability: f.ability,
					species: f.species, level: f.level, fainted: true};
			}
			return false;
		}
		if (cmd === 'switch' || cmd === 'drag') {
			if (side.active[p] && side.active[p].position !== p) side.active[p] = null; // its Pokémon is elsewhere now
			const down = this.faintedAs.get(key) || side.mons.get(id.name);
			if (id.side === this.foe && down && (down.fainted || this.faintedAs.has(key))) this._illusionFainted(down);
			this.faintedAs.delete(key);
			if (shadows[p] && shadows[p].proven && id.side === this.foe) this._illusionFainted(shadows[p], false);
			if (shadows[p]) side.active[p] = shadows[p]; // the one the Tracker sees leave (Baton Pass takes over its boosts)
			delete shadows[p];
			const m = side.active[other];
			if (m && !m.fainted && m.position === other && m.name === id.name) {
				shadows[other] = {...m};
				this.t._undoStay(m); // the Tracker's record of the name is the newcomer's now: as before the first came in
				side.active[other] = null;
			}
			return false;
		}
		if (cmd === 'swap') { // Ally Switch: the shadow changes slot too
			if (Number(parts[3]) !== p) [shadows[0], shadows[1]] = [shadows[1], shadows[0]];
			for (const i of [0, 1]) if (!shadows[i]) delete shadows[i];
			return false;
		}
		const d = shadows[p];
		if (cmd === 'faint') {
			const m = side.active[other];
			const beside = shadows[other] && shadows[other].name === id.name;
			const two = beside || (d && m && m.position === other && m.name === id.name);
			if (two && this.direct.hit(id.side + 'ab'[p])) {
				if (d) { // the first of the two is the real one: it has the name, the newcomer stands as the shadow
					shadows[other] = m;
					side.mons.set(d.name, d);
					side.active[p] = d;
					side.active[other] = null;
					delete shadows[p];
				}
				shadows[other].proven = true;
				return false;
			}
			if (two) {
				this.faintedAs.set(key, d || side.active[p] || {});
				if (beside) {
					takeName();
					side.active[p] = null;
				} else delete shadows[p]; // the Tracker's record already is the one standing
				return true;
			}
			if (d) { // the other one of that name has left the field: the name is shown fainting
				delete shadows[p];
				if (d.proven) {
					if (id.side === this.foe) this._illusionFainted(d);
					return true;
				}
				side.mons.set(d.name, d);
				side.active[p] = d;
				return false;
			}
		}
		if (!d) return false;
		// the Tracker reads the line for the shadow's own record
		const named = side.mons.get(d.name);
		side.mons.set(d.name, d);
		this.t.updateLines([line]);
		side.mons.set(d.name, named);
		return true;
	}

	/** The opponent's Illusion user (the one sheet entry whose species can have it) is shown to be the one that fainted
	 * (or, `fainted` false, that left the field) with the record `down`. */
	_illusionFainted(down, fainted = true) {
		const side = this.t.sides[this.foe];
		const can = side.sheet.filter(set => Object.values(DEX.species.get(set.species).abilities || {}).includes('Illusion'));
		if (can.length !== 1 || down.sheet === can[0]) return;
		const known = [...side.mons.values()].find(m => m.sheet === can[0]);
		if (known && known.position !== null) return;
		const z = known || this.t.mon({side: this.foe, name: DEX.species.get(can[0].species).baseSpecies}, can[0].species); // (its name in the lines)
		if (fainted) Object.assign(z, {fainted: true, hp: {now: 0, max: down.hp ? down.hp.max : null}, status: ''});
		else Object.assign(z, {hp: down.hp, status: down.status});
		if (down.itemLine) z.item = down.item;
	}

	/** The opponent's sheet entries that can be the Illusion user in a disguised slot (by species: abilities shown). */
	_illusionUser(opp) {
		const can = opp.filter(m => !m.fainted && m.position === null &&
			Object.values(DEX.species.get(m.name).abilities || {}).includes('Illusion'));
		return can.length === 1 ? can[0] : null;
	}

	_extra(line) {
		const parts = line.split('|');
		const cmd = parts[1];
		if (cmd === 'teamsize') {
			if (this.teamSize[parts[2]] !== undefined) this.teamSize[parts[2]] = Number(parts[3]) || null;
		} else if (cmd === '-sidestart' || cmd === '-sideend') {
			const id = parseIdent(parts[2]);
			if (!id || !this.layers[id.side]) return;
			const eff = toID(String(parts[3] || '').replace(/^move: /, ''));
			const L = this.layers[id.side];
			if (cmd === '-sideend') delete L[eff];
			else L[eff] = LAYERED.has(eff) ? (L[eff] || 0) + 1 : 1;
		} else if (cmd === '-swapsideconditions') { // Court Change: which conditions stand where is the Tracker's
			const {p1, p2} = this.layers;
			for (const c of LAYERED) {
				const [x, y] = [p1[c], p2[c]];
				delete p1[c];
				delete p2[c];
				if (y) p1[c] = y;
				if (x) p2[c] = x;
			}
		}
	}

	observe(request, {facts = null} = {}) {
		const me = this.t.sides[this.side];
		const foe = this.t.sides[this.foe];
		const preview = !!(request && request.teamPreview);
		const closed = this.rules === 'closed';
		const own = this._own(request, preview);
		const revealedOpp = this.rev.forSheet(this.foe, {closed});
		const opp = this._opp(preview, revealedOpp, closed);
		for (const [slot, d] of Object.entries(this.disguised)) {
			const u = this._illusionUser(opp);
			if (!u || opp.some(m => m.position === Number(slot) && !m.fainted)) continue;
			u.seen = 'field';
			if (d.fainted) {
				Object.assign(u, {fainted: true, hpFrac: 0, status: ''});
			} else {
				u.position = Number(slot);
				if (d.hp && d.hp.max) u.hpFrac = Math.max(0, Math.min(1, d.hp.now / d.hp.max));
				u.status = d.status || '';
				if (d.proven) { // shown to be the Illusion user: all that is shown there is its own
					u.boosts = {...d.boosts};
					u.volatiles = volatilesOf(d);
					if (d.types) u.types = d.types.slice();
					if (d.itemLine) u.item = toID(d.item);
				}
			}
		}
		const megaAvailOwn = !me.megaUsed && own.some(m => m.megaStone && m.megaForm && !m.fainted && m.brought && !m.isMega);
		let megaAvailOpp = false, megaAvailOppKnown = true;
		if (!foe.megaUsed) {
			const live = opp.filter(m => !m.fainted);
			megaAvailOpp = live.some(m => m.megaStone && m.megaForm && !m.isMega);
			if (closed && !megaAvailOpp) megaAvailOppKnown = live.every(m => m.item !== null);
		}
		if (request && request.side && !preview) {
			// Illusion: the request shows the viewer's own active Pokémon as they really are (History reads view lines)
			const list = [];
			request.side.pokemon.forEach((p, i) => {
				if (i < 2 && p.active) list.push({pos: i, species: String(p.details || '').split(',')[0]});
			});
			this.history.ownActive(list);
		}
		const snap = this.history.snapshot();
		const sideConds = s => {
			const out = {};
			for (const c of this.t.sides[s].conditions) out[c] = this.layers[s][c] || 1;
			return out;
		};
		return {
			v: OBS4_VERSION,
			side: this.side,
			turn: this.t.turn,
			preview,
			rules: this.rules,
			own,
			opp,
			field: {
				weather: this.t.field.weather,
				terrain: this.t.field.terrain,
				pseudo: [...this.t.field.pseudo].sort(),
				conditions: {own: sideConds(this.side), opp: sideConds(this.foe)},
			},
			megaUsed: {own: me.megaUsed, opp: foe.megaUsed},
			megaAvailable: {own: megaAvailOwn, opp: megaAvailOpp},
			megaAvailableKnown: {own: true, opp: megaAvailOppKnown},
			revealed: opp.map(m => revealedOpp[m.sheet]),
			history: snap,
			counters: {mons: snap.mons, field: snap.field},
			facts,
		};
	}

	_ownSheetIndex(speciesName) {
		const key = speciesInfo(speciesName).key;
		return this.t.sides[this.side].sheet.findIndex(s => speciesInfo(s.species).key === key);
	}

	_ownRevealed(k) {
		const r = this.rev.forSheet(this.side)[k];
		return r ? {item: r.item, ability: r.ability, moves: r.moves} : {item: false, ability: false, moves: {}};
	}

	_own(request, preview) {
		const team = (request && request.side && request.side.pokemon) || [];
		const active = (request && !preview && request.active) || [];
		const sheet = this.t.sides[this.side].sheet;
		const out = [];
		const keys = new Set();
		team.forEach((p, i) => {
			const name = (parseIdent(p.ident) || {name: ''}).name;
			const speciesName = detailsSpecies(p.details);
			const sp = speciesInfo(speciesName);
			const k = this._ownSheetIndex(speciesName);
			const set = k >= 0 ? sheet[k] : null;
			const cond = parseCondition(p.condition) || {now: 0, max: 0, status: '', fainted: true};
			const fainted = cond.fainted;
			if (!this._maxhp) this._maxhp = new Map();
			if (!fainted) this._maxhp.set(p.ident, cond.max);
			const maxhp = fainted ? this._maxhp.get(p.ident) || null : cond.max;
			const onField = !preview && p.active && i < 2;
			// by slot on the field: an Illusion user's lines name the Pokémon it is shown as
			const slotMon = onField ? this.shadows[this.side][i] || this.t.sides[this.side].active[i] : null;
			const tm = slotMon && !fainted ? slotMon : this.t.sides[this.side].mons.get(name);
			// the form it is in now: the request names a form only when the change lasts (Mega Evolution, not Stance Change)
			const inForm = onField && !fainted && tm && speciesInfo(tm.species).key === sp.key;
			const form = inForm ? speciesInfo(tm.species) : sp;
			const itemId = toID(p.item);
			const act = !preview && p.active && i < active.length ? active[i] : null;
			let known = this.pp.get(p.ident);
			if (act && Array.isArray(act.moves)) {
				known = {...(known || {})};
				for (const m of act.moves) if (m.pp !== undefined) known[toID(m.id)] = {pp: m.pp, maxpp: m.maxpp};
				this.pp.set(p.ident, known);
			}
			const actMoves = act && Array.isArray(act.moves) ? act.moves : null;
			const moves = (p.moves || []).map(mid => {
				const id = toID(mid);
				const kk = known && known[id];
				const a = actMoves ? actMoves.find(m => toID(m.id) === id) : null;
				return {id, pp: kk ? kk.pp : null, maxpp: kk ? kk.maxpp : null, disabled: !!(a && a.disabled)};
			});
			keys.add(sp.key);
			if (p.stats && maxhp) this.shown.set(sp.key, {stats: {...p.stats}, maxhp});
			out.push({
				key: sp.key,
				name: set ? set.species : speciesName,
				sheet: k,
				species: dictSpecies(form, inForm ? tm.species : speciesName),
				types: tm && tm.types ? tm.types.slice() : form.types.slice(),
				baseStats: {...form.baseStats},
				hp: fainted ? 0 : cond.now,
				maxhp,
				hpFrac: fainted || !cond.max ? 0 : cond.now / cond.max,
				status: fainted ? '' : cond.status,
				boosts: tm && onField ? {...tm.boosts} : zeroBoosts(),
				item: itemId,
				ability: toID(p.ability || p.baseAbility),
				moves,
				stats: p.stats ? {...p.stats} : null,
				position: onField ? i : null,
				fainted,
				brought: true,
				isMega: sp.isMega,
				megaStone: isMegaStone(itemId),
				canMega: !!(act && (act.canMegaEvo || act.canMegaEvoX || act.canMegaEvoY)),
				megaForm: sp.isMega ? null : megaForm(itemId, speciesName),
				volatiles: onField && !fainted ? volatilesOf(tm) : {},
				revealed: this._ownRevealed(k),
			});
		});
		// Pokémon left behind at team preview: from the player's own open sheet, in sheet order.
		sheet.forEach((set, k) => {
			if (out.length >= 6) return;
			const sp = speciesInfo(set.species);
			if (keys.has(sp.key)) return;
			keys.add(sp.key);
			const itemId = toID(set.item);
			const shown = this.shown.get(sp.key) || null;
			out.push({
				key: sp.key,
				name: set.species,
				sheet: k,
				species: dictSpecies(sp, set.species),
				types: sp.types.slice(),
				baseStats: {...sp.baseStats},
				hp: shown ? shown.maxhp : null,
				maxhp: shown ? shown.maxhp : null,
				hpFrac: 1,
				status: '',
				boosts: zeroBoosts(),
				item: itemId,
				ability: toID(set.ability),
				moves: (set.moves || []).map(m => ({id: toID(m), pp: null, maxpp: null, disabled: false})),
				stats: shown ? {...shown.stats} : null,
				position: null,
				fainted: false,
				brought: false,
				isMega: sp.isMega,
				megaStone: isMegaStone(itemId),
				canMega: false,
				megaForm: sp.isMega ? null : megaForm(itemId, set.species),
				volatiles: {},
				revealed: this._ownRevealed(k),
			});
		});
		return out;
	}

	_opp(preview, revealed, closed) {
		const foe = this.t.sides[this.foe];
		const byEntry = new Map();
		for (const m of foe.mons.values()) if (m.sheet) byEntry.set(m.sheet, m);
		const seenCount = byEntry.size;
		const size = this.teamSize[this.foe];
		const unseenCount = foe.sheet.length - seenCount;
		const allBrought = !preview && size !== null && unseenCount > 0 && size - seenCount === unseenCount;
		return foe.sheet.map((set, k) => {
			const m = byEntry.get(set) || null;
			const r = revealed[k];
			const speciesName = m ? m.species : set.species;
			const sp = speciesInfo(speciesName);
			const shownItem = toID(m && m.item !== undefined ? m.item : set.item);
			const shownAbility = toID(m && m.ability !== undefined ? m.ability : set.ability);
			const itemKnown = !closed || r.item;
			const item = itemKnown ? shownItem : null;
			let hpFrac = 1;
			if (m && m.fainted) hpFrac = 0;
			else if (m && m.hp && m.hp.max) hpFrac = Math.max(0, Math.min(1, m.hp.now / m.hp.max));
			const onField = !!(m && m.position !== null && !m.fainted);
			return {
				key: speciesInfo(set.species).key,
				name: set.species,
				sheet: k,
				species: dictSpecies(sp, speciesName),
				types: m && m.types ? m.types.slice() : sp.types.slice(),
				baseStats: {...sp.baseStats},
				hpFrac,
				status: m && !m.fainted ? m.status || '' : '',
				boosts: m && onField ? {...m.boosts} : zeroBoosts(),
				item,
				ability: !closed || r.ability ? shownAbility : null,
				moves: (set.moves || []).map(toID).filter(id => !closed || r.moves[id]).map(id => ({id})),
				position: onField ? m.position : null,
				fainted: !!(m && m.fainted),
				seen: m ? 'field' : allBrought ? 'brought' : 'unseen',
				isMega: sp.isMega,
				megaStone: itemKnown ? isMegaStone(shownItem) : null,
				megaForm: itemKnown && !sp.isMega ? megaForm(shownItem, speciesName) : null,
				volatiles: onField ? volatilesOf(m) : {},
			};
		});
	}
}

/** The structured legal list (engine/src/opts.js) with each option's choice string as `choice`. */
function options4(legal) {
	const {structuredOptions} = require('../opts');
	const opts = structuredOptions(legal);
	return opts.map((o, i) => ({...o, choice: legal.actions[i].choice}));
}

module.exports = {Observer4, OBS4_VERSION, options4, encodeState, decodeState};
