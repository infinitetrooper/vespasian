'use strict';
// Player-visible state for the thin encoder (Phase 2), built ONLY from what the player is shown: its own
// request and its own view (engine/src/view.js), like engine/src/tracker.js, which it reuses. It never sees
// a battle object (check 2.0f). Species, move, item and ability properties come from Showdown's Champions
// Dex (static data, the same for every game).
//
//   const ob = new Observer(side); ob.update(viewLines)   // the player's new view lines, in order
//   ob.observe(request) -> obs (plain JSON; the request is not changed):
//     {side, turn, own: [6 mon], opp: [6 mon], field, megaUsed: {own, opp}}
//   own: the request's Pokémon in request order (team positions 1.. of the request are own[0..]); after team
//     preview Showdown's request lists only the brought Pokémon, so the ones left behind follow, in
//     open-sheet order, marked brought: false. Own mon:
//     {key, species, types, baseStats, hp, maxhp, hpFrac, status, boosts, item, ability,
//      moves: [{id, type, category, basePower, accuracy, alwaysHits, priority, target, pp, maxpp, disabled}],
//      stats, position (0 | 1 | null), fainted, brought, megaStone, isMega, canMega, megaForm, counters}
//   opp: the opponent's open team sheet in sheet order, joined with the view. Opp mon:
//     {key, species, types, baseStats, hpFrac, status, boosts, item, ability,
//      moves: [{id, type, category, basePower, accuracy, alwaysHits, priority, target}], position, fainted,
//      seen: 'field' | 'brought' | 'unseen', megaStone, isMega, megaForm, counters}
//     Nothing about the opponent's spread: no nature, Stat Points, IVs, exact stats or max HP [B2, C11].
//   key: the Pokémon's base species id; unique within a team (Species Clause). Options (opts.js) name
//     Pokémon by the same key, so either side's options can be joined to these lists.
//   counters (rule counters; all zero / '' for a Pokémon not on the field): {protectStreak (successful protect-type moves in a row), turnsOnField (turn
//     starts seen since it came in), lastMove (move id last used since it came in, '' if none), locked
//     (the move id it is locked into, or '')}.
//   field: {weather, terrain, trickRoom, tailwind: {own, opp}, screens: {own: [...], opp: [...]},
//     pseudo: [...], sideConditions: {own: [...], opp: [...]}}
//   seen: 'field' once it has been on the field; 'brought' when the opponent's brought count shows every
//     Pokémon not yet seen must have been brought; otherwise 'unseen'.

const {Dex} = require('pokemon-showdown');
const {Tracker, parseIdent, parseCondition, detailsSpecies} = require('./tracker');

const DEX = Dex.mod('champions');
const toID = s => String(s || '').toLowerCase().replace(/[^a-z0-9]+/g, '');
const SCREENS = ['reflect', 'lightscreen', 'auroraveil'];
const CHOICE_ITEMS = new Set(['choiceband', 'choicescarf', 'choicespecs']);
const BOOSTS = ['atk', 'def', 'spa', 'spd', 'spe', 'accuracy', 'evasion'];

const speciesCache = new Map();
function speciesInfo(name) {
	let s = speciesCache.get(name);
	if (!s) {
		const sp = DEX.species.get(name);
		s = {
			id: sp.exists ? sp.id : toID(name),
			key: toID(sp.exists ? sp.baseSpecies : name),
			types: sp.exists ? sp.types.slice() : [],
			baseStats: sp.exists ? {...sp.baseStats} : {hp: 0, atk: 0, def: 0, spa: 0, spd: 0, spe: 0},
			isMega: !!(sp.exists && (sp.isMega || /^Mega/.test(sp.forme || ''))),
			ability0: sp.exists ? toID(sp.abilities['0']) : '',
		};
		speciesCache.set(name, s);
	}
	return s;
}

