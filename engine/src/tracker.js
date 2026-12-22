'use strict';
// Player-visible battle state, parsed ONLY from one player's own view (engine/src/view.js), for the
// max-damage bot [C3]. It never sees a battle object: everything here is something the player was shown.
//
//   const t = new Tracker('p1'); t.update(view)   // view: the player's view string (may grow between calls)
//   t.updateLines(lines)                           // or: only the new view lines, in order (Phase 2's obs.js)
//   t.sides.p1 / t.sides.p2:
//     sheet       open team sheet sets in team order (Teams.unpack of the |showteam| line; the opponent's
//                 nature is '' because view.js filters it [B2]; Stat Points are never shown)
//     mons        Map name -> Mon (a Pokémon seen on the field, keyed by the name in its ident)
//     active      [Mon|null, Mon|null] by field position (a, b)
//     megaUsed    a Mega Evolution has been shown for this side
//     conditions  Set of side conditions shown (reflect, lightscreen, auroraveil, tailwind, ...)
//   Mon: {name, species, level, sheet (its sheet set or null), hp: {now, max} as shown (the opponent's in
//        percent, max = 100), status, boosts, item ('' once shown removed), ability, types (null = the
//        species' own), fainted, position (0, 1 or null), moveActions (|move| and |cant| lines shown for
//        it since its last switch-in, as Showdown's activeMoveActions counts them for Fake Out),
//        volatiles (Set of effects shown with -start / -end)}
//   t.field: {weather, terrain, pseudo: Set (trick room etc.)}; t.turn
//
// Illusion is read as shown until the lines show it: at its end (|replace|) what was shown under the disguise (HP, status,
// boosts, effects, item changes) goes to the Pokémon really there, and the Pokémon it was shown as is again what it was
// before that switch-in (not seen, if it never came in). One shown fainting and then coming in alive likewise.
// Not modelled (read as shown): Transform. Lines this file doesn't know are ignored.

const {Teams, Dex} = require('pokemon-showdown');

const DEX = Dex.mod('champions');
const BOOST_STATS = ['atk', 'def', 'spa', 'spd', 'spe', 'accuracy', 'evasion'];
const toID = s => String(s || '').toLowerCase().replace(/[^a-z0-9]+/g, '');

function zeroBoosts() {
	return {atk: 0, def: 0, spa: 0, spd: 0, spe: 0, accuracy: 0, evasion: 0};
}

/** 'p2a: Milotic' -> {side: 'p2', position: 0, name: 'Milotic'}; 'p2: Milotic' -> position null. */
function parseIdent(s) {
	const m = /^(p[1-4])([a-d]?): ?(.*)$/.exec(String(s || '').trim());
	if (!m) return null;
	return {side: m[1], position: m[2] ? m[2].charCodeAt(0) - 97 : null, name: m[3]};
}

/** 'Charizard-Mega-Y, L50, F' -> 'Charizard-Mega-Y' */
function detailsSpecies(details) {
	return String(details || '').split(',')[0].trim();
}

/** 'Charizard, L50, F' -> 50 (100 when no level is shown, as in Showdown) */
function detailsLevel(details) {
	const m = /, L(\d+)/.exec(String(details || ''));
	return m ? Number(m[1]) : 100;
}

/** '54/100y', '155/155 brn', '0 fnt' -> {now, max, status, fainted} */
function parseCondition(cond) {
	const [hpPart, status] = String(cond || '').trim().split(/\s+/);
	if (hpPart === '0' || status === 'fnt') return {now: 0, max: null, status: '', fainted: true};
	const m = /^(\d+)\/(\d+)/.exec(hpPart || '');
	if (!m) return null;
	return {now: Number(m[1]), max: Number(m[2]), status: status || '', fainted: false};
}

function clampBoost(v) {
	return Math.max(-6, Math.min(6, v));
}

/**
 * What a switch-in takes over from the Pokémon it replaces (Showdown's copyVolatileFrom): Baton Pass the boosts and every
 * effect Showdown does not mark noCopy (Substitute, confusion, Leech Seed, Curse, Perish Song, ...; not Encore, Yawn, ...),
 * Shed Tail only the Substitute. `tags`: the switch line's parts after the condition. null: nothing is passed.
 */
