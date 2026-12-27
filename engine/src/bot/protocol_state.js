'use strict';
// The fact calculator's input rebuilt from what a player is shown (Phase 8, Part A; checks 8.4a, 8.4c). The bot on a
// Showdown server has no Battle object: it gets the battle room's lines and its own requests. This module reads them
// and gives the calculator's input (engine/src/calc/state.js SCHEMA) as the training path's state reader would give
// it for the same player at the same moment (readState(battle, side)), field by field, and the same input at the
// start of every move action (what the in-game narrowing, engine/src/calc/ingame.js, reads there).
//
//   const st = new ProtocolState(side, {team (the bot's own packed team or sets, sheet order), rules});
//   st.line(line)                 one view line (non-view lines and the opponent's nature already removed)
//   st.request(request)           the bot's own request at a decision (own Pokémon: HP, item, ability, moves, stats)
//   st.input() -> input           the calculator's input now
//   st.onMoveAction = fn(ev)      called at the start of each move action, before its first line is read:
//                                 ev = {slot: 'p1a', side, k, input: <the input then>, turn, line (its first line)}
//   st.onLine = fn(line, parts)   called for each line before it is read (after an action it starts has begun)
//   {hidden: true} with closed rules (docs/v2-plan.md 1.6, the believed sets): what the lines have not shown of an
//                                 opponent's Pokémon is null in its entry, not '' ("Hidden details" below)
//   st.shown(k) -> {species, item, ability, moves, ruledOut}   what the lines have shown of the opponent's entry k
//   st.shownVersion               goes up when any of that changes
//   st.chose(slot, moveId, targetSlot)   the move the bot chose for its own Pokémon there this turn
//   st.willAct(slot)              the Pokémon there still has its move action of this turn to run
//   st.trace                      what the reader could not follow (unknown lines are ignored, never guessed)
//
// Rules (each mirrors Showdown's own bookkeeping, pinned commit; checked against the state reader by the Phase 8
// harness engine/src/harness/bot_inputs.js at every decision and every move action of engine games):
// - Sheets: the own team as uploaded; the opponent's from its |showteam| line (open sheets; nature removed before
//   anything reads it [B2]). Closed sheets: the opponent's entries carry the species, gender and level shown at
//   team preview and only what the view has revealed since.
// - A Pokémon is "seen" (read from its tracked state) once it has been on the field; the own side's are all read
//   at team preview and the brought four afterwards (the request lists them).
// - Every per-Pokémon counter the state reader reads (activeTurns, activeMoveActions, timesAttacked, attackedBy,
//   newlySwitched, hurtThisTurn, statsRaised/LoweredThisTurn, moveLastTurnResult, Protean, Supreme Overlord's
//   fallen count) follows Showdown's rule for when it is set and cleared (switch-in, switch-out, faint, the turn's
//   end), from the lines that show those events.
// - Volatiles: started and ended by the lines that show them; the ones Showdown keeps silently (Protect's stall
//   counter, a choice lock, a two-turn move's charge, a flinch, Unburden) from the lines that cause them; the ones
//   that end silently when their duration runs out are counted down at the end of each turn, as Showdown does.
// - Illusion: read as shown. At its end (|replace|) the shown state moves to the Pokémon really there. Two opposing
//   Pokémon under one name: the first keeps a record of its own (sd.shadow: {pos, m}) beside the newcomer's; when one
//   faints or leaves, the one still standing is the Pokémon of that name (state.js, decision 2026-12-22), and one that
//   fainted so is kept (sd.fallenAs: {k, m, pos}) until the lines show which of the two it was. One that faints after an
//   attack's hit was the real one (direct_hits.js): the one still standing is then the Illusion user.
// - Hidden details ({hidden: true}): the opponent's entries begin as team preview shows them. An item, ability or move
//   counts as shown when a line names it (the observer's rule, obs4/revealed.js). Then: item null while the Pokémon
//   still holds the item it came with and no line has named it; sheetItem null until that item is named, also after it was
//   swapped away unnamed; ability, baseAbility and sheetAbility the same; moves the ones it has used. What depends on
//   a hidden detail goes along in the entry's `hidden` record, for belief/index.js believeInput: {lostItem: it lost
//   its item in this stay (Unburden), metronome: the count it has if it holds a Metronome}. What is shown under an
//   Illusion moves to the Pokémon really there when it ends. A field effect of unknown length lasts until its line.
// - Own stats: the request always gives the Pokémon's own ones. Those Transform, Power Split, Guard Split, Speed Swap or
//   Power Trick changed are kept here from the lines instead, null when an opponent's hidden ones went into them
//   (state.js statSources), until the Pokémon leaves, faints or changes form.
// - Moves inside a move action (Copycat's called move, a bounced or snatched one, Dancer, Instruct) are read as actions of
//   their own: their targets, their hits and their user's result (Showdown's useMove and runMove).
// - willMove: the Pokémon on the field that chose a move this turn and have not acted yet (switches run first, so
//   it is known once the move part of the turn has begun; the state reader's queueKnown rule for the opponent).

const {Dex} = require('pokemon-showdown/dist/sim/dex');
const {Teams} = require('pokemon-showdown/dist/sim/teams');
const {DirectHits} = require('../direct_hits');
const {effectOf, holderIn} = require('../obs4/revealed');
const {EntryWatch} = require('../belief/announced');

const DEX = Dex.mod('champions');
const SIDES = ['p1', 'p2'];
const BROUGHT = 4; // VGC: four of the six are brought
const SLOTS = 'abcdef';
const BOOSTS = ['atk', 'def', 'spa', 'spd', 'spe', 'accuracy', 'evasion'];
const STATS5 = ['atk', 'def', 'spa', 'spd', 'spe'];
const STATS6 = ['hp', ...STATS5];
const toID = s => String(s || '').toLowerCase().replace(/[^a-z0-9]+/g, '');
const other = s => (s === 'p1' ? 'p2' : 'p1');

const PROTECT_SIDE = new Set(['quickguard', 'wideguard', 'craftyshield', 'matblock']);
const RESTORE_STATUS = new Set(['slp', 'frz']);
// the blocks that stop a move without making it fail (Showdown's NOT_FAIL: the move's result is null)
const PROTECTS = new Set(['protect', 'detect', 'kingsshield', 'spikyshield', 'banefulbunker', 'silktrap', 'burningbulwark',
	'obstruct', 'maxguard', 'wideguard', 'quickguard', 'matblock', 'craftyshield']);
// the moves that add Showdown's 'stall' counter when they work (stallingMove)
const STALLING = new Set(['protect', 'detect', 'kingsshield', 'spikyshield', 'banefulbunker', 'silktrap', 'burningbulwark',
	'obstruct', 'maxguard', 'endure']);
// lines that show a move did something to a target (a status move's or a heal's 'attacked by' record needs one)
const EFFECT_LINES = new Set(['-heal', '-status', '-boost', '-unboost', '-start', '-singleturn', '-item', '-enditem',
	'-activate', '-setboost', '-clearboost', '-clearpositiveboost', '-clearnegativeboost', '-transform', '-swapboost',
	'-curestatus', '-sethp', '-copyboost', '-invertboost', '-singlemove', '-formechange', 'drag', '-ability', '-endability']);
// a target's block shown as '-activate' that makes the move fail on it (terrains, Safeguard, the veils)
const FAIL_ACTIVATE = new Set(['psychicterrain', 'electricterrain', 'mistyterrain', 'safeguard', 'sweetveil', 'flowerveil',
	'aromaveil', 'pastelveil', 'telepathy']);
const ABSORB_BOOST = new Set(['lightningrod', 'stormdrain', 'motordrive', 'sapsipper', 'wellbakedbody', 'windrider']);
// a Showdown fullname in '[from]' that gives the ability a '-ability' line names
const GIVES_ABILITY = /^(move: (Skill Swap|Role Play|Entrainment|Simple Beam|Worry Seed|Doodle)|ability: (Trace|Mummy|Lingering Aroma|Wandering Spirit|Receiver|Power of Alchemy))$/;
// the side conditions Court Change moves to the other side (moves.js courtchange); Wide Guard and Quick Guard stay
const COURT_CHANGE = ['mist', 'lightscreen', 'reflect', 'spikes', 'safeguard', 'tailwind', 'toxicspikes', 'stealthrock', 'waterpledge',
	'firepledge', 'grasspledge', 'stickyweb', 'auroraveil'];
// the volatiles that go with copied stat changes (Transform, Psych Up, Costar): taken from the one copied, silently when it has none
const COPIED = ['dragoncheer', 'focusenergy'];
// the item of a Pokémon that these give or take is named by the line that shows it changing hands
const TAKES_ITEM = /^(move: (Thief|Covet)|ability: (Magician|Pickpocket))$/;
// moves with these in '[from]' are the Pokémon's own (obs4/revealed.js)
const OWN_MOVE_SOURCES = new Set(['lockedmove', 'sleeptalk', 'instruct']);
const FEEDS = new Set(['bugbite', 'pluck', 'fling']);
const NOT_A_SHEET_MOVE = new Set(['struggle', 'recharge']);
const PREVIEW_HIDES = /-\*$/; // team preview shows some forms as 'Gourgeist-*'
const SHOWN_AS_BASE = new Set(['Greninja-Bond', 'Rockruff-Dusk']); // (Pokemon.getUpdatedDetails)
const CHOICE = new Set(['choiceband', 'choicescarf', 'choicespecs']);
// move targets that do not go through the per-target hit loop (no 'attacked by' record)
const NO_HIT_LOOP = new Set(['self', 'allySide', 'foeSide', 'all', 'allyTeam']);
// volatiles that end without a line: counted down at each turn's end as Showdown does (the rest end with a line)
const SILENT_END = new Set(['stall', 'allyswitch', 'flinch', 'protect', 'kingsshield', 'spikyshield', 'banefulbunker', 'silktrap',
	'burningbulwark', 'obstruct', 'maxguard', 'endure', 'helpinghand', 'followme', 'ragepowder', 'roost', 'twoturnmove',
	'mustrecharge', 'focuspunch', 'spotlight', 'powder', 'electrify', 'magiccoat', 'snatch', 'quash', 'instruct', 'grudge',
	'rage', 'lockon', 'counter', 'mirrorcoat', 'chillyreception', 'beakblast', 'lockedmove']);
const COUNTERS = new Set(['counter', 'mirrorcoat', 'chillyreception']);
// moves that mix two Pokémon's stats (their '-activate' line) and how
const STAT_MIXES = {'move: Power Split': ['atk', 'spa'], 'move: Guard Split': ['def', 'spd'], 'move: Speed Swap': null};
// the abilities that keep an effect from their side, by the '-block' line that shows it
const BLOCKING_VEILS = new Set(['aromaveil', 'flowerveil', 'pastelveil', 'sweetveil']);
// abilities that put an item they find on their holder: its last user has it no more
const LAST_ITEM_BACK = /^(move: Recycle|ability: (Harvest|Pickup))$/;

// ------------------------------------------------------------------------------------------------ parsing
function parseIdent(s) {
	const m = /^(p[1-4])([a-f]?): ?(.*)$/.exec(String(s || '').trim());
	if (!m) return null;
	return {side: m[1], pos: m[2] ? SLOTS.indexOf(m[2]) : null, name: m[3]};
}

function parseDetails(d) {
	const parts = String(d || '').split(',').map(x => x.trim());
	let level = 100, gender = '';
	for (const p of parts.slice(1)) {
		if (/^L\d+$/.test(p)) level = Number(p.slice(1));
		else if (p === 'M' || p === 'F') gender = p;
	}
	return {species: parts[0], level, gender};
}

/** '154/172 par' (own, exact) or '54/100y par' (opponent, shown) or '0 fnt'. */
function parseHP(cond) {
	const s = String(cond || '').trim();
	const [hpPart, status] = s.split(/\s+/);
	if (hpPart === '0' || status === 'fnt') return {hp: 0, max: null, mark: '', status: '', fainted: true};
	const m = /^(\d+)\/(\d+)([yrg]?)$/.exec(hpPart || '');
	if (!m) return null;
	return {hp: Number(m[1]), max: Number(m[2]), mark: m[3], status: status || '', fainted: false};
}

/** What Showdown shows of a Pokémon's HP to the other player (state.js shownHealth). */
function shownHealth(hp, maxhp) {
	if (!hp) return {pct: 0, mark: ''};
	const pct = Math.floor(100 * hp / maxhp) || 1;
	let mark = '';
	if (pct === 20) mark = hp * 5 > maxhp ? 'y' : 'r';
	else if (pct === 50) mark = hp * 2 > maxhp ? 'g' : 'y';
	return {pct, mark};
}

/** The tags of a line ('[from] item: Life Orb' -> from: 'item: Life Orb'). */
function tagsOf(parts, start) {
	const t = {};
	for (const p of parts.slice(start)) {
		const m = /^\[(\w+)\]\s?(.*)$/.exec(p);
		if (m) t[m[1]] = m[2];
	}
	return t;
}

/** Whether a '|move|' line is a Pokémon's own chosen move, not one another move or an ability made it use. A Round after
 * another's Round has '[from] move: Round': its own action, made to come next (Showdown's queue.prioritizeAction). */
function ownMove(tags, moveId) {
	return !tags.from || tags.from === 'lockedmove' || (moveId === 'round' && tags.from === 'move: Round');
}

/** 'move: Taunt' -> 'taunt'; 'ability: Flash Fire' -> 'flashfire'. */
function effectId(name) {
	return toID(String(name || '').replace(/^(move|ability|item):\s*/i, ''));
}

// ------------------------------------------------------------------------------------------------ dex helpers
// Some cosmetic forms (Alcremie-Salted-Cream, Florges' colours, Furfrou's trims) are missing from the calculator's data and
// from every table made with it: they are read as the form they are listed under, which fights the same.
let calcSpecies = null;
function calcName(sp) {
	if (!calcSpecies) calcSpecies = require('../../../calc/data/dex.json').species;
	return !calcSpecies[sp.id] && sp.isCosmeticForme ? toID(sp.baseSpecies) : sp.id;
}

const speciesCache = new Map();
function species(name) {
	let s = speciesCache.get(name);
	if (!s) {
		const sp = DEX.species.get(name);
		s = {id: calcName(sp), name: sp.name, types: sp.types.slice(), weighthg: sp.weighthg, baseSpecies: toID(sp.baseSpecies),
			sp, baseStats: sp.baseStats};
		speciesCache.set(name, s);
	}
	return s;
}

function trunc(num, bits = 0) {
	if (bits) return (num >>> 0) % (2 ** bits);
	return num >>> 0;
}

/** Champions' stat formula (data/mods/champions/scripts.js statModify, the Reg M-D rule table: no level clause mod). */
function statsOf(set, sp) {
	const nature = DEX.natures.get(set.nature);
	const out = {};
	for (const s of STATS6) {
		const evs = set.evs && Number.isInteger(set.evs[s]) ? set.evs[s] : 0;
		let stat = sp.baseStats[s];
		if (s === 'hp') { out.hp = stat + evs + 75; continue; }
		stat = stat + evs + 20;
		if (nature.plus === s) stat = trunc(trunc(stat * 110, 16) / 100);
		else if (nature.minus === s) stat = trunc(trunc(stat * 90, 16) / 100);
		out[s] = stat;
	}
	return out;
}

/** The species a set would Mega Evolve into (Champions actions.canMegaEvo), or ''. */
function megaOf(speciesName, itemId) {
	const sp = DEX.species.get(speciesName);
	const item = DEX.items.get(itemId || '');
	return toID((item.megaStone && item.megaStone[sp.name]) || '');
}

function spreadOf(set) {
	const evs = {}, ivs = {};
	for (const s of STATS6) {
		evs[s] = set.evs && Number.isInteger(set.evs[s]) ? set.evs[s] : 0;
		ivs[s] = set.ivs && Number.isInteger(set.ivs[s]) ? set.ivs[s] : 31;
	}
	return {nature: String(set.nature || ''), evs, ivs};
}

/** A copy of a Pokémon's tracked state (its identity fields left out). */
function snapshotMon(m) {
	const out = {};
	for (const [f, v] of Object.entries(m)) {
		if (f === 'preSwitch' || f === 'k' || f === 'name' || f === 'shownName') continue;
		if (v instanceof Map) out[f] = new Map([...v].map(([a, b]) => [a, b && typeof b === 'object' ? {...b} : b]));
		else if (Array.isArray(v)) out[f] = v.map(x => (x && typeof x === 'object' ? {...x} : x));
		else if (v && typeof v === 'object') out[f] = {...v};
		else out[f] = v;
	}
	return out;
}

