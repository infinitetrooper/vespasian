'use strict';
// The bot's one door from Showdown's messages to the model's inputs (Phase 8, Part A; checks 8.4a, 8.4c, 8.9b).
// Opus work: a difference here is silent (the model would play on inputs it was never trained on).
//
//   const {BotPlayer, NON_VIEW} = require('./pipeline');
//   const p = new BotPlayer({side = null, team (packed, the bot's own, sheet order), rules = 'open', calc, encoder,
//                            factPath, table, beliefs: {odds}});
//                          beliefs (docs/v2-plan.md 2.5; odds: belief/index.js loadSetOdds): with closed sheets, the
//                            opponent's hidden items, abilities and moves are filled in with the likeliest ones before
//                            the calculator reads them, and obs4.opp[k].belief holds the guesses with their chances
//                            {item, itemP, ability, abilityP, moves: [{id, p}]}; a detail obs4 itself shows is left out
//                            (item or ability null with chance 0, moves without the shown ones). No |showteam| line is
//                            read then, whoever's it is
//   p.feed(lines)            the battle room's lines in arrival order (room prefix removed). Non-view lines are ignored
//                            (NON_VIEW); the opponent's |showteam| line has its nature removed before anything reads
//                            it [B2]; a |player| line is kept.
//   p.setRules('closed')     the opponent denied open sheets: closed-sheet inputs from here on
//   p.decide(request, {refused = []}) -> {kind, legal, n, block (Buffer, null when n === 1), facts (the fact text, null
//                            when n === 1), obs4, opts4, tk, natureFiltered (true once an opponent sheet was seen and
//                            filtered, null before)}
//   p.stats -> {decisions, natureFiltered, notComputedFacts, narrowingErrors}
//   decisionRecord(d) -> the decision's line for the saved game's decisions.jsonl: {kind, n, legal (choice strings),
//                            block_sha256, facts_sha256, obs4_sha256, opts4_sha256} (the 8.4a comparison reads it)
//   NON_VIEW                 the line types that are not part of the player's view of the battle
//
// What it does at a decision, exactly as the match-mode worker does for a 'py' side (engine/src/worker.js
// advanceMatch): the legal list from the request minus the refused choices (engine/src/actions.js); one legal option:
// nothing else is computed (the worker answers it without the model). Otherwise: the facts of the player's view (the
// fact calculator on the input engine/src/bot/protocol_state.js rebuilt from the lines and requests, with the player's
// own in-game narrowing, engine/src/bot/protocol_narrowing.js), Observer4 over the view lines since the last model
// decision, options4 of the legal list, and the Rust encoder with names shown (names are hidden only in training).
//
// The bot never builds or reads a Battle object: nothing here requires the simulator's battle modules, the engine's
// Game, the Battle-reading state reader (engine/src/calc/state.js) or the Battle-hooking narrowing (calc/ingame.js).
// The fact path's own pieces it uses (factsText from engine/src/calc/index.js and Narrowing from
// engine/src/calc/narrow.js, both unchanged) are handed in by the caller as `factPath` (factPath() in
// engine/src/harness/bot_inputs.js and the bot client make it), because those modules load state.js for its SCHEMA
// constant; readState itself is never called on this path.

const {Teams} = require('pokemon-showdown/dist/sim/teams');
const {Dex} = require('pokemon-showdown/dist/sim/dex');
const {legalActions} = require('../actions');
const {Observer4, options4} = require('../obs4');
const {ProtocolState} = require('./protocol_state');
const {ProtocolNarrowing} = require('./protocol_narrowing');
const {Beliefs, believeInput} = require('../belief');

const NON_VIEW = ['|t:|', '|j|', '|J|', '|l|', '|L|', '|n|', '|N|', '|c|', '|c:|', '|chat|', '|raw|', '|html|', '|uhtml|',
	'|uhtmlchange|', '|inactive|', '|inactiveoff|', '|error|', '|request|', '|title|', '|init|', '|deinit|', '|notify|',
	'|tempnotify|', '|tempnotifyoff|', '|sentchoice|', '|timestamp|', '|:|', '|badge|', '|bigerror|', '|askreg|',
	'|hidelines|', '|unlink|', '|noinit|', '|expire|', '|users|', '|usercount|', '|pm|'];
const NON_VIEW_CMDS = new Set(NON_VIEW.map(p => p.split('|')[1]));
const NATURE_FIELD = 5; // Teams.pack: name|species|item|ability|moves|nature|evs|gender|ivs|...
const OPP = {p1: 'p2', p2: 'p1'};
const SLOTS = 4; // moves of a Pokémon

