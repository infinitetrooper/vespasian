'use strict';
// The revealed-so-far record [check 4.13; decisions.md "Information each side sees", "Input ready for closed sheets"]:
// for every sheet entry of both sides, what the game has shown the viewer about it, read ONLY from the viewer's own
// view lines (engine/src/view.js). The species is always known (team preview shows it). The rest becomes revealed
// when the game shows it, and never earlier:
//   move     the turn it is used: a '|move|' line of that Pokémon naming a move on its sheet, used as its own move
//            (no [from], or [from] a lock, Sleep Talk or Instruct, which use the Pokémon's own moves; a Round that another
//            Round makes come next is its user's chosen move too). A move
//            called through another effect (Metronome, Dancer, Magic Bounce, Copycat, ...) reveals nothing. A
//            '|cant|' line naming the move it tried to use also reveals it.
//   item     when it activates or is consumed: '|-item|' (shown held, e.g. Air Balloon, Frisk, Trick), '|-enditem|'
//            (consumed or removed), '|-mega|' (the Mega Stone), an '-activate'/'-block' whose effect is 'item: X', or
//            any line with '[from] item: X' (the holder is the '[of]' Pokémon when there is one, else the subject). Not a
//            berry's effect inside Bug Bite, Pluck or Fling: it was another's (one's own is shown leaving, '|-enditem|').
//   ability  when it triggers: '|-ability|', an '-activate'/'-block'/'-start'/'-end' whose effect is 'ability: X',
//            any line with '[from] ability: X' (the holder is the '[of]' Pokémon when there is one, else the subject;
//            Trace: the subject holds Trace and the '[of]' Pokémon the traced ability), and a Mega Evolution (the
//            Mega form has a single ability, shown by its species).
// What is shown of an Illusion user under another's name counts for that name until the lines show it: at Illusion's end
// (|replace|), or when a Pokémon shown fainting comes in alive, that stay's reveals leave the name's record (under closed
// sheets they would show an item the player was never shown) and count for the Pokémon really there.
// Known: under closed sheets a move the disguised one uses that is not on the shown Pokémon's sheet is left out.
// Anything this file does not recognise reveals nothing (a missed reveal can only make the record lag; a wrong one
// could leak an unrevealed detail under closed sheets, check 4.14).
//
//   const r = new Revealed(tracker)   // the Tracker the observer feeds (engine/src/tracker.js); call r.line(line)
//   r.line(line)                       // AFTER the tracker has read the same line
//   r.entry(side, sheetIndex) -> {item: bool, ability: bool, moves: Set(moveid)}
//   r.forSheet(side, {closed}) -> [per sheet entry {species: true, item, ability, moves: {moveid: bool}}]
//     open: every sheet move is listed with its flag; closed: only the revealed moves are listed (an unrevealed
//     move id is not in the observation at all).

const {Dex} = require('pokemon-showdown');
const {parseIdent} = require('../tracker');

const DEX = Dex.mod('champions');
const toID = s => String(s || '').toLowerCase().replace(/[^a-z0-9]+/g, '');
const OWN_MOVE_SOURCES = new Set(['lockedmove', 'sleeptalk', 'instruct']);
const FEEDS = new Set(['bugbite', 'pluck', 'fling']);
// lines after which a move's effects are over (the empty one: Showdown writes it between a turn's parts)
const ACTION_ENDS = new Set(['', 'switch', 'cant', 'upkeep', 'turn']);

/**
 * Whose item or ability a '[from] item: X' / '[from] ability: X' line shows: 'of' (the '[of]' Pokémon: Rocky Helmet, Rough
 * Skin, Drizzle, Frisk, Hospitality), 'subject', or null (nobody's). In a '-heal' line '[of]' is the Pokémon that was
 * hit (Shell Bell) or that attacked (Water Absorb), but for Hospitality, which heals its ally; in a stolen item's lines
 * (Pickpocket, Magician) it is the victim.
 */
function holderIn(cmd, from, hasOf) {
	if (!hasOf) return 'subject';
	if (from.kind === 'ability' && /^(Pickpocket|Magician)$/.test(from.name)) return cmd === '-item' ? 'subject' : null;
	if (cmd === '-heal' && !(from.kind === 'ability' && from.name === 'Hospitality')) return 'subject';
	return 'of';
}

