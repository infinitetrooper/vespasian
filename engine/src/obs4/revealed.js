'use strict';
// The revealed-so-far record [check 4.13; decisions.md "Information each side sees", "Input ready for closed sheets"]:
// for every sheet entry of both sides, what the game has shown the viewer about it, read ONLY from the viewer's own
// view lines (engine/src/view.js). The species is always known (team preview shows it). The rest becomes revealed
// when the game shows it, and never earlier:
//   move     the turn it is used: a '|move|' line of that Pokémon naming a move on its sheet, used as its own move
//            (no [from], or [from] a lock, Sleep Talk or Instruct, which use the Pokémon's own moves). A move
//            called through another effect (Metronome, Dancer, Magic Bounce, Copycat, ...) reveals nothing. A
//            '|cant|' line naming the move it tried to use also reveals it.
//   item     when it activates or is consumed: '|-item|' (shown held, e.g. Air Balloon, Frisk, Trick), '|-enditem|'
//            (consumed or removed), '|-mega|' (the Mega Stone), an '-activate'/'-block' whose effect is 'item: X', or
//            any line with '[from] item: X' (the holder is the '[of]' Pokémon when there is one, else the subject).
//   ability  when it triggers: '|-ability|', an '-activate'/'-block'/'-start'/'-end' whose effect is 'ability: X',
//            any line with '[from] ability: X' (the holder is the '[of]' Pokémon when there is one, else the subject;
//            Trace: the subject holds Trace and the '[of]' Pokémon the traced ability), and a Mega Evolution (the
//            Mega form has a single ability, shown by its species).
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

function fresh() {
	return {item: false, ability: false, moves: new Set()};
}

/** '[from] item: Leftovers' -> {kind: 'item', name: 'Leftovers'}; also 'item: X' as a bare effect. */
function effectOf(s) {
	const m = /^(?:\[from\]\s*)?(item|ability|move):\s*(.+)$/.exec(String(s || '').trim());
	return m ? {kind: m[1], name: m[2].trim()} : null;
}

class Revealed {
	constructor(tracker) {
		this.t = tracker;
		this.rec = {p1: [], p2: []}; // by sheet index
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

	_revealMove(ident, moveName) {
		const x = this._entryOf(ident);
		if (!x) return;
		const id = toID(moveName);
		if (this._sheetMoves(x.side, x.k).includes(id)) x.e.moves.add(id);
	}

	_reveal(ident, kind) {
		const x = this._entryOf(ident);
		if (x) x.e[kind] = true;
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
		switch (cmd) {
		case 'move': {
			const src = tags.from !== undefined ? toID(String(tags.from).replace(/^move:\s*/, '')) : null;
			if (src === null || OWN_MOVE_SOURCES.has(src)) this._revealMove(subject, args[1]);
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
			if (eff && eff.kind === 'item') this._reveal(subject, 'item');
			else if (eff && eff.kind === 'ability') this._reveal(subject, 'ability');
			break;
		}
		default:
			break;
		}
		if (from && (from.kind === 'item' || from.kind === 'ability') && cmd !== '-ability') {
			const owner = tags.of !== undefined && tags.of !== '' ? tags.of : subject;
			if (parseIdent(owner)) this._reveal(owner, from.kind);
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

module.exports = {Revealed, effectOf};