/** The opponent's open sheet with every nature removed (engine/src/view.js filterOpponentNature, same rule). */
function filterOpponentNature(line, side) {
	const prefix = `|showteam|${OPP[side]}|`;
	if (!line.startsWith(prefix)) return line;
	const sets = line.slice(prefix.length).split(']').map(set => {
		const fields = set.split('|');
		if (fields.length > NATURE_FIELD) fields[NATURE_FIELD] = '';
		return fields.join('|');
	});
	return prefix + sets.join(']');
}

/** The view line a room line gives (null for a non-view line). */
function viewLine(line) {
	if (typeof line !== 'string' || !line.startsWith('|')) return line === '' ? null : null;
	const cmd = line.split('|')[1];
	if (NON_VIEW_CMDS.has(cmd)) return null;
	return line;
}

class BotPlayer {
	constructor({side = null, team, rules = 'open', calc = null, encoder = null, factPath = null, table = null,
		beliefs = null} = {}) {
		if (!team) throw new Error('BotPlayer: the bot\'s own packed team is required');
		if (!['open', 'closed'].includes(rules)) throw new Error(`BotPlayer: rules must be 'open' or 'closed', not ${rules}`);
		if (calc && !factPath) throw new Error('BotPlayer: a calculator needs its factPath (factsText and Narrowing)');
		this.team = team;
		this.rules = rules;
		this.calc = calc;
		this.encoder = encoder;
		this.factPath = factPath;
		this.table = table;
		if (beliefs && !beliefs.odds) throw new Error('BotPlayer: beliefs need the set odds ({odds})');
		this.setOdds = beliefs ? beliefs.odds : null;
		this.beliefs = null;
		this.side = side;
		this.pending = []; // view lines before the side is known
		this.viewNew = []; // view lines since the last model decision (Observer4 reads them then)
		this.sheetSeen = false;
		this.filtered = false;
		this.plant = null; // test only: a function changing the calculator input (negative control)
		this.revealed = new Map(); // closed sheets: the opponent's sheet index -> the moves it has been seen to use
		this.sheetsMade = false;
		this._stats = {decisions: 0, natureFiltered: 0, notComputedFacts: 0, narrowingErrors: 0};
		if (side) this._init(side);
	}

	_init(side) {
		if (!['p1', 'p2'].includes(side)) throw new Error(`BotPlayer: unknown side ${side}`);
		this.side = side;
		this.obs = new Observer4(side, {rules: this.rules});
		const believed = !!this.setOdds && this.rules === 'closed';
		this.state = new ProtocolState(side, {team: this.team, rules: this.rules, hidden: believed});
		this.beliefs = believed ? new Beliefs({odds: this.setOdds, state: this.state}) : null;
		this.sheetsMade = false;
		this.narrowing = this.calc ? new ProtocolNarrowing({viewer: side, calc: this.calc, factPath: this.factPath,
			table: this.table, state: this.state, beliefs: this.beliefs}) : null;
		const queued = this.pending;
		this.pending = [];
		for (const l of queued) this._view(l);
	}

	setRules(rules) {
		if (!['open', 'closed'].includes(rules)) throw new Error(`BotPlayer: rules must be 'open' or 'closed', not ${rules}`);
		if (rules === this.rules) return;
		if (this._stats.decisions > 0) throw new Error('BotPlayer.setRules: the rules are set before the first decision');
		this.rules = rules;
		if (this.side) {
			const lines = this.allLines || [];
			this.allLines = [];
			this.viewNew = [];
			this._init(this.side);
			for (const l of lines) this._view(l);
		}
	}

	feed(lines) {
		for (const raw of lines) {
			const l = viewLine(raw);
			if (l === null) continue;
			if (!this.side) {
				this.pending.push(l);
				continue;
			}
			this._view(l);
		}
	}

	_view(line) {
		let l = line;
		if (this.beliefs && l.startsWith('|showteam|')) return;
		if (l.startsWith(`|showteam|${OPP[this.side]}|`)) {
			l = filterOpponentNature(l, this.side);
			this.sheetSeen = true;
			if (!this.filtered) {
				this.filtered = true;
				this._stats.natureFiltered++;
			}
		}
		(this.allLines = this.allLines || []).push(l);
		this.viewNew.push(l);
		this.state.line(l);
		// every line: an ability or item can be shown by a tag naming the opponent's Pokémon only in its '[of]' part
		// ('|-fieldstart|move: Grassy Terrain|[from] ability: Grassy Surge|[of] p2a: Rillaboom')
		if (this.rules === 'closed' && !this.beliefs) this._reveal(l);
	}