function zeroBoosts() {
	return {atk: 0, def: 0, spa: 0, spd: 0, spe: 0, accuracy: 0, evasion: 0};
}

function moveData(id) {
	return DEX.moves.get(id);
}

/** Power Trick (nothing to do for stats that are not known). */
function swapAttackDefense(m) {
	m.statsMoved = true;
	if (m.stats) m.stats = {...m.stats, atk: m.stats.def, def: m.stats.atk};
}

/** Power Split and Guard Split give both the average of two stats, rounded down; Speed Swap trades the Speeds. */
function mixStats(a, b, split) {
	a.statsMoved = b.statsMoved = true;
	if (!a.stats || !b.stats) {
		a.stats = b.stats = null;
	} else if (split) {
		const both = Object.fromEntries(split.map(s => [s, Math.floor((a.stats[s] + b.stats[s]) / 2)]));
		a.stats = {...a.stats, ...both};
		b.stats = {...b.stats, ...both};
	} else {
		const spe = a.stats.spe;
		a.stats = {...a.stats, spe: b.stats.spe};
		b.stats = {...b.stats, spe};
	}
}

/** Whether a status move changes its target's stats (Charm, Swagger). */
function boostsOnly(id) {
	const m = id ? moveData(id) : null;
	return !!m && m.category === 'Status' && !!m.boosts && m.target !== 'self';
}

/** Whether a move's damage does not go through the damage formula (Night Shade, Super Fang, Counter, Fissure). */
function fixedDamage(id) {
	const m = moveData(id);
	return !!(m.damage || m.damageCallback || m.ohko);
}

/** The volatile Showdown adds for a move's protection (Protect, Detect -> 'protect'; King's Shield -> 'kingsshield'). */
function protectVolatile(moveId) {
	const m = moveData(moveId);
	return m.exists && m.volatileStatus ? m.volatileStatus : null;
}

function durationOf(id) {
	const c = DEX.conditions.get(id);
	return c && c.exists && Number.isInteger(c.duration) ? c.duration : null;
}

// ------------------------------------------------------------------------------------------------ the state
class ProtocolState {
	constructor(side, {team, rules = 'open', hidden = false} = {}) {
		if (!SIDES.includes(side)) throw new Error(`ProtocolState: unknown side ${side}`);
		this.me = side;
		this.foe = other(side);
		this.rules = rules;
		this.hidden = hidden && rules === 'closed';
		this.shownVersion = 0;
		this.gasSeen = false; // Neutralizing Gas has been shown this game
		this.watch = this.hidden ? new EntryWatch(this) : null;
		this.trick = null; // the two Pokémon of a Trick being shown
		const sets = typeof team === 'string' ? Teams.unpack(team) : team ? team.map(s => ({...s})) : null;
		this.turn = 0;
		this.started = false;
		this.field = {weather: '', weatherTurns: null, terrain: '', terrainTurns: null, pseudo: new Map()};
		this.sides = {};
		for (const s of SIDES) {
			this.sides[s] = {id: s, own: s === side, sheet: s === side ? sets : null, preview: [], mons: new Map(),
				active: [null, null], future: [null, null], conditions: new Map(), totalFainted: 0, megaUsed: false, names: new Map(),
				brought: null, shadow: null, fallenAs: null};
		}
		this.direct = new DirectHits();
		this.onMoveAction = null;
		this.onLine = null; // fn(line, parts): each line, after an action it starts has begun and before it is read
		this.ready = []; // the bot's own Counter and Mirror Coat, chosen but not got ready yet
		this.landing = null; // a Future Sight that lands: {mon: its user, move, on: the one hit}, until its damage line
		this.eating = null; // the ident whose berry was eaten on the line before
		this.traded = null; // while the lines of a Trick run: ident -> the item it got and used up at once
		this.order = []; // the own side's sheet indices in Showdown's order
		this.felled = null; // one that such a hit made faint, and the hit: {m, hit}
		this.aimed = new Map(); // own slot -> {move, target} chosen this turn
		this.instructed = null; // the slot of the Pokémon that Instruct makes move next
		this.expected = new Map(); // own slot -> the sheet index the bot chose to switch in there (Illusion shows another)
		this.trace = {unknownLines: 0, notes: []};
		this.act = null; // the move action being read: {slot, side, k, move, targets, ...}
		this.actStack = []; // the actions a bounced move interrupted
		this.actedThisTurn = new Set(); // slots whose move action has run this turn ('p1a')
		this.movePhase = false; // a move action has started this turn (the switch part is over)
		this.switchedThisTurn = false;
		this.residual = false;
		this.cudChew = null; // the Pokémon (its ident) whose Cud Chew was just shown
	}

	// ---------------------------------------------------------------------------------------- lookup
	_side(id) {
		return this.sides[id];
	}

	/** The sheet index of a Pokémon named in a line ('p2a: Name'); null when unknown. */
	_k(ident) {
		const id = typeof ident === 'string' ? parseIdent(ident) : ident;
		if (!id || !this.sides[id.side]) return null;
		const sd = this.sides[id.side];
		if (id.pos !== null && id.pos !== undefined && sd.active[id.pos] !== null) {
			const k = sd.active[id.pos];
			const m = sd.mons.get(k);
			if (m && m.shownName === id.name) return k;
		}
		const k = sd.names.get(id.name);
		return k === undefined ? null : k;
	}

	_mon(ident) {
		const id = typeof ident === 'string' ? parseIdent(ident) : ident;
		if (!id) return null;
		const sh = this.sides[id.side] && this.sides[id.side].shadow;
		if (sh && id.pos === sh.pos && id.name === sh.m.shownName) return sh.m;
		const k = this._k(id);
		return k === null ? null : this.sides[id.side].mons.get(k) || null;
	}

	/** The Pokémon standing in a slot (null: nobody). */
	_at(sd, pos) {
		if (sd.shadow && sd.shadow.pos === pos) return sd.shadow.m;
		const k = sd.active[pos];
		return k === null || k === undefined ? null : sd.mons.get(k) || null;
	}

	/** The sheet index a switch-in's details point at (by species, then base species; own side by name). */
	_sheetIndex(sd, name, details) {
		const {species: spName} = parseDetails(details);
		const sheet = sd.sheet || [];
		const sp = DEX.species.get(spName);
		if (sd.own) {
			const byName = sheet.findIndex(s => (s.name || s.species) === name);
			if (byName >= 0) return byName;
		} else {
			// Illusion beside a transformed Ditto it copies: Ditto's name with the species Ditto has turned into
			const turned = [...sd.mons.values()].find(m => m.onField && m.transformed && m.shownName === name);
			if (turned) return turned.k;
		}
		let k = sheet.findIndex(s => DEX.species.get(s.species).id === sp.id);
		if (k < 0) k = sheet.findIndex(s => toID(DEX.species.get(s.species).baseSpecies) === toID(sp.baseSpecies));
		if (k < 0 && !sd.own) {
			k = sd.preview.findIndex(p => toID(DEX.species.get(p.species).baseSpecies) === toID(sp.baseSpecies));
		}
		return k < 0 ? null : k;
	}

	_newMon(sd, k) {
		const set = sd.sheet ? sd.sheet[k] : null;
		const pv = sd.preview[k] || {};
		const spName = set ? set.species : pv.species;
		const sp = species(spName);
		const own = sd.own;
		const stats = own ? statsOf(set, sp.sp) : null;
		const item = set ? toID(set.item) : '';
		const ability = set ? toID(set.ability) : '';
		const m = {
			k, name: set ? String(set.name || '') : sp.name, shownName: set ? String(set.name || set.species) : sp.name,
			sheetSpecies: sp.id, sheetItem: item, sheetAbility: ability,
			speciesId: sp.id, baseSpeciesId: sp.id, level: set ? set.level : pv.level, gender: pv.gender || (set && set.gender !== 'N' && set.gender) || '',
			types: sp.types.slice(), addedType: '',
			hp: own ? stats.hp : null, maxhp: own ? stats.hp : null, pct: 100, mark: '', fainted: false, status: '',
			boosts: zeroBoosts(), item, lastItem: '', itemKnockedOff: false, ateBerry: false,
			ability, baseAbility: ability,
			moves: set ? (set.moves || []).map(toID) : [], baseMoves: null,
			volatiles: new Map(),
			activeTurns: 0, activeMoveActions: 0,
			canMega: set && !sd.megaUsed ? megaOf(set.species, set.item) : '', transformed: false, weighthg: sp.weighthg,
			slowStopped: false, // Slow Start was ended early (Gastro Acid): its count stands still
			statsMoved: false, // its stats are kept from the lines, not the request (null: not known)
			proteanUsed: false, fallen: 0, timesAttacked: 0, moveLastTurnResult: null, moveThisTurnResult: undefined,
			abilityCounter: 0, berryWeaken: false,
			newlySwitched: true, hurtThisTurn: false, statsRaisedThisTurn: false, statsLoweredThisTurn: false,
			attackedBy: [], stats: stats ? {atk: stats.atk, def: stats.def, spa: stats.spa, spd: stats.spd, spe: stats.spe} : null,
			seen: own, onField: false, position: null, lastMove: '',
			// hidden details only: what the lines have named of its sheet entry (null: nothing), whether its present item is
			// known, whether it lost one in this stay, the abilities its silent entries rule out, this stay's own reveals
			shItem: null, shAbility: ability || null, shMoves: [], itemKnown: !this.hidden || own, lostItem: false, ruledOut: [],
			swapped: false, // its ability was swapped in this stay
			stay: {item: null, ability: null, moves: []},
		};
		m.baseMoves = m.moves.slice();
		sd.mons.set(k, m);
		sd.names.set(m.shownName, k);
		return m;
	}

	// ---------------------------------------------------------------------------------------- requests
	/** The bot's own switch choice for a slot (from its request's party list): the Pokémon that will come in there. */
	expectSwitch(slot, ident, details) {
		const id = parseIdent(ident);
		if (!id) return;
		const k = this._sheetIndex(this.sides[this.me], id.name, details);
		if (k !== null) this.expected.set(slot, k);
	}

	/** The bot's own chosen move: Counter, Mirror Coat and Chilly Reception are got ready at the turn's start, which no line shows. */
	chose(slot, move, target = null) {
		this.aimed.set(slot, {move, target});
		const m = this._at(this.sides[this.me], SLOTS.indexOf(slot[2]));
		if (m && COUNTERS.has(move)) this.ready.push({m, move});
	}

	request(req) {
		if (!req || !req.side || req.side.id !== this.me) return;
		this._endAction(); // a request comes after the action that asked for it
		if (this.afterUpkeep) this._checkFainted();
		const sd = this.sides[this.me];
		const listed = [];
		for (const rp of req.side.pokemon) {
			const id = parseIdent(rp.ident);
			const k = this._sheetIndex(sd, id.name, rp.details);
			listed.push(k);
			if (k !== null && !sd.mons.get(k)) this._newMon(sd, k);
		}
		this.order = listed.slice();
		// the request names the Pokémon really in each slot: an Illusion user the lines showed as another is put right
		const nActive = req.active ? req.active.length : req.forceSwitch ? req.forceSwitch.length : 0;
		for (let pos = 0; pos < nActive && pos < listed.length; pos++) {
			const real = listed[pos];
			const shownK = sd.active[pos];
			if (real === null || shownK === null || shownK === undefined || shownK === real) continue;
			const shown = sd.mons.get(shownK);
			const m = sd.mons.get(real);
			if (!shown || !m || !shown.onField || m.fainted) continue;
			this._moveShown(sd, shown, m, pos);
			sd.active[pos] = real;
		}
		req.side.pokemon.forEach((rp, i) => {
			const k = listed[i];
			if (k === null) return;
			const m = sd.mons.get(k);
			const c = parseHP(rp.condition);
			if (c) {
				if (c.fainted) { m.hp = 0; m.fainted = true; } else { m.hp = c.hp; m.maxhp = c.max; m.fainted = false; }
			}
			m.item = toID(rp.item);
			m.ability = toID(rp.ability);
			m.baseAbility = toID(rp.baseAbility);
			m.moves = rp.moves.map(toID);
			if (!m.statsMoved) m.stats = {...rp.stats};
			// a rampage that ended without its confusion being shown: the request offers the other moves again
			const act = req.active && req.active[i];
			if (act && (act.moves || []).length > 1 && m.volatiles.has('lockedmove')) m.volatiles.delete('lockedmove');
		});
		if (!req.teamPreview && sd.brought === null && this.started) sd.brought = listed.filter(k => k !== null);
	}

	/** The shown state of `prev` (an Illusion disguise) moves to `m`, the Pokémon really in slot `pos`. */
	_moveShown(sd, prev, m, pos) {
		for (const f of ['hp', 'pct', 'mark', 'fainted', 'status', 'boosts', 'volatiles', 'activeTurns', 'activeMoveActions',
			'timesAttacked', 'attackedBy', 'newlySwitched', 'hurtThisTurn', 'statsRaisedThisTurn', 'statsLoweredThisTurn',
			'moveThisTurnResult', 'moveLastTurnResult']) m[f] = prev[f];
		// item changes shown in this stay happened to the Pokémon really there
		if (prev.itemLine) for (const f of ['item', 'lastItem', 'itemKnockedOff', 'ateBerry', 'itemLine']) m[f] = prev[f];
		if (this.hidden && !sd.own) this._moveReveals(prev, m);
		if (sd.own) { m.hp = prev.hp; m.maxhp = m.maxhp || prev.maxhp; }
		const shownName = prev.shownName;
		if (prev.preSwitch) Object.assign(prev, snapshotMon(prev.preSwitch));
		prev.onField = false;
		prev.position = null;
		m.onField = true;
		m.position = pos;
		m.seen = true;
		if (sd.own) {
			m.shownName = shownName; // still shown as the other until its Illusion ends
		}
		for (const s2 of SIDES) for (const mm of this.sides[s2].mons.values()) {
			for (const e of mm.attackedBy) if (e.source === prev) { e.source = m; e.k = m.k; }
			const held = mm.volatiles.get('trapped');
			if (held && held.by === prev) held.by = m;
		}
		for (const a of [this.act, ...this.actStack]) {
			if (!a) continue;
			if (a.mon === prev) { a.mon = m; a.k = m.k; }
			if (a.mainMon === prev) a.mainMon = m;
			for (const [key, t] of [...a.targets]) {
				if (t.mon !== prev) continue;
				a.targets.delete(key);
				t.mon = m;
				t.key = sd.id + ':' + m.k;
				a.targets.set(t.key, t);
			}
		}
	}

	/** Illusion's end: what the stay has shown is the real one's (`prev` gets back what it was before the stay). */
	_moveReveals(prev, m) {
		const st = prev.stay;
		if (m.shItem === null && st.item !== null) m.shItem = st.item;
		if (prev.itemLine || (!m.itemKnown && st.item !== null)) {
			m.item = prev.item;
			m.itemKnown = prev.itemKnown;
		}
		m.lostItem = prev.lostItem;
		if (!m.ability && st.ability) {
			m.ability = m.baseAbility = m.shAbility = st.ability;
		}
		for (const mv of st.moves) if (!m.shMoves.includes(mv) && m.shMoves.length < 4) m.shMoves.push(mv);
		m.stay = {item: st.item, ability: st.ability, moves: st.moves.slice()};
		this.shownVersion++;
	}

	// ---------------------------------------------------------------------------------------- lines
	line(line) {
		if (!line || line[0] !== '|') return;
		this.direct.line(line);
		const parts = line.split('|');
		const cmd = parts[1];
		if (cmd === 'switch' && this.act) this._endAction(); // a switch is its own action (a drag is part of a move)
		if (cmd !== 'turn' && this.turn > 0) this.inTurn = true;
		if (cmd !== 'turn' && this.ready.length) {
			for (const {m, move} of this.ready) if (m.onField) m.volatiles.set(move, vol(move, {duration: 1}));
			this.ready = [];
		}
		this._maybeActionStart(cmd, parts, line);
		if (this.onLine) this.onLine(line, parts);
		if (this.act) this._actNote(cmd, parts);
		if (this.hidden) this._show(cmd, parts);
		const h = this['_' + cmd.replace(/^-/, 'x_')];
		if (h) h.call(this, parts, line);
		if (this.hidden) this.watch.line(cmd, parts);
		if (cmd !== '-activate') this.cudChew = null;
		if (this.trick && !/^-(activate|item|enditem)$/.test(cmd)) this.trick = null;
		if (this.landing && !/^-(end|crit|supereffective|resisted|enditem|activate|damage)$/.test(cmd) && cmd !== 'split') this.landing = null;
		this.lastCmd = cmd;
		this.eating = cmd === '-enditem' && parts.includes('[eat]') ? parts[2] : null;
		if (this.traded && !/^-(activate|item|enditem|clearnegativeboost|boost)$/.test(cmd)) this.traded = null;
	}