function passedOn(old, tags) {
	const by = tags.map(t => /^\[from\] (Baton Pass|Shed Tail)$/.exec(t)).find(Boolean);
	if (!by || !old || old.fainted) return null;
	if (by[1] === 'Shed Tail') return {boosts: zeroBoosts(), volatiles: new Set(old.volatiles.has('substitute') ? ['substitute'] : [])};
	const passes = v => {
		const c = DEX.conditions.get(/^perish\d$/.test(v) ? 'perishsong' : v);
		return c.exists && !c.noCopy;
	};
	return {boosts: {...old.boosts}, volatiles: new Set([...old.volatiles].filter(passes))};
}

class Tracker {
	/** @param {'p1'|'p2'} side the player whose view this is */
	constructor(side) {
		if (side !== 'p1' && side !== 'p2') throw new Error(`Tracker: unknown side ${side}`);
		this.me = side;
		this.foe = side === 'p1' ? 'p2' : 'p1';
		this.reset();
	}

	reset() {
		this._text = '';
		this.turn = 0;
		this.field = {weather: '', terrain: '', pseudo: new Set()};
		this.sides = {};
		for (const s of ['p1', 'p2']) {
			this.sides[s] = {sheet: [], mons: new Map(), active: [null, null], megaUsed: false, conditions: new Set()};
		}
	}

	/**
	 * Brings the state up to date with a player view. If the view extends the one seen last, only the
	 * new lines are read; otherwise (a different game) the state is rebuilt from the start.
	 */
	update(view) {
		const text = String(view || '');
		let tail;
		if (this._text && text.length >= this._text.length && text.startsWith(this._text)) {
			tail = text.slice(this._text.length);
		} else {
			this.reset();
			tail = text;
		}
		this._text = text;
		if (tail) for (const line of tail.split('\n')) if (line) this._line(line);
		return this;
	}

	/** Reads new view lines (the lines after those already read; never a different game's). */
	updateLines(lines) {
		for (const line of lines) if (line) this._line(line);
		return this;
	}

	/** The Mon an ident refers to; created (and matched to its sheet entry) on first sight. */
	mon(ident, details) {
		const id = typeof ident === 'string' ? parseIdent(ident) : ident;
		if (!id || !this.sides[id.side]) return null;
		const side = this.sides[id.side];
		let m = side.mons.get(id.name);
		if (!m) {
			const species = details ? detailsSpecies(details) : id.name;
			m = {
				name: id.name, species, level: details ? detailsLevel(details) : 50, sheet: this._sheetEntry(side, species, id.name), hp: null, status: '',
				boosts: zeroBoosts(), item: undefined, ability: undefined, types: null, fainted: false,
				position: null, moveActions: 0, volatiles: new Set(),
			};
			if (m.sheet) {
				m.item = m.sheet.item ? DEX.items.get(m.sheet.item).name : '';
				m.ability = m.sheet.ability ? DEX.abilities.get(m.sheet.ability).name : '';
			}
			side.mons.set(id.name, m);
		}
		return m;
	}

	_sheetEntry(side, species, name) {
		const used = new Set([...side.mons.values()].map(m => m.sheet).filter(Boolean));
		const free = side.sheet.filter(s => !used.has(s));
		const sp = DEX.species.get(species);
		return free.find(s => s.species === species) ||
			free.find(s => DEX.species.get(s.species).baseSpecies === sp.baseSpecies) ||
			free.find(s => s.name === name) || null;
	}

	_switchIn(ident, details, condition, tags = []) {
		const id = parseIdent(ident);
		if (!id || id.position === null) return;
		const side = this.sides[id.side];
		const prev = side.active[id.position];
		const passed = passedOn(prev, tags);
		if (prev) {
			prev.position = null;
			prev.boosts = zeroBoosts();
			prev.volatiles = new Set();
			prev.types = null;
		}
		const known = side.mons.has(id.name);
		const m = this.mon(id, details);
		if (m.fainted) this._undoStay(m); // the one that fainted under this name was an Illusion user
		m.before = known ? {hp: m.hp, status: m.status, item: m.item, ability: m.ability, species: m.species,
			level: m.level, fainted: m.fainted} : null;
		m.itemLine = m.abilityLine = false;
		m.species = detailsSpecies(details) || m.species;
		m.level = detailsLevel(details);
		m.position = id.position;
		m.moveActions = 0;
		m.boosts = passed ? passed.boosts : zeroBoosts();
		m.volatiles = passed ? passed.volatiles : new Set();
		m.types = null;
		side.active[id.position] = m;
		this._setCondition(m, condition);
	}