function fresh() {
	return {item: false, ability: false, moves: new Set()};
}

/** '[from] item: Leftovers' -> {kind: 'item', name: 'Leftovers'}; also 'item: X' as a bare effect. */
function effectOf(s) {
	const m = /^(?:\[from\]\s*)?(item|ability|move):\s*(.+)$/.exec(String(s || '').trim());
	return m ? {kind: m[1], name: m[2].trim()} : null;
}

class Revealed {
	constructor(tracker, {closed = false} = {}) {
		this.t = tracker;
		this.closed = closed;
		this.rec = {p1: [], p2: []}; // by sheet index
		this.stays = {}; // slot 'p2a' -> what was revealed in the stay there: {k, before, item, ability, moves}
		this.feeding = false; // inside a move that can feed another's berry to a Pokémon
		this.fell = {}; // 'p2:<name>' -> the stay that ended with that name shown fainting
	}

	entry(side, k) {
		const list = this.rec[side];
		while (list.length <= k) list.push(fresh());
		return list[k];
	}

	_index(side, mon) {
		if (!mon || !mon.sheet) return -1;
		return this.t.sides[side].sheet.indexOf(mon.sheet);
	}

	_entryOf(ident) {
		const id = parseIdent(ident);
		if (!id || !this.t.sides[id.side]) return null;
		const mon = this.t.sides[id.side].mons.get(id.name);
		const k = this._index(id.side, mon);
		if (k < 0) return null;
		return {side: id.side, k, mon, e: this.entry(id.side, k)};
	}

	_sheetMoves(side, k) {
		const set = this.t.sides[side].sheet[k];
		return set ? set.moves.map(toID) : [];
	}

	_stay(ident) {
		const id = parseIdent(ident);
		return id && id.position !== null ? this.stays[id.side + 'ab'[id.position]] || null : null;
	}

	/** Follows the stays on the field; called for every line, before what it reveals. */
	_follow(cmd, args) {
		const id = parseIdent(args[0]);
		if (!id || !this.t.sides[id.side]) return;
		const slot = id.position === null ? null : id.side + 'ab'[id.position];
		const key = `${id.side}:${id.name}`;
		if (cmd === '-heal') {
			if (slot === null) delete this.fell[key]; // Revival Blessing
			return;
		}
		if (slot === null) return;
		if (cmd === 'faint') {
			if (this.stays[slot]) this.fell[key] = this.stays[slot];
			delete this.stays[slot];
		} else if (cmd === 'swap') {
			const [a, b] = [id.side + 'a', id.side + 'b'];
			if (slot !== id.side + 'ab'[Number(args[1])]) [this.stays[a], this.stays[b]] = [this.stays[b], this.stays[a]];
		} else if (cmd === 'replace') {
			const st = this.stays[slot];
			if (st) this._undo(id.side, st, slot);
			const x = this._entryOf(args[0]);
			if (x && st) {
				if (st.item) x.e.item = true;
				if (st.ability) x.e.ability = true;
				for (const mv of st.moves) if (this._sheetMoves(x.side, x.k).includes(mv)) x.e.moves.add(mv);
			}
		} else if (cmd === 'switch' || cmd === 'drag') {
			if (this.fell[key]) this._undo(id.side, this.fell[key], slot);
			delete this.fell[key];
			const x = this._entryOf(args[0]);
			this.stays[slot] = x ? {k: x.k, before: {item: x.e.item, ability: x.e.ability, moves: new Set(x.e.moves)},
				item: false, ability: false, moves: new Set()} : null;
		}
	}

	/** Takes a stay's reveals out of its name's record (kept: what a second Pokémon of that name has revealed). */
	_undo(side, st, slot) {
		const e = this.entry(side, st.k);
		Object.assign(e, {item: st.before.item, ability: st.before.ability, moves: new Set(st.before.moves)});
		const o = this.stays[side + (slot.endsWith('a') ? 'b' : 'a')];
		if (!o || o === st || o.k !== st.k) return;
		e.item = e.item || o.item;
		e.ability = e.ability || o.ability;
		for (const mv of o.moves) if (this._sheetMoves(side, st.k).includes(mv)) e.moves.add(mv);
	}