	// team preview ---------------------------------------------------------------------------
	_poke(p) {
		const sd = this.sides[p[2]];
		if (!sd) return;
		const d = parseDetails(p[3]);
		sd.preview.push({species: d.species, level: d.level, gender: d.gender});
		if (this.hidden && !sd.own) {
			// (Illusion is the only ability of the Pokémon that have it: the species shows it)
			const abilities = Object.values(DEX.species.get(d.species).abilities || {});
			sd.sheet = sd.sheet || [];
			sd.sheet.push({name: '', species: d.species.replace(PREVIEW_HIDES, ''), item: '',
				ability: abilities.length === 1 && abilities[0] === 'Illusion' ? 'illusion' : '', moves: [], level: d.level, gender: d.gender});
			this.shownVersion++;
		}
	}

	// hidden details ---------------------------------------------------------------------------
	/** What the lines have shown of the opponent's sheet entry k (see "Hidden details"). */
	shown(k) {
		const sd = this.sides[this.foe];
		const m = sd.mons.get(k);
		const set = sd.sheet[k];
		if (!m) return {species: toID(set.species), item: null, ability: set.ability || null, moves: [], ruledOut: []};
		return {species: toID(set.species), item: m.shItem, ability: m.shAbility, moves: m.shMoves.slice(), ruledOut: m.ruledOut.slice()};
	}

	/** Entry k's Pokémon is `m` from here on (of two under one name): what the lines have shown of the entry is what they showed of it. */
	_stands(sd, k, m) {
		sd.mons.set(k, m);
		this.shownVersion++;
	}

	/** What is known of the opponent's entry k as it is now: {item, ability}, null while hidden. */
	now(k) {
		const m = this.sides[this.foe].mons.get(k);
		return {item: m && m.itemKnown ? m.item : null, ability: (m && m.ability) || this.sides[this.foe].sheet[k].ability || null};
	}

	_showItem(m, item) {
		if (!m || m.itemKnown) return;
		m.itemKnown = true;
		m.item = item;
		if (m.shItem === null) m.shItem = item;
		m.stay.item = item;
		this.shownVersion++;
	}

	/** The item it came with is named after it has left its hands. */
	_showSheetItem(m, item) {
		if (!m || m.shItem !== null) return;
		m.shItem = item;
		m.stay.item = item;
		this.shownVersion++;
	}

	_showAbility(m, ability) {
		if (!m || m.ability) return;
		m.ability = ability;
		this.shownVersion++;
		if (m.swapped) return; // not the one it came with
		m.baseAbility = m.baseAbility || ability;
		m.shAbility = m.shAbility || ability;
		m.stay.ability = ability;
	}

	_showMove(m, move) {
		if (!m || m.transformed || !move || NOT_A_SHEET_MOVE.has(move) || m.shMoves.includes(move) || m.shMoves.length >= 4) return;
		m.shMoves.push(move);
		m.stay.moves.push(move);
		this.shownVersion++;
	}

	/** The opponent's Pokémon a line names (null: an own one, or nobody). */
	_foeMon(ident) {
		const id = parseIdent(ident);
		return id && id.side === this.foe ? this._mon(id) : null;
	}

	/** What a line names of the opponent's hidden details, read before the line changes the state. */
	_show(cmd, p) {
		const tags = {};
		for (const x of p.slice(3)) {
			const t = /^\[(from|of)\]\s*(.*)$/.exec(x);
			if (t) tags[t[1]] = t[2];
		}
		const from = tags.from === undefined ? null : effectOf(tags.from);
		const m = this._foeMon(p[2]), of = this._foeMon(tags.of);
		if (from && from.kind === 'ability' && toID(from.name) === 'neutralizinggas') this.gasSeen = true;
		if (cmd === 'move') {
			const src = tags.from === undefined ? null : toID(tags.from.replace(/^move:\s*/, ''));
			if (src === null || OWN_MOVE_SOURCES.has(src) || ownMove(tags, toID(p[3]))) this._showMove(m, toID(p[3]));
			return;
		}
		if (cmd === 'cant') {
			// a Pokémon whose ability stops another's move is the one named; the move is the '[of]' one's
			const eff = effectOf(p[3]);
			if (eff && eff.kind === 'ability') this._showAbility(m, toID(eff.name));
			else if (p[4] && !p[4].startsWith('[')) this._showMove(m, toID(p[4]));
			return;
		}
		if (cmd === '-item' || cmd === '-enditem') {
			this._showItemLine(cmd, p, tags, m, of);
			if (cmd === '-enditem') return;
		} else if (cmd === '-mega') {
			this._showItem(m, toID(p[4]));
		} else if (cmd === '-ability') {
			if (toID(p[3]) === 'neutralizinggas') this.gasSeen = true;
			if (!from) this._showAbility(m, toID(p[3]));
			else if (from.kind === 'ability') { // Trace, Receiver: its own ability, and whose it copies
				this._showAbility(m, toID(from.name));
				this._showAbility(of, toID(p[3]));
			}
			return;
		} else if (cmd === '-activate' || cmd === '-block' || cmd === '-start' || cmd === '-end') {
			const eff = effectOf(p[3]);
			if (eff && eff.kind === 'item') {
				if (!this._fedBerry(eff.name)) this._showItem(m, toID(eff.name));
			} else if (eff && eff.kind === 'ability') {
				// a veil's line names the Pokémon it guards; the one with the ability is the '[of]' one
				if (cmd === '-block' && tags.of) this._showAbility(of, toID(eff.name));
				else this._showAbility(m, toID(eff.name));
				if (toID(eff.name) === 'symbiosis') this._showItem(m, toID(p[4]));
				if (toID(eff.name) === 'forewarn') this._showMove(of, toID(p[4]));
			}
			if (cmd === '-activate' && /^move: (Trick|Switcheroo)$/.test(p[3] || '')) {
				this.trick = [this._mon(p[2]), tags.of ? this._mon(tags.of) : null];
			}
			if (cmd === '-activate' && /^(move: )?Skill Swap$/.test(p[3] || '') && p[4] && !p[4].startsWith('[')) {
				this._showAbility(m, toID(p[5])); // the line names what each has now
				this._showAbility(of, toID(p[4]));
			}
		}
		if (from && (from.kind === 'item' || from.kind === 'ability')) {
			const who = holderIn(cmd, from, tags.of !== undefined && tags.of !== '');
			const owner = who === 'of' ? of : who === 'subject' ? m : null;
			if (from.kind === 'item' && !this._fedBerry(from.name)) this._showItem(owner, toID(from.name));
			else if (from.kind === 'ability') this._showAbility(owner, toID(from.name));
		}
	}

	/** A berry's effect inside Bug Bite, Pluck or Fling: the one it works on ate another's (its own would be shown leaving). */
	_fedBerry(name) {
		return !!this.act && FEEDS.has(this.act.move) && DEX.items.get(name).isBerry;
	}

	_showItemLine(cmd, p, tags, m, of) {
		const item = toID(p[3]);
		if (cmd === '-enditem' && this.cudChew === p[2]) return; // not an item it holds
		const swap = /^move: (Trick|Switcheroo)$/.test(tags.from || '') && this.trick;
		if (swap) {
			const me = this._mon(p[2]);
			const giver = this.trick.find(x => x && x !== me) || null;
			const foe = giver && this._sideOf(giver) === this.foe ? giver : null;
			if (cmd === '-item') this._showSheetItem(foe, item); // what it received is what the other came with
			else {
				this._showItem(m, item);
				this._showSheetItem(foe, ''); // it received nothing
			}
			return;
		}
		if (cmd === '-item' && TAKES_ITEM.test(tags.from || '')) {
			this._showItem(of, item);
			this._showItem(m, ''); // only a Pokémon without an item takes one
			return;
		}
		if (cmd === '-item' && /^(move: (Recycle|Bestow)|ability: (Harvest|Pickup))$/.test(tags.from || '')) {
			this._showItem(m, '');
			if (tags.from === 'move: Bestow') this._showItem(of, item);
			return;
		}
		this._showItem(m, item);
	}

	_showteam(p, line) {
		const sd = this.sides[p[2]];
		if (!sd || sd.own) return;
		if (this.rules === 'closed') return;
		const packed = line.slice(`|showteam|${p[2]}|`.length);
		sd.sheet = Teams.unpack(packed);
		sd.sheetSeen = true;
	}

	_start() {
		this.started = true;
		// Showdown drops the Pokémon left behind from the battle; the own side's brought four come with the request
		const own = this.sides[this.me];
		own.mons = new Map([...own.mons].filter(([k]) => false));
		own.names = new Map();
	}

	_turn(p) {
		const n = Number(p[2]);
		this._endAction();
		this._nextTurn();
		this.turn = n;
		this.actedThisTurn = new Set();
		this.movePhase = false;
		this.switchedThisTurn = false;
		this.residual = false;
		this.afterUpkeep = false;
		this.inTurn = false;
		this.ready = [];
		this.aimed = new Map();
		this.instructed = null;
	}

	_upkeep() {
		this._endAction();
		for (const s of SIDES) for (let pos = 0; pos < 2; pos++) { // Slow Start's turns (its last is shown by its '-end' line)
			const m = this._at(this.sides[s], pos);
			if (m && m.onField && !m.fainted && m.ability === 'slowstart' && !m.slowStopped && m.activeTurns && m.abilityCounter > 1) m.abilityCounter--;
		}
		for (const s of SIDES) for (let pos = 0; pos < 2; pos++) {
			const m = this._at(this.sides[s], pos);
			if (!m || !m.onField || m.fainted || m.ability !== 'cudchew' || !m.abilityCounter) continue;
			if (m.chewsLate) m.chewsLate = false;
			else m.abilityCounter--;
		}
		this._residualDurations();
		this.afterUpkeep = true;
		this._checkFainted();
	}

	/** Showdown's checkFainted (run when the turn's actions are all done): a fainted Pokémon still in its slot is shown
	 * as 'fnt' when its side has a Pokémon left to send in. */
	_checkFainted() {
		for (const s of SIDES) {
			const sd = this.sides[s];
			if (this._benchLeft(sd) <= 0) continue;
			for (let pos = 0; pos < sd.active.length; pos++) {
				const m = this._at(sd, pos);
				if (m && m.fainted) m.status = 'fnt';
			}
			if (sd.fallenAs && sd.active[sd.fallenAs.pos] === null) sd.fallenAs.m.status = 'fnt';
		}
	}

	/** A Pokémon's place in Showdown's order of its side: its slot, also once it has fainted there; on the bench, the last
	 * request's order, changed by each switch since. An opponent's order is not shown ('c'). */
	_placeOf(m) {
		const pos = this.sides[this._sideOf(m)].active.indexOf(m.k);
		if (pos >= 0) return SLOTS[pos];
		return SLOTS[Math.max(2, this.sides[this._sideOf(m)].own ? this.order.indexOf(m.k) : 2)];
	}

	/** How many Pokémon of a side could still be sent in (four are brought; the fainted and those on the field cannot). */
	_benchLeft(sd) {
		// (counted from the Pokémon themselves: Revival Blessing brings a fainted one back)
		if (sd.own && sd.brought) {
			return sd.brought.filter(k => { const m = sd.mons.get(k); return m && !m.fainted && !m.onField; }).length;
		}
		let seen = (sd.shadow ? 1 : 0) + (sd.fallenAs ? 1 : 0), left = 0; // (two Pokémon shown under one name)
		for (const m of sd.mons.values()) {
			if (!m.seen) continue;
			seen++;
			if (!m.fainted && !m.onField) left++;
		}
		return Math.max(0, BROUGHT - seen) + left;
	}

	_x_() {}

	/** An empty line: Showdown writes one when the battle resumes after a decision and when the residual action
	 * starts; either way the move action being read is over. */
	_(p) {
		this._endAction();
	}

	/** Showdown's nextTurn bookkeeping for the Pokémon on the field (battle.js nextTurn). */
	_nextTurn() {
		const newTurn = this.turn + 1;
		for (const s of SIDES) {
			const sd = this.sides[s];
			for (let pos = 0; pos < sd.active.length; pos++) {
				const m = this._at(sd, pos);
				if (!m) continue;
				m.newlySwitched = false;
				m.moveLastTurnResult = m.moveThisTurnResult === true ? 1 : m.moveThisTurnResult === false ? 0 : null;
				m.moveThisTurnResult = undefined;
				if (newTurn !== 1) {
					m.statsRaisedThisTurn = false;
					m.statsLoweredThisTurn = false;
					m.hurtThisTurn = false;
				}
				m.attackedBy = m.attackedBy.filter(a => a.source.onField && !a.source.fainted)
					.map(a => ({...a, thisTurn: false}));
				const cl = m.volatiles.get('choicelock');
				if (cl && (!CHOICE.has(m.item) || !m.moves.includes(cl.move))) m.volatiles.delete('choicelock');
				if (!m.fainted) m.activeTurns++;
			}
		}
	}

	_residualDurations() {
		for (const s of SIDES) {
			const sd = this.sides[s];
			for (let pos = 0; pos < sd.active.length; pos++) {
				const m = this._at(sd, pos);
				if (m && m.onField && !m.fainted) {
					if (m.status === 'slp') m.volatiles.delete('lockedmove');
					for (const [id, v] of m.volatiles) {
						if (!SILENT_END.has(id) || v.duration === null || v.duration === undefined) continue;
						v.duration--;
						if (v.duration <= 0) {
							m.volatiles.delete(id);
							if (id === 'twoturnmove' && v.move) m.volatiles.delete(v.move); // (twoturnmove onEnd)
						}
					}
				}
			}
			for (const [id, c] of sd.conditions) {
				if (c.turns === null) continue;
				c.turns--;
				if (c.turns <= 0 && c.unsure) c.turns = 1; // its setter may hold what makes it last: its end is a line
				else if (c.turns <= 0) sd.conditions.delete(id);
			}
		}
		const f = this.field;
		if (f.weather && f.weatherTurns !== null) {
			f.weatherTurns--;
			if (f.weatherTurns <= 0 && f.weatherUnsure) f.weatherTurns = 1;
			else if (f.weatherTurns <= 0) { f.weather = ''; f.weatherTurns = null; }
		}
		if (f.terrain && f.terrainTurns !== null) {
			f.terrainTurns--;
			if (f.terrainTurns <= 0 && f.terrainUnsure) f.terrainTurns = 1;
			else if (f.terrainTurns <= 0) { f.terrain = ''; f.terrainTurns = null; }
		}
		for (const [id, t] of f.pseudo) {
			if (t === null) continue;
			if (t - 1 <= 0) f.pseudo.delete(id);
			else f.pseudo.set(id, t - 1);
		}
	}

	// switching ------------------------------------------------------------------------------
	/** The form of a Pokémon that team preview shows without it ('Gourgeist-*'), at its first switch-in. */
	_showForm(sd, k, name) {
		const sp = DEX.species.get(name);
		if (sp.isMega || sp.battleOnly || sd.sheet[k].species === sp.name) return;
		sd.sheet[k].species = sp.name;
		const m = sd.mons.get(k);
		if (m) m.sheetSpecies = m.baseSpeciesId = species(sp.name).id;
		this.shownVersion++;
	}

	/** The species a line's details mean: some forms are shown under their base form's name only (Greninja-Bond). */
	_named(sd, k, name) {
		const sheet = sd.sheet && sd.sheet[k] ? DEX.species.get(sd.sheet[k].species) : null;
		return species(sheet && SHOWN_AS_BASE.has(sheet.name) && sheet.baseSpecies === name ? sheet.name : name);
	}

	_switch(p) { this._switchIn(p, false); }
	_drag(p) { this._switchIn(p, true); }

