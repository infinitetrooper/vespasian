'use strict';
// The opponent-seat observer ("shadow", docs/think-ahead-plan.md 4.4): what the look-ahead imagines the opponent sees.
// An Observer4 for the OTHER side, fed the viewer's own lines, with the viewer's exact-HP lines rewritten to the public
// percentage form by Showdown's own rule. It never sees a line the viewer was not shown.
//
//   const sh = new Shadow(viewer, {rules = 'open', hidden = false});   viewer 'p1' | 'p2': whose look-ahead this is
//       hidden: closed sheets by guesses (V2). Nobody is sent a sheet, so the observer starts with sheets of what team
//       preview shows, and sh.reader (a ProtocolState of that seat) follows what the lines have shown of the viewer's team
//   sh.update(viewLines)          the viewer's new view lines, in order (any batching gives the same state)
//   sh.snapshot() -> plain JSON;  Shadow.restore(snapshot) -> Shadow
//   sh.seat({preview, hpAt, team}) -> Observer4   an observer for the opponent's seat in one world, ready for
//                                 observe(request) with that world's request. The shadow itself is not changed.
//       preview: the world's team-preview request of that seat (the stats of its six, which a player sees there)
//       team: hidden only: that seat's own six in this world (Showdown sets, sheet order)
//       hpAt(i, shown) -> {now, max} | null: the world's exact HP behind the i-th HP line of the opponent's side
//                                 (shown: its public form); null or no function: the percentage as shown
//   publicLine(line, viewer) -> the line as the other side is shown it, or null for a line only the viewer is shown
//   publicHealth('154/172 par') -> '89/100 par'
//
// What a player at that seat knows and the viewer was not shown stays unknown here: its natures and Stat Points, its
// exact HP (percentages until seat() is given a world's), its PP (counted from the moves the lines show).
// Games with an Illusion user are not looked ahead (plan 4.3); nothing here undoes a disguise beyond what Observer4 does.

const {Dex} = require('pokemon-showdown/dist/sim/dex');
const {Teams} = require('pokemon-showdown/dist/sim/teams');
const {Observer4, encodeState, decodeState} = require('../obs4');
const {ProtocolState} = require('../bot/protocol_state');
const {EntryWatch} = require('../belief/announced');
const {DirectHits} = require('../direct_hits');

const DEX = Dex.mod('champions');
const OPP = {p1: 'p2', p2: 'p1'};
const HP_CMDS = {switch: 4, drag: 4, '-damage': 3, '-heal': 3, '-sethp': 3}; // the part of the line that holds the HP
const ABILITY_FIELD = 3; // (blank: an empty one is read as the species' first)
const NATURE_FIELD = 5; // Teams.pack: name|species|item|ability|moves|nature|...
const toID = s => String(s || '').toLowerCase().replace(/[^a-z0-9]+/g, '');

/** Showdown's public form of an exact condition (sim/pokemon.js getHealth, the Champions branch). */
function publicHealth(cond) {
	const m = /^(\d+)\/(\d+)(.*)$/.exec(cond);
	if (!m) return cond; // '0 fnt', the same for both players
	const hp = Number(m[1]), max = Number(m[2]);
	const pct = Math.floor(100 * hp / max) || 1;
	let shown = `${pct}/100`;
	if (pct === 20) shown += hp * 5 > max ? 'y' : 'r';
	else if (pct === 50) shown += hp * 2 > max ? 'g' : 'y';
	return shown + m[3];
}

function publicLine(line, viewer) {
	if (line.startsWith('|-hint|')) return null; // Showdown can send a hint to one side only
	if (line.startsWith(`|showteam|${viewer}|`)) {
		const head = `|showteam|${viewer}|`;
		return head + line.slice(head.length).split(']').map(set => {
			const f = set.split('|');
			if (f.length > NATURE_FIELD) f[NATURE_FIELD] = '';
			return f.join('|');
		}).join(']');
	}
	const parts = line.split('|');
	const at = HP_CMDS[parts[1]];
	if (!at || !parts[2] || !parts[2].startsWith(viewer) || !parts[at]) return line;
	parts[at] = publicHealth(parts[at]);
	return parts.join('|');
}