const moveCache = new Map();
function moveInfo(id) {
	let m = moveCache.get(id);
	if (!m) {
		const mv = DEX.moves.get(id);
		m = {
			id: mv.exists ? mv.id : toID(id),
			type: mv.exists ? mv.type : '',
			category: mv.exists ? mv.category : '',
			basePower: mv.exists ? mv.basePower : 0,
			accuracy: typeof mv.accuracy === 'number' ? mv.accuracy : 100,
			alwaysHits: mv.accuracy === true,
			priority: mv.exists ? mv.priority : 0,
			target: mv.exists ? mv.target : '',
		};
		moveCache.set(id, m);
	}
	return m;
}

function isStalling(moveId) {
	const mv = DEX.moves.get(moveId);
	return !!(mv.exists && mv.stallingMove);
}

/** The Mega form an item would give this species (types, base stats, ability), or null. */
function megaForm(itemId, speciesName) {
	const item = DEX.items.get(itemId);
	if (!item.exists || !item.megaStone) return null;
	let target = item.megaStone;
	if (typeof target !== 'string') {
		const base = DEX.species.get(speciesName).baseSpecies;
		target = target[speciesName] || target[base] || null;
	}
	if (!target) return null;
	const s = speciesInfo(target);
	return {species: s.id, types: s.types.slice(), baseStats: {...s.baseStats}, ability: s.ability0};
}

function isMegaStone(itemId) {
	const item = DEX.items.get(itemId);
	return !!(item.exists && item.megaStone);
}

function freshCounters() {
	return {protectStreak: 0, turnsOnField: 0, lastMove: '', locked: ''};
}

class Observer {
	/** @param {'p1'|'p2'} side */
	constructor(side) {
		if (side !== 'p1' && side !== 'p2') throw new Error(`Observer: unknown side ${side}`);
		this.side = side;
		this.foe = side === 'p1' ? 'p2' : 'p1';
		this.t = new Tracker(side);
		this.counters = {p1: new Map(), p2: new Map()}; // name in ident -> counters
		this.teamSize = {p1: null, p2: null};
		this.pp = new Map(); // own ident -> {moveId: {pp, maxpp}} as last shown in a request
		this._stallPending = null; // {side, name}: a protect-type move whose success is not yet known
	}

	/** Reads the player's new view lines (the lines after the ones already read). */
	update(lines) {
		for (const line of lines) {
			if (!line) continue;
			this.t.updateLines([line]);
			this._counters(line);
		}
		return this;
	}

	_ctr(side, name) {
		let c = this.counters[side].get(name);
		if (!c) {
			c = freshCounters();
			this.counters[side].set(name, c);
		}
		return c;
	}

	_counters(line) {
		const parts = line.split('|');
		const cmd = parts[1];
		if (cmd !== 'move' && cmd !== '-fail' && cmd !== '-singleturn' && cmd !== '-activate') {
			// any other line ends the window in which a protect-type move can still be shown to fail
			if (this._stallPending && cmd !== '-hint') this._stallPending = null;
		}
		switch (cmd) {
		case 'teamsize': {
			if (this.teamSize[parts[2]] !== undefined) this.teamSize[parts[2]] = Number(parts[3]) || null;
			break;
		}
		case 'switch': case 'drag': case 'replace': {
			const id = parseIdent(parts[2]);
			if (id) this.counters[id.side].set(id.name, freshCounters());
			break;
		}
		case 'turn': {
			for (const s of ['p1', 'p2']) {
				for (const m of this.t.sides[s].active) if (m && !m.fainted) this._ctr(s, m.name).turnsOnField++;
			}
			break;
		}
		case 'move': {
			const id = parseIdent(parts[2]);
			if (!id) break;
			const c = this._ctr(id.side, id.name);
			const mid = toID(parts[3]);
			c.lastMove = mid;
			if (isStalling(mid)) {
				c.protectStreak++;
				this._stallPending = {side: id.side, name: id.name};
			} else {
				c.protectStreak = 0;
				this._stallPending = null;
			}
			break;
		}
		case '-fail': {
			const id = parseIdent(parts[2]);
			const p = this._stallPending;
			if (id && p && p.side === id.side && p.name === id.name) this._ctr(id.side, id.name).protectStreak = 0;
			this._stallPending = null;
			break;
		}
		case 'cant': {
			const id = parseIdent(parts[2]);
			if (id) this._ctr(id.side, id.name).protectStreak = 0;
			break;
		}
		default:
			break;
		}
	}