	_switchIn(p) {
		const id = parseIdent(p[2]);
		if (!id || id.pos === null) return;
		const sd = this.sides[id.side];
		const d = parseDetails(p[3]);
		if (!sd.own) {
			// an opponent's Pokémon shown fainting comes back alive: the one that fainted was its Illusion user
			const kd = this._sheetIndex(sd, id.name, p[3]);
			const shownDown = kd === null ? null : sd.mons.get(kd);
			if (shownDown && shownDown.fainted) this._faintWasIllusion(sd, shownDown);
			else if (sd.fallenAs && sd.fallenAs.k === kd) this._faintWasIllusion(sd, sd.fallenAs.m);
			if (sd.fallenAs && sd.fallenAs.k === kd) sd.fallenAs = null;
		}
		const old = this._at(sd, id.pos);
		const from = tagsOf(p, 5).from || '';
		const copy = old && old.onField && /^(Baton Pass|Shed Tail)$/.test(from) ?
			{boosts: {...old.boosts}, volatiles: new Map([...old.volatiles].filter(([vid]) =>
				(from === 'Shed Tail' ? vid === 'substitute' : !(DEX.conditions.get(vid).noCopy))).map(([vid, v]) => [vid, {...v}])),
			shed: from === 'Shed Tail'} : null;
		if (old && old.onField) this._switchOut(sd, old);
		else if (old && !old.fainted && !old.onField) this._switchOut(sd, old); // revived into its own slot: cleared
		else if (old && old.fainted) { old.status = ''; old.statsRaisedThisTurn = false; old.statsLoweredThisTurn = false; }
		// (Showdown clears a fainted one's status when another takes its slot)
		if (sd.fallenAs && sd.fallenAs.pos === id.pos && sd.active[id.pos] === null) sd.fallenAs.m.status = '';
		if (sd.shadow) {
			// one of two under one name leaves: the other is the Pokémon of that name
			if (sd.shadow.pos !== id.pos && sd.mons.get(sd.shadow.m.k) === old) this._stands(sd, sd.shadow.m.k, sd.shadow.m);
			if (sd.shadow.pos === id.pos || sd.mons.get(sd.shadow.m.k) === sd.shadow.m) sd.shadow = null;
		}
		let k = this._sheetIndex(sd, id.name, p[3]);
		const slot = id.side + SLOTS[id.pos];
		let disguised = false;
		if (sd.own && this.expected.has(slot)) {
			// the bot's own choice says which Pokémon comes in: an Illusion user shows another's name and details
			const want = this.expected.get(slot);
			this.expected.delete(slot);
			if (want !== k && p[1] === 'switch') {
				disguised = true;
				k = want;
			}
		}
		if (k === null) { this.trace.notes.push(`unknown switch-in ${p[2]}`); return; }
		if (sd.own && this.order.includes(k)) { // (the two trade places)
			const i = this.order.indexOf(k);
			[this.order[id.pos], this.order[i]] = [k, this.order[id.pos]];
		}
		if (this.hidden && !sd.own && PREVIEW_HIDES.test(sd.preview[k].species)) this._showForm(sd, k, d.species);
		let m = sd.mons.get(k);
		if (!sd.own && m && m.onField && !m.fainted && m.position !== id.pos) {
			// the name is standing in the other slot: that one keeps its record, the newcomer starts from what the name was
			// before that one came in
			sd.shadow = {pos: m.position, m};
			const first = m;
			m = this._newMon(sd, k);
			Object.assign(m, snapshotMon(first.preSwitch), {name: first.name, shownName: first.shownName});
			this.shownVersion++; // (the newcomer has another record than the first)
			sd.names.set(m.shownName, k);
		}
		if (!m) m = this._newMon(sd, k);
		// what it was before this switch-in, in case the one switching in is an Illusion user in its shape
		m.itemLine = false;
		m.preSwitch = snapshotMon(m);
		m.stay = {item: null, ability: null, moves: []};
		if (m.shownName !== id.name) {
			sd.names.delete(m.shownName);
			m.shownName = id.name;
			sd.names.set(id.name, k);
		}
		if (!sd.own) m.name = id.name;
		if (!disguised) {
			const sp = this._named(sd, k, d.species);
			m.speciesId = sp.id;
			m.level = d.level;
			m.gender = d.gender;
			m.types = sp.types.slice();
			m.weighthg = sp.weighthg;
		} else {
			const sp = species(m.baseSpeciesId);
			m.types = sp.types.slice();
			m.weighthg = sp.weighthg;
		}
		m.addedType = '';
		m.seen = true;
		m.onField = true;
		m.position = id.pos;
		m.activeTurns = 0;
		m.activeMoveActions = 0;
		m.proteanUsed = false;
		m.fallen = 0;
		m.abilityCounter = 0;
		m.berryWeaken = false;
		m.boosts = zeroBoosts();
		m.volatiles = new Map();
		if (copy) {
			// Baton Pass / Shed Tail (copyVolatileFrom: the incoming one is cleared, then takes the boosts and the
			// volatiles that can be passed)
			this._clearVolatile(m);
			if (!copy.shed) m.boosts = copy.boosts;
			m.volatiles = copy.volatiles;
			if (m.volatiles.has('powertrick')) swapAttackDefense(m); // (its onCopy)
		}
		this._hp(m, p[4]);
		sd.active[id.pos] = k;
		if (this.turn > 0) this.actedThisTurn.add(id.side + SLOTS[id.pos]); // a switch-in has no move this turn
		if (!this.movePhase) this.switchedThisTurn = true;
		// a Pokémon carrying a Metronome item: Showdown adds its volatile on switch-in (its onStart: lastMove '',
		// numConsecutive 0; an item's Start runs even when the item is ignored; one passed by Baton Pass is kept)
		if (this._mayHold(m, 'metronome') && !m.volatiles.has('metronome') && !this._ignoresItem(m)) m.volatiles.set('metronome', {id: 'metronome', layers: null, stat: '', move: '', count: 0, multiplier: null});
	}

	/**
	 * An opponent's Pokémon `prev` the lines showed fainting is shown coming onto the field alive (a switch or drag
	 * naming it while its record is still fainted: no Revival Blessing line brought it back). The one that fainted was
	 * the side's Illusion user disguised as it (one per team; the state reader's rule, state.js illusionShown byReturn,
	 * hunt round 1 decision 2026-12-20): as at Illusion's end, the shown state (fainted) moves to the Illusion user's
	 * record, which now counts as seen, and `prev` is as it was before that disguised switch-in. A slot still holding the
	 * fainted one now holds the Illusion user. Nothing is done when the sheet does not name exactly one Illusion user.
	 */
	_faintWasIllusion(sd, prev) {
		const sheet = sd.sheet || [];
		const users = sheet.map((set, k) => (toID(set.ability) === 'illusion' ? k : null)).filter(k => k !== null);
		if (users.length !== 1 || users[0] === prev.k) return;
		const z = sd.mons.get(users[0]) || this._newMon(sd, users[0]);
		if (z.fainted) return;
		// no line has named it: its name as _readSide gives an opponent's entry not yet seen
		if (!z.seen) z.name = DEX.species.get(sheet[z.k].species).baseSpecies;
		const slots = [];
		sd.active.forEach((k, pos) => { if (k === prev.k) slots.push(pos); });
		this._moveShown(sd, prev, z, null);
		z.onField = false;
		for (const pos of slots) sd.active[pos] = z.k;
	}

	/** The one still standing of two under one name is the side's Illusion user (the other, the real one, fainted): what was
	 * shown there is its own. False when the sheet does not name exactly one Illusion user. */
	_isTheIllusion(sd, shown, pos) {
		const users = (sd.sheet || []).map((set, k) => (toID(set.ability) === 'illusion' ? k : null)).filter(k => k !== null);
		if (users.length !== 1 || users[0] === shown.k) return false;
		const z = sd.mons.get(users[0]) || this._newMon(sd, users[0]);
		if (z.fainted) return false;
		if (!z.seen) z.name = DEX.species.get(sd.sheet[z.k].species).baseSpecies;
		const sp = species(shown.speciesId);
		const typed = shown.types.join() !== sp.types.join() ? shown.types.slice() : null;
		const added = shown.addedType;
		const name = shown.shownName;
		this._moveShown(sd, shown, z, pos);
		if (typed) z.types = typed;
		z.addedType = added;
		z.shownName = name; // the lines go on naming it so
		z.volatiles.delete('choicelock');
		sd.active[pos] = z.k;
		return true;
	}

	/** Showdown's switch-out of a Pokémon with HP (switchIn: clearVolatile and the flags). */
	_switchOut(sd, m) {
		this._clearVolatile(m);
		m.onField = false;
		m.position = null;
		m.statsRaisedThisTurn = false;
		m.statsLoweredThisTurn = false;
		if (m.fainted) m.status = '';
	}

	/** A Pokémon that leaves frees the ones it trapped, and the one that trapped it (Showdown's linked volatiles). */
	_letGo(m) {
		const held = m.volatiles.get('trapped');
		m.volatiles.delete('trapped');
		if (held && held.by) this._trapperOf(held.by);
		for (const s of SIDES) for (let pos = 0; pos < 2; pos++) {
			const x = this._at(this.sides[s], pos);
			if (x && x !== m && x.volatiles.has('trapped') && x.volatiles.get('trapped').by === m) x.volatiles.delete('trapped');
		}
	}

	/** Showdown's 'trapper' volatile: on a Pokémon for as long as one it trapped is still trapped. */
	_trapperOf(m) {
		const holds = SIDES.some(s => [0, 1].some(pos => {
			const x = this._at(this.sides[s], pos);
			return !!x && x.volatiles.has('trapped') && x.volatiles.get('trapped').by === m;
		}));
		if (!holds) m.volatiles.delete('trapper');
		else if (!m.volatiles.has('trapper')) m.volatiles.set('trapper', vol('trapper'));
	}

	/** Champions clearVolatile. */
	_clearVolatile(m) {
		if (m.volatiles.has('commanded')) { // a Dondozo falls or leaves: the Tatsugiri comes out of it, and no line says so
			const at = this.sides[this._sideOf(m)];
			if (at) for (const o of at.mons.values()) o.volatiles.delete('commanding');
		}
		this._letGo(m);
		m.boosts = zeroBoosts();
		m.lostItem = false;
		m.swapped = false;
		m.moves = m.baseMoves.slice();
		m.transformed = false;
		m.ability = m.baseAbility;
		m.volatiles = new Map();
		m.moveLastTurnResult = null;
		m.moveThisTurnResult = undefined;
		m.attackedBy = [];
		m.hurtThisTurn = false;
		m.newlySwitched = true;
		m.timesAttacked = 0;
		m.speciesId = m.baseSpeciesId;
		m.types = species(m.baseSpeciesId).types.slice();
		m.weighthg = species(m.baseSpeciesId).weighthg;
		m.addedType = '';
		// its stats return to its base forme's (Stance Change, other in-battle formes; Transform, Power Split...)
		const sd = this.sides[this._sideOf(m)];
		if (sd && sd.sheet) this._ownStats(sd, m, species(m.baseSpeciesId).sp);
	}

	/** A Pokémon's own stats in a form (Showdown's setSpecies); an opponent's are not known. */
	_ownStats(sd, m, sp) {
		m.statsMoved = false;
		m.stats = null;
		if (!sd.own) return null;
		const st = statsOf(sd.sheet[m.k], sp);
		m.stats = {atk: st.atk, def: st.def, spa: st.spa, spd: st.spd, spe: st.spe};
		return st;
	}

	_replace(p) {
		// Illusion ends: the slot's Pokémon is shown as itself
		const id = parseIdent(p[2]);
		if (!id || id.pos === null) return;
		const sd = this.sides[id.side];
		const prev = this._at(sd, id.pos);
		const typed = prev && prev.types.join() !== species(prev.speciesId).types.join() ? prev.types.slice() : null; // (Soak...)
		const added = prev ? prev.addedType : '';
		const k = this._sheetIndex(sd, id.name, p[3]);
		if (k === null) return;
		let m = sd.mons.get(k);
		if (!m) m = this._newMon(sd, k);
		// the shown state moves to the Pokémon really there; the disguise's own Pokémon never came in (it is as it
		// was before that switch-in)
		if (prev && prev !== m) {
			this._moveShown(sd, prev, m, id.pos);
			if (sd.shadow) {
				// of two under one name this one was the Illusion user: the other is the real one
				if (sd.shadow.m !== prev) this._stands(sd, prev.k, sd.shadow.m);
				sd.shadow = null;
			} else if (sd.fallenAs && sd.fallenAs.k === prev.k) {
				this._stands(sd, prev.k, sd.fallenAs.m); // the one that fainted under that name was the real one
				sd.fallenAs = null;
			}
		}
		// a Choice lock inferred from the disguise's item and moves: the Illusion user's own lock is shown only after
		// a move shown as itself (hunt round 1 decision 2026-12-21; state.js illusionShown lockHidden)
		if (!sd.own) m.volatiles.delete('choicelock');
		const d = parseDetails(p[3]);
		const sp = species(d.species);
		m.speciesId = sp.id;
		m.types = typed || sp.types.slice(); // (a type change shown under the disguise is its own)
		m.addedType = added;
		m.level = d.level;
		m.gender = d.gender;
		m.seen = true;
		m.onField = true;
		m.position = id.pos;
		if (!sd.own) m.name = id.name;
		if (m.shownName !== id.name) { sd.names.delete(m.shownName); m.shownName = id.name; sd.names.set(id.name, k); }
		sd.active[id.pos] = k;
	}

	_swap(p) {
		const id = parseIdent(p[2]);
		if (!id) return;
		const sd = this.sides[id.side];
		const to = Number(p[3]);
		const from = id.pos;
		if (!(to >= 0 && to < 2) || from === null) return;
		if (from === to) return;
		const ma = this._at(sd, from), mb = this._at(sd, to);
		if (sd.shadow) sd.shadow.pos = 1 - sd.shadow.pos;
		if (sd.fallenAs) sd.fallenAs.pos = 1 - sd.fallenAs.pos;
		const a = sd.active[from], b = sd.active[to];
		sd.active[from] = b;
		sd.active[to] = a;
		if (sd.own) [this.order[from], this.order[to]] = [this.order[to], this.order[from]];
		const sa = id.side + SLOTS[from], sb = id.side + SLOTS[to];
		const ha = this.actedThisTurn.has(sa), hb = this.actedThisTurn.has(sb);
		this.actedThisTurn.delete(sa); this.actedThisTurn.delete(sb);
		if (ha) this.actedThisTurn.add(sb);
		if (hb) this.actedThisTurn.add(sa);
		const aa = this.aimed.get(sa), ab = this.aimed.get(sb); // (what each of the two chose goes with it)
		this.aimed.delete(sa); this.aimed.delete(sb);
		if (aa) this.aimed.set(sb, aa);
		if (ab) this.aimed.set(sa, ab);
		for (const [m, pos] of [[ma, to], [mb, from]]) if (m) m.position = pos;
		// the action being read stays its user's: the partner's own move comes from the slot the user left
		for (const act of [this.act, ...this.actStack]) {
			if (act && (act.slot === sa || act.slot === sb)) act.slot = act.slot === sa ? sb : sa;
		}
		if (tagsOf(p, 4).from === 'move: Ally Switch' && ma) ma.volatiles.set('allyswitch', vol('allyswitch')); // its counter
	}

	_detailschange(p) {
		const m = this._mon(p[2]);
		if (!m) return;
		const d = parseDetails(p[3]);
		const sp = species(d.species);
		m.speciesId = sp.id;
		m.baseSpeciesId = sp.id;
		m.types = sp.types.slice();
		m.addedType = '';
		m.weighthg = sp.weighthg;
		const sd = this.sides[parseIdent(p[2]).side];
		const st = this._ownStats(sd, m, sp.sp);
		if (st) m.maxhp = st.hp; // (Showdown keeps the HP)
		const ab = sp.sp.abilities && sp.sp.abilities['0'];
		if (ab && sp.sp.isMega) {
			this._setAbility(m, toID(ab)); // (its state starts again: Protean can change the type once more)
			m.baseAbility = m.ability;
		}
	}