	/** A Pokémon as it was before its last switch-in (an Illusion user came in under its name). */
	_undoStay(m) {
		const set = m.sheet || {};
		Object.assign(m, m.before || {hp: null, status: '', fainted: false, species: set.species || m.species,
			item: set.item ? DEX.items.get(set.item).name : m.sheet ? '' : undefined,
			ability: set.ability ? DEX.abilities.get(set.ability).name : m.sheet ? '' : undefined});
		Object.assign(m, {position: null, boosts: zeroBoosts(), volatiles: new Set(), types: null, moveActions: 0,
			itemLine: false, abilityLine: false});
	}

	/** Illusion's end: the slot's Pokémon is shown as itself, with what was shown under the disguise. */
	_replace(ident, details) {
		const id = parseIdent(ident);
		if (!id || id.position === null) return;
		const side = this.sides[id.side];
		const was = side.active[id.position];
		const m = this.mon(id, details);
		if (was && was !== m) {
			for (const f of ['hp', 'status', 'boosts', 'volatiles', 'types', 'moveActions', 'itemLine', 'abilityLine']) m[f] = was[f];
			if (was.itemLine) m.item = was.item;
			if (was.abilityLine) m.ability = was.ability;
			const seen = !!was.before;
			this._undoStay(was);
			if (!seen && side.mons.get(was.name) === was) side.mons.delete(was.name);
		}
		m.species = detailsSpecies(details) || m.species;
		m.level = detailsLevel(details);
		m.fainted = false;
		m.position = id.position;
		side.active[id.position] = m;
	}

	_setCondition(m, condition) {
		const c = parseCondition(condition);
		if (!m || !c) return;
		if (c.fainted) {
			m.fainted = true;
			m.hp = {now: 0, max: m.hp ? m.hp.max : null};
			m.status = '';
			return;
		}
		m.fainted = false;
		m.hp = {now: c.now, max: c.max};
		m.status = c.status;
	}