	_countersOf(side, name, itemId) {
		const c = {...(this.counters[side].get(name) || freshCounters())};
		c.locked = CHOICE_ITEMS.has(itemId) && c.lastMove ? c.lastMove : '';
		return c;
	}

	observe(request) {
		const me = this.t.sides[this.side];
		const foe = this.t.sides[this.foe];
		const preview = !!(request && request.teamPreview);
		const own = this._own(request, preview);
		const opp = this._opp(preview);
		const conds = side => [...side.conditions].sort();
		return {
			side: this.side,
			turn: this.t.turn,
			own,
			opp,
			field: {
				weather: this.t.field.weather,
				terrain: this.t.field.terrain,
				trickRoom: this.t.field.pseudo.has('trickroom'),
				tailwind: {own: me.conditions.has('tailwind'), opp: foe.conditions.has('tailwind')},
				screens: {own: SCREENS.filter(x => me.conditions.has(x)), opp: SCREENS.filter(x => foe.conditions.has(x))},
				pseudo: [...this.t.field.pseudo].sort(),
				sideConditions: {own: conds(me), opp: conds(foe)},
			},
			megaUsed: {own: me.megaUsed, opp: foe.megaUsed},
		};
	}

	_own(request, preview) {
		const team = (request && request.side && request.side.pokemon) || [];
		const active = (request && !preview && request.active) || [];
		const out = [];
		const keys = new Set();
		team.forEach((p, i) => {
			const name = (parseIdent(p.ident) || {name: ''}).name;
			const speciesName = detailsSpecies(p.details);
			const sp = speciesInfo(speciesName);
			const cond = parseCondition(p.condition) || {now: 0, max: 0, status: '', fainted: true};
			const fainted = cond.fainted;
			const maxhp = fainted ? (this._maxhp && this._maxhp.get(p.ident)) || null : cond.max;
			if (!fainted) {
				if (!this._maxhp) this._maxhp = new Map();
				this._maxhp.set(p.ident, cond.max);
			}
			const tm = this.t.sides[this.side].mons.get(name);
			const itemId = toID(p.item);
			// pp as shown: the active request's move list for an active Pokémon, else the last one seen
			const act = p.active && i < active.length ? active[i] : null;
			let known = this.pp.get(p.ident);
			if (act && Array.isArray(act.moves)) {
				known = {...(known || {})};
				for (const m of act.moves) if (m.pp !== undefined) known[m.id] = {pp: m.pp, maxpp: m.maxpp, disabled: !!m.disabled};
				this.pp.set(p.ident, known);
			}
			const actMoves = act && Array.isArray(act.moves) ? act.moves : null;
			const moves = (p.moves || []).map(mid => {
				const info = moveInfo(mid);
				const k = known && known[info.id];
				const a = actMoves ? actMoves.find(m => m.id === info.id) : null;
				return {...info, pp: k ? k.pp : null, maxpp: k ? k.maxpp : null, disabled: !!(a && a.disabled)};
			});
			const onField = !preview && p.active && i < 2 && !fainted;
			const counters = onField ? this._countersOf(this.side, name, itemId) : freshCounters();
			if (actMoves && actMoves.length === 1 && (p.moves || []).length > 1 && actMoves[0].pp === undefined) {
				counters.locked = toID(actMoves[0].id); // a move the Pokémon must repeat (e.g. Outrage)
			}
			keys.add(sp.key);
			out.push({
				key: sp.key,
				species: sp.id,
				types: tm && tm.types ? tm.types.slice() : sp.types.slice(),
				baseStats: {...sp.baseStats},
				hp: fainted ? 0 : cond.now,
				maxhp,
				hpFrac: fainted || !cond.max ? 0 : cond.now / cond.max,
				status: fainted ? '' : cond.status,
				boosts: tm ? {...tm.boosts} : Object.fromEntries(BOOSTS.map(b => [b, 0])),
				item: itemId,
				ability: toID(p.ability || p.baseAbility),
				moves,
				stats: p.stats ? {...p.stats} : null,
				position: !preview && p.active && i < 2 ? i : null,
				fainted,
				brought: true,
				megaStone: isMegaStone(itemId),
				isMega: sp.isMega,
				canMega: !!(act && (act.canMegaEvo || act.canMegaEvoX || act.canMegaEvoY)),
				megaForm: sp.isMega ? null : megaForm(itemId, speciesName),
				counters,
			});
		});
		// Pokémon left behind at team preview: from the player's own open sheet, in sheet order.
		for (const set of this.t.sides[this.side].sheet) {
			if (out.length >= 6) break;
			const sp = speciesInfo(set.species);
			if (keys.has(sp.key)) continue;
			keys.add(sp.key);
			const itemId = toID(set.item);
			out.push({
				key: sp.key,
				species: sp.id,
				types: sp.types.slice(),
				baseStats: {...sp.baseStats},
				hp: null,
				maxhp: null,
				hpFrac: 1,
				status: '',
				boosts: Object.fromEntries(BOOSTS.map(b => [b, 0])),
				item: itemId,
				ability: toID(set.ability),
				moves: (set.moves || []).map(m => ({...moveInfo(toID(m)), pp: null, maxpp: null, disabled: false})),
				stats: null,
				position: null,
				fainted: false,
				brought: false,
				megaStone: isMegaStone(itemId),
				isMega: sp.isMega,
				canMega: false,
				megaForm: sp.isMega ? null : megaForm(itemId, set.species),
				counters: freshCounters(),
			});
		}
		return out;
	}