	_x_formechange(p) {
		const m = this._mon(p[2]);
		if (!m) return;
		const sp = species(p[3]);
		m.speciesId = sp.id;
		m.types = sp.types.slice();
		m.addedType = '';
		m.weighthg = sp.weighthg;
		const sd = this.sides[parseIdent(p[2]).side];
		this._ownStats(sd, m, sp.sp);
		const tags = tagsOf(p, 4);
		if (tags.from && /ability:/.test(tags.from)) { /* ability stays */ }
	}

	_x_mega(p) {
		const id = parseIdent(p[2]);
		if (!id) return;
		const sd = this.sides[id.side];
		sd.megaUsed = true;
		for (const m of sd.mons.values()) m.canMega = '';
		const m = this._mon(p[2]);
		if (m) m.moveThisTurnResult = true;
	}

	_faint(p) {
		const id = parseIdent(p[2]);
		const m = this._mon(p[2]);
		if (!m) return;
		const sd = this.sides[id.side];
		sd.totalFainted = Math.min(100, sd.totalFainted + 1);
		m.hp = 0;
		m.pct = 0;
		m.mark = '';
		m.fainted = true;
		this._clearVolatile(m);
		m.onField = false;
		if (this.felled && this.felled.m === m) {
			m.timesAttacked++;
			m.attackedBy.push(this.felled.hit);
		}
		this.felled = null;
		// two shown under one name: the one still standing is the Pokémon of that name
		const other = id.pos === null || sd.own || sd.active[1 - id.pos] !== m.k ? null : this._at(sd, 1 - id.pos);
		if (other && other !== m && other.onField) {
			if (this.direct.hit(id.side + SLOTS[id.pos]) && this._isTheIllusion(sd, other, 1 - id.pos)) {
				this._stands(sd, m.k, m);
				sd.shadow = null;
				return;
			}
			this._stands(sd, m.k, other);
			sd.shadow = null;
			sd.active[id.pos] = null;
			sd.fallenAs = {k: m.k, m, pos: id.pos};
		}
		if (this.afterUpkeep) this._checkFainted(); // (Perish Song: a line after the turn's end, and maybe no request to me before the next)
	}

	// HP and status ---------------------------------------------------------------------------
	_hp(m, cond) {
		const c = parseHP(cond);
		if (!c) return;
		const sd = this.sides[this._sideOf(m)];
		if (c.fainted) {
			m.hp = 0; m.pct = 0; m.mark = ''; m.fainted = true;
			return;
		}
		m.fainted = false;
		if (sd.own) {
			m.hp = c.hp; m.maxhp = c.max;
			const h = shownHealth(c.hp, c.max);
			m.pct = h.pct; m.mark = h.mark;
		} else {
			m.pct = c.hp; m.mark = c.mark;
		}
		m.status = c.status;
	}

	_sideOf(m) {
		for (const s of SIDES) if (this.sides[s].mons.get(m.k) === m || (this.sides[s].shadow && this.sides[s].shadow.m === m)) return s;
		return null;
	}

	_x_damage(p) {
		const m = this._mon(p[2]);
		if (!m) return;
		const own = this.sides[this._sideOf(m)].own;
		const before = m.hp;
		this._hp(m, p[3]);
		const tags = tagsOf(p, 4);
		const a = this.act;
		const direct = (a && !tags.from && a.directDamage && this._isUser(p[2])) || tags.from === 'recoil'; // (Struggle)
		if (!direct) m.hurtThisTurn = !m.fainted;
		if (a && m.fainted && this._isUser(p[2])) a.userKo = tags.from || 'move';
		if (this.landing && this.landing.on === m && !tags.from) {
			const {mon, move} = this.landing;
			const side = this._sideOf(mon);
			this.landing = null;
			m.berryWeaken = false;
			if (!m.fainted) m.timesAttacked++;
			const slot = side + this._placeOf(mon);
			const hit = {source: mon, side, k: mon.k, move, slot, thisTurn: true, hit: true, damage: own && Number.isInteger(before) ? before - m.hp : 0};
			if (m.fainted) this.felled = {m, hit}; // (its record is made after the faint)
			else m.attackedBy.push(hit);
		} else if (a && a.move && !tags.from && !this._isUser(p[2])) {
			const t = this._tgt(p[2]);
			if (t) {
				t.dmgLines++;
				if (!fixedDamage(a.move)) m.berryWeaken = false; // Ripen's halving is spent (its onSourceModifyDamage)
				t.damage = own && Number.isInteger(before) ? before - m.hp : 0;
				// Fake Out always flinches what it hits (its 100% secondary) unless that is blocked
				if (a.move === 'fakeout' && !m.fainted && !['innerfocus', 'shielddust'].includes(m.ability) &&
					m.item !== 'covertcloak' && a.mon && a.mon.ability !== 'sheerforce') m.volatiles.set('flinch', vol('flinch'));
			}
		}
	}

	_x_heal(p) {
		const m = this._mon(p[2]);
		if (!m) return;
		const wasFainted = m.fainted;
		this._hp(m, p[3]);
		if (wasFainted && !m.fainted) m.status = ''; // Revival Blessing (its other state is kept)
	}

	_x_sethp(p) {
		const m = this._mon(p[2]);
		if (m) this._hp(m, p[3]);
	}

	_x_status(p) {
		const m = this._mon(p[2]);
		if (m) m.status = p[3];
	}

	_x_curestatus(p) {
		const m = this._mon(p[2]);
		if (m) m.status = '';
		else {
			// a benched Pokémon cured by Heal Bell / Aromatherapy ('p1: Name')
			const id = parseIdent(p[2]);
			if (id) {
				const sd = this.sides[id.side];
				const k = sd.names.get(id.name);
				if (k !== undefined && sd.mons.get(k)) sd.mons.get(k).status = '';
			}
		}
	}

	_x_cureteam(p) {
		const id = parseIdent(p[2]);
		if (!id) return;
		for (const m of this.sides[id.side].mons.values()) m.status = '';
	}

	// boosts ------------------------------------------------------------------------------------
	_boost(m, stat, delta) {
		const before = m.boosts[stat];
		m.boosts[stat] = Math.max(-6, Math.min(6, before + delta));
	}

	/** A self-targeted stat move whose boosts all changed nothing has failed (Showdown: boost() false, no effect). */
	_selfBoost(p, n) {
		const a = this.act;
		if (!a || !a.move || !this._isUser(p[2]) || tagsOf(p, 5).from) return;
		const mv = moveData(a.move);
		if (mv.category !== 'Status' || !mv.boosts || mv.target !== 'self') return;
		a.selfBoosts = (a.selfBoosts || 0) + 1;
		if (n !== 0) a.selfBoostChanged = true;
	}

	/** The same for another's stats (Charm at -6): the target that kept them all was not hit. */
	_targetBoost(p, n) {
		const a = this.act;
		if (!a || !boostsOnly(a.move) || this._isUser(p[2]) || tagsOf(p, 5).from) return;
		const t = this._tgt(p[2]);
		if (t && n !== 0) t.boosted = true;
	}

	_x_boost(p) {
		const m = this._mon(p[2]);
		if (!m) return;
		const n = Number(p[4]);
		this._selfBoost(p, n);
		this._targetBoost(p, n);
		this._boost(m, p[3], n);
		if (n > 0) m.statsRaisedThisTurn = true;
		if (this.act && this.act.mon === m && this.act.move === 'minimize') m.volatiles.set('minimize', vol('minimize'));
	}

	_x_unboost(p) {
		const m = this._mon(p[2]);
		if (!m) return;
		const n = Number(p[4]);
		this._selfBoost(p, n);
		this._targetBoost(p, n);
		this._boost(m, p[3], -n);
		if (n > 0) m.statsLoweredThisTurn = true;
	}

	_x_setboost(p) {
		const m = this._mon(p[2]);
		if (!m) return;
		if (Number(p[4]) > m.boosts[p[3]]) m.statsRaisedThisTurn = true; // (Belly Drum, Anger Point)
		m.boosts[p[3]] = Number(p[4]);
	}

	_x_clearboost(p) {
		const m = this._mon(p[2]);
		if (m) m.boosts = zeroBoosts();
	}

	_x_clearallboost() {
		for (const s of SIDES) for (const k of this.sides[s].active) {
			const m = k === null ? null : this.sides[s].mons.get(k);
			if (m) m.boosts = zeroBoosts();
		}
	}

	_x_clearpositiveboost(p) {
		const m = this._mon(p[2]);
		if (m) for (const b of BOOSTS) if (m.boosts[b] > 0) m.boosts[b] = 0;
	}

	_x_clearnegativeboost(p) {
		const m = this._mon(p[2]);
		if (m) for (const b of BOOSTS) if (m.boosts[b] < 0) m.boosts[b] = 0;
	}

	_x_invertboost(p) {
		const m = this._mon(p[2]);
		if (m) for (const b of BOOSTS) m.boosts[b] = -m.boosts[b] || 0;
	}

	_x_copyboost(p) {
		const a = this._mon(p[2]), b = this._mon(p[3]);
		if (!a || !b) return;
		a.boosts = {...b.boosts};
		this._copyCritBoosts(a, b);
	}

	_copyCritBoosts(m, from) {
		for (const id of COPIED) if (!from.volatiles.has(id)) m.volatiles.delete(id);
	}

	_x_swapboost(p) {
		const a = this._mon(p[2]), b = this._mon(p[3]);
		if (!a || !b) return;
		const stats = p[4] ? p[4].split(', ').map(s => s.trim()) : BOOSTS;
		for (const s of stats) {
			const t = a.boosts[s];
			a.boosts[s] = b.boosts[s];
			b.boosts[s] = t;
		}
	}

	// items and abilities ----------------------------------------------------------------------
	/** It holds this item, or an item that is hidden and could be this one. */
	_mayHold(m, item) {
		return m.itemKnown ? m.item === item : true;
	}

	/** The Pokémon no longer holds its item (Showdown's takeItem: no lastItem). */
	_loseItem(m) {
		m.itemLine = true;
		m.itemKnown = true;
		m.lostItem = m.onField;
		m.item = '';
		if (m.ability === 'unburden' && m.onField) m.volatiles.set('unburden', vol('unburden'));
	}

	/** Showdown's setItem. */
	_gainItem(m, item) {
		m.item = item;
		m.itemKnown = true;
		m.lostItem = false;
		m.itemLine = true;
		// setItem runs the new item's Start: a Choice item forgets the move that another Choice item locked in;
		// a Metronome item adds its volatile (kept as it is when already there)
		if (CHOICE.has(m.item)) m.volatiles.delete('choicelock');
		if (m.item === 'metronome' && m.onField && !m.volatiles.has('metronome')) {
			m.volatiles.set('metronome', {id: 'metronome', layers: null, stat: '', move: '', count: 0, multiplier: null});
		}
	}

	/** Showdown's setAbility on the field: the ability's own state starts again; what the old one kept up ends. */
	_setAbility(m, ability) {
		if (m.ability === 'unburden' && ability !== 'unburden') m.volatiles.delete('unburden');
		m.ability = ability;
		m.proteanUsed = false;
		m.abilityCounter = 0;
		m.berryWeaken = false;
		m.fallen = 0;
	}

	_x_enditem(p) {
		const m = this._mon(p[2]);
		if (!m) return;
		if (this.cudChew === p[2]) { // Cud Chew eats its last berry again: not the item it holds
			m.ateBerry = true;
			m.abilityCounter = 0;
			return;
		}
		if ('weaken' in tagsOf(p, 4)) return; // (the berry eaten on the lines before; Symbiosis may have given another item since)
		m.itemLine = true;
		m.itemKnown = true;
		m.lostItem = m.onField;
		const tags = tagsOf(p, 4);
		const item = toID(p[3]);
		if (this.traded && !tags.from) this.traded.set(p[2], item);
		if (tags.from === 'stealeat') {
			m.item = ''; // Bug Bite / Pluck: taken (no lastItem) and eaten by the attacker
			const eater = tags.of ? this._mon(tags.of) : null;
			if (eater) this._ate(eater, item);
		} else if (tags.from === 'move: Knock Off' || /^move: (Knock Off)$/.test(tags.from || '')) {
			m.item = ''; // (Showdown sets itemKnockedOff only in Gens 3-4)
		} else if (tags.from === 'move: Fling') {
			m.lastItem = item; // (Showdown's fling condition keeps it)
			m.item = '';
			// a berry is eaten by the one it hits, without a line that says so
			const hit = this.act && this.act.mon === m && DEX.items.get(item).isBerry ? [...this.act.targets.values()] : [];
			for (const t of hit) if (t.dmgLines > 0 && !t.sub) {
				this._ate(t.mon, item);
				this._chews(t.mon, item);
			}
		} else if ('eat' in tags) {
			m.lastItem = item;
			m.item = '';
			m.ateBerry = true;
			// (one eaten against a hit is spent on that hit: its '-damage' line comes after this one)
			this._ripen(m, item);
			this._chews(m, item);
		} else if (tags.from && /^move: (Thief|Covet|Trick|Switcheroo|Bug Bite|Pluck|Incinerate|Corrosive Gas)$/.test(tags.from)) {
			m.item = '';
		} else if ('silent' in tags && tags.from && /^move:/.test(tags.from)) {
			m.item = '';
		} else if (item === 'airballoon') {
			m.item = ''; // popped: Showdown clears the item directly (no lastItem)
		} else if (tags.from && !/gem/i.test(tags.from)) {
			m.item = ''; // taken (Pickpocket, Magician, moves): takeItem keeps no lastItem
		} else {
			m.lastItem = item;
			m.item = '';
		}
		if (m.ability === 'unburden' && m.onField) m.volatiles.set('unburden', vol('unburden'));
	}

	/** Recycle and Harvest give a Pokémon the last item it used again; Pickup, the one that another used this turn. */
	_lastItemBack(m, item, found) {
		if (!found) { m.lastItem = ''; return; }
		const from = SIDES.flatMap(s => [0, 1].map(pos => this._at(this.sides[s], pos)))
			.filter(x => x && x !== m && x.onField && x.lastItem === item);
		if (from.length) from[0].lastItem = '';
	}

	/** A berry another Pokémon held. */
	_ate(m, item) {
		if (DEX.items.get(item).onEat) m.ateBerry = true;
		this._ripen(m, item);
	}

	/** Ripen remembers a berry that weakens a type, for the next hit (its onEatItem). */
	_ripen(m, item) {
		if (m.ability === 'ripen' && !m.volatiles.has('gastroacid')) m.berryWeaken = DEX.items.get(item).isBerry && !!DEX.items.get(item).onSourceModifyDamage;
	}

	/** Cud Chew counts from the berry to the end of the next turn (one eaten as a turn ends: of the turn after it). */
	_chews(m, item) {
		if (m.ability !== 'cudchew' || m.volatiles.has('gastroacid') || !DEX.items.get(item).isBerry) return;
		m.chewsLate = !this.act && !this._othersPending();
		m.abilityCounter = m.chewsLate ? 1 : 2;
	}

	_x_item(p) {
		const m = this._mon(p[2]);
		if (!m) return;
		const tags = tagsOf(p, 4);
		if (tags.from && /^(move: (Trick|Switcheroo|Thief|Covet|Bestow|Recycle)|ability: (Harvest|Pickup|Pickpocket|Magician))$/.test(tags.from)) {
			if (this.traded && this.traded.get(p[2]) === toID(p[3])) return; // got and used up at once (White Herb), shown the other way round
			if (/Trick|Switcheroo/.test(tags.from) && (m.item || !m.itemKnown)) this._loseItem(m); // (its own was taken first)
			this._gainItem(m, toID(p[3]));
			if (LAST_ITEM_BACK.test(tags.from)) this._lastItemBack(m, toID(p[3]), tags.from === 'ability: Pickup');
			// stolen: not every way to take an item writes the victim's '-enditem' (Covet, Magician)
			const victim = tags.of && /^(move: (Thief|Covet)|ability: (Magician|Pickpocket))$/.test(tags.from) ? this._mon(tags.of) : null;
			if (victim && victim !== m && victim.item) this._loseItem(victim);
		} else if (!tags.from || /^ability: Frisk/.test(tags.from)) {
			// revealed (Air Balloon on entry, Frisk): the item is what it already was
			if (!m.item) m.item = toID(p[3]);
		}
	}

	_x_ability(p) {
		const m = this._mon(p[2]);
		if (!m) return;
		const tags = tagsOf(p, 5);
		const ab = toID(p[3]);
		if (tags.from && GIVES_ABILITY.test(tags.from)) this._setAbility(m, ab);
	}

