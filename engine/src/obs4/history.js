'use strict';
// History and counters of one player's view [C7] (checks 4.25a-b), built ONLY from that player's own view lines
// (engine/src/view.js: public lines plus the player's own |split| lines, the opponent's nature removed).
//
//   const {History} = require('./history');
//   const h = new History(side, {rules = 'open'});   // side 'p1' | 'p2': the viewer; 'own' = the viewer's side
//   h.update(viewLines);                  // the player's new view lines, in order (as Game.viewLines gives them)
//   h.ownActive([{pos, species}]);        // the viewer's own active Pokémon as its request shows them (Illusion)
//   h.snapshot() -> {last: [T0, T1], mons: {'own:<key>' | 'opp:<key>': M}, field: F}
//     T0 = the last completed turn, T1 = the one before; each null when there is none yet, else
//       {turn, actions: {own: {a: A, b: A}, opp: {a: A, b: A}}, first: 'own:a' | 'own:b' | 'opp:a' | 'opp:b' | null}
//       A = {kind: 'move' | 'switch' | 'cant' | 'none', move (id or ''), target ('own:a' | ... | null), mega (bool),
//            damage: [{target, pct}], actor ('own:<key>' | 'opp:<key>' | null)}
//            pct: HP lost as % of the target's HP, from the shown HP lines (the viewer's own Pokémon exact, the
//            opponent's as the percentage Showdown shows); damage lines with a [from] tag (recoil, items, abilities,
//            weather, status) are not the action's damage
//     M = {protectStreak (0 to 6, as Showdown's stall counter), firstTurn (bool: on the field and has not acted
//          since it came in), lastMove (id or ''),
//          lock: {move, kind, turnsLeft (number | null when not shown)} | null, active (bool),
//          locks: {choice: {move} | null, choiceKnown (bool), encore: {move, turnsLeft} | null,
//                  disable: {move, turnsLeft} | null, taunt: {turnsLeft} | null,
//                  rampage: {move, turnsLeft (null when not shown)} | null}}            key: base species id
//     F = {weather: {id, turnsLeft, known}, terrain: {id, turnsLeft, known}, trickRoom: {active, turnsLeft},
//          tailwind: {own: {active, turnsLeft}, opp: {active, turnsLeft}},
//          screens: {own: {reflect, lightscreen, auroraveil}, opp: {...}}   each {active, turnsLeft, known}}
//   A timer that depends on an item (the weather rocks, Terrain Extender, Light Clay) is known when the item its
//   setter held when it was set is known: always for the viewer's own Pokémon; for the opponent's under open sheets
//   (the sheet), under closed sheets only once that item is revealed in the view (or once the effect has outlasted
//   its normal length, which the player sees). Unknown: turnsLeft null, known false (decisions.md, "Phase 4 opponent
//   details that carry markers (4.11)"). A choice lock depends on the item the same way.
//
// Readings (decisions.md, Phase 4 block): a turn's actions are each field slot's first own action line between
// |turn| and |upkeep| (a |switch|, |move| or |cant|; moves called by another move or by an ability, and
// replacements after the end of turn, are not actions); "who moved first" is the first |move| or |cant| of the
// turn; a target is recorded only for moves whose user picks a target; turnsLeft counts the ends of turn still to
// come with the effect active (Showdown's remaining duration); the last move, the Protect streak and the locks
// are cleared when the Pokémon leaves the field, as Showdown clears them.

const {Dex} = require('pokemon-showdown/dist/sim/dex');
const {Teams} = require('pokemon-showdown/dist/sim/teams');

const {DirectHits} = require('../direct_hits');
const {holderIn} = require('./revealed');

const DEX = Dex.mod('champions');
// the lines that Trick and Switcheroo write: an item that works at once (White Herb, a seed) is shown used up before it is shown given
const TRADE_LINES = new Set(['-activate', '-item', '-enditem', '-clearnegativeboost', '-boost']);
const toID = s => String(s || '').toLowerCase().replace(/[^a-z0-9]+/g, '');
const SLOTS = ['a', 'b'];
/** Whether a Pokémon (key 'own:<base species id>') can have Klutz in Champions. */
function mayHaveKlutz(key) {
	const sp = DEX.species.get(key.slice(4));
	return !sp.exists || Object.values(sp.abilities).some(a => toID(a) === 'klutz');
}

/** Whether a Pokémon can be an Illusion user (by the species shown: a regional form's name is its label). */
function mayHaveIllusion(m) {
	return [m.label, m.key.slice(4)].some(n => Object.values(DEX.species.get(n).abilities || {}).includes('Illusion'));
}

/** The state that belongs to a Pokémon's current time on the field (moved by an Illusion transfer). */
const ON_FIELD = ['hp', 'moveActions', 'activeTurns', 'lastMove', 'protectStreak', 'stall', 'choiceMove', 'encore',
	'disable', 'taunt', 'rampage', 'actedThisTurn', 'usedRampageThisTurn'];
const RAISES_STALL = new Set(['wideguard', 'quickguard']);
// Showdown's stall counter stops at counterMax 729 = 3^6 (data/conditions.ts "stall"), so the streak it uses stops at 6
const STALL_MAX = 6;
const CHOSEN_TARGET = new Set(['normal', 'any', 'adjacentAlly', 'adjacentAllyOrSelf', 'adjacentFoe']);
const CHOICE_ITEMS = new Set(['choiceband', 'choicespecs', 'choicescarf']);
const WEATHER_ROCK = {raindance: 'damprock', sunnyday: 'heatrock', sandstorm: 'smoothrock', snowscape: 'icyrock',
	hail: 'icyrock'};
// the abilities another effect takes away or gives: the '[from]' of a |-ability| line that does not show the Pokémon's own
const GIVES_ABILITY = /^(move: |ability: (Trace|Mummy|Lingering Aroma|Wandering Spirit|Receiver|Power of Alchemy)$)/;
const STEALS_ITEM = /^(move: (Thief|Covet)|ability: (Magician|Pickpocket))$/;
const SCREENS = {reflect: 'reflect', lightscreen: 'lightscreen', auroraveil: 'auroraveil'};

/** 'p2a: Rotom' -> {side: 'p2', pos: 0, name: 'Rotom'}; 'p2: P2' -> pos null. */
function parseIdent(s) {
	const m = /^(p[12])([ab]?):? ?(.*)$/.exec(String(s || '').trim());
	if (!m) return null;
	return {side: m[1], pos: m[2] ? m[2].charCodeAt(0) - 97 : null, name: m[3]};
}