	/** Closed sheets: an opponent's move line adds that move to what is known of its sheet entry. */
	_reveal(line) {
		const parts = line.split('|');
		const cmd = parts[1];
		const toId = x => String(x || '').toLowerCase().replace(/[^a-z0-9]+/g, '');
		const opp = OPP[this.side];
		const kOf = ident => (String(ident || '').startsWith(opp) ? this.state._k(ident) : null);
		const entry = k => {
			if (!this.revealed.has(k)) this.revealed.set(k, {moves: [], item: null, ability: null, itemGone: false});
			return this.revealed.get(k);
		};
		// an item or ability named in a tag: the Pokémon it belongs to is the line's own, or the [of] one
		for (const tag of parts.slice(3)) {
			const m = /^\[from\]\s*(item|ability):\s*(.+)$/.exec(tag);
			if (!m) continue;
			const ofTag = parts.slice(3).find(x => x.startsWith('[of]'));
			const owner = m[1] === 'ability' && ofTag ? ofTag.slice(4).trim() : parts[2];
			const k = kOf(owner);
			if (k === null) continue;
			const e = entry(k);
			if (m[1] === 'item' && e.item === null) e.item = toId(m[2]);
			if (m[1] === 'ability' && e.ability === null) e.ability = toId(m[2]);
		}
		const k = kOf(parts[2]);
		if (k === null) return;
		const e = entry(k);
		if (cmd === 'move' && !parts.slice(4).some(x => x.startsWith('[from]'))) {
			const id = toId(parts[3]);
			if (id && !e.moves.includes(id) && e.moves.length < 4) e.moves.push(id);
		} else if (cmd === '-item' || cmd === '-enditem') {
			if (e.item === null) e.item = toId(parts[3]);
			e.itemGone = true; // the observer's tracker follows this line itself
		} else if (cmd === '-mega' && e.item === null) {
			e.item = toId(parts[4]);
		} else if (cmd === '-ability' && e.ability === null && !parts.slice(4).some(x => x.startsWith('[from]'))) {
			e.ability = toId(parts[3]);
		}
	}

	/**
	 * Closed sheets (no |showteam| line comes): the observer is given the bot's own sheet and, for the opponent, a
	 * sheet of what team preview showed (species, level, gender), its moves filled in as they are seen.
	 */
	_closedSheets() {
		if (this.rules !== 'closed') return;
		const seen = (this.allLines || []).some(l => l.startsWith('|showteam|'));
		if (!this.sheetsMade && !seen) {
			const at = this.viewNew.findIndex(l => l.startsWith('|teampreview'));
			if (at >= 0) {
				const opp = this.state.sides[OPP[this.side]].preview.map(pv => ({name: '', species: pv.species, item: '',
					ability: '', moves: [], nature: '', evs: {}, gender: pv.gender, ivs: {}, level: pv.level}));
				// an empty packed ability means the species' first ability to Teams.unpack (the observer's tracker would
				// then hold a guess as if it were shown); a blank one unpacks to '' (unknown until a line shows it)
				const packedOpp = Teams.pack(opp).split(']').map(set => {
					const f = set.split('|');
					f[3] = ' ';
					return f.join('|');
				}).join(']');
				const lines = {[this.side]: `|showteam|${this.side}|${this.team}`, [OPP[this.side]]: `|showteam|${OPP[this.side]}|${packedOpp}`};
				this.viewNew.splice(at + 1, 0, lines.p1, lines.p2);
				this.sheetsMade = true;
			}
		}
		if (this.sheetsMade) {
			const sheet = this.obs.t.sides[OPP[this.side]].sheet || [];
			for (const [k, e] of this.revealed) {
				if (!sheet[k]) continue;
				sheet[k].moves = e.moves.slice();
				if (e.item !== null) sheet[k].item = e.item;
				if (e.ability !== null) sheet[k].ability = e.ability;
				// the observer's tracker took the item and ability from the sheet when it first saw the Pokémon
				const DEX = Dex.mod('champions');
				for (const tm of this.obs.t.sides[OPP[this.side]].mons.values()) {
					if (tm.sheet !== sheet[k]) continue;
					if (e.item !== null && !e.itemGone && tm.item === '') tm.item = DEX.items.get(e.item).name;
					if (e.ability !== null && tm.ability === '') tm.ability = DEX.abilities.get(e.ability).name;
				}
			}
		}
	}