	_line(line) {
		const parts = line.split('|');
		const cmd = parts[1];
		const a = parts[2], b = parts[3], c = parts[4];
		switch (cmd) {
		case 'showteam': {
			const side = this.sides[a];
			if (side) side.sheet = Teams.unpack(parts.slice(3).join('|')) || [];
			break;
		}
		case 'turn':
			this.turn = Number(a) || this.turn;
			break;
		case 'move': case 'cant': {
			const m = this.mon(a);
			if (m) m.moveActions++;
			break;
		}
		case 'switch': case 'drag':
			this._switchIn(a, b, c, parts.slice(5));
			break;
		case 'replace':
			this._replace(a, b);
			break;
		case 'swap': {
			const id = parseIdent(a);
			const to = Number(b);
			if (!id || id.position === null || !(to === 0 || to === 1)) break;
			const side = this.sides[id.side];
			const from = id.position;
			if (from === to) break;
			[side.active[from], side.active[to]] = [side.active[to], side.active[from]];
			side.active.forEach((m, i) => { if (m) m.position = i; });
			break;
		}
		case 'detailschange': {
			const m = this.mon(a);
			if (m) {
				m.species = detailsSpecies(b);
				m.ability = undefined; // the new form's ability until one is shown
				const sp = DEX.species.get(m.species);
				if (sp.exists) m.ability = sp.abilities['0'] || '';
			}
			break;
		}
		case '-formechange': {
			const m = this.mon(a);
			if (m) m.species = detailsSpecies(b);
			break;
		}
		case '-mega': {
			const id = parseIdent(a);
			if (id && this.sides[id.side]) this.sides[id.side].megaUsed = true;
			break;
		}
		case 'faint': {
			const m = this.mon(a);
			if (m) {
				m.fainted = true;
				m.hp = {now: 0, max: m.hp ? m.hp.max : null};
			}
			break;
		}
		case '-damage': case '-heal': case '-sethp':
			this._setCondition(this.mon(a), b);
			break;
		case '-status': {
			const m = this.mon(a);
			if (m) m.status = b || '';
			break;
		}
		case '-curestatus': {
			const m = this.mon(a);
			if (m) m.status = '';
			break;
		}
		case '-cureteam': {
			const id = parseIdent(a);
			if (id && this.sides[id.side]) for (const m of this.sides[id.side].mons.values()) m.status = '';
			break;
		}
		case '-boost': case '-unboost': {
			const m = this.mon(a);
			if (m && BOOST_STATS.includes(b)) {
				const n = Number(c) || 0;
				m.boosts[b] = clampBoost(m.boosts[b] + (cmd === '-boost' ? n : -n));
			}
			break;
		}
		case '-setboost': {
			const m = this.mon(a);
			if (m && BOOST_STATS.includes(b)) m.boosts[b] = clampBoost(Number(c) || 0);
			break;
		}
		case '-clearboost': {
			const m = this.mon(a);
			if (m) m.boosts = zeroBoosts();
			break;
		}
		case '-clearallboost':
			for (const s of Object.values(this.sides)) for (const m of s.active) if (m) m.boosts = zeroBoosts();
			break;
		case '-clearpositiveboost': case '-clearnegativeboost': {
			const m = this.mon(a);
			if (m) {
				for (const k of BOOST_STATS) {
					if (cmd === '-clearpositiveboost' ? m.boosts[k] > 0 : m.boosts[k] < 0) m.boosts[k] = 0;
				}
			}
			break;
		}
		case '-invertboost': {
			const m = this.mon(a);
			if (m) for (const k of BOOST_STATS) m.boosts[k] = -m.boosts[k] || 0;
			break;
		}
		case '-copyboost': {
			const from = this.mon(a), to = this.mon(b);
			if (from && to) to.boosts = {...from.boosts};
			break;
		}
		case '-swapboost': {
			const x = this.mon(a), y = this.mon(b);
			if (x && y) {
				const stats = c ? c.split(',').map(s => s.trim()).filter(s => BOOST_STATS.includes(s)) : BOOST_STATS;
				for (const k of stats) [x.boosts[k], y.boosts[k]] = [y.boosts[k], x.boosts[k]];
			}
			break;
		}
		case '-enditem': {
			const m = this.mon(a);
			if (m) { m.item = ''; m.itemLine = true; }
			break;
		}
		case '-item': {
			const m = this.mon(a);
			if (m) { m.item = DEX.items.get(b).name || b || ''; m.itemLine = true; }
			break;
		}
		case '-ability': {
			const m = this.mon(a);
			if (m && b) { m.ability = DEX.abilities.get(b).name || b; m.abilityLine = true; }
			break;
		}
		case '-endability': {
			const m = this.mon(a);
			if (m) { m.ability = ''; m.abilityLine = true; }
			break;
		}
		case '-start': {
			const m = this.mon(a);
			if (!m) break;
			const effect = String(b || '').replace(/^(move|ability|item): /, '');
			if (toID(effect) === 'typechange') m.types = String(c || '').split('/').filter(Boolean);
			else m.volatiles.add(toID(effect));
			break;
		}
		case '-end': {
			const m = this.mon(a);
			if (m) m.volatiles.delete(toID(String(b || '').replace(/^(move|ability|item): /, '')));
			break;
		}
		case '-weather':
			this.field.weather = a === 'none' ? '' : toID(a);
			break;
		case '-fieldstart': case '-fieldend': {
			const effect = toID(String(a || '').replace(/^move: /, ''));
			if (/terrain$/.test(effect)) this.field.terrain = cmd === '-fieldstart' ? effect : '';
			else if (cmd === '-fieldstart') this.field.pseudo.add(effect);
			else this.field.pseudo.delete(effect);
			break;
		}
		case '-sidestart': case '-sideend': {
			const id = parseIdent(a);
			if (!id || !this.sides[id.side]) break;
			const effect = toID(String(b || '').replace(/^move: /, ''));
			if (cmd === '-sidestart') this.sides[id.side].conditions.add(effect);
			else this.sides[id.side].conditions.delete(effect);
			break;
		}
		default:
			break;
		}
	}
}

module.exports = {Tracker, parseIdent, parseCondition, detailsSpecies, detailsLevel};