/** '135/185', '50/100y', '27/100 psn', '0 fnt' -> {now, max} (null when no HP is given). */
function parseHP(s) {
	const t = String(s || '').trim();
	if (/^0( |$)/.test(t)) return {now: 0, max: null};
	const m = /^(\d+)\/(\d+)/.exec(t);
	return m ? {now: +m[1], max: +m[2]} : null;
}

function baseKey(speciesName) {
	const sp = DEX.species.get(speciesName);
	return toID(sp.exists ? sp.baseSpecies : speciesName);
}

/** The tags of a protocol line: {from: 'item: Leftovers' | ..., of: 'p2a: X', still: true, ...}. */
function tagsOf(parts, start) {
	const tags = {};
	for (let i = start; i < parts.length; i++) {
		const m = /^\[(\w+)\] ?(.*)$/.exec(parts[i]);
		if (m) tags[m[1]] = m[2] === '' ? true : m[2];
	}
	return tags;
}

/** The length of an effect that depends on whether its target still acts after it (plain data, so that an observer's
 * state can be written as JSON: Observer4.snapshot). */
function lengthOf(pending, acts) {
	return acts ? pending.acts : pending.not;
}

function blankAction() {
	return {kind: 'none', move: '', target: null, mega: false, damage: [], actor: null};
}

class History {
	constructor(side, {rules = 'open'} = {}) {
		if (side !== 'p1' && side !== 'p2') throw new Error(`History: bad side ${side}`);
		if (rules !== 'open' && rules !== 'closed') throw new Error(`History: bad rules ${rules}`);
		this.side = side;
		this.rules = rules;
		this.mons = new Map(); // key -> mon state
		this.direct = new DirectHits();
		this.active = {p1: [null, null], p2: [null, null]};
		this.turn = null; // the turn being played (between |turn| and |upkeep|), or null
		this.turnNo = 0;
		this.last = [null, null];
		this.ctx = null; // the action damage lines belong to: {slot, A, key}
		this.mover = null; // the Pokémon whose move is being read, its slot's action or not: it sets what the lines start
		this.magicRoom = false; // held items do nothing
		this.traded = null; // while a Trick's lines run: ident -> the item it got and used up at once (White Herb), shown before the item came
		this.cudChew = null; // the Pokémon whose Cud Chew was just shown: the berry eaten next is not one it holds
		this.weather = null; this.terrain = null; this.trickRoom = null;
		this.tailwind = {own: null, opp: null};
		this.screens = {own: {}, opp: {}};
		this.persistent = null; // a Persistent activation waiting for the effect it lengthens
	}

	rel(sideId) {
		return sideId === this.side ? 'own' : 'opp';
	}

	mon(key) {
		let m = this.mons.get(key);
		if (!m) {
			m = {key, hp: null, active: false, pos: null, moveActions: 0, activeTurns: 0, lastMove: '', protectStreak: 0,
				stall: null, choiceMove: '', encore: null, disable: null, taunt: null, rampage: null,
				items: [undefined], epoch: 0, ability: undefined, ownAbility: undefined, actedThisTurn: false, usedRampageThisTurn: false};
			this.mons.set(key, m);
		}
		return m;
	}

	/** The key of the Pokémon an ident names: the slot's occupant, or (if none is known) its name. */
	keyOf(ident) {
		const p = typeof ident === 'string' ? parseIdent(ident) : ident;
		if (!p) return null;
		if (p.pos !== null && this.active[p.side][p.pos]) return this.active[p.side][p.pos];
		const key = `${this.rel(p.side)}:${baseKey(p.name)}`;
		if (p.pos !== null) {
			this.mon(key).active = true;
			this.mon(key).pos = p.pos;
			this.active[p.side][p.pos] = key;
		}
		return key;
	}

	slotOf(ident) {
		const p = typeof ident === 'string' ? parseIdent(ident) : ident;
		return p && p.pos !== null ? `${this.rel(p.side)}:${SLOTS[p.pos]}` : null;
	}

	// ---------------------------------------------------------------- items (for item-dependent timers)

	itemNow(m) {
		const v = m.items[m.epoch];
		return v === undefined ? null : v;
	}

	revealItem(m, id) {
		if (m.items[m.epoch] === undefined) m.items[m.epoch] = id;
	}

	changeItem(m, id) {
		m.epoch++;
		m.items[m.epoch] = id;
		m.choiceMove = '';
	}

	/** The item of `key` went to another Pokémon, shown on that one's line only (or here too: then it is gone already). */
	loseItem(key, id) {
		const m = this.mon(key);
		if (this.itemNow(m) === '') return;
		m.items[m.epoch] = id;
		this.changeItem(m, '');
	}

	// ---------------------------------------------------------------- abilities (Klutz: a held item does nothing)

	/** `ability` is now on `key`; `old`: the one it had, when the line names it. */
	giveAbility(key, ability, old = '') {
		const m = this.mon(key);
		if (m.ownAbility === undefined && !m.abilityGiven && old) m.ownAbility = toID(old);
		m.ability = ability;
		m.abilityGiven = true;
	}

	/** Whether held items do nothing for this Pokémon now: true, false or null (not known). */
	ignoresItem(m) {
		if (this.magicRoom) return true;
		return m.ability ? m.ability === 'klutz' : (mayHaveKlutz(m.key) ? null : false);
	}

	/** The item changes shown in this stay on the field were an Illusion user's: the item is again what it was before. */
	undoItems(m) {
		if (m.entryEpoch === undefined || (m.epoch === m.entryEpoch && m.items[m.epoch] === m.entryItem)) return;
		m.items.push(m.entryItem); // (appended: a timer set in the stay keeps the item it was set with)
		m.epoch = m.entryEpoch = m.items.length - 1;
	}

	/** Illusion's end: the item changes shown on `a` in this stay happened to `b`. */
	moveItems(a, b) {
		if (a.entryEpoch === undefined) return;
		// the item shown used up, taken or revealed, when it was not known to be b's
		const shown = a.items[a.entryEpoch];
		if (b.items[b.epoch] === undefined && shown !== a.entryItem) b.items[b.epoch] = shown;
		const changes = a.items.slice(a.entryEpoch + 1, a.epoch + 1);
		b.items.push(...changes);
		b.epoch += changes.length;
	}

	// ---------------------------------------------------------------- leaving and entering the field

	leave(key, fainted) {
		const m = this.mon(key);
		m.active = false; m.pos = null; m.lastMove = ''; m.protectStreak = 0; m.stall = null; m.choiceMove = '';
		m.encore = null; m.disable = null; m.taunt = null; m.rampage = null; m.moveActions = 0; m.activeTurns = 0;
		if (m.abilityGiven) m.ability = m.ownAbility;
		m.abilityGiven = false;
		if (fainted) m.hp = {now: 0, max: m.hp ? m.hp.max : 100};
	}