/** '54/100y par' -> {now: 54, max: 100}; '0 fnt' -> {now: 0, max: null} (history.js parseHP). */
function parseShown(s) {
	if (/^0( |$)/.test(s)) return {now: 0, max: null};
	const m = /^(\d+)\/(\d+)/.exec(s);
	return m ? {now: Number(m[1]), max: Number(m[2])} : null;
}

/** A ProtocolState as plain JSON and back (its two callbacks belong to whoever narrows with it and are left out). */
const READER = {ProtocolState, EntryWatch, DirectHits};
function readerState(reader) {
	return encodeState(Object.assign(Object.create(ProtocolState.prototype), reader, {onMoveAction: null, onLine: null,
		watch: reader.watch && Object.assign(Object.create(EntryWatch.prototype), reader.watch, {st: null})}), READER);
}
function readerFrom(data) {
	const reader = decodeState(data, READER);
	if (reader.watch) reader.watch.st = reader;
	return reader;
}

class Shadow {
	constructor(viewer, {rules = 'open', hidden = false} = {}) {
		if (!OPP[viewer]) throw new Error(`Shadow: unknown side ${viewer}`);
		this.viewer = viewer;
		this.side = OPP[viewer];
		this.rules = rules;
		this.ob = new Observer4(this.side, {rules});
		this.reader = hidden && rules === 'closed' ? new ProtocolState(this.side, {team: [], rules, hidden: true}) : null;
		this.hpCount = 0; // HP lines of that side so far
		this.hp = {}; // number of the HP line -> its public form (those a kept damage figure is made of)
		this.hpNow = {}; // history key -> the number of its last HP line
		this.uses = {}; // name -> {move id: PP used, as the lines show}
		this.busy = {}; // name -> it spends its next turn on the move it has begun
		this.ppSeen = {}; // name -> the same as at its last move request (a player sees PP only there)
	}

	update(lines) {
		if (!Array.isArray(lines) || lines.some(l => typeof l !== 'string')) throw new Error('Shadow.update: view lines (strings) only');
		for (const line of lines) {
			const l = line && publicLine(line, this.viewer);
			if (!l) continue;
			if (this.reader) this._read(l);
			this._line(l);
			if (this.reader && l.startsWith('|teampreview')) for (const sheet of this._previewSheets()) this._line(sheet);
		}
		return this;
	}

	// ---------------------------------------------------------------- closed sheets by guesses
	/** Before the observer reads a line: the reader, and what a line of that side itself says of its own sheet. */
	_read(line) {
		const own = this.reader.sides[this.side];
		const parts = line.split('|');
		if (parts[1] === 'teampreview') {
			own.sheet = own.preview.map(m => ({name: '', species: m.species.replace(/-\*$/, ''), item: '', ability: '', moves: [], nature: '',
				evs: {}, gender: m.gender, ivs: {}, level: m.level}));
		}
		const mine = String(parts[2] || '').startsWith(this.side);
		if (mine && (parts[1] === 'switch' || parts[1] === 'drag')) {
			const k = this.reader._sheetIndex(own, this._name(parts[2]), parts[3]);
			if (k !== null) own.sheet[k].name = this._name(parts[2]);
		}
		this.reader.line(line);
		const used = parts[1] === 'move' ? parts[3] : parts[1] === 'cant' && parts[4] && parts[4][0] !== '[' ? parts[4] : null;
		if (!mine || !used) return;
		const mon = this.ob.t.sides[this.side].mons.get(this._name(parts[2])); // (its record of shown moves needs them on the sheet)
		if (mon && mon.sheet && !mon.sheet.moves.map(toID).includes(toID(used))) mon.sheet.moves.push(toID(used));
	}

	/** Both sheets as team preview shows them, in the lines an open-sheet player is sent (as BotPlayer makes its own). */
	_previewSheets() {
		return ['p1', 'p2'].map(s => `|showteam|${s}|${Teams.pack(this.reader.sides[s].sheet).split(']')
			.map(set => set.split('|').map((x, i) => (i === ABILITY_FIELD ? ' ' : x)).join('|')).join(']')}`);
	}