	_revealMove(ident, moveName) {
		const x = this._entryOf(ident);
		if (!x) return;
		const id = toID(moveName);
		const st = this._stay(ident);
		if (st) st.moves.add(id);
		if (this._sheetMoves(x.side, x.k).includes(id)) x.e.moves.add(id);
	}

	_reveal(ident, kind, name = null) {
		const x = this._entryOf(ident);
		const st = this._stay(ident);
		if (st) st[kind] = true;
		// an item named that is not this Pokémon's (an Illusion user's own) does not show this Pokémon's item. Closed sheets:
		// the player sees that item on it, so it is shown (an unknown one would give the disguise away) until |replace|
		if (x && kind === 'item' && name && x.mon.item && toID(x.mon.item) !== toID(name)) {
			if (!this.closed) return;
			x.mon.item = DEX.items.get(name).name || name;
			x.mon.itemLine = true;
		}
		if (x) x.e[kind] = true;
	}

	/** An item's effect that names no item of its subject's: a berry another Pokémon held. */
	_fed(eff) {
		return this.feeding && !!DEX.items.get(eff.name).isBerry;
	}

	line(line) {
		if (!line || line[0] !== '|') return;
		const parts = line.split('|');
		const cmd = parts[1];
		const args = [];
		const tags = {};
		for (let i = 2; i < parts.length; i++) {
			const p = parts[i];
			const m = /^\[(from|of)\]\s*(.*)$/.exec(p);
			if (m) tags[m[1]] = m[2];
			else args.push(p);
		}
		const subject = args[0];
		const from = tags.from !== undefined ? effectOf(tags.from) : null;
		if (ACTION_ENDS.has(cmd)) this.feeding = false;
		this._follow(cmd, args);
		switch (cmd) {
		case 'move': {
			const src = tags.from !== undefined ? toID(String(tags.from).replace(/^move:\s*/, '')) : null;
			this.feeding = FEEDS.has(toID(args[1]));
			if (src === null || OWN_MOVE_SOURCES.has(src) || (src === 'round' && toID(args[1]) === 'round')) this._revealMove(subject, args[1]);
			return; // a move line's [from] is never an item or ability of the user's own
		}
		case 'cant':
			if (args[2]) this._revealMove(subject, args[2]);
			break;
		case '-item':
			this._reveal(subject, 'item');
			break;
		case '-enditem':
			this._reveal(subject, 'item');
			break;
		case '-mega':
			this._reveal(subject, 'item');
			this._reveal(subject, 'ability');
			break;
		case 'detailschange': {
			const sp = DEX.species.get(String(args[1] || '').split(',')[0]);
			if (sp.exists && sp.isMega) this._reveal(subject, 'ability');
			break;
		}
		case '-ability':
			if (from && from.kind === 'ability' && toID(from.name) === 'trace') {
				this._reveal(subject, 'ability'); // the subject holds Trace (and now shows the traced ability)
				if (tags.of) this._reveal(tags.of, 'ability');
				return;
			}
			if (from && from.kind === 'move') return; // an ability given by a move (Skill Swap, Role Play, ...)
			this._reveal(subject, 'ability');
			break;
		case '-activate': case '-block': case '-start': case '-end': {
			const eff = effectOf(args[1]);
			if (eff && eff.kind === 'item') { if (!this._fed(eff)) this._reveal(subject, 'item', eff.name); }
			else if (eff && eff.kind === 'ability') this._reveal(subject, 'ability');
			break;
		}
		default:
			break;
		}
		if (from && (from.kind === 'item' || from.kind === 'ability') && cmd !== '-ability' &&
			!(from.kind === 'item' && this._fed(from))) {
			const who = holderIn(cmd, from, tags.of !== undefined && tags.of !== '');
			const owner = who === 'of' ? tags.of : who && subject;
			if (owner && parseIdent(owner)) this._reveal(owner, from.kind, from.name);
		}
	}

	forSheet(side, {closed = false} = {}) {
		const sheet = this.t.sides[side].sheet;
		return sheet.map((set, k) => {
			const e = this.entry(side, k);
			const moves = {};
			for (const id of set.moves.map(toID)) {
				const rev = e.moves.has(id);
				if (rev || !closed) moves[id] = rev;
			}
			return {species: true, item: e.item, ability: e.ability, moves};
		});
	}
}

module.exports = {Revealed, effectOf, holderIn};