	enter(p, details, hpText, by = '') {
		// Baton Pass hands on Showdown's stall counter, Taunt and a rampage (not Encore, Disable or a Choice lock:
		// noCopy); Shed Tail nothing kept here
		const giver = by === 'Baton Pass' && this.active[p.side][p.pos] ? this.mon(this.active[p.side][p.pos]) : null;
		const passed = giver && {protectStreak: giver.protectStreak, taunt: giver.taunt, rampage: giver.rampage};
		const species = String(details || '').split(',')[0];
		let key = `${this.rel(p.side)}:${baseKey(species || p.name)}`;
		// Illusion beside a transformed Ditto it copies: the line has Ditto's name with the species Ditto has turned into
		const beside = this.active[p.side][1 - p.pos];
		if (beside && this.mon(beside).name === p.name) key = beside.split('#')[0];
		// Illusion disguised as the teammate in the other slot: two slots would share one record, so this slot gets
		// a shadow record ('<key>#<slot>') until the disguise breaks (transfer); the snapshot shows it under the
		// name the player sees and keeps its counters apart
		let shownAs = null;
		if (this.active[p.side][1 - p.pos] === key) {
			shownAs = key;
			key = `${key}#${SLOTS[p.pos]}`;
		} else {
			const m = this.mons.get(key);
			if (m && m.hp && m.hp.now === 0) this.undoItems(m); // shown fainting, back alive: an Illusion user fainted under its name
		}
		const prev = this.active[p.side][p.pos];
		if (prev && prev !== key) this.leave(prev, false);
		// the disguise left unrevealed, so the teammate it copied (a shadow record in the other slot) gets its own name back
		if (prev && prev !== key) this.giveBack(p.side, 1 - p.pos, prev);
		const fresh = !this.mons.has(key);
		const m = this.mon(key);
		// a new shadow record holds the item the player knows for the name it shows, as it was before the first of the two
		// came in (an item-dependent timer it sets reads it; the timer moves to the real Pokémon when the disguise breaks)
		if (shownAs && fresh) m.items[0] = this.mon(shownAs).entryItem;
		m.entryEpoch = m.epoch;
		m.entryItem = m.items[m.epoch];
		m.stint = (m.stint || 0) + 1; // which stay on the field a timer's setter acted in
		if (!m.label) m.label = p.name;
		m.name = p.name; // as the lines name it in this stay
		m.hpBefore = m.hp; // restored if this entry turns out to be an Illusion disguise (transfer)
		m.active = true; m.pos = p.pos; m.moveActions = 0; m.activeTurns = 0; m.lastMove = ''; m.choiceMove = '';
		m.protectStreak = 0; m.stall = null;
		if (passed) Object.assign(m, passed);
		const hp = parseHP(hpText);
		if (hp) m.hp = hp;
		this.active[p.side][p.pos] = key;
		return key;
	}

	// ---------------------------------------------------------------- the turn record

	action(slot) {
		const [s, x] = slot.split(':');
		return this.turn.actions[s][x];
	}

	finishTurn() {
		if (!this.turn) return;
		const T = this.turn;
		this.last = [T, this.last[0]];
		this.turn = null;
		this.ctx = null;
		this.mover = null;
	}

	// ---------------------------------------------------------------- timers

	timer(base, setterKey, itemId, ext) {
		let setter = null;
		if (setterKey) {
			const m = this.mon(setterKey);
			setter = {key: setterKey, epoch: m.epoch, stint: m.stint || 0};
			if (itemId && this.ignoresItem(m)) itemId = null; // (Magic Room, Klutz: the item did not lengthen it)
		}
		return {base, ext, itemId, setter, elapsed: 0};
	}

	/** {turnsLeft, known} of a timer (null timer: not active). */
	timerState(t) {
		if (!t) return {active: false, turnsLeft: 0, known: true};
		let dur = t.base;
		let known = true;
		if (t.itemId) {
			let item = null;
			const m = t.setter ? this.mons.get(t.setter.key) : null;
			if (m) {
				const v = m.items[t.setter.epoch];
				item = v === undefined ? null : v;
			}
			if (item !== null) dur = item === t.itemId ? t.ext : t.base;
			else if (t.elapsed >= t.base) dur = t.ext; // it outlasted its normal length: the player saw it
			else known = false;
		}
		return {active: true, turnsLeft: known ? Math.max(0, dur - t.elapsed) : null, known};
	}

	/**
	 * Illusion resolved: the timers the record `from` set in its current stay on the field (all of them for a shadow
	 * record) were set by `to`; the item they depend on is `to`'s, as many item changes back as `from` saw since.
	 */
	moveSetter(from, to) {
		const a = this.mons.get(from);
		if (!a) return;
		const b = this.mon(to);
		const shadow = from.includes('#');
		for (const t of [this.weather, this.terrain, this.trickRoom, this.tailwind.own, this.tailwind.opp,
			...Object.values(this.screens.own), ...Object.values(this.screens.opp)]) {
			if (!t || !t.setter || t.setter.key !== from) continue;
			if (!shadow && t.setter.stint !== (a.stint || 0)) continue;
			t.setter = {key: to, epoch: Math.max(0, b.epoch - (a.epoch - t.setter.epoch)), stint: b.stint || 0};
		}
	}

	setterOf(tags) {
		if (tags.of) return this.keyOf(tags.of);
		return this.mover;
	}

	// ---------------------------------------------------------------- lines

	update(lines) {
		for (const line of lines) this.line(line);
	}