	_x_endability(p) {
		const m = this._mon(p[2]);
		if (m) m.volatiles.set('gastroacid', vol('gastroacid'));
	}

	_x_transform(p) {
		const m = this._mon(p[2]);
		const t = this._mon(p[3]);
		if (!m || !t) return;
		m.transformed = true;
		m.speciesId = t.speciesId;
		m.types = t.types.slice();
		m.boosts = {...t.boosts};
		m.moves = this.hidden && this._sideOf(t) === this.foe && !t.transformed ? t.shMoves.slice() : t.moves.slice();
		this._setAbility(m, t.ability);
		m.statsMoved = true;
		m.stats = t.stats ? {...t.stats} : null;
		m.weighthg = t.weighthg;
		m.addedType = t.addedType;
		m.timesAttacked = t.timesAttacked;
		this._copyCritBoosts(m, t);
	}

	/** The types a '-start|X|typechange' line gives. Reflect Type names none, only whose they are ('[of]' its target). */
	_newTypes(m, p, tags) {
		if (p[4] && !p[4].startsWith('[')) return {types: p[4].split('/'), added: ''};
		const t = tags.of ? this._mon(tags.of) : null;
		if (!t) return {types: m.types, added: m.addedType};
		const types = t.types.filter(x => x !== '???' && !(x === 'Flying' && t.volatiles.has('roost')));
		return {types: types.length ? types : ['Normal'], added: t.addedType};
	}

	// volatiles ---------------------------------------------------------------------------------
	_x_start(p) {
		const m = this._mon(p[2]);
		if (!m) return;
		const eff = p[3];
		const tags = tagsOf(p, 4);
		const raw = String(eff);
		if (raw === 'typechange') {
			if ('silent' in tags && !tags.from) return; // nextTurn's re-announcement of the shown types
			const {types, added} = this._newTypes(m, p, tags);
			m.types = types;
			m.addedType = added; // (Showdown's setType drops an added type)
			if (tags.from && /ability: (Protean|Libero)/.test(tags.from)) m.proteanUsed = true;
			return;
		}
		if (raw === 'typeadd') { m.addedType = p[4]; return; }
		const pm = /^perish(\d)$/.exec(raw);
		if (pm) { m.volatiles.set('perishsong', vol('perishsong', {duration: 4})); return; }
		const fm = /^fallen(\d)$/.exec(raw);
		if (fm) { m.fallen = Number(fm[1]); return; }
		const pq = /^(protosynthesis|quarkdrive)(atk|def|spa|spd|spe)$/.exec(raw);
		if (pq) { m.volatiles.set(pq[1], vol(pq[1], {stat: pq[2]})); return; }
		const sm = /^[Ss]tockpile(\d)$/.exec(raw);
		if (sm) { m.volatiles.set('stockpile', vol('stockpile', {layers: Number(sm[1])})); return; }
		const id = effectId(raw);
		if (!id) return;
		if (id === 'futuresight' || id === 'doomdesire') { // waits on the target's slot; nothing on its user
			const at = this.act && this._isUser(p[2]) && this.act.mainTarget ? parseIdent(this.act.mainTarget) : null;
			if (at && at.pos !== null) this.sides[at.side].future[at.pos] = {mon: m, move: id};
			return;
		}
		if (id === 'slowstart') { m.abilityCounter = 5; m.slowStopped = false; return; } // (kept in the ability's state, not a volatile)
		if (id === 'disable') { m.volatiles.set('disable', vol('disable', {move: toID(p[4])})); return; }
		if (id === 'encore') {
			m.volatiles.set('encore', vol('encore', {move: m.lastMove || ''}));
			return;
		}
		if (id === 'confusion' && 'fatigue' in tags) {
			m.volatiles.delete('lockedmove');
			if (this.act && this.act.mon === m) this.act.tired = true;
		}
		// (Smack Down: one in the air comes down, its move is over)
		if (id === 'smackdown') for (const v of ['fly', 'bounce', 'twoturnmove', 'magnetrise', 'telekinesis']) m.volatiles.delete(v);
		const cur = m.volatiles.get(id);
		if (cur) return;
		m.volatiles.set(id, vol(id));
		if (id === 'powertrick') swapAttackDefense(m);
	}

	_x_end(p) {
		const m = this._mon(p[2]);
		if (!m) return;
		const raw = String(p[3]);
		const pq = /^(protosynthesis|quarkdrive)/.exec(toID(raw));
		if (pq) { m.volatiles.delete(pq[1]); return; }
		if (/^[Ss]tockpile$/.test(raw)) { m.volatiles.delete('stockpile'); return; }
		if (raw === 'typechange') { // Mimicry when its terrain ends
			m.types = species(m.baseSpeciesId).types.slice();
			m.addedType = '';
			return;
		}
		let id = effectId(raw);
		if (id === 'illusion') return;
		if (id === 'slowstart') { // (stopped before its last turn: the count stays where it is)
			if (p.includes('[silent]')) m.slowStopped = true;
			else m.abilityCounter = 0;
			return;
		}
		if (/^perish/.test(id)) id = 'perishsong';
		// the line names the move (Infestation); Octolock's has the same tag
		if (p.includes('[partiallytrapped]') && id !== 'octolock') id = 'partiallytrapped';
		if (id === 'powertrick' && m.volatiles.has(id)) swapAttackDefense(m);
		if (id === 'futuresight' || id === 'doomdesire') { // it lands now, a hit of the one that used it
			this._endAction();
			const {side, pos} = parseIdent(p[2]);
			const from = this.sides[side].future[pos];
			if (from) this.landing = {...from, on: m};
			this.sides[side].future[pos] = null;
			return;
		}
		m.volatiles.delete(id);
	}

	_raiseStall(m) {
		const st = m.volatiles.get('stall');
		if (st) st.duration = 2;
		else m.volatiles.set('stall', vol('stall', {duration: 2}));
	}

	_x_singleturn(p) {
		const m = this._mon(p[2]);
		if (!m) return;
		const id = effectId(p[3]);
		if (id === 'instruct') { this.instructed = p[2].slice(0, 3); return; }
		if (PROTECT_SIDE.has(id)) {
			const sd = this.sides[parseIdent(p[2]).side];
			sd.conditions.set(id, {turns: 1, layers: null});
			// Wide Guard and Quick Guard raise the user's stall counter when they work (onHitSide), as Protect does
			if (id === 'wideguard' || id === 'quickguard') this._raiseStall(m);
			return;
		}
		if ((id === 'protect' || id === 'endure') && this.act && this.act.move) {
			const v = protectVolatile(this.act.move) || id;
			m.volatiles.set(v, vol(v, {duration: 1}));
			if (this.act.stalling) this._raiseStall(m);
			return;
		}
		if (id === 'helpinghand') {
			const cur = m.volatiles.get('helpinghand');
			if (cur) { cur.multiplier = Math.trunc(cur.multiplier * 1.5); return; }
			m.volatiles.set('helpinghand', vol('helpinghand', {duration: 1, multiplier: 6144}));
			return;
		}
		m.volatiles.set(id, vol(id, {duration: durationOf(id)}));
	}

	_x_singlemove(p) {
		const m = this._mon(p[2]);
		if (!m) return;
		const id = effectId(p[3]);
		m.volatiles.set(id, vol(id));
	}

	_x_activate(p) {
		const m = this._mon(p[2]);
		const eff = String(p[3] || '');
		const id = effectId(eff);
		const tags = tagsOf(p, 4);
		if (!m) return;
		if (id === 'trapped') {
			// by the move's user; Jaw Lock's user by its target; a Pokémon that traps itself (No Retreat) by nobody
			const a = this.act;
			const by = !a || !a.move ? null : a.mon !== m ? a.mon : a.move === 'jawlock' ? a.mainMon : null;
			m.volatiles.set('trapped', {...vol('trapped'), by});
			if (by) this._trapperOf(by);
			return;
		}
		if (eff in STAT_MIXES) {
			const o = tags.of ? this._mon(tags.of) : null;
			if (o) mixStats(m, o, STAT_MIXES[eff]);
			return;
		}
		if (eff === 'ability: Dancer') { // it dances at once: a move of its own that takes no action
			this._endAction();
			const at = parseIdent(p[2]);
			m.activeMoveActions++;
			m.volatiles.delete('destinybond');
			this.act = Object.assign(this._newAct(at.side + SLOTS[at.pos], at.side, m.k, m), {extra: true});
			return;
		}
		if (/^move: (Bind|Wrap|Fire Spin|Whirlpool|Sand Tomb|Clamp|Infestation|Magma Storm|Snap Trap|Thunder Cage)$/.test(eff)) {
			m.volatiles.set('partiallytrapped', vol('partiallytrapped'));
			return;
		}
		if (eff === 'move: Lock-On') { m.volatiles.set('lockon', vol('lockon', {duration: 2})); return; } // its user's
		const other = tags.of ? this._mon(tags.of) : null;
		if (eff === 'Skill Swap') { // the user's new ability and the other's; not named between allies
			if (!other) return;
			const [a, b] = p[4] ? [toID(p[4]), toID(p[5])] : [other.ability, m.ability];
			this._setAbility(m, a);
			this._setAbility(other, b);
			m.swapped = other.swapped = true;
			return;
		}
		if (eff === 'ability: Mummy' || eff === 'ability: Lingering Aroma') { // the one that touched it takes the ability
			const hit = this._mon(p[4]);
			if (hit) this._setAbility(hit, id);
			return;
		}
		if (eff === 'ability: Symbiosis') { // the holder's item goes to its ally
			this._loseItem(m);
			if (other) this._gainItem(other, toID(p[4]));
			return;
		}
		if (eff === 'move: Trick') { this.traded = new Map(); return; } // (Switcheroo's line says Trick too)
		if (eff === 'ability: Cud Chew') { this.cudChew = p[2]; return; }
		if (eff === 'move: Gravity') { // it comes down, its move with it
			if (m.volatiles.has('fly') || m.volatiles.has('bounce')) for (const v of ['fly', 'bounce', 'twoturnmove']) m.volatiles.delete(v);
			m.volatiles.delete('magnetrise');
			m.volatiles.delete('telekinesis');
			return;
		}
		if (eff === 'move: Feint' || p[4] === '[broken]') { // its protection is gone (Showdown's hitStepBreakProtect)
			for (const v of PROTECTS) m.volatiles.delete(v);
			m.volatiles.delete('stall');
			for (const v of PROTECT_SIDE) this.sides[parseIdent(p[2]).side].conditions.delete(v);
			return;
		}
		if (id === 'commander') { // the Dondozo it went into is marked too, for as long as that one stays
			m.volatiles.set('commanding', vol('commanding'));
			if (other) other.volatiles.set('commanded', vol('commanded'));
		}
	}

	_x_prepare(p) {
		const m = this._mon(p[2]);
		if (!m) return;
		const mv = toID(p[3]);
		if (mv === 'chillyreception') return; // (shown before the move, which got it ready; it is not a charge)
		m.volatiles.set(mv, vol(mv));
		m.volatiles.set('twoturnmove', vol('twoturnmove', {duration: 2, move: mv}));
		if (this.act && this._isUser(p[2])) this.act.charging = true;
	}

	_x_mustrecharge(p) {
		const m = this._mon(p[2]);
		if (m) m.volatiles.set('mustrecharge', vol('mustrecharge', {duration: 2}));
	}

	// field and sides ---------------------------------------------------------------------------
	_x_weather(p) {
		const w = toID(p[2]);
		const tags = tagsOf(p, 3);
		if ('upkeep' in tags) return;
		if (!w || w === 'none') { this.field.weather = ''; this.field.weatherTurns = null; return; }
		this.field.weather = w;
		this.field.weatherTurns = this._fieldDuration(w, tags);
		this.field.weatherUnsure = this.unsure;
	}

	/** An effect's turns. this.unsure: its setter's item is hidden and could make it last longer. */
	_fieldDuration(id, tags) {
		this.unsure = false;
		const c = DEX.conditions.get(id);
		if (!c || !c.exists) return null;
		let d = Number.isInteger(c.duration) ? c.duration : null;
		const of = tags.of ? this._mon(tags.of) : null;
		const src = of || (this.act ? this.sides[this.act.side].mons.get(this.act.k) : null);
		const EXT = {raindance: 'damprock', sunnyday: 'heatrock', sandstorm: 'smoothrock', snowscape: 'icyrock', hail: 'icyrock',
			electricterrain: 'terrainextender', grassyterrain: 'terrainextender', psychicterrain: 'terrainextender',
			mistyterrain: 'terrainextender', reflect: 'lightclay', lightscreen: 'lightclay', auroraveil: 'lightclay'};
		if (d !== null && EXT[id] && src && src.item === EXT[id] && !this._ignoresItem(src)) d = 8;
		else if (d !== null && EXT[id] && src && !src.itemKnown) this.unsure = true;
		if (id === 'desolateland' || id === 'primordialsea' || id === 'deltastream') d = null;
		return d;
	}

	_ignoresItem(m) {
		return m.ability === 'klutz' || m.volatiles.has('embargo') || this.field.pseudo.has('magicroom');
	}

	_x_fieldstart(p) {
		const id = effectId(p[2]);
		const tags = tagsOf(p, 3);
		if (/terrain$/.test(id)) {
			this.field.terrain = id;
			this.field.terrainTurns = this._fieldDuration(id, tags);
			this.field.terrainUnsure = this.unsure;
		} else {
			this.field.pseudo.set(id, this._fieldDuration(id, tags));
		}
	}

	_x_fieldactivate(p) {
		if (p[2] === 'move: Fairy Lock') this.field.pseudo.set('fairylock', this._fieldDuration('fairylock', {}));
	}

	_x_fieldend(p) {
		const id = effectId(p[2]);
		if (/terrain$/.test(id)) { if (this.field.terrain === id) { this.field.terrain = ''; this.field.terrainTurns = null; } }
		else this.field.pseudo.delete(id);
	}

	_x_sidestart(p) {
		const s = String(p[2]).slice(0, 2);
		const sd = this.sides[s];
		if (!sd) return;
		const id = effectId(p[3]);
		const cur = sd.conditions.get(id);
		if (cur && (id === 'spikes' || id === 'toxicspikes')) { cur.layers++; return; }
		const layers = id === 'spikes' || id === 'toxicspikes' ? 1 : null;
		let turns = this._fieldDuration(id, tagsOf(p, 4));
		if (id === 'tailwind' || PROTECT_SIDE.has(id)) turns = durationOf(id);
		sd.conditions.set(id, this.unsure ? {turns, layers, unsure: true} : {turns, layers});
	}

	_x_sideend(p) {
		const s = String(p[2]).slice(0, 2);
		const sd = this.sides[s];
		if (sd) sd.conditions.delete(effectId(p[3]));
	}

	_x_swapsideconditions() {
		const a = this.sides.p1.conditions, b = this.sides.p2.conditions;
		for (const id of COURT_CHANGE) {
			const x = a.get(id), y = b.get(id);
			a.delete(id);
			b.delete(id);
			if (y) a.set(id, y);
			if (x) b.set(id, x);
		}
	}

	// moves --------------------------------------------------------------------------------------
	/** The target record of the move action being read (created on first mention). */
	_tgt(ident) {
		const id = parseIdent(ident);
		if (!id || !this.act) return null;
		const m = this._mon(id);
		if (!m) return null;
		const key = id.side + ':' + m.k;
		let t = this.act.targets.get(key);
		if (!t) {
			t = {key, side: id.side, mon: m, slot: id.pos === null ? null : id.side + SLOTS[id.pos], damage: 0, dmgLines: 0,
				failed: false, neutral: false, sub: false};
			this.act.targets.set(key, t);
		}
		return t;
	}