	/**
	 * Closed sheets with beliefs: the observer's sheet of the opponent is what the reader of the lines (this.state) has been
	 * shown, so the two agree. Called before the observer reads new lines and after.
	 */
	_shownSheets(read) {
		const opp = OPP[this.side];
		if (!this.sheetsMade) {
			const at = this.viewNew.findIndex(l => l.startsWith('|teampreview'));
			if (at < 0) return;
			const sets = this.state.sides[opp].sheet.map(s => ({name: '', species: s.species, item: '', ability: '', moves: [], nature: '',
				evs: {}, gender: s.gender, ivs: {}, level: s.level}));
			// (a blank ability: an empty one is read as the species' first)
			const packed = Teams.pack(sets).split(']').map(set => set.split('|').map((x, i) => (i === 3 ? ' ' : x)).join('|')).join(']');
			const lines = {[this.side]: `|showteam|${this.side}|${this.team}`, [opp]: `|showteam|${opp}|${packed}`};
			this.viewNew.splice(at + 1, 0, lines.p1, lines.p2);
			this.sheetsMade = true;
			if (!read) return;
		}
		const DEX = Dex.mod('champions');
		const side = this.obs.t.sides[opp];
		side.sheet.forEach((set, k) => {
			const is = this.state.shown(k);
			set.species = this.state.sides[opp].sheet[k].species;
			set.moves = is.moves;
			set.item = is.item || '';
			set.ability = is.ability || '';
			if (!read) return;
			const now = this.state.now(k);
			for (const tm of side.mons.values()) {
				if (tm.sheet !== set) continue;
				if (now.item && !tm.item) tm.item = DEX.items.get(now.item).name;
				if (now.ability && !tm.ability) tm.ability = DEX.abilities.get(now.ability).name;
			}
		});
	}

	/**
	 * obs4's `belief` of each opposing Pokémon: only what obs4 does not show itself, and guessed moves only for the slots
	 * its shown moves leave free. (The shown ones are at most 4: ProtocolState counts no fifth, and _shownSheets gives obs4
	 * no other.)
	 */
	_beliefsInto(obs) {
		for (const m of obs.opp) {
			const b = this.beliefs.forObserver(m.sheet);
			// a swap between two opponents names no abilities, and the observer keeps both; this.state knows what is known
			if (m.ability !== null) m.ability = this.state.now(m.sheet).ability;
			const has = new Set(m.moves.map(x => x.id));
			m.belief = {item: m.item === null ? b.item : null, itemP: m.item === null ? b.itemP : 0,
				ability: m.ability === null ? b.ability : null, abilityP: m.ability === null ? b.abilityP : 0,
				moves: b.moves.filter(x => !has.has(x.id)).slice(0, Math.max(0, SLOTS - has.size))};
		}
	}

	get stats() {
		const s = {...this._stats};
		if (this.narrowing) s.narrowingErrors = this.narrowing.errors;
		return s;
	}

	decide(request, {refused = []} = {}) {
		if (!request || !request.side) throw new Error('BotPlayer.decide: a request with its side is required');
		if (!this.side) this._init(request.side.id);
		else if (request.side.id !== this.side) throw new Error(`BotPlayer.decide: a request for ${request.side.id}, not ${this.side}`);
		const legal = legalActions(request, {exclude: refused});
		const n = legal.actions.length;
		this._stats.decisions++;
		const base = {kind: legal.kind, legal: legal.actions.map(a => a.choice), n, natureFiltered: this.filtered ? true : null};
		if (this.narrowing) this.narrowing.flush(); // a request comes after the action that asked for it has ended
		this.state.request(request);
		this.lastInput = null;
		if (n <= 1) return {...base, block: null, facts: null, obs4: null, opts4: null, tk: null, notComputed: 0, unmarkedFacts: 0};
		let facts = null;
		let notComputed = null;
		if (this.calc) {
			let input = this.state.input();
			if (this.beliefs) input = believeInput(input, this.side, this.beliefs.now());
			if (this.plant) input = this.plant(input);
			this.lastInput = input;
			const out = this.factPath.factsText(this.calc, input, {narrowing: this.narrowing.narrowing, table: this.table});
			facts = out.text;
			notComputed = out.notComputed;
			this._stats.notComputedFacts += out.notComputed;
		}
		if (this.beliefs) this._shownSheets(false);
		else this._closedSheets();
		this.obs.update(this.viewNew);
		this.viewNew = [];
		if (this.beliefs) this._shownSheets(true);
		else if (this.sheetsMade) this._closedSheets();
		const obsObj = this.obs.observe(request, {facts: null});
		if (this.beliefs) this._beliefsInto(obsObj);
		const obs4 = JSON.stringify(obsObj);
		const opts4 = JSON.stringify(options4(legal));
		const block = this.encoder ? this.encoder.encodeText(obs4, opts4, facts, false) : null;
		return {...base, block, facts, obs4: obsObj, opts4: JSON.parse(opts4), tk: tokenKeys(obsObj), notComputed,
			unmarkedFacts: facts === null ? null : unmarkedFacts(facts)};
	}