	line(line) {
		if (!line || line[0] !== '|') return;
		this.direct.line(line);
		if (line === '|') {
			this.ctx = null; // a blank line starts the turn's actions or the end-of-turn effects
			this.mover = null;
			return;
		}
		const parts = line.slice(1).split('|');
		const cmd = parts[0];
		const cudChew = this.cudChew;
		this.cudChew = null;
		if (this.traded && !TRADE_LINES.has(parts[0])) this.traded = null;
		switch (cmd) {
		case 'showteam': return this.onShowteam(parts);
		case 'poke': {
			const p = parseIdent(parts[1] + ':');
			const species = String(parts[2] || '').split(',')[0];
			if (p && species) {
				const m = this.mon(`${this.rel(p.side)}:${baseKey(species)}`);
				if (!m.label) m.label = species;
			}
			return;
		}
		case 'turn': return this.onTurn(+parts[1]);
		case 'upkeep': return this.onUpkeep();
		case 'switch': case 'drag': return this.onSwitch(parts, cmd === 'switch');
		case 'replace': { // Illusion broke: the slot's Pokémon is shown as what it really is
			const p = parseIdent(parts[1]);
			const species = String(parts[2] || '').split(',')[0];
			if (p && p.pos !== null && species) this.transfer(p, `${this.rel(p.side)}:${baseKey(species)}`);
			return;
		}
		case 'swap': {
			const p = parseIdent(parts[1]);
			if (!p || p.pos === null) return;
			const to = +parts[2];
			const act = this.active[p.side];
			if (to === 0 || to === 1) [act[0], act[1]] = [act[1], act[0]];
			for (const i of [0, 1]) if (act[i]) this.mon(act[i]).pos = i;
			return;
		}
		case 'faint': {
			const p = parseIdent(parts[1]);
			if (p && p.pos !== null) this.realFaints(p);
			const key = this.keyOf(p);
			if (key) this.leave(key, true);
			if (p && p.pos !== null && this.active[p.side][p.pos] === key) this.active[p.side][p.pos] = null;
			// Illusion: two Pokémon were shown under this name and one fainted unrevealed: the one still standing is the live
			// one, as shown (unless an attack's hit showed the real one fainted: realFaints)
			if (key && p.pos !== null) this.giveBack(p.side, 1 - p.pos, key);
			return;
		}
		case 'move': return this.onMove(parts);
		case 'cant': return this.onCant(parts);
		case '-transform': {
			// Showdown ends a choice lock once the Pokémon no longer has the locked move (choicelock onDisableMove);
			// after Transform its moves are the target's, so a lock on Transform itself ends
			const key = this.keyOf(parts[1]);
			const m = key && this.mons.get(key);
			if (m && m.choiceMove === 'transform') m.choiceMove = '';
			return;
		}
		case '-mega': {
			const key = this.keyOf(parts[1]);
			if (key && parts[3]) this.revealItem(this.mon(key), toID(parts[3]));
			const slot = this.slotOf(parts[1]);
			if (this.turn && slot) this.action(slot).mega = true;
			return;
		}
		case '-damage': case '-heal': case '-sethp': return this.onHP(parts, cmd);
		case '-fail': {
			const key = this.keyOf(parts[1]);
			if (key && this.ctx && this.ctx.key === key) {
				const m = this.mon(key);
				if (m.stall === 'pending') m.stall = 'failed';
				this.actionFailed();
			}
			return this.itemTag(parts, 2);
		}
		case '-item': return this.onItem(parts);
		case '-enditem': return parts[1] === cudChew ? undefined : this.onEndItem(parts);
		case '-start':
			if (parts[2] === 'ability: Flash Fire') this.actionFailed(); // it took the move in (Raging Fury)
			return this.onStart(parts);
		case '-end': return this.onEnd(parts);
		case '-miss': case '-immune':
			this.actionFailed();
			return this.itemTag(parts, 2);
		case '-activate': {
			const key = this.keyOf(parts[1]);
			const what = String(parts[2] || '');
			if (what === 'confusion') return this.onConfusedTry(parts);
			if (/^move: (Protect|Detect|Spiky Shield|King's Shield|Baneful Bunker|Silk Trap|Burning Bulwark|Obstruct|Max Guard)$/.test(what)) {
				this.actionFailed();
			}
			if (/^move: Feint$/.test(what) || parts[3] === '[broken]') { // its protection was broken: Showdown's stall counter goes too
				const m = key && this.mon(key);
				if (m) { m.stall = 'failed'; m.protectStreak = 0; }
				return;
			}
			if (what === 'move: Trick') this.traded = new Map(); // (Switcheroo's line says Trick too)
			if (key && this.onAbilityOrItemMoved(what, parts, key)) return;
			if (key && what.startsWith('item: ')) this.revealItem(this.mon(key), toID(what.slice(6)));
			if (what === 'ability: Persistent') {
				const tags = tagsOf(parts, 3);
				this.persistent = toID(tags.move || '');
			}
			return this.itemTag(parts, 3);
		}
		case '-ability': {
			// an ability shown on the field (|-ability|X|Ability|...): the holder's current ability
			const key = this.keyOf(parts[1]);
			const from = tagsOf(parts, 3).from;
			if (parts[2] === 'Sap Sipper' && parts[3] === 'boost') this.actionFailed(); // it took the move in (Petal Dance)
			if (key && parts[2]) {
				const m = this.mon(key);
				if (typeof from === 'string' && GIVES_ABILITY.test(from)) {
					this.giveAbility(key, toID(parts[2]), /^\[/.test(parts[3] || '[') ? '' : parts[3]);
				} else {
					m.ability = toID(parts[2]);
					if (!m.abilityGiven && m.ownAbility === undefined) m.ownAbility = m.ability;
				}
			}
			return this.itemTag(parts, 3);
		}
		case '-weather': return this.onWeather(parts);
		case '-fieldstart': return this.onFieldStart(parts);
		case '-fieldend': {
			const id = toID(String(parts[1] || '').replace(/^move: /, ''));
			if (id === 'trickroom') this.trickRoom = null;
			else if (id === 'magicroom') this.magicRoom = false;
			else if (this.terrain && this.terrain.id === id) this.terrain = null;
			return;
		}
		case '-swapsideconditions': // Court Change
			[this.tailwind.own, this.tailwind.opp] = [this.tailwind.opp, this.tailwind.own];
			[this.screens.own, this.screens.opp] = [this.screens.opp, this.screens.own];
			return;
		case '-sidestart': case '-sideend': return this.onSide(parts, cmd === '-sidestart');
		default:
			if (cmd.startsWith('-')) this.itemTag(parts, 2);
		}
	}

	/** |-activate| lines that move an ability or an item from one Pokémon to another. True: nothing else to read. */
	onAbilityOrItemMoved(what, parts, key) {
		const tags = tagsOf(parts, 3);
		const other = typeof tags.of === 'string' ? this.keyOf(tags.of) : null;
		if (what === 'ability: Cud Chew') {
			this.cudChew = parts[1];
			return true;
		}
		if (what === 'ability: Symbiosis') { // the holder's item goes to its ally
			this.loseItem(key, toID(parts[3]));
			if (other) this.changeItem(this.mon(other), toID(parts[3]));
			return true;
		}
		if (what === 'ability: Mummy' || what === 'ability: Lingering Aroma') { // the attacker takes the holder's ability
			const hit = this.keyOf(parts[3]);
			const old = parts.slice(4).find(x => x.startsWith('[ability] '));
			if (hit) this.giveAbility(hit, toID(what.slice(9)), old ? old.slice(10) : '');
			return true;
		}
		if (what === 'Skill Swap') { // names the user's new ability and the other's; neither between allies
			if (!other) return true;
			const [a, b] = parts[3] ? [toID(parts[3]), toID(parts[4])] : [this.mon(other).ability, this.mon(key).ability];
			this.giveAbility(key, a, parts[4]);
			this.giveAbility(other, b, parts[3]);
			return true;
		}
		return false;
	}

	onShowteam(parts) {
		const sideId = parts[1];
		const sets = Teams.unpack(parts.slice(2).join('|'));
		if (!sets) return;
		const rel = this.rel(sideId);
		for (const set of sets) {
			const species = set.species || set.name;
			const m = this.mon(`${rel}:${baseKey(species)}`);
			if (!m.label) m.label = species;
			if (rel === 'own' || this.rules === 'open') {
				if (m.items[0] === undefined) m.items[0] = toID(set.item);
				if (!m.ability) m.ability = toID(set.ability);
				if (m.ownAbility === undefined) m.ownAbility = toID(set.ability);
			}
		}
	}

	onTurn(n) {
		this.finishTurn();
		this.turnNo = n;
		for (const side of ['p1', 'p2']) {
			for (const key of this.active[side]) if (key) this.mon(key).activeTurns++;
		}
		for (const m of this.mons.values()) {
			m.actedThisTurn = false;
			m.usedRampageThisTurn = false;
			m.stall = null;
		}
		this.turn = {turn: n, first: null, actions: {own: {a: blankAction(), b: blankAction()},
			opp: {a: blankAction(), b: blankAction()}}};
		this.ctx = null;
	}

	onUpkeep() {
		// effects started this turn: their length depends on whether their target still acted after them
		for (const m of this.mons.values()) {
			for (const k of ['encore', 'disable', 'taunt']) {
				const e = m[k];
				if (e && e.pending) {
					e.dur = lengthOf(e.pending, e.actedAfter);
					e.pending = null;
				}
			}
		}
		// one end of turn passes for every effect still active
		for (const t of [this.weather, this.terrain, this.trickRoom, this.tailwind.own, this.tailwind.opp,
			...Object.values(this.screens.own), ...Object.values(this.screens.opp)]) {
			if (t) t.elapsed++;
		}
		for (const m of this.mons.values()) {
			for (const k of ['encore', 'disable', 'taunt']) if (m[k]) m[k].elapsed++;
			// Protect streak: Showdown's stall counter survives only a turn in which the Pokémon protected again
			if (m.stall === 'pending') m.protectStreak = Math.min(STALL_MAX, m.protectStreak + 1);
			else m.protectStreak = 0;
			m.stall = null;
			if (m.rampage && !m.usedRampageThisTurn) m.rampage = null;
			if (m.rampage) m.rampage.tentative = false;
		}
		this.finishTurn();
	}

	/**
	 * Illusion. The Pokémon in slot p was shown as `from` (the slot's occupant) but is really `to`: a |replace| line
	 * says so for both players, and the viewer's own request says so for its own side from the start. Its time on
	 * the field (counters, locks, last move, HP) moves to `to`, the actions booked to `from` this turn and in the
	 * last 2 turns are rebooked to `to`, and `from` goes back to how it was before the disguise came in.
	 */
	transfer(p, to) {
		const act = this.active[p.side];
		const from = act[p.pos];
		if (!from || from === to) return;
		const a = this.mon(from);
		const b = this.mon(to);
		this.moveItems(a, b);
		this.moveSetter(from, to);
		this.undoItems(a);
		for (const k of ON_FIELD) b[k] = a[k];
		b.active = true; b.pos = p.pos;
		act[p.pos] = to;
		if (act[1 - p.pos] !== from) { // the disguise's own Pokémon is not on the field: undo what its entry did
			a.active = false; a.pos = null; a.lastMove = ''; a.protectStreak = 0; a.stall = null; a.choiceMove = '';
			a.encore = null; a.disable = null; a.taunt = null; a.rampage = null; a.moveActions = 0; a.activeTurns = 0;
			a.actedThisTurn = false; a.usedRampageThisTurn = false;
			if (a.hpBefore !== undefined) a.hp = a.hpBefore;
		}
		for (const T of [this.turn, ...this.last]) {
			if (!T) continue;
			for (const r of ['own', 'opp']) for (const x of SLOTS) if (T.actions[r][x].actor === from) T.actions[r][x].actor = to;
		}
		if (this.ctx && this.ctx.key === from) this.ctx.key = to;
		if (this.mover === from) this.mover = to;
		if (from.includes('#')) this.mons.delete(from);
		// the Pokémon the disguise copied may be in the other slot under a shadow record: it gets its own name back
		const other = act[1 - p.pos];
		if (other && other !== from && other.split('#')[0] === from) this.rename(other, from, 1 - p.pos, p.side);
	}

	/**
	 * The Pokémon `key` left the field or fainted unrevealed: a shadow record of that name in slot `pos` (Illusion; its
	 * tag can name the other slot after an Ally Switch) gets the name back. It is another stay on the field, so timers
	 * the one that is gone set stay its own if the one standing is later revealed.
	 */
	giveBack(side, pos, key) {
		const other = this.active[side][pos];
		if (!other || other === key || other.split('#')[0] !== key) return;
		const m = this.mon(key);
		m.stint = (m.stint || 0) + 1;
		this.rename(other, key, pos, side);
	}

	/**
	 * One of two Pokémon shown under one name faints after an attack's hit that did not end an Illusion: it is the real
	 * one, so the one still standing is the side's Illusion user (the one species shown at team preview that can have it).
	 */
	realFaints(p) {
		const [x, other] = [this.active[p.side][p.pos], this.active[p.side][1 - p.pos]];
		if (!x || !other || x.split('#')[0] !== other.split('#')[0] || !this.direct.hit(p.side + SLOTS[p.pos])) return;
		const rel = this.rel(p.side);
		const can = [...this.mons.values()].filter(m => m.key.startsWith(`${rel}:`) && !m.key.includes('#') && !m.active && mayHaveIllusion(m));
		if (can.length === 1) this.transfer({side: p.side, pos: 1 - p.pos}, can[0].key);
	}

	/** Moves a shadow record (Illusion) back to its real key. */
	rename(sh, key, pos, side) {
		const a = this.mon(sh);
		const b = this.mon(key);
		// its item is the one seen on it (appended, so timers set under the name keep the item they were set with);
		// nothing to carry when no item change was shown on either and its own item is unknown
		if (a.epoch || b.epoch || a.items[0] !== undefined) {
			const n = b.items.length;
			b.epoch = n + a.epoch;
			b.items.push(...a.items);
			b.entryEpoch = n + (a.entryEpoch || 0);
			b.entryItem = a.entryItem;
		}
		this.moveSetter(sh, key);
		for (const k of ON_FIELD) b[k] = a[k];
		b.active = true; b.pos = pos;
		this.active[side][pos] = key;
		for (const T of [this.turn, ...this.last]) {
			if (!T) continue;
			for (const r of ['own', 'opp']) for (const x of SLOTS) if (T.actions[r][x].actor === sh) T.actions[r][x].actor = key;
		}
		if (this.ctx && this.ctx.key === sh) this.ctx.key = key;
		if (this.mover === sh) this.mover = key;
		this.mons.delete(sh);
	}

	/**
	 * The viewer's own active Pokémon as its request shows them (the truth, Illusion included):
	 * [{pos: 0 | 1, species}]. Called by the observer at each decision, before the snapshot.
	 */
	ownActive(list) {
		for (const {pos, species} of list || []) {
			if ((pos === 0 || pos === 1) && species) this.transfer({side: this.side, pos}, `own:${baseKey(species)}`);
		}
	}

	onSwitch(parts, isSwitch) {
		const p = parseIdent(parts[1]);
		if (!p || p.pos === null) return;
		const slot = `${this.rel(p.side)}:${SLOTS[p.pos]}`;
		const key = this.enter(p, parts[2], parts[3], tagsOf(parts, 4).from);
		if (isSwitch && this.turn) {
			const A = this.action(slot);
			if (A.kind === 'none' && !this.turn.acted?.[slot]) {
				A.kind = 'switch';
				A.actor = key;
				this.markActed(slot);
				this.ctx = {slot, A, key};
			}
		}
	}

	markActed(slot) {
		if (!this.turn.acted) this.turn.acted = {};
		this.turn.acted[slot] = true;
	}

	onMove(parts) {
		const p = parseIdent(parts[1]);
		if (!p) return;
		const key = this.keyOf(p);
		const slot = this.slotOf(p);
		const m = this.mon(key);
		const move = DEX.moves.get(parts[2]);
		const id = move.exists ? move.id : toID(parts[2]);
		const tags = tagsOf(parts, 4);
		// '[from]lockedmove': the user's own locked action (a rampage's later turns, a two-turn move's second turn)
		const locked = typeof tags.from === 'string' && toID(tags.from) === 'lockedmove';
		// 'Round' after another Pokémon's Round ('[from] move: Round'): its own chosen move, made to come next (Showdown's
		// queue.prioritizeAction), not a move called by another
		const queued = id === 'round' && tags.from === 'move: Round';
		this.mover = key;
		const from = typeof tags.from === 'string' && !locked && !queued ? tags.from : '';
		if (from.startsWith('move:')) { // a move called by another move: the caller was the action
			if (move.exists && !tags.still && (move.stallingMove || RAISES_STALL.has(id))) m.stall = 'pending'; // (its counter goes up all the same)
			return;
		}
		const isDancer = from.replace(/\s/g, '').toLowerCase() === 'ability:dancer';
		if (from && !isDancer) {
			this.ctx = null; // a reflected move (Magic Bounce) is not its user's action
			return;
		}
		m.moveActions++;
		if (isDancer) {
			this.ctx = null;
			return;
		}
		m.lastMove = id;
		m.actedThisTurn = true;
		if (!m.choiceMove && this.ignoresItem(m) !== true) m.choiceMove = id; // (an item that does nothing locks nothing in)
		// Showdown's stall counter (the next Protect's 1-in-3^n chance): protect-type moves, and Wide Guard and
		// Quick Guard, which raise the counter when they work (onHitSide adds 'stall') but never fail because of it
		if (move.exists && (move.stallingMove || RAISES_STALL.has(move.id))) m.stall = 'pending';
		else m.stall = null;
		if (move.exists && move.self && move.self.volatileStatus === 'lockedmove') {
			// Showdown's lock lasts 2 or 3 uses. A use that misses, is blocked or fails ends it silently (only a hit
			// renews it); the 2nd use is followed by fatigue confusion if it was the last, and the 3rd always is.
			// Tentative: dropped if the action does not reach its target (a miss, an immunity, a Protect, a failure).
			const hit = !tags.miss && !tags.notarget && !tags.still;
			if (locked && m.rampage && m.rampage.move === id) {
				m.rampage.uses++;
				m.rampage.tentative = true;
				if (m.rampage.uses >= 3 || !hit) m.rampage = null;
			} else if (!locked && hit) {
				m.rampage = {move: id, uses: 1, tentative: true};
			} else {
				m.rampage = null;
			}
			m.usedRampageThisTurn = true;
		}
		if (!this.turn || !slot) {
			this.ctx = null;
			return;
		}
		const A = this.action(slot);
		const confusedTry = A.confused && A.actor === key; // it got past confusion: the action is this move
		if (this.turn.acted?.[slot] && !confusedTry) {
			this.ctx = null; // the slot has already acted this turn (e.g. after a mid-turn switch-in)
			return;
		}
		A.confused = false;
		A.kind = 'move';
		A.move = id;
		A.actor = key;
		const t = parseIdent(parts[3]);
		A.target = move.exists && CHOSEN_TARGET.has(move.target) && t && t.pos !== null ?
			`${this.rel(t.side)}:${SLOTS[t.pos]}` : null;
		this.markActed(slot);
		if (!this.turn.first) this.turn.first = slot;
		this.ctx = {slot, A, key};
		this.noteActionOf(key);
	}

	/** |-activate|X|confusion: X tries to act while confused (Showdown counts it as a move action even when it
	 * then hurts itself and no |move| line follows). Its slot's action reads 'cant' unless a move follows. */
	onConfusedTry(parts) {
		const p = parseIdent(parts[1]);
		if (!p) return;
		const key = this.keyOf(p);
		const slot = this.slotOf(p);
		const m = this.mon(key);
		m.moveActions++;
		m.actedThisTurn = true;
		this.noteActionOf(key);
		if (!this.turn || !slot || this.turn.acted?.[slot]) return;
		const A = this.action(slot);
		A.kind = 'cant';
		A.actor = key;
		A.move = '';
		A.confused = true;
		this.markActed(slot);
		if (!this.turn.first) this.turn.first = slot;
		this.ctx = {slot, A, key};
	}

	/** The current action did not reach its target: a tentative first rampage does not lock. */
	actionFailed() {
		if (!this.ctx) return;
		const m = this.mon(this.ctx.key);
		if (m.rampage && m.rampage.tentative) m.rampage = null;
	}

	onCant(parts) {
		const tags = tagsOf(parts, 4);
		// |cant|<holder>|ability: Dazzling / Queenly Majesty / Armor Tail|<move>|[of] <mover>: the subject is the
		// Pokémon whose ability blocked the move; the action is the mover's, which had already used the move
		// (Showdown sets its last move and choice lock before the ability stops it)
		const blocked = String(parts[2] || '').startsWith('ability: ') && typeof tags.of === 'string';
		const p = parseIdent(blocked ? tags.of : parts[1]);
		if (!p) return;
		const key = this.keyOf(p);
		const slot = this.slotOf(p);
		const m = this.mon(key);
		m.moveActions++;
		m.actedThisTurn = true;
		m.stall = null;
		if (blocked && parts[3]) {
			const mv = DEX.moves.get(parts[3]);
			const id = mv.exists ? mv.id : toID(parts[3]);
			m.lastMove = id;
			if (!m.choiceMove && this.ignoresItem(m) !== true) m.choiceMove = id;
		}
		if (!this.turn || !slot || this.turn.acted?.[slot]) return;
		const A = this.action(slot);
		A.kind = 'cant';
		A.actor = key;
		const mv = DEX.moves.get(parts[3] || '');
		A.move = parts[3] ? (mv.exists ? mv.id : toID(parts[3])) : '';
		this.markActed(slot);
		if (!this.turn.first) this.turn.first = slot;
		this.ctx = {slot, A, key};
		this.noteActionOf(key);
	}

	/** A Pokémon acted: effects started on it earlier this turn now know it still acted after them. */
	noteActionOf(key) {
		for (const o of this.mons.values()) if (o.key !== key && o.rampage) o.rampage.tentative = false;
		const m = this.mon(key);
		for (const k of ['encore', 'disable', 'taunt']) if (m[k] && m[k].pending) m[k].actedAfter = true;
	}

	onHP(parts, cmd) {
		const p = parseIdent(parts[1]);
		if (!p) return;
		const key = this.keyOf(p);
		const m = this.mon(key);
		const hp = parseHP(parts[2]);
		const tags = tagsOf(parts, 3);
		this.itemTag(parts, 3);
		if (!hp) return;
		const max = hp.max === null ? (m.hp ? m.hp.max : 100) : hp.max;
		const now = {now: hp.now, max};
		const before = m.hp ? m.hp.now / m.hp.max : 1;
		m.hp = now;
		if (cmd !== '-damage' || tags.from !== undefined || !this.ctx || !this.turn) return;
		const target = this.slotOf(p);
		if (!target) return;
		const pct = Math.max(0, Math.min(100, (before - now.now / now.max) * 100));
		const d = this.ctx.A.damage.find(x => x.target === target);
		if (d) d.pct = Math.min(100, d.pct + pct);
		else this.ctx.A.damage.push({target, pct});
	}

	/** A [from] item: tag names an item its holder (revealed.js holderIn) holds. */
	itemTag(parts, start) {
		const tags = tagsOf(parts, start);
		if (typeof tags.from !== 'string' || !tags.from.startsWith('item: ')) return;
		const who = holderIn(parts[0], {kind: 'item', name: tags.from.slice(6)}, !!tags.of);
		const key = this.keyOf(who === 'of' ? tags.of : parts[1]);
		if (key) this.revealItem(this.mon(key), toID(tags.from.slice(6)));
	}

	onItem(parts) {
		const key = this.keyOf(parts[1]);
		if (!key) return;
		const m = this.mon(key);
		const id = toID(parts[2]);
		const tags = tagsOf(parts, 3);
		const from = typeof tags.from === 'string' ? tags.from : '';
		const reveal = tags.identify || from === 'ability: Frisk' || !from;
		if (this.traded && this.traded.get(parts[1]) === id) return;
		if (reveal) m.items[m.epoch] = id;
		else this.changeItem(m, id);
		const victim = STEALS_ITEM.test(from) && typeof tags.of === 'string' ? this.keyOf(tags.of) : null;
		if (victim && victim !== key) this.loseItem(victim, id); // (only some of the ways to take an item write its |-enditem|)
	}

	onEndItem(parts) {
		const key = this.keyOf(parts[1]);
		if (!key) return;
		// (a resist berry's second line comes after it was eaten: Symbiosis may have given another item in between)
		if (parts.includes('[weaken]')) return;
		if (this.traded && tagsOf(parts, 3).from === undefined) {
			this.traded.set(parts[1], toID(parts[2]));
			this.changeItem(this.mon(key), toID(parts[2]));
		}
		const m = this.mon(key);
		m.items[m.epoch] = toID(parts[2]);
		this.changeItem(m, '');
	}

	onStart(parts) {
		const key = this.keyOf(parts[1]);
		if (!key) return;
		const m = this.mon(key);
		const what = String(parts[2] || '').replace(/^move: /, '');
		const tags = tagsOf(parts, 3);
		this.itemTag(parts, 3);
		const id = toID(what);
		if (id === 'encore') {
			// 3 turns, one more if its target does not act again this turn (Champions' Encore, queue.willMove)
			m.encore = {move: m.lastMove, elapsed: 0, dur: 4, actedAfter: false,
				pending: {acts: 3, not: 4}};
		} else if (id === 'disable') {
			// 5 turns, one fewer if its target still acts this turn or is the Pokémon moving now (Cursed Body)
			const moving = this.ctx && this.ctx.key === key;
			const mv = DEX.moves.get(parts[3] || '');
			m.disable = {move: parts[3] ? (mv.exists ? mv.id : toID(parts[3])) : '', elapsed: 0, dur: moving ? 4 : 5,
				actedAfter: false, pending: moving ? null : {acts: 4, not: 5}};
		} else if (id === 'taunt') {
			// 3 turns, one more if its target was on the field before this turn and does not act again this turn
			const old = m.activeTurns > 0;
			m.taunt = {elapsed: 0, dur: old ? 4 : 3, actedAfter: false,
				pending: {acts: 3, not: old ? 4 : 3}};
		} else if (id === 'confusion' && tags.fatigue) {
			m.rampage = null;
		}
	}

	onEnd(parts) {
		const key = this.keyOf(parts[1]);
		if (!key) return;
		const m = this.mon(key);
		const id = toID(String(parts[2] || '').replace(/^move: /, ''));
		this.itemTag(parts, 3);
		if (id === 'encore') m.encore = null;
		else if (id === 'disable') m.disable = null;
		else if (id === 'taunt') m.taunt = null;
	}

	onWeather(parts) {
		const name = parts[1];
		const tags = tagsOf(parts, 2);
		if (tags.upkeep) return;
		this.itemTag(parts, 2);
		const id = toID(name);
		if (!id || id === 'none') {
			this.weather = null;
			return;
		}
		const rock = WEATHER_ROCK[id] || null;
		this.weather = this.timer(5, this.setterOf(tags), rock, 8);
		this.weather.id = id;
	}

	onFieldStart(parts) {
		const id = toID(String(parts[1] || '').replace(/^move: /, ''));
		const tags = tagsOf(parts, 2);
		const setter = this.setterOf(tags);
		if (id === 'trickroom') {
			const base = this.persistent === 'trickroom' ? 7 : 5;
			this.persistent = null;
			this.trickRoom = this.timer(base, setter, null, base);
		} else if (id === 'magicroom') {
			this.magicRoom = true;
		} else if (id.endsWith('terrain')) {
			this.terrain = this.timer(5, setter, 'terrainextender', 8);
			this.terrain.id = id;
		}
	}

	onSide(parts, start) {
		const p = parseIdent(parts[1]);
		if (!p) return;
		const rel = this.rel(p.side);
		const id = toID(String(parts[2] || '').replace(/^move: /, ''));
		if (id === 'tailwind') {
			if (!start) {
				this.tailwind[rel] = null;
				return;
			}
			const base = this.persistent === 'tailwind' ? 6 : 4;
			this.persistent = null;
			this.tailwind[rel] = this.timer(base, this.setterOf(tagsOf(parts, 3)), null, base);
		} else if (SCREENS[id]) {
			if (!start) delete this.screens[rel][id];
			else this.screens[rel][id] = this.timer(5, this.setterOf(tagsOf(parts, 3)), 'lightclay', 8);
		}
	}

	// ---------------------------------------------------------------- snapshot

	snapshot() {
		const copy = T => (T ? {turn: T.turn, first: T.first, actions: {
			own: {a: copyA(T.actions.own.a), b: copyA(T.actions.own.b)},
			opp: {a: copyA(T.actions.opp.a), b: copyA(T.actions.opp.b)}}} : null);
		const shown = k => (k ? k.split('#')[0] : k); // a shadow record shows as the name the player sees
		const copyA = A => ({kind: A.kind, move: A.move, target: A.target, mega: A.mega, actor: shown(A.actor),
			damage: A.damage.map(d => ({target: d.target, pct: d.pct}))});
		const mons = {};
		for (const m of this.mons.values()) if (!m.key.includes('#')) mons[m.key] = this.monState(m);
		const tw = t => { const s = this.timerState(t); return {active: s.active, turnsLeft: s.turnsLeft}; };
		const screens = {};
		for (const rel of ['own', 'opp']) {
			screens[rel] = {};
			for (const id of Object.keys(SCREENS)) screens[rel][id] = this.timerState(this.screens[rel][id] || null);
		}
		const w = this.timerState(this.weather);
		const t = this.timerState(this.terrain);
		return {
			last: [copy(this.last[0]), copy(this.last[1])],
			mons,
			field: {
				weather: {id: this.weather ? this.weather.id : '', turnsLeft: w.turnsLeft, known: w.known},
				terrain: {id: this.terrain ? this.terrain.id : '', turnsLeft: t.turnsLeft, known: t.known},
				trickRoom: tw(this.trickRoom),
				tailwind: {own: tw(this.tailwind.own), opp: tw(this.tailwind.opp)},
				screens,
			},
		};
	}

	monState(m) {
		const left = e => {
			if (!e) return null;
			// Showdown fixes these lengths by whether the target still moves this turn (queue.willMove): at the end
			// of the turn that is whether it acted after the effect started; in a decision in the middle of the turn
			// (after U-turn, say) a target on the field since the turn began that has not acted yet still will
			const willAct = e.actedAfter || (!!this.turn && !m.actedThisTurn && m.activeTurns > 0);
			const dur = e.pending ? lengthOf(e.pending, willAct) : e.dur;
			return Math.max(0, dur - e.elapsed);
		};
		const item = this.itemNow(m);
		const locked = m.active && !!m.choiceMove;
		// Klutz makes a held choice item do nothing; while the ability is unknown the lock is known only if the
		// species cannot have Klutz
		const klutz = m.ability ? m.ability === 'klutz' : (mayHaveKlutz(m.key) ? null : false); // (Magic Room keeps a lock)
		const choiceKnown = !locked || (item !== null && (klutz !== null || !CHOICE_ITEMS.has(item)));
		const choice = locked && choiceKnown && CHOICE_ITEMS.has(item) && !klutz ? {move: m.choiceMove} : null;
		const locks = {
			choice, choiceKnown,
			encore: m.encore ? {move: m.encore.move, turnsLeft: left(m.encore)} : null,
			disable: m.disable ? {move: m.disable.move, turnsLeft: left(m.disable)} : null,
			taunt: m.taunt ? {turnsLeft: left(m.taunt)} : null,
			rampage: m.rampage ? {move: m.rampage.move, turnsLeft: m.rampage.uses >= 2 ? 1 : null} : null,
		};
		let lock = null;
		if (locks.encore) lock = {move: locks.encore.move, kind: 'encore', turnsLeft: locks.encore.turnsLeft};
		else if (locks.rampage) lock = {move: locks.rampage.move, kind: 'rampage', turnsLeft: locks.rampage.turnsLeft};
		else if (locks.choice) lock = {move: locks.choice.move, kind: 'choice', turnsLeft: null};
		else if (locks.disable) lock = {move: locks.disable.move, kind: 'disable', turnsLeft: locks.disable.turnsLeft};
		else if (locks.taunt) lock = {move: '', kind: 'taunt', turnsLeft: locks.taunt.turnsLeft};
		// between |turn| and |upkeep| (a mid-turn decision, e.g. after U-turn) Showdown's counter already holds this
		// turn's Protect: one more after a success, 0 after a failure
		const streak = m.stall === 'pending' ? Math.min(STALL_MAX, m.protectStreak + 1) : m.stall === 'failed' ? 0
			: m.protectStreak;
		return {protectStreak: streak, firstTurn: m.active && m.moveActions === 0, lastMove: m.lastMove,
			lock, locks, active: m.active};
	}
}

module.exports = {History, parseHP, parseIdent};