	_opp(preview) {
		const foe = this.t.sides[this.foe];
		const byEntry = new Map();
		for (const m of foe.mons.values()) if (m.sheet) byEntry.set(m.sheet, m);
		const seenCount = byEntry.size;
		const size = this.teamSize[this.foe];
		const unseenCount = foe.sheet.length - seenCount;
		const allBrought = !preview && size !== null && unseenCount > 0 && size - seenCount === unseenCount;
		return foe.sheet.map(set => {
			const m = byEntry.get(set) || null;
			const speciesName = m ? m.species : set.species;
			const sp = speciesInfo(speciesName);
			const itemId = toID(m && m.item !== undefined ? m.item : set.item);
			let hpFrac = 1;
			if (m && m.fainted) hpFrac = 0;
			else if (m && m.hp && m.hp.max) hpFrac = Math.max(0, Math.min(1, m.hp.now / m.hp.max));
			return {
				key: speciesInfo(set.species).key,
				species: sp.id,
				types: m && m.types ? m.types.slice() : sp.types.slice(),
				baseStats: {...sp.baseStats},
				hpFrac,
				status: m && !m.fainted ? m.status || '' : '',
				boosts: m ? {...m.boosts} : Object.fromEntries(BOOSTS.map(b => [b, 0])),
				item: itemId,
				ability: toID(m && m.ability !== undefined ? m.ability : set.ability),
				moves: (set.moves || []).map(x => moveInfo(toID(x))),
				position: m && m.position !== null && !m.fainted ? m.position : null,
				fainted: !!(m && m.fainted),
				seen: m ? 'field' : allBrought ? 'brought' : 'unseen',
				megaStone: isMegaStone(itemId),
				isMega: sp.isMega,
				megaForm: sp.isMega ? null : megaForm(itemId, speciesName),
				counters: m && m.position !== null && !m.fainted ? this._countersOf(this.foe, m.name, itemId) : freshCounters(),
			};
		});
	}
}

module.exports = {Observer, speciesInfo, moveInfo, isMegaStone, megaForm};