	/** What a line inside a move action says about the move's outcome on each target (Showdown's hit steps). */
	_actNote(cmd, p) {
		const a = this.act;
		if (!a.move) {
			// before the move line: the action's Pokémon could not move (Showdown: BeforeMove failed, result false)
			if (cmd === 'cant' || (cmd === '-damage' && /confusion/.test(p[4] || ''))) a.cant = true;
			if (cmd === 'cant' && p[3] === 'recharge') a.recharge = true;
			return;
		}
		if (a.ended) return;
		const tags = tagsOf(p, 3);
		if (EFFECT_LINES.has(cmd) && p[2] && !this._isUser(p[2]) && !/^(item|ability): /.test(tagsOf(p, 3).from || '')) {
			const t = this._tgt(p[2]);
			if (t && !(cmd === '-activate' && (PROTECTS.has(effectId(p[3])) || FAIL_ACTIVATE.has(effectId(p[3]))))) t.effect = true;
		} else if (p[2] && this._isUser(p[2]) && /^-(ability|start|copyboost|swapboost|transform|activate)$/.test(cmd) && !/^(item|ability): /.test(tags.from || '')) {
			// a move that shows its effect on the user, naming the target (Role Play, Reflect Type, Skill Swap, Psych Up, Power Swap,
			// Transform)
			const at = /^-(copyboost|swapboost|transform)$/.test(cmd) ? p[3] : a.move === 'conversion2' ? a.mainTarget : tags.of;
			const t = at && !this._isUser(at) ? this._tgt(at) : null;
			if (t) t.effect = true;
		}
		switch (cmd) {
		case '-block': {
			const t = this._tgt(p[2]);
			if (BLOCKING_VEILS.has(effectId(p[3])) && moveData(a.move).category === 'Status') {
				if (this._isUser(p[2])) a.failed = true; // (Rest)
				else if (t) t.failed = true;
			}
			break;
		}
		case '-immune': case '-miss': {
			const t = this._tgt(cmd === '-miss' ? p[3] || p[2] : p[2]);
			if (t && t.boosted) break; // Swagger on one that cannot be confused: its Attack rose
			// not the move: the Intimidate it gave (Role Play, Skill Swap), or the status that Synchronize sent back
			if (cmd === '-immune' && (a.intimidates || (t && t.dmgLines > 0))) break;
			if (t) t.failed = true; else a.failed = true;
			break;
		}
		case '-fail': {
			const eff = String(p[3] || '');
			if (a.stalling && this._isUser(p[2]) && this._othersPending()) a.mon.volatiles.delete('stall');
			if (a.move === 'allyswitch' && this._isUser(p[2])) { // nobody to trade with: counted; its chance failed: cleared
				if (eff === 'move: Ally Switch') a.mon.volatiles.set('allyswitch', vol('allyswitch'));
				else a.mon.volatiles.delete('allyswitch');
			}
			const mv = moveData(a.move);
			if (a.move === 'corrosivegas') { // (on one without an item: it was hit all the same)
				const t = this._tgt(p[2]);
				if (t) t.effect = true;
				break;
			}
			if (a.move === 'allyswitch' && eff === 'move: Ally Switch') break; // (its onHit gives NOT_FAIL)
			// a status that did not come back to the user (Synchronize)
			if (eff && DEX.conditions.get(eff).effectType === 'Status' && p[2] && this._isUser(p[2]) && mv.target !== 'self') break;
			if (/^move: /.test(eff) && effectId(eff) === mv.id && p[2] && this._isUser(p[2]) && !('weak' in tagsOf(p, 4)) &&
				mv.id !== 'substitute' && mv.id !== 'shedtail') {
				a.neutral = true; // the move's own TryMove check (Double Shock: null)
				if (mv.onTryMove) this._metronomeUndo(a);
				break;
			}
			// the weather's TryMove check (Primordial Sea, Desolate Land): before the Metronome item's
			if (/^(Primordial Sea|Desolate Land)$/.test(tagsOf(p, 4).from || '') && p[2] && this._isUser(p[2])) this._metronomeUndo(a);
			if (eff === 'unboost') { // a stat drop stopped (Clear Body): the move itself went through, unless it is all it does
				const t = p[2] && !this._isUser(p[2]) ? this._tgt(p[2]) : null;
				if (t && !boostsOnly(a.move)) t.effect = true;
				break;
			}
			if (!eff && p[2] && this._isUser(p[2]) && this._intoSubstitute(a, mv)) { a.worked = true; break; }
			if (eff === 'heal' && a.move === 'rest') { a.failed = true; break; } // Rest at full HP does nothing
			if (eff === 'heal' && !a.still) break; // a heal move's own check (Synthesis: NOT_FAIL), not the generic one
			const t = p[2] && !this._isUser(p[2]) ? this._tgt(p[2]) : null;
			if (t) t.failed = true; else a.failed = true;
			break;
		}
		case '-activate': {
			const id = effectId(p[3]);
			if (id === 'powder' && p[2] && this._isUser(p[2])) this._metronomeUndo(a); // Powder's TryMove (priority -1)
			const t = this._tgt(p[2]);
			if (PROTECTS.has(id)) { if (t) t.neutral = true; else a.neutral = true; }
			else if (FAIL_ACTIVATE.has(id) && t && !t.boosted) { t.failed = true; t.effect = false; }
			else if (id === 'substitute' && t && 'damage' in tagsOf(p, 4)) t.sub = true;
			break;
		}
		case '-end': {
			// the hit that breaks a Substitute (a Pokémon's own ends only as it leaves)
			if (effectId(p[3]) === 'substitute' && moveData(a.move).category !== 'Status') {
				const t = this._isUser(p[2]) ? null : this._tgt(p[2]);
				if (t) t.sub = true;
			}
			break;
		}
		case 'cant': {
			// a move blocked by an ability on the target side (Queenly Majesty, Dazzling, Armor Tail): '[of]' the user
			const of = tagsOf(p, 4).of;
			if (of && this._isUser(of)) a.failed = true;
			// stopped at TryMove before the Metronome item's step: by an ability ([of] the user: Damp, Dazzling, Armor
			// Tail) or by the move's own check (Pollen Puff under Heal Block, Shell Trap not hit)
			if ((of && this._isUser(of)) || (!of && p[2] && this._isUser(p[2]))) this._metronomeUndo(a);
			break;
		}
		case '-ability': {
			// an ability that takes the move in and boosts instead (Lightning Rod, Storm Drain, Motor Drive, Sap Sipper...)
			if (toID(p[3]) === 'intimidate') a.intimidates = true;
			if (tags.from === 'move: Doodle' && a.mainTarget && !this._isUser(a.mainTarget)) this._tgt(a.mainTarget).effect = true;
			if (ABSORB_BOOST.has(toID(p[3]))) { const t = this._tgt(p[2]); if (t) t.failed = true; }
			break;
		}
		case '-start': {
			if (p[3] === 'confusion' && boostsOnly(a.move)) { const t = this._tgt(p[2]); if (t) t.boosted = true; } // (Swagger at +6)
			if (/^ability: Flash Fire$/.test(p[3] || '')) { const t = this._tgt(p[2]); if (t) t.failed = true; }
			break;
		}
		case '-heal': {
			if (/^ability: (Water Absorb|Volt Absorb|Earth Eater|Dry Skin)$/.test(tags.from || '')) {
				const t = this._tgt(p[2]); if (t) t.failed = true;
			}
			break;
		}
		case '-hitcount': a.hitcount = Number(p[3]) || 0; break;
		case 'move': {
			const from = tagsOf(p, 4).from || '';
			// a move the user's own move calls (Copycat, Sleep Talk, Me First): Showdown's useMove on the same user; what comes of
			// it is what came of the action
			if (this._isUser(p[2]) && /^move: /.test(from) && effectId(from) === a.move && moveData(a.move).callsMove) {
				this.act = Object.assign(this._newAct(a.slot, a.side, a.k, a.mon), {extra: a.extra, called: true});
				this._setMove(this.act, a.mon, toID(p[3]), p, tagsOf(p, 4));
				break;
			}
			// bounced back (Magic Bounce, Magic Coat): the target's TryHit gives null, which Showdown counts as a failure; snatched:
			// so is the PrepareHit of the one it was taken from
			if (/^(ability: Magic Bounce|move: (Magic Coat|Snatch))$/.test(from)) {
				const t = this._tgt(p[2]);
				if (t) t.failed = true;
				a.failed = true;
				// the lines that follow belong to the bounced move, used by the bouncer (Showdown's useMove: it sets
				// the bouncer's move result and makes its own 'attacked by' records)
				const id = parseIdent(p[2]);
				const bm = this._mon(id);
				if (bm && id.pos !== null) {
					this.actStack.push(a);
					this.act = this._newAct(id.side + SLOTS[id.pos], id.side, bm.k, bm);
					this._setMove(this.act, bm, toID(p[3]), p, tagsOf(p, 4));
					this.act.bounced = true;
				}
			}
			break;
		}
		case '-anim': {
			// a charge move that fires at once (Solar Beam in sun, Electro Shot in rain): no charge turn
			if (a.charging && this._isUser(p[2])) {
				a.charging = false;
				a.mon.volatiles.delete(a.move);
				a.mon.volatiles.delete('twoturnmove');
				if (!a.mainTarget && p[4] && parseIdent(p[4])) { a.mainTarget = p[4]; a.mainMon = this._mon(p[4]); if (!this._isUser(p[4])) this._tgt(p[4]); }
			}
			break;
		}
		default:
		}
	}

	/**
	 * A status move of `mv`'s kind that a Substitute stopped: '-fail' on its user, and Showdown counts it as one that worked
	 * (the Substitute's onTryPrimaryHit gives null, which the hit loop does not take for a failure). The line hides the target,
	 * so one of the opponent's that failed for another reason beside a Substitute is taken for this too; it is taken to be aimed
	 * at the bot's side.
	 */
	_intoSubstitute(a, mv) {
		if (!a.still || mv.category !== 'Status' || mv.flags.bypasssub || NO_HIT_LOOP.has(mv.target)) return false;
		if (a.mon.ability === 'infiltrator' && mv.infiltrates !== false) return false;
		const aimed = this.aimed.get(a.slot);
		const there = x => this._at(this.sides[x.slice(0, 2)], SLOTS.indexOf(x[2]));
		// (one aimed at an opponent that is gone goes to the other one)
		const chosen = aimed && aimed.move === mv.id && aimed.target ? aimed.target : null;
		const left = chosen && chosen[1] !== a.slot[1] ? [chosen, chosen.slice(0, 2) + (chosen[2] === 'a' ? 'b' : 'a')].filter(x => {
			const m = there(x);
			return m && m.onField && !m.fainted;
		}) : [chosen];
		const slots = chosen ? left.slice(0, 1) : SIDES.flatMap(s => [s + 'a', s + 'b']).filter(x => x[1] !== a.slot[1]);
		return slots.some(x => {
			const m = there(x);
			return !!m && m.onField && !m.fainted && m.volatiles.has('substitute');
		});
	}

	/** Whether another Pokémon still has a move to make this turn (Showdown's queue.willAct()). */
	_othersPending() {
		for (const s of SIDES) {
			const sd = this.sides[s];
			for (let i = 0; i < sd.active.length; i++) {
				const k = sd.active[i];
				const m = k === null ? null : this._at(sd, i);
				const slot = s + SLOTS[i];
				if (m && m.onField && !m.fainted && !this.actedThisTurn.has(slot) && !(this.act && this.act.slot === slot)) return true;
			}
		}
		return false;
	}

	_isUser(ident) {
		const id = parseIdent(ident);
		return !!id && this.act && id.side === this.act.side && this._k(id) === this.act.k;
	}

	/** Ends the move action being read: its result (Showdown's moveThisTurnResult), the 'attacked by' records and the
	 * hit counts (Rage Fist) on its targets. */
	_endAction() {
		while (this.actStack.length) {
			this._endOne();
			this.act = this.actStack.pop();
		}
		this._endOne();
	}

	_endOne() {
		const a = this.act;
		if (!a) return;
		this.act = null;
		const m = a.mon;
		if (!m) return;
		if (a.move === 'beakblast') m.volatiles.delete('beakblast'); // (its onAfterMove)
		if (a.charging) this._metronomeUndo(a); // a charge turn: the move's TryMove gives null before the item's step
		if (!a.move) {
			if (a.cant) {
				m.moveThisTurnResult = a.recharge || m.fainted ? null : false; // (mustrecharge's BeforeMove gives null; so does a faint)
				const two = m.volatiles.get('twoturnmove');
				if (two) { // the charged move is aborted (twoturnmove onMoveAborted, then its onEnd)
					m.volatiles.delete('twoturnmove');
					if (two.move) m.volatiles.delete(two.move);
				}
			}
			return;
		}
		const mv = moveData(a.move);
		const user = a.side + ':' + a.k;
		const targets = [...a.targets.values()].filter(t => t.key !== user);
		let result;
		if (a.notarget || a.failedEarly) result = false;
		else if (a.worked && !targets.some(t => t.boosted || t.effect)) result = true;
		else if (NO_HIT_LOOP.has(mv.target)) {
			if (a.selfBoosts && !a.selfBoostChanged) a.failed = true;
			result = a.failed ? false : a.neutral ? null : true;
		} else {
			let positive, listed;
			const userTarget = !!a.mainMon && a.mainMon === m;
			// one whose stats all stayed as they were (Charm at -6, Clear Body): Showdown's boost() did nothing
			if (boostsOnly(mv.id)) for (const t of targets) if (!t.boosted && !t.neutral) t.failed = true;
			if (a.spread !== null) {
				// '[spread]' lists the targets left after the hit steps (the move's result); a target whose effect then
				// failed (Life Dew on a full-HP ally) gets no record
				listed = targets.filter(t => t.slot && a.spread.includes(t.slot));
				if (a.spread.includes(a.slot)) listed.push({self: true});
				positive = listed.filter(t => !t.self && !t.failed);
			} else {
				const main = a.mainMon ? this._sideOf(a.mainMon) + ':' + a.mainMon.k : null;
				positive = targets.filter(t => !t.failed && !t.neutral &&
					(t.dmgLines > 0 || t.sub || (t.key === main && !mv.smartTarget)));
				if (a.failed || a.neutral) positive = positive.filter(t => t.dmgLines > 0 || t.sub);
				listed = positive.slice();
				if (userTarget && !a.failed && !a.neutral) listed.push({self: true});
			}
			const anyFail = a.failed || targets.some(t => t.failed);
			result = listed.length ? true : anyFail ? false : null;
			if (a.worked) result = true;
			if (a.charging) result = null;
			// the per-target records Showdown makes after the hit loop (gotAttacked; Rage Fist's count)
			for (const t of positive) {
				if (t.sub && !t.dmgLines) continue;
				if (!t.dmgLines && !t.effect) continue; // nothing happened to it (Pollen Puff on a full-HP ally: NOT_FAIL)
				const hitNum = mv.category !== 'Status' && t.dmgLines > 0;
				const tm = t.mon; // (a target that fainted from the hit still gets the record: it is made after the faint)
				if (!tm.onField && !tm.fainted) continue; // dragged out (Whirlwind): the switch-out cleared it
				tm.attackedBy.push({source: m, side: a.side, k: a.k, move: mv.id, slot: a.slot, thisTurn: true, hit: hitNum,
					damage: hitNum ? t.damage : 0});
				if (hitNum) tm.timesAttacked += a.hitcount !== null && !mv.smartTarget ? a.hitcount : t.dmgLines;
			}
			if (mv.self && mv.self.volatileStatus === 'lockedmove') this._rampage(a, m, mv, result);
		}
		// a user that fainted inside its move (Rocky Helmet, Rough Skin: in the hit loop, whose faints are resolved before
		// the result is set) keeps the result; one that fainted after it (recoil, Life Orb) was cleared afterwards
		if (!m.fainted && !m.onField) return; // dragged out during its own action (Red Card): switching out cleared it
		// (High Jump Kick's crash, Steel Beam's cost: the line names the move)
		if (!m.fainted || !/^(Recoil|recoil|item: Life Orb|[a-z]+)$/.test(a.userKo || '') || a.userKo === 'move') m.moveThisTurnResult = result;
	}

	/**
	 * Outrage and the like: two or three turns, then confusion (lockedmove). One that did not hit ends it at once
	 * (onAfterMove). Its last turn is shown by the confusion; where that is kept off (Own Tempo) only by the third turn.
	 */
	_rampage(a, m, mv, result) {
		const cur = m.volatiles.get('lockedmove');
		const turns = cur ? cur.turns + 1 : 1;
		if (result !== true || a.tired || m.fainted || turns >= 3) m.volatiles.delete('lockedmove');
		else m.volatiles.set('lockedmove', {...vol('lockedmove', {move: mv.id, duration: 2}), turns});
	}

	_tgtKey(ident) {
		const id = parseIdent(ident);
		if (!id) return null;
		const k = this._k(id);
		return k === null ? null : id.side + ':' + k;
	}