	_line(line) {
		const h = this.ob.history;
		const parts = line.split('|');
		const cmd = parts[1];
		const mine = String(parts[2] || '').startsWith(this.side);
		const hpText = mine && HP_CMDS[cmd] ? parts[HP_CMDS[cmd]] : null;
		if (mine && cmd === 'move') this._usePP(parts);
		if (mine && (cmd === '-prepare' || cmd === '-mustrecharge')) this.busy[this._name(parts[2])] = true;
		if (mine && cmd === '-anim') delete this.busy[this._name(parts[2])]; // the charged move went off at once
		if (!hpText || !parseShown(hpText)) {
			this.ob.update([line]);
			if (cmd === 'turn') this._requestPP();
			return;
		}
		const i = this.hpCount++;
		this.hp[i] = hpText;
		const target = h.slotOf(parts[2]);
		const dmg = () => (h.ctx && h.turn && target ? h.ctx.A.damage.find(x => x.target === target) : null);
		const pos = 'ab'.indexOf(parts[2][2]); // (-1: a Pokémon off the field, named without its slot)
		const at = () => (pos >= 0 ? h.active[this.side][pos] : null);
		const from = this.hpNow[at()];
		const counted = cmd === '-damage' && h.ctx && h.turn && !parts.slice(4).some(p => p.startsWith('[from]'));
		this.ob.update([line]);
		const d = counted ? dmg() : null;
		if (d) (d.steps = d.steps || []).push([from === undefined ? null : from, i]);
		if (at()) this.hpNow[at()] = i;
	}

	// ---------------------------------------------------------------- PP, counted from the shown moves
	_name(ident) {
		return String(ident).replace(/^p[12][ab]?: ?/, '');
	}

	_addUse(name, moveId, n) {
		const u = this.uses[name] || (this.uses[name] = {});
		u[moveId] = (u[moveId] || 0) + n;
	}

	_usePP(parts) {
		if (parts.slice(4).some(p => p.startsWith('[from]'))) return; // a locked or called move costs none
		const id = toID(parts[3]);
		this._addUse(this._name(parts[2]), id, 1 + this._pressure(id, parts));
	}

	/** One more PP for every Pokémon with Pressure the move is aimed at (Champions' getMoveTargets, pressureTargets). */
	_pressure(id, parts) {
		const foes = this.ob.t.sides[this.viewer].active;
		const has = m => (m && !m.fainted && m.position !== null && toID(m.ability) === 'pressure' ? 1 : 0);
		if (!foes.some(has)) return 0;
		const mv = DEX.moves.get(id);
		if (['allAdjacent', 'allAdjacentFoes', 'all'].includes(mv.target) || mv.flags.mustpressure) return foes.reduce((n, m) => n + has(m), 0);
		const at = /^p[12]([ab]): /.exec(parts[4] || '');
		return at && parts[4].startsWith(this.viewer) ? has(foes['ab'.indexOf(at[1])]) : 0;
	}

	/** A new turn: the player on that side is shown the PP of its Pokémon on the field, but not of one locked into a move
	 * (a rampage, a charged move's second turn, a turn of recharging: its request lists that move alone, without PP). */
	_requestPP() {
		const h = this.ob.history;
		const busy = this.busy;
		this.busy = {};
		h.active[this.side].forEach((key, pos) => {
			const m = this.ob.t.sides[this.side].active[pos];
			if (!key || !m || m.fainted) return;
			if (h.mon(key).rampage || busy[m.name]) return;
			this.ppSeen[m.name] = {...(this.uses[m.name] || {})};
		});
	}