	/**
	 * The choice the bot sent for `request` (the client calls it after sending): which of its Pokémon each switch
	 * brings in (an Illusion user is shown as another Pokémon; the next request would also put it right) and its
	 * queued moves this turn (its own Counter is ready from the turn's start, which no line shows; the in-game narrowing reads them when its own Pokémon cannot move and the move is not
	 * shown; the training path reads Showdown's queue).
	 */
	chose(choice, request) {
		if (!request || !request.side || typeof choice !== 'string' || !this.state) return;
		const party = request.side.pokemon || [];
		const team = /^team\s+(\d+)/.exec(choice.trim());
		if (request.teamPreview && team) {
			// the first ones of the order lead (an Illusion user leading is shown as another)
			const order = team[1].split('').map(Number);
			for (let pos = 0; pos < 2 && pos < order.length; pos++) {
				const p = party[order[pos] - 1];
				if (p) this.state.expectSwitch(this.side + 'abcdef'[pos], p.ident, p.details);
			}
			return;
		}
		const parts = choice.split(',').map(x => x.trim());
		const slots = request.active ? request.active.length : request.forceSwitch ? request.forceSwitch.length : 0;
		for (let pos = 0; pos < slots; pos++) {
			const c = parts[pos] || '';
			const slot = this.side + 'abcdef'[pos];
			let m = /^switch\s+(\d+)/.exec(c);
			if (m && party[Number(m[1]) - 1]) {
				const p = party[Number(m[1]) - 1];
				this.state.expectSwitch(slot, p.ident, p.details);
				continue;
			}
			m = /^move\s+(\d+)/.exec(c);
			const act = request.active && request.active[pos];
			if (m && act && act.moves && act.moves[Number(m[1]) - 1]) {
				const move = act.moves[Number(m[1]) - 1].id;
				const at = /^move\s+\d+\s+([+-]?)([12])\b/.exec(c); // 1, 2: an opponent; -1, -2: the own side
				this.state.chose(slot, move, at ? (at[1] === '-' ? this.side : OPP[this.side]) + 'ab'[Number(at[2]) - 1] : null);
				if (this.narrowing) this.narrowing.chose(slot, move);
			}
		}
	}
}

/** The 12 token keys of an Observer4 observation (engine/src/worker.js tokenKeys). */
function tokenKeys(obs) {
	const out = [];
	for (const side of ['own', 'opp']) {
		const mons = obs[side] || [];
		for (let i = 0; i < 6; i++) out.push(i < mons.length ? `${side}:${mons[i].key}` : '');
	}
	return out;
}

/**
 * Facts neither computed nor marked 'not computed' [C12] in a decision's facts text (the calculator's wire form,
 * engine/src/calc/wire.js: {fields, groups: {group: [row, ...] | null}}): a row whose 'notComputed' marker is not set
 * and whose 'kind' is null. Every computed fact has a kind; 8.2c expects 0.
 */
function unmarkedFacts(text) {
	const w = JSON.parse(text);
	const nc = w.fields.indexOf('notComputed'), kind = w.fields.indexOf('kind');
	if (nc < 0 || kind < 0) throw new Error('unmarkedFacts: the facts text has no notComputed or kind field');
	let n = 0;
	for (const rows of Object.values(w.groups || {})) {
		for (const row of rows || []) if (!row[nc] && (row[kind] === null || row[kind] === undefined)) n++;
	}
	return n;
}

function decisionRecord(d) {
	const crypto = require('node:crypto');
	const sha = x => (x === null || x === undefined ? null : crypto.createHash('sha256').update(x).digest('hex'));
	return {kind: d.kind, n: d.n, legal: d.legal, block_sha256: sha(d.block), facts_sha256: sha(d.facts),
		obs4_sha256: d.obs4 ? sha(JSON.stringify(d.obs4)) : null, opts4_sha256: d.opts4 ? sha(JSON.stringify(d.opts4)) : null};
}

module.exports = {BotPlayer, NON_VIEW, filterOpponentNature, viewLine, decisionRecord, tokenKeys, unmarkedFacts};