	/** A line that starts a Pokémon's move action (before Showdown runs it): call onMoveAction with the input then. */
	_maybeActionStart(cmd, p, line) {
		let ident = null;
		if (cmd === 'move') {
			const tags = tagsOf(p, 4);
			if (!ownMove(tags, toID(p[3]))) return;
			ident = p[2];
		} else if (cmd === 'cant') {
			if (tagsOf(p, 4).of) return; // blocked by the target's ability (Queenly Majesty): part of the user's action
			ident = p[2];
		}
		else if (cmd === '-activate' && (p[3] === 'confusion' || p[3] === 'move: Attract')) ident = p[2]; // (shown before it moves)
		else if (cmd === '-curestatus' && RESTORE_STATUS.has(p[3]) && p[4] === '[msg]') {
			if (this.eating === p[2]) return; // (its berry cured it)
			// thawed or woken at the start of its own move (not thawed by a hit of a Fire move or a thawing move inside
			// another Pokémon's move: Showdown's frz onDamagingHit)
			if (this.act && this.act.move && p[3] === 'frz') {
				const key = this._tgtKey(p[2]);
				const t = key ? this.act.targets.get(key) : null;
				const mv = moveData(this.act.move);
				if (t && t.dmgLines > 0 && (mv.thawsTarget || (mv.type === 'Fire' && mv.category !== 'Status'))) return;
			}
			// (Uproar wakes everyone on the field before it hits)
			if (this.act && this.act.move === 'uproar' && p[3] === 'slp' && ['move', '-curestatus'].includes(this.lastCmd)) return;
			ident = p[2];
		} else if (cmd === '-formechange' && /^aegislash/.test(toID(p[3]))) ident = p[2]; // Stance Change, before its move
		else return;
		const id = parseIdent(ident);
		if (!id || id.pos === null) return;
		const slot = id.side + SLOTS[id.pos];
		const real = this.actStack.length ? this.actStack[0] : this.act; // (not a bounced move inside it)
		if (real && real.slot === slot && (!real.extra || !real.move)) return; // the same action goes on
		if (this.instructed === slot) { // Instruct: the move again, beside the action of its own it had or still has
			this.instructed = null;
			this._endAction();
			const im = this._at(this.sides[id.side], id.pos);
			if (!im) return;
			im.activeMoveActions++;
			im.volatiles.delete('destinybond');
			this.act = Object.assign(this._newAct(slot, id.side, im.k, im), {extra: true});
			return;
		}
		if (this.actedThisTurn.has(slot)) return;
		this._endAction();
		const k = this.sides[id.side].active[id.pos];
		const m = this._at(this.sides[id.side], id.pos);
		if (cmd === 'cant' && p[3] === 'flinch' && m) m.volatiles.set('flinch', vol('flinch')); // added unseen by the hit
		// Counter, Mirror Coat and Chilly Reception are got ready at the turn's start, which no line shows: their own action does
		if (cmd === 'move' && COUNTERS.has(toID(p[3])) && m) m.volatiles.set(toID(p[3]), vol(toID(p[3]), {duration: 1}));
		this.starting = slot; // the queue no longer holds the action being started
		if (this.onMoveAction) this.onMoveAction({slot, side: id.side, k, turn: this.turn, input: this.input(), line});
		this.starting = null;
		this.movePhase = true;
		this.actedThisTurn.add(slot);
		if (m) {
			m.activeMoveActions++;
			m.volatiles.delete('glaiverush'); // removed before its next move (onBeforeMove)
			m.volatiles.delete('destinybond');
			const cl = m.volatiles.get('choicelock');
			if (cl && !CHOICE.has(m.item)) m.volatiles.delete('choicelock');
		}
		this.act = this._newAct(slot, id.side, k, m);
	}

	_newAct(slot, side, k, m) {
		return {slot, side, k, mon: m, move: null, targets: new Map(), spread: null, hitcount: null, failed: false,
			neutral: false, cant: false, notarget: false, failedEarly: false, charging: false, mainTarget: null,
			directDamage: false, mainMon: null};
	}

	_move(p) {
		const tags = tagsOf(p, 4);
		const m = this._mon(p[2]);
		if (!m) return;
		const mv = toID(p[3]);
		const id = parseIdent(p[2]);
		const a = this.act;
		if (a && a.slot === id.side + SLOTS[id.pos] && !a.move && (ownMove(tags, mv) || a.extra)) {
			this._setMove(a, m, mv, p, tags);
		}
		m.lastMove = mv;
		this._metronomeUse(m, mv, p, tags);
	}

	/**
	 * The Metronome item's consecutive-use count (Showdown items.js metronome condition, onTryMove at priority -2). It
	 * runs at the move's TryMove step, after the '|move|' line, for every move that gets there (the Pokémon's own, a
	 * called, bounced or danced one; not a move that calls another): the count goes up when the move is the last one
	 * and the user's move last turn worked, a two-turn move's second turn makes it 1 (a new move) or one more, anything
	 * else makes it 0; the item no longer held (or ignored: Klutz, Embargo, Magic Room), the volatile goes. A move that
	 * stops before that step does not change it: one with no target at all ('[notarget]' with no target named), a
	 * charge turn, and the ones _actNote undoes from the lines that follow (_metronomeUndo).
	 */
	_metronomeUse(m, mv, p, tags) {
		const v = m.volatiles.get('metronome');
		if (!v) return;
		if ('notarget' in tags && !p[4]) return; // Showdown's first '[notarget]' check comes before TryMove
		const undo = {mon: m, prev: v};
		if (!this._mayHold(m, 'metronome') || this._ignoresItem(m)) m.volatiles.delete('metronome');
		else if (!moveData(mv).callsMove) {
			let count;
			if (v.move === mv && m.moveLastTurnResult) count = (v.count || 0) + 1;
			else if (m.volatiles.has('twoturnmove')) count = v.move !== mv ? 1 : (v.count || 0) + 1;
			else count = 0;
			m.volatiles.set('metronome', {...v, move: mv, count});
		}
		if (this.act && this._isUser(p[2])) this.act.metronome = undo;
	}

	/** The move stopped before its TryMove step reached the Metronome item (see _metronomeUse): its count is as it was. */
	_metronomeUndo(a) {
		const u = a.metronome;
		if (!u) return;
		a.metronome = null;
		u.mon.volatiles.set('metronome', u.prev);
	}

	_setMove(a, m, mv, p, tags) {
		{
			a.move = mv;
			a.directDamage = ['substitute', 'bellydrum', 'curse', 'shedtail', 'filletaway', 'clangoroussoul'].includes(mv);
			a.mainTarget = p[4] && parseIdent(p[4]) ? p[4] : null;
			a.mainMon = a.mainTarget ? this._mon(a.mainTarget) : null;
			if ('notarget' in tags) a.notarget = true;
			if ('still' in tags) a.still = true;
			if ('miss' in tags && a.mainTarget) { const t = this._tgt(a.mainTarget); if (t) t.failed = true; }
			if ('spread' in tags) {
				a.spread = String(tags.spread || '').split(',').map(x => x.trim()).filter(Boolean);
				for (const slot of a.spread) {
					const sd = this.sides[slot.slice(0, 2)];
					const k = sd ? sd.active[SLOTS.indexOf(slot[2])] : null;
					const tm = k === null || k === undefined ? null : sd.mons.get(k);
					if (tm) this._tgt(`${slot}: ${tm.shownName}`);
				}
			} else if (a.mainTarget && !this._isUser(a.mainTarget)) this._tgt(a.mainTarget);
			const own = ownMove(tags, mv); // the Pokémon's own move (not a bounced one)
			if (tags.from === 'lockedmove') {
				const charge = m.volatiles.get(mv);
				if (charge && mv !== 'uproar') m.volatiles.delete(mv); // a two-turn move's second turn
			} else if (own) {
				if (m.volatiles.has('lockedmove')) m.volatiles.delete('lockedmove');
			}
			// a choice item locks the move in when it is used (choicelock onStart)
			if (own && CHOICE.has(m.item) && !this._ignoresItem(m) && !m.volatiles.has('choicelock')) m.volatiles.set('choicelock', vol('choicelock', {move: mv}));
			// a stalling move's counter: set when it works, dropped when its chance fails
			if (STALLING.has(mv)) a.stalling = true;
		}
	}

	_cant(p) {
		const m = this._mon(p[2]);
		if (!m) return;
		if (p[3] === 'recharge') m.volatiles.delete('mustrecharge');
		if (p[3] === 'flinch') m.volatiles.set('flinch', vol('flinch'));
	}

	// ---------------------------------------------------------------------------------------- output
	input() {
		const view = {movePhase: this.movePhase || !this.switchedThisTurn};
		const f = this.field;
		return {
			side: this.me,
			turn: this.turn,
			preview: this.turn === 0,
			field: {
				weather: f.weather, weatherTurns: f.weather ? f.weatherTurns : null,
				terrain: f.terrain, terrainTurns: f.terrain ? f.terrainTurns : null,
				pseudoWeather: [...f.pseudo.keys()].sort().map(id => ({id, turns: f.pseudo.get(id)})),
			},
			sides: {p1: this._readSide('p1', view), p2: this._readSide('p2', view)},
		};
	}

	_readSide(s, view) {
		const sd = this.sides[s];
		const own = sd.own;
		const sheet = sd.sheet || sd.preview.map(pv => ({name: '', species: pv.species, item: '', ability: '', moves: [], level: pv.level, gender: pv.gender}));
		const megaUsed = sd.megaUsed;
		const mons = sheet.map((set, k) => {
			const m = sd.shadow && sd.shadow.m.k === k ? sd.shadow.m : sd.mons.get(k); // (two of one name: the first's state)
			const gender = sd.preview[k] ? sd.preview[k].gender : (m ? m.gender : '');
			if (m && (own || m.seen)) return this._hide(this._monOut(m, set, own, view, s), m, own);
			const out = this._hide(sheetOut(set, gender, {own, megaUsed}), m, own);
			if (!own) out.name = DEX.species.get(set.species).baseSpecies; // the name is shown only when it comes in
			return out;
		});
		const active = sd.active.map(k => (k === null ? null : k));
		const illusion = !own && sheet.some((set, k) => toID(set.ability) === 'illusion' && !(sd.mons.get(k) && sd.mons.get(k).fainted));
		const conditions = [...sd.conditions.keys()].sort().map(id => {
			const c = sd.conditions.get(id);
			return {id, turns: c.turns, layers: c.layers};
		});
		return {active, megaUsed, illusion, totalFainted: sd.totalFainted, conditions, mons};
	}

	/** The entry with null for what the lines have not shown (see "Hidden details"). */
	_hide(out, m, own) {
		if (!this.hidden || own) return out;
		if (!m) {
			out.sheetItem = out.item = null;
			out.sheetAbility = out.ability = out.baseAbility = out.sheetAbility || null;
			out.hidden = {lostItem: false, metronome: null};
			return out;
		}
		out.sheetItem = m.shItem;
		out.sheetAbility = m.shAbility;
		out.item = m.itemKnown ? m.item : null;
		out.ability = m.ability || null;
		out.baseAbility = m.baseAbility || null;
		if (!m.transformed) out.moves = m.shMoves.slice();
		out.hidden = {lostItem: m.lostItem && !m.ability, metronome: null};
		const i = m.itemKnown ? -1 : out.volatiles.findIndex(v => v.id === 'metronome');
		if (i >= 0) [out.hidden.metronome] = out.volatiles.splice(i, 1);
		return out;
	}

	/** The Pokémon in this slot still has its move action of this turn to run (Showdown's queue.willMove). */
	willAct(slot) {
		const sd = this.sides[slot.slice(0, 2)];
		const m = this._at(sd, SLOTS.indexOf(slot[2]));
		return !!(m && this.inTurn && !this.afterUpkeep && m.onField && !m.fainted && !this.actedThisTurn.has(slot) &&
			!(this.act && this.act.slot === slot) && this.starting !== slot);
	}

	_monOut(m, set, own, view, s) {
		const sp = species(set.species);
		const h = own ? shownHealth(m.hp, m.maxhp) : {pct: m.pct, mark: m.mark};
		const willMove = this.inTurn && !this.afterUpkeep && m.onField && !m.fainted &&
			!this.actedThisTurn.has(s + SLOTS[m.position]) && !(this.act && this.act.slot === s + SLOTS[m.position]) && this.starting !== s + SLOTS[m.position] ? 1 : 0;
		return {
			name: own ? String(set.name || '') : m.name,
			sheetSpecies: sp.id, sheetItem: toID(set.item), sheetAbility: toID(set.ability),
			speciesId: m.speciesId, baseSpeciesId: m.baseSpeciesId, level: m.level, gender: m.gender,
			inPlay: true,
			types: m.types.slice(), addedType: m.addedType,
			hp: own ? m.hp : null, maxhp: own ? m.maxhp : null, hpPercent: m.fainted ? 0 : h.pct, hpMark: m.fainted ? '' : h.mark,
			fainted: m.fainted,
			status: m.status,
			boosts: {...m.boosts},
			item: m.item, lastItem: m.lastItem, itemKnockedOff: m.itemKnockedOff, ateBerry: m.ateBerry,
			ability: m.ability, baseAbility: m.baseAbility,
			moves: m.moves.slice(),
			volatiles: [...m.volatiles.keys()].sort().map(id => {
				const v = m.volatiles.get(id);
				return {id, layers: v.layers, stat: v.stat, move: v.move, count: v.count, multiplier: v.multiplier};
			}),
			activeTurns: m.activeTurns, activeMoveActions: m.activeMoveActions,
			canMega: m.canMega, transformed: m.transformed, weighthg: m.weighthg,
			proteanUsed: m.proteanUsed, fallen: m.fallen, timesAttacked: m.timesAttacked,
			moveLastTurnResult: m.moveLastTurnResult, abilityCounter: m.abilityCounter, berryWeaken: m.berryWeaken,
			newlySwitched: m.newlySwitched, hurtThisTurn: m.hurtThisTurn, statsRaisedThisTurn: m.statsRaisedThisTurn,
			statsLoweredThisTurn: m.statsLoweredThisTurn,
			willMove: own || view.movePhase ? willMove : null,
			attackedBy: m.attackedBy.map(a => ({side: a.side, index: a.source.k, move: a.move, slot: a.slot, thisTurn: a.thisTurn,
				hit: a.hit, damage: own ? a.damage : null})),
			stats: own && m.stats ? {...m.stats} : null,
			spread: own ? spreadOf(set) : null,
		};
	}
}

function vol(id, o = {}) {
	return {id, layers: o.layers === undefined ? null : o.layers, stat: o.stat || '', move: o.move || '',
		count: o.count === undefined ? null : o.count, multiplier: o.multiplier === undefined ? null : o.multiplier,
		duration: o.duration === undefined ? durationOf(id) : o.duration};
}

/** A sheet entry with its sheet values only (not yet seen, or left behind): state.js sheetMon. */
function sheetOut(set, gender, {own, megaUsed}) {
	const sp = species(set.species);
	return {
		name: String(set.name || ''),
		sheetSpecies: sp.id, sheetItem: toID(set.item), sheetAbility: toID(set.ability),
		speciesId: sp.id, baseSpeciesId: sp.id, level: set.level, gender,
		inPlay: false,
		types: sp.types.slice(), addedType: '',
		hp: null, maxhp: null, hpPercent: own ? null : 100, hpMark: '', fainted: false,
		status: '',
		boosts: zeroBoosts(),
		item: toID(set.item), lastItem: '', itemKnockedOff: false, ateBerry: false,
		ability: toID(set.ability), baseAbility: toID(set.ability),
		moves: (set.moves || []).map(toID),
		volatiles: [],
		activeTurns: 0, activeMoveActions: 0,
		canMega: megaUsed ? '' : megaOf(set.species, set.item), transformed: false, weighthg: sp.weighthg,
		proteanUsed: false, fallen: 0, abilityCounter: 0, berryWeaken: false,
		timesAttacked: 0, moveLastTurnResult: null,
		newlySwitched: false, hurtThisTurn: false, statsRaisedThisTurn: false, statsLoweredThisTurn: false,
		willMove: 0, attackedBy: [],
		stats: null,
		spread: own ? spreadOf(set) : null,
	};
}

module.exports = {ProtocolState, parseIdent, parseDetails, parseHP, shownHealth, statsOf, megaOf, effectId, tagsOf, SLOTS};