	// ---------------------------------------------------------------- the observer in a world
	seat({preview = null, hpAt = null, team = null} = {}) {
		const ob = Observer4.restore(this.ob.snapshot());
		if (team) {
			ob.t.sides[this.side].sheet.forEach((set, k) => {
				const {species, item, ability, moves} = team[k];
				Object.assign(set, {species, item, ability, moves: moves.slice()});
			});
		}
		if (preview) {
			if (!preview.teamPreview || preview.side.id !== this.side) throw new Error('Shadow.seat: preview must be that seat\'s team-preview request');
			ob.observe(preview); // as a player's observer does at team preview: the six's stats and full HP
		}
		for (const [name, uses] of Object.entries(this.ppSeen)) {
			const mon = ob.t.sides[this.side].mons.get(name);
			const pp = {};
			for (const id of ((mon && mon.sheet && mon.sheet.moves) || []).map(toID)) {
				const maxpp = maxPP(id);
				pp[id] = {pp: Math.max(0, maxpp - (uses[id] || 0)), maxpp};
			}
			ob.pp.set(`${this.side}: ${name}`, pp);
		}
		if (hpAt) this._exact(ob, hpAt);
		for (const T of [ob.history.turn, ...ob.history.last]) {
			if (T) for (const A of [T.actions.own.a, T.actions.own.b, T.actions.opp.a, T.actions.opp.b]) for (const d of A.damage) delete d.steps;
		}
		return ob;
	}

	/** The damage figures of that side's Pokémon again, from exact HP (history.js onHP's arithmetic). */
	_exact(ob, hpAt) {
		const hp = i => (i === null || this.hp[i] === undefined ? null : hpAt(i, this.hp[i]) || parseShown(this.hp[i]));
		for (const T of [ob.history.turn, ...ob.history.last]) {
			if (!T) continue;
			for (const A of [T.actions.own.a, T.actions.own.b, T.actions.opp.a, T.actions.opp.b]) {
				for (const d of A.damage) {
					if (!d.steps) continue;
					let sum = null;
					for (const [a, b] of d.steps) {
						const x = hp(a), y = hp(b);
						const before = x ? x.now / x.max : 1;
						const max = y.max === null ? (x ? x.max : 100) : y.max;
						const pct = Math.max(0, Math.min(100, (before - y.now / max) * 100));
						sum = sum === null ? pct : Math.min(100, sum + pct);
					}
					d.pct = sum;
				}
			}
		}
	}

	// ---------------------------------------------------------------- state
	/** Plain JSON. HP lines no kept figure needs any more are left out, so the size does not grow with the game. */
	snapshot() {
		const keep = new Set(Object.values(this.hpNow));
		const h = this.ob.history;
		for (const T of [h.turn, ...h.last]) {
			if (!T) continue;
			for (const A of [T.actions.own.a, T.actions.own.b, T.actions.opp.a, T.actions.opp.b]) {
				for (const d of A.damage) for (const s of d.steps || []) for (const i of s) if (i !== null) keep.add(i);
			}
		}
		for (const i of Object.keys(this.hp)) if (!keep.has(Number(i))) delete this.hp[i];
		return {viewer: this.viewer, rules: this.rules, ...(this.reader && {reader: readerState(this.reader)}), ob: this.ob.snapshot(), hpCount: this.hpCount, hp: {...this.hp},
			hpNow: {...this.hpNow}, uses: JSON.parse(JSON.stringify(this.uses)), busy: {...this.busy}, ppSeen: JSON.parse(JSON.stringify(this.ppSeen))};
	}

	static restore(s) {
		const sh = new Shadow(s.viewer, {rules: s.rules});
		sh.ob = Observer4.restore(s.ob);
		if (s.reader) sh.reader = readerFrom(s.reader);
		const own = JSON.parse(JSON.stringify({hpCount: s.hpCount, hp: s.hp, hpNow: s.hpNow, uses: s.uses, busy: s.busy, ppSeen: s.ppSeen}));
		return Object.assign(sh, own);
	}
}

const maxpps = new Map();
function maxPP(id) {
	if (!maxpps.has(id)) {
		const m = DEX.moves.get(id);
		maxpps.set(id, m.noPPBoosts ? m.pp : (m.pp / 5 + 1) * 4); // data/mods/champions/scripts.js calculatePP
	}
	return maxpps.get(id);
}

module.exports = {Shadow, publicLine, publicHealth, readerState, readerFrom};
