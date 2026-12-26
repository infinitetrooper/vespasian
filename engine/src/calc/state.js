'use strict';
// The state reader (implementation-plan.md, Phase 3, "What is built" 3; checks 3.15a-d, 3.6a): reads a Showdown
// battle into the calculator's input, from one player's point of view. Called in product code through
// Game.factInput (engine/src/game.js) and the fact path's computeFacts (engine/src/calc/index.js, U10), both reads
// only (decisions.md, "Made during build", rows "Phase 3 state reader through Game" and "Phase 3 U10 the fact path
// entry").
//
//   readState(battle, side, {trueSpreads = false} = {}) -> input (plain, JSON-serialisable; see SCHEMA)
//   INPUT_FIELDS   every field path the calculator receives (3.15c reads it): 'input.*', 'field.*', 'side.*', 'mon.*'
//   FIELD_SOURCES  {path: the Showdown field it is read from}
//   SCHEMA         the input's exact shape (pack.js packs by it; the harness checks every input against it)
//
// Rules (each checked field by field against the battle by engine/src/harness/calc_state.js):
// - Raw fields only. No Showdown getter that runs an event is called (Phase 0 found event-running getters such
//   as getTypes under Roost can change the battle); the only Showdown function called is
//   battle.actions.canMegaEvo on a plain stand-in object, for a sheet entry that has no Pokémon in the battle
//   (it reads the species and the item only). The battle is unchanged afterwards (3.6a).
// - sides[s].mons is the open team sheet in sheet order (battle[s].team), all six, for both sides.
// - Own side: everything is known. A sheet entry with a Pokémon in the battle (all six at team preview, the
//   four brought afterwards) is read from that Pokémon (inPlay true); one left behind keeps its sheet values,
//   with no HP (inPlay false). Its stats are null while they are made from an opponent's hidden ones (Transform,
//   Power Split, Guard Split, Speed Swap: statSources): the player is never shown them, and what needs them is then
//   'not computed'.
// - Opponent: only what the player has been shown. An entry is read from its Pokémon once that Pokémon has been
//   on the field (previouslySwitchedIn > 0 or active; inPlay true). Before that it has its sheet values only
//   (full HP shown as 100, no status, no boosts, the sheet's item and ability, its species' types and weight),
//   whether or not it was brought, so an entry never tells whether it was brought. Its gender is the one shown
//   at team preview (the '|poke|' lines of the battle log; Showdown drops the Pokémon left behind from the
//   battle after preview). Its HP is the percentage Showdown shows (Champions: floor(100 * hp / maxhp), at
//   least 1, with the colour mark Showdown adds at 20 and 50). Its exact HP, max HP, stats and spread are null
//   unless the test-only option trueSpreads is set [B2, C11].
// - trueSpreads (TEST ONLY; the exact checks "with the true spreads known"): adds, for both sides, every
//   spread (nature, Stat Points, IVs) from the sheet sets, and the exact HP, max HP and stats of every Pokémon in
//   the battle.
// - Illusion [C12]: an opponent's active Pokémon under Illusion is shown as the Pokémon it imitates: the
//   active slot points at that sheet entry, whose identity (species, types, item, ability, moves, level,
//   gender, weight) is the imitated Pokémon's and whose shown state (HP, status, boosts, volatiles, turns on
//   the field) is the active Pokémon's. sides[opp].illusion is true while the opponent's sheet holds an
//   Illusion user not known to have fainted (the player saw it faint as itself, or saw the Pokémon it was
//   shown as fainting come back alive); facts touching that side are
//   for U10's 'not computed' rule. The Illusion user's own entry (user decision 2026-12-18 on check 8.4c's
//   leaks): read as never seen (its sheet values) until the player has been shown it as itself (a '|switch|',
//   '|drag|' or '|replace|' line of the battle log naming it), on the field disguised, after leaving it, or
//   after fainting disguised; once shown, by the rules above. One that fainted disguised was shown as the
//   Pokémon it imitated fainting: that entry shows its state (fainted), in the slot while it stays there, until
//   the imitated Pokémon is shown back on the field alive (a '|switch|', '|drag|' or '|replace|' line naming it
//   after the '|faint|' line; hunt round 1, orchestrator decision 2026-12-20): from then on the player knows the
//   Pokémon that fainted was the Illusion user, so the imitated Pokémon's entry is read from itself, the Illusion
//   user counts as shown (and fainted), and the side's Illusion marker is off. Known
//   limits (reported to the user; what the player was shown then is not in the battle object): the imitated
//   Pokémon's entry after a disguised stay that ended by switching out, and an Illusion user shown earlier and
//   disguised again, are read from the battle.
// - Volatiles: every volatile's id with the parts of its state the handlers read so far (layers, the boosted
//   stat of Protosynthesis / Quark Drive, the move of a lock, the Metronome item's last move and count, and
//   (U5) the multiplier of Helping Hand and Fury Cutter, x 4096). Not an opponent's Counter, Mirror Coat or Chilly Reception at a decision
//   before it is used (hideChosen).
//   Per-Pokémon turn state the damage handlers read (turnState below) and the within-turn state of a decision
//   in the middle of a turn: Showdown's queue and who hit whom (withinTurn below). Side conditions, pseudo-weathers, weather and
//   terrain with their turns left (Showdown's duration; null when it has none).

const {Dex} = require('pokemon-showdown/dist/sim/dex');
const {DirectHits} = require('../direct_hits');

const DEX = Dex.mod('champions');
const SIDES = ['p1', 'p2'];
const BOOSTS = ['atk', 'def', 'spa', 'spd', 'spe', 'accuracy', 'evasion'];
const STATS5 = ['atk', 'def', 'spa', 'spd', 'spe'];
const STATS6 = ['hp', ...STATS5];
const slotOf = p => p.side.id + 'abcdef'[p.position];
const toID = s => String(s || '').toLowerCase().replace(/[^a-z0-9]+/g, '');

// ---------------------------------------------------------------------------------------------------------
// The input's shape. Leaf types: 'str', 'int', 'int?' (int or null), 'bool'. {obj: [[key, type], ...]},
// {list: type}, {nullable: type}.
const BOOSTS_T = {obj: BOOSTS.map(b => [b, 'int'])};
const MON = {obj: [
	['name', 'str'],
	['sheetSpecies', 'str'], ['sheetItem', 'str'], ['sheetAbility', 'str'],
	['speciesId', 'str'], ['baseSpeciesId', 'str'], ['level', 'int'], ['gender', 'str'],
	['inPlay', 'bool'],
	['types', {list: 'str'}], ['addedType', 'str'],
	['hp', 'int?'], ['maxhp', 'int?'], ['hpPercent', 'int?'], ['hpMark', 'str'], ['fainted', 'bool'],
	['status', 'str'],
	['boosts', BOOSTS_T],
	['item', 'str'], ['lastItem', 'str'], ['itemKnockedOff', 'bool'], ['ateBerry', 'bool'],
	['ability', 'str'], ['baseAbility', 'str'],
	['moves', {list: 'str'}],
	['volatiles', {list: {obj: [['id', 'str'], ['layers', 'int?'], ['stat', 'str'], ['move', 'str'], ['count', 'int?'],
		['multiplier', 'int?']]}}],
	['activeTurns', 'int'], ['activeMoveActions', 'int'],
	['canMega', 'str'], ['transformed', 'bool'], ['weighthg', 'int'],
	['proteanUsed', 'bool'], ['fallen', 'int'], ['timesAttacked', 'int'], ['moveLastTurnResult', 'int?'],
	['abilityCounter', 'int'], ['berryWeaken', 'bool'],
	['newlySwitched', 'bool'], ['hurtThisTurn', 'bool'], ['statsRaisedThisTurn', 'bool'],
	['statsLoweredThisTurn', 'bool'], ['willMove', 'int?'],
	['attackedBy', {list: {obj: [['side', 'str'], ['index', 'int'], ['move', 'str'], ['slot', 'str'],
		['thisTurn', 'bool'], ['hit', 'bool'], ['damage', 'int?']]}}],
	['stats', {nullable: {obj: STATS5.map(s => [s, 'int'])}}],
	['spread', {nullable: {obj: [['nature', 'str'], ['evs', {obj: STATS6.map(s => [s, 'int'])}],
		['ivs', {obj: STATS6.map(s => [s, 'int'])}]]}}],
]};
const SIDE = {obj: [
	['active', {list: 'int?'}],
	['megaUsed', 'bool'], ['illusion', 'bool'], ['totalFainted', 'int'],
	['conditions', {list: {obj: [['id', 'str'], ['turns', 'int?'], ['layers', 'int?']]}}],
	['mons', {list: MON}],
]};
const FIELD = {obj: [
	['weather', 'str'], ['weatherTurns', 'int?'], ['terrain', 'str'], ['terrainTurns', 'int?'],
	['pseudoWeather', {list: {obj: [['id', 'str'], ['turns', 'int?']]}}],
]};
const SCHEMA = {obj: [
	['side', 'str'], ['turn', 'int'], ['preview', 'bool'],
	['field', FIELD],
	['sides', {obj: [['p1', SIDE], ['p2', SIDE]]}],
]};

// Where each input field comes from in Showdown (3.15c: a handler's reads may name either).
const MON_SOURCES = {
	name: 'pokemon.set.name', sheetSpecies: 'pokemon.set.species', sheetItem: 'pokemon.set.item',
	sheetAbility: 'pokemon.set.ability', speciesId: 'pokemon.species', baseSpeciesId: 'pokemon.baseSpecies',
	level: 'pokemon.level', gender: 'pokemon.gender', inPlay: 'pokemon.previouslySwitchedIn',
	types: 'pokemon.types', addedType: 'pokemon.addedType', hp: 'pokemon.hp', maxhp: 'pokemon.maxhp',
	hpPercent: 'pokemon.getHealth', hpMark: 'pokemon.getHealth', fainted: 'pokemon.fainted', status: 'pokemon.status',
	boosts: 'pokemon.boosts', item: 'pokemon.item', lastItem: 'pokemon.lastItem',
	itemKnockedOff: 'pokemon.itemKnockedOff', ateBerry: 'pokemon.ateBerry', ability: 'pokemon.ability',
	baseAbility: 'pokemon.baseAbility', moves: 'pokemon.moveSlots', volatiles: 'pokemon.volatiles',
	activeTurns: 'pokemon.activeTurns', activeMoveActions: 'pokemon.activeMoveActions',
	canMega: 'pokemon.canMegaEvo', transformed: 'pokemon.transformed', weighthg: 'pokemon.weighthg',
	proteanUsed: 'pokemon.abilityState.protean', fallen: 'pokemon.abilityState.fallen',
	abilityCounter: 'pokemon.abilityState.counter', berryWeaken: 'pokemon.abilityState.berryWeaken',
	timesAttacked: 'pokemon.timesAttacked', moveLastTurnResult: 'pokemon.moveLastTurnResult',
	newlySwitched: 'pokemon.newlySwitched', hurtThisTurn: 'pokemon.hurtThisTurn',
	statsRaisedThisTurn: 'pokemon.statsRaisedThisTurn', statsLoweredThisTurn: 'pokemon.statsLoweredThisTurn',
	willMove: 'battle.queue', attackedBy: 'pokemon.attackedBy',
	stats: 'pokemon.storedStats', spread: 'pokemon.set',
};
const SIDE_SOURCES = {
	active: 'side.active', megaUsed: 'side.pokemon.canMegaEvo', illusion: 'side.team.ability',
	totalFainted: 'side.totalFainted', conditions: 'side.sideConditions', mons: 'side.team',
};
const FIELD_SOURCES_TOP = {
	weather: 'field.weather', weatherTurns: 'field.weatherState.duration', terrain: 'field.terrain',
	terrainTurns: 'field.terrainState.duration', pseudoWeather: 'field.pseudoWeather',
};
const INPUT_SOURCES = {side: 'side.id', turn: 'battle.turn', preview: 'battle.turn'};

function fieldPaths() {
	const fields = [], sources = {};
	function walk(type, path, source) {
		fields.push(path);
		sources[path] = source;
		const t = type.nullable || type;
		if (t.obj) for (const [k, sub] of t.obj) walk(sub, `${path}.${k}`, `${source}.${k}`);
		else if (t.list && t.list.obj) for (const [k, sub] of t.list.obj) walk(sub, `${path}.${k}`, `${source}.${k}`);
	}
	for (const [k, t] of SCHEMA.obj) if (!['field', 'sides'].includes(k)) walk(t, `input.${k}`, INPUT_SOURCES[k]);
	for (const [k, t] of FIELD.obj) walk(t, `field.${k}`, FIELD_SOURCES_TOP[k]);
	for (const [k, t] of SIDE.obj) if (k !== 'mons') walk(t, `side.${k}`, SIDE_SOURCES[k]);
	fields.push('side.mons');
	sources['side.mons'] = SIDE_SOURCES.mons;
	for (const [k, t] of MON.obj) walk(t, `mon.${k}`, MON_SOURCES[k]);
	return {fields, sources};
}
const {fields: INPUT_FIELDS, sources: FIELD_SOURCES} = fieldPaths();

// ---------------------------------------------------------------------------------------------------------
// Some cosmetic forms (Alcremie-Salted-Cream, Florges' colours, Furfrou's trims) are missing from the calculator's data and
// from every table made with it: they are read as the form they are listed under, which fights the same (the bot's rule).
let calcSpecies = null;
const calcIds = new Map(); // a species' id -> the calculator's
function calcId(sp) {
	let id = calcIds.get(sp.id);
	if (id === undefined) {
		if (!calcSpecies) calcSpecies = require('../../../calc/data/dex.json').species;
		id = !calcSpecies[sp.id] && sp.isCosmeticForme ? toID(sp.baseSpecies) : sp.id;
		calcIds.set(sp.id, id);
	}
	return id;
}

const speciesCache = new Map();
function species(name) {
	let s = speciesCache.get(name);
	if (!s) {
		const sp = DEX.species.get(name);
		s = {id: calcId(sp), name: sp.name, types: sp.types.slice(), weighthg: sp.weighthg, sp};
		speciesCache.set(name, s);
	}
	return s;
}

/** What Showdown shows of a Pokémon's HP to the other player (Champions' Pokemon.getHealth, read raw). */
function shownHealth(hp, maxhp) {
	if (!hp) return {pct: 0, mark: ''};
	const pct = Math.floor(100 * hp / maxhp) || 1;
	let mark = '';
	if (pct === 20) mark = hp * 5 > maxhp ? 'y' : 'r';
	else if (pct === 50) mark = hp * 2 > maxhp ? 'g' : 'y';
	return {pct, mark};
}

/**
 * Genders shown at team preview, by side and sheet position (the '|poke|' lines of the battle log). Kept once the log
 * holds the line that ends team preview: Showdown never touches a line before it again (it only adds lines at the end
 * and edits its last '|move|' or '|-anim|' line, which comes later; engine/test/calc_state_kept.test.js scans the
 * pinned source for any other write). Until then the log is read every time.
 */
const gendersKept = new WeakMap(); // battle -> {log, genders}
function previewGenders(battle) {
	const kept = gendersKept.get(battle);
	if (kept && kept.log === battle.log) return kept.genders;
	const out = {p1: [], p2: []};
	const log = battle.log;
	for (let i = 0; i < log.length; i++) {
		const line = log[i];
		if (line.startsWith('|poke|')) {
			const parts = line.split('|');
			const side = parts[2];
			const details = parts[3].split(', ');
			const g = details.slice(1).find(x => x === 'M' || x === 'F') || '';
			if (out[side]) out[side].push(g);
		} else if (line === '|start' || line.startsWith('|turn|')) {
			gendersKept.set(battle, {log, genders: out});
			break;
		}
	}
	return out;
}

/** The species a sheet entry would Mega Evolve into (Showdown's own canMegaEvo, on a stand-in), or ''. */
function sheetMega(battle, set) {
	const sp = DEX.species.get(set.species);
	const item = DEX.items.get(set.item);
	const stand = {baseSpecies: sp, species: sp, getItem: () => item, baseMoves: (set.moves || []).map(toID)};
	return toID(battle.actions.canMegaEvo(stand) || '');
}

/**
 * What a sheet entry's own species, item, ability and moves give: their ids, the species and the Mega form. Worked out
 * once per entry (the battle's own set object) and again whenever one of the four is no longer what it was worked out
 * from. In the pinned Showdown that is never during a battle; the one place that writes one of them
 * (Battle.showOpenTeamSheets, a Zacian or Zamazenta holding its Rusted item, not legal here) runs before the first read.
 * The name and the level are not here: they are read from the set every time.
 */
const sheetKept = new WeakMap();
function sheetOf(battle, set) {
	const moves = set.moves || [];
	let k = sheetKept.get(set);
	if (!k || k.from.species !== set.species || k.from.item !== set.item || k.from.ability !== set.ability ||
		k.from.moves.length !== moves.length || !k.from.moves.every((m, i) => m === moves[i])) {
		k = {from: {species: set.species, item: set.item, ability: set.ability, moves: moves.slice()}, sp: species(set.species),
			item: toID(set.item), ability: toID(set.ability), moves: moves.map(toID), mega: sheetMega(battle, set)};
		sheetKept.set(set, k);
	}
	return k;
}

function spreadOf(set) {
	const evs = {}, ivs = {};
	for (const s of STATS6) {
		evs[s] = set.evs && Number.isInteger(set.evs[s]) ? set.evs[s] : 0;
		ivs[s] = set.ivs && Number.isInteger(set.ivs[s]) ? set.ivs[s] : 31;
	}
	return {nature: String(set.nature || ''), evs, ivs};
}

function zeroBoosts() {
	return {atk: 0, def: 0, spa: 0, spd: 0, spe: 0, accuracy: 0, evasion: 0};
}

/**
 * A volatile's effectState.multiplier (Helping Hand: 1.5, then x 1.5 on each restart; Fury Cutter: 1, 2, 4) as an
 * integer: multiplier x 4096. Exact: Showdown's chainModify(multiplier) uses trunc(multiplier * 4096) and nothing
 * else reads it, and every value the pinned data sets is a whole number of 1/4096ths; any other is refused loudly
 * (added in U5).
 */
function multiplier4096(id, m) {
	if (m === undefined || m === null) return null;
	const x = m * 4096;
	if (typeof m !== 'number' || !Number.isInteger(x) || x < 0 || x > 0x7fffffff) {
		throw new Error(`state reader: volatile ${id} has multiplier ${m}, not a whole number of 1/4096ths`);
	}
	return x;
}

/**
 * Counter and Mirror Coat put their volatile on the user before the turn's first action (beforeTurnCallback), Chilly
 * Reception before its first move (priorityChargeCallback), and no line shows it: at a decision in the middle of the turn it would tell the opponent which move is still to come. Left out of
 * an opponent's entry while a decision is asked for (battle.requestState), until the '|move|' line shows it. The reads
 * at the start of an action, which only the narrowing makes and which it uses together with the move then shown, keep it.
 */
const CHOSEN_UNSHOWN = new Set(['counter', 'mirrorcoat', 'chillyreception']);
function hideChosen(battle, sid, active, mons) {
	if (!battle.requestState) return;
	active.forEach((k, i) => {
		const m = k === null ? null : mons[k];
		if (!m || !m.volatiles.some(v => CHOSEN_UNSHOWN.has(v.id))) return;
		const shown = new Set();
		for (let j = battle.log.length - 1; j >= 0 && !battle.log[j].startsWith('|turn|'); j--) {
			if (battle.log[j].startsWith(`|move|${sid}${'abcdef'[i]}: `)) shown.add(toID(battle.log[j].split('|')[3]));
		}
		m.volatiles = m.volatiles.filter(v => !CHOSEN_UNSHOWN.has(v.id) || shown.has(v.id));
	});
}

function volatilesOf(p) {
	return Object.keys(p.volatiles).sort().map(id => {
		const st = p.volatiles[id];
		return {
			id,
			layers: Number.isInteger(st.layers) ? st.layers : null,
			stat: typeof st.bestStat === 'string' ? st.bestStat : '',
			// the move of a lock; the Metronome item's volatile keeps its last move as lastMove
			move: typeof st.move === 'string' ? st.move : typeof st.lastMove === 'string' ? st.lastMove : '',
			count: Number.isInteger(st.numConsecutive) ? st.numConsecutive : null, // the Metronome item's count
			multiplier: multiplier4096(id, st.multiplier), // Helping Hand's (and Fury Cutter's) multiplier x 4096
		};
	});
}

/**
 * Per-Pokémon state the damage handlers read that is not a volatile: Protean / Libero used this time in,
 * Supreme Overlord's fallen count (taken when it came in), Slow Start's turns left (abilityState.counter; 0 when
 * none) and Ripen's halving still to apply after a resist berry was eaten (abilityState.berryWeaken) (both added
 * in U7), times hit (Rage Fist), last turn's move result
 * (Stomping Tantrum, Temper Flare, the Metronome item: null when none, 1 when it worked, 0 when it failed),
 * and this turn's flags (Payback, Assurance, Burning Jealousy, Lash Out). All shown to the player by the log.
 * hurtThisTurn is only whether it was hurt (Showdown keeps the HP left, which is hidden for the opponent).
 */
function turnState(p) {
	const a = p.abilityState || {};
	const r = p.moveLastTurnResult;
	return {
		proteanUsed: !!(a.protean || a.libero), fallen: Number.isInteger(a.fallen) ? a.fallen : 0,
		abilityCounter: Number.isInteger(a.counter) ? a.counter : 0, berryWeaken: !!a.berryWeaken,
		timesAttacked: p.timesAttacked || 0, moveLastTurnResult: r === true ? 1 : r === false ? 0 : null,
		newlySwitched: !!p.newlySwitched, hurtThisTurn: !!p.hurtThisTurn,
		statsRaisedThisTurn: !!p.statsRaisedThisTurn, statsLoweredThisTurn: !!p.statsLoweredThisTurn,
	};
}
const SHEET_TURN_STATE = Object.freeze({proteanUsed: false, fallen: 0, abilityCounter: 0, berryWeaken: false,
	timesAttacked: 0, moveLastTurnResult: null,
	newlySwitched: false, hurtThisTurn: false, statsRaisedThisTurn: false, statsLoweredThisTurn: false,
	willMove: 0});

/**
 * Whether the player knows which Pokémon still have a move to make this turn. Showdown runs every switch
 * before any move (no Pursuit in this format). Unknown only in the switch part of a turn: since the last
 * '|turn|' line (or the start) a Pokémon came in ('|switch|' / '|drag|') and no move has been tried ('|move|',
 * '|cant|') and the turn has not ended ('|upkeep|'); then the opponent may still have a switch queued, which is
 * hidden. Otherwise the actions left in the queue are the moves of Pokémon that have not acted yet (none at the
 * start of a turn), which the player has been shown.
 */
function queueKnown(battle) {
	const log = battle.log;
	let switched = false;
	for (let i = log.length - 1; i >= 0; i--) {
		const l = log[i];
		if (l.startsWith('|turn|')) break;
		if (l.startsWith('|move|') || l.startsWith('|cant|') || l.startsWith('|upkeep|')) return true;
		if (l.startsWith('|switch|') || l.startsWith('|drag|')) switched = true;
	}
	return !switched;
}

/**
 * Within-turn state for a Pokémon on the field (Payback and Analytic read Showdown's queue; Avalanche,
 * Comeuppance and Metal Burst read who hit it). `view`: {own, exact, movePhase (= queueKnown), viewer}.
 * - willMove: 1 when Showdown's queue holds a move action for it this turn, else 0. For the opponent's
 *   Pokémon it is null while queueKnown is false (a pending switch is hidden).
 * - attackedBy: Showdown's record of who hit it (side and sheet index of the attacker, as the player saw it under
 *   Illusion; the move; the attacker's slot; this turn or not; whether the hit did damage); the damage is exact
 *   for the own side and with trueSpreads, else null (the opponent's exact HP is hidden). An opponent's attacker
 *   that fainted disguised (Showdown's onFaint dropped its disguise) is named as the Pokémon it was shown as until
 *   the player is shown otherwise (view.faintedAs: faintDisguises below; hunt round 1 decision 2026-12-21).
 */
function withinTurn(battle, p, view) {
	const wm = battle.queue.willMove(p) ? 1 : 0;
	return {
		willMove: view.own || view.exact || view.movePhase ? wm : null,
		attackedBy: (p.attackedBy || []).map(a => {
			const src = a.source;
			let shownSet = src.set;
			if (src.side.id !== view.viewer) {
				if (view.known && view.known.has(src)) shownSet = src.set;
				else if (src.illusion) shownSet = src.illusion.set;
				else if (view.faintedAs && view.faintedAs.has(src)) shownSet = view.faintedAs.get(src).set;
			}
			const hit = typeof a.damageValue === 'number';
			return {
				side: src.side.id, index: src.side.team.indexOf(shownSet), move: a.move || '', slot: a.slot || '',
				thisTurn: !!a.thisTurn, hit, damage: view.own || view.exact ? a.damage : null,
			};
		}),
	};
}

/** A '|move|' line of the Pokémon's own move (no '[from]' tag but '[from]lockedmove'; the bot's rule). */
function ownMoveLine(line) {
	return !line.split('|').slice(4).some(t => t.startsWith('[from]') && t !== '[from]lockedmove');
}

/**
 * The item-given volatiles on a disguise's entry (hunt round 1 decisions 2026-12-21): the Illusion user's own are not
 * what the player sees; it infers them from the item it is shown (the imitated Pokémon's). A Choice lock: the shown
 * item is a Choice item (not under Klutz) and a move of its own was shown in this stay, the first one (`lockMove`;
 * the bot's rule: protocol_state.js adds the lock at that move line). The Metronome item's volatile only when the
 * shown item is the Metronome item (both holding one cannot happen: Item Clause).
 */
function disguiseVolatiles(p, base, lockMove) {
	const out = volatilesOf(p).filter(v => v.id !== 'choicelock' && (v.id !== 'metronome' || base.item === 'metronome'));
	if (lockMove && DEX.items.get(base.item).isChoice && toID(base.ability) !== 'klutz') {
		out.push(...volatilesOf({volatiles: {choicelock: {move: lockMove}}}));
	}
	return out.sort((a, b) => (a.id < b.id ? -1 : a.id > b.id ? 1 : 0));
}

/**
 * The opponent's Illusion users that fainted disguised and that the player has not been shown otherwise (not
 * revealed; 8.4c decision): Map Illusion user -> the Pokémon a '|faint|' line showed fainting in its place (the only
 * one named so whose own Pokémon has not fainted). `illu`: illusionShown(battle, side).
 */
function faintDisguises(side, illu, names = illu.faintNames) {
	const out = new Map();
	for (const [z, st] of illu) {
		if (st.revealed || !z.fainted) continue;
		const named = side.pokemon.filter(d => d !== z && !d.fainted && names.has(d.name));
		if (named.length === 1) out.set(z, named[0]);
	}
	return out;
}

/**
 * What the player has been shown of the opponent's Illusion users (user decision 2026-12-18, decisions.md row "Phase 8
 * check 8.4c: training's hidden-information leaks"): for each of `side`'s Pokémon whose sheet ability is Illusion,
 * {revealed, faintShown, byReturn} from the battle log. revealed: a '|switch|', '|drag|' or '|replace|' line has named
 * it as itself (a disguised switch-in names the Pokémon it imitates; Illusion's end is a '|replace|' naming it), or
 * byReturn; faintShown: a '|faint|' line has named it (it fainted disguised: the line named the imitated Pokémon).
 * byReturn (hunt round 1, orchestrator decision 2026-12-20, following the user's rule that the input follows what the
 * player was shown): a Pokémon a '|faint|' line named came back on the field alive afterwards (a '|switch|', '|drag|'
 * or '|replace|' line named it, with no Revival Blessing bringing it back in between), so the one that fainted was the
 * side's Illusion user disguised as it (one Illusion user per team) and the player now knows it fainted. Only those
 * lines count: other lines can name the fainting Pokémon by its shown name just after its '|faint|' line (Showdown
 * runs the Faint event, where Illusion's onFaint drops the disguise, after writing that line). Showdown's idents are
 * '<side><slot>: <name>' (Pokemon.toString, the name the imitated one's while disguised). The Map's faintNames: every
 * name a '|faint|' line has named on the side. lockHidden (hunt round 1 decision 2026-12-21): its current stay on the
 * field was revealed by Illusion's end ('|replace|') and no move of its own has been shown since, so a Choice lock
 * it took while disguised is not shown (the player infers a lock from a move shown with the item; the bot so).
 * Two of the side's Pokémon can stand under one name (an Illusion user beside the Pokémon it imitates). When one of
 * them faints unrevealed, the one still standing is the live Pokémon of that name (decision 2026-12-22, as shown): the
 * name is not in faintNames, only in besideNames (who hit whom still names the fainted one so), and the slot it fainted
 * in is in `emptied` until another Pokémon comes in there. Unless it fainted after an attack's hit, which always ends
 * Illusion (../direct_hits.js): then it was the real one, and the player knows the one still standing is the Illusion
 * user: it counts as shown (revealed) and its slot is in `knownIn` for the rest of that stay. fellIn: slot letter -> the name shown fainting there.
 * Empty when the side has no Illusion user in the battle (then the log is not read).
 */
function illusionShown(battle, side) {
	const out = new Map();
	out.faintNames = new Set(); // every name a '|faint|' line has named on this side
	out.besideNames = new Set(); // those while another Pokémon stood under the same name
	out.emptied = new Set(); // slot letters
	out.fellIn = {};
	out.knownIn = new Map(); // slot letter -> its {revealed, ...}
	const at = {}; // slot letter -> the name standing there
	const direct = new DirectHits();
	const byName = new Map();
	for (const p of side.pokemon) {
		if (toID(p.set.ability) !== 'illusion') continue;
		const st = {revealed: false, faintShown: false, byReturn: false, lockHidden: false};
		out.set(p, st);
		byName.set(p.name, st);
	}
	out.firstMove = {}; // slot letter -> the first own move shown since its last switch-in ('' none yet)
	if (!out.size) return out;
	const rx = new RegExp(`^\\|(switch|drag|replace|faint|move|swap)\\|${side.id}([a-f]): ([^|]*)(?:\\|([^|]*))?`);
	const revived = new RegExp(`^\\|-heal\\|${side.id}[a-f]?: ([^|]*)\\|.*\\|\\[from\\] move: Revival Blessing`);
	const down = new Set(); // names a '|faint|' line named, not shown since alive on the field or revived
	let byReturn = false;
	for (const line of battle.log) {
		direct.line(line);
		const r = revived.exec(line);
		if (r) {
			down.delete(r[1]);
			continue;
		}
		const x = rx.exec(line);
		if (!x) continue;
		const m = [x[0], x[1], x[3]];
		if (m[1] === 'swap') { // Ally Switch
			const to = 'abcdef'[Number(x[4])];
			if (to !== x[2]) {
				[at[x[2]], at[to]] = [at[to], at[x[2]]];
				[out.fellIn[x[2]], out.fellIn[to]] = [out.fellIn[to], out.fellIn[x[2]]];
				const [p, q] = [out.emptied.delete(x[2]), out.emptied.delete(to)];
				if (p) out.emptied.add(to);
				if (q) out.emptied.add(x[2]);
				const known = [out.knownIn.get(x[2]), out.knownIn.get(to)];
				out.knownIn.clear();
				if (known[0]) out.knownIn.set(to, known[0]);
				if (known[1]) out.knownIn.set(x[2], known[1]);
			}
			continue;
		}
		if (m[1] === 'move') {
			// a move it is shown using as itself (its own move: not one called by another effect)
			const st = byName.get(m[2]) || out.knownIn.get(x[2]);
			if (ownMoveLine(line)) {
				if (st) st.lockHidden = false;
				if (out.firstMove[x[2]] === '') out.firstMove[x[2]] = toID(line.split('|')[3]);
			}
			continue;
		}
		if (m[1] === 'switch' || m[1] === 'drag') out.firstMove[x[2]] = '';
		if (m[1] === 'faint') {
			at[x[2]] = null;
			out.fellIn[x[2]] = m[2];
			const other = Object.keys(at).find(s => at[s] === m[2]);
			if (out.knownIn.has(x[2])) out.knownIn.get(x[2]).faintShown = true;
			else if (other && direct.hit(side.id + x[2]) && byName.size === 1) {
				const [st] = byName.values();
				Object.assign(st, {revealed: true, lockHidden: true});
				out.knownIn.set(other, st);
				out.faintNames.add(m[2]);
			} else if (other) {
				out.besideNames.add(m[2]);
				out.emptied.add(x[2]);
			} else out.faintNames.add(m[2]);
			down.add(m[2]);
		} else if (down.delete(m[2]) && !byName.has(m[2])) byReturn = true;
		if (m[1] !== 'faint') {
			at[x[2]] = m[2];
			out.emptied.delete(x[2]);
			out.knownIn.delete(x[2]);
		}
		const st = byName.get(m[2]);
		if (!st) continue;
		if (m[1] === 'faint') st.faintShown = true;
		else st.revealed = true;
		// a stay on the field that Illusion's end revealed: a Choice lock is shown only after a move shown as itself
		if (m[1] !== 'faint') st.lockHidden = m[1] === 'replace';
	}
	if (byReturn) {
		for (const st of out.values()) Object.assign(st, {revealed: true, byReturn: true});
	}
	return out;
}

/**
 * Whose stats a Pokémon's stored stats were made from. Transform copies the target's, Power Split, Guard Split and Speed
 * Swap mix or swap those of two Pokémon. Showdown tells nobody the numbers: the player's request goes on showing the
 * Pokémon's own ones (baseStoredStats, getSwitchRequestData), so stats made from an opponent's are as hidden as the
 * opponent's. Read from the battle log's lines, slot by slot; a switch-in, a faint and a change of form give a Pokémon its
 * own stats again (setSpecies). The log is read on from where the last call stopped: Showdown changes no line that is
 * read here once it is written (previewGenders above).
 *   statSources(battle) -> {p1a: Set of the sides whose stats are in it, ...}
 */
const SOURCE_LINE = /^\|(?:switch|drag|faint|detailschange|-formechange|-transform|swap|-activate)\|(p[12])([a-f]): /;
const MIXES_STATS = /^move: (?:Power Split|Guard Split|Speed Swap)$/;
const sourcesKept = new WeakMap(); // battle -> {log, read, slots}
function statSources(battle) {
	const log = battle.log;
	let kept = sourcesKept.get(battle);
	if (!kept || kept.log !== log || kept.read > log.length) {
		kept = {log, read: 0, slots: {}};
		sourcesKept.set(battle, kept);
	}
	const {slots} = kept;
	const at = slot => slots[slot] || new Set([slot.slice(0, 2)]);
	for (; kept.read < log.length; kept.read++) {
		const line = log[kept.read];
		const m = SOURCE_LINE.exec(line);
		if (!m) continue;
		const parts = line.split('|');
		const slot = m[1] + m[2];
		if (parts[1] === '-transform') {
			slots[slot] = at(parts[3].slice(0, 3));
		} else if (parts[1] === 'swap') { // Ally Switch
			const to = m[1] + 'abcdef'[Number(parts[3])];
			[slots[slot], slots[to]] = [at(to), at(slot)];
		} else if (parts[1] === '-activate') {
			const of = parts.slice(4).find(t => t.startsWith('[of] '));
			if (!of || !MIXES_STATS.test(parts[3])) continue;
			const other = of.slice(5, 8);
			slots[slot] = slots[other] = new Set([...at(slot), ...at(other)]);
		} else {
			delete slots[slot];
		}
	}
	return slots;
}

/** Whether the stored stats of the viewer's own Pokémon were made from an opponent's, which it cannot know. */
function statsHidden(battle, p) {
	if (!p.isActive || p.fainted) return false;
	const from = statSources(battle)[slotOf(p)];
	return !!from && [...from].some(s => s !== p.side.id);
}

/** A sheet entry with its sheet values only (not yet seen, or left behind). */
function sheetMon(battle, set, gender, {own, megaUsed, trueSpreads}) {
	const {sp, item, ability, moves, mega} = sheetOf(battle, set);
	return {
		name: String(set.name || ''),
		sheetSpecies: sp.id, sheetItem: item, sheetAbility: ability,
		speciesId: sp.id, baseSpeciesId: sp.id, level: set.level, gender,
		inPlay: false,
		types: sp.types.slice(), addedType: '',
		hp: null, maxhp: null, hpPercent: own ? null : 100, hpMark: '', fainted: false,
		status: '',
		boosts: zeroBoosts(),
		item, lastItem: '', itemKnockedOff: false, ateBerry: false,
		ability, baseAbility: ability,
		moves: moves.slice(),
		volatiles: [],
		activeTurns: 0, activeMoveActions: 0,
		canMega: megaUsed ? '' : mega, transformed: false, weighthg: sp.weighthg,
		...SHEET_TURN_STATE, attackedBy: [],
		stats: null,
		spread: own || trueSpreads ? spreadOf(set) : null,
	};
}

/** A sheet entry read from its Pokémon. `shown`: the Pokémon whose shown state is used (Illusion). */
function pokemonMon(p, set, {own, trueSpreads, shown = p, battle, movePhase, viewer, faintedAs = null, known = null}) {
	const exact = own || trueSpreads;
	const h = shownHealth(shown.hp, shown.maxhp);
	const sheet = sheetOf(battle, set);
	return {
		name: String(set.name || ''),
		sheetSpecies: sheet.sp.id, sheetItem: sheet.item, sheetAbility: sheet.ability,
		speciesId: calcId(p.species), baseSpeciesId: calcId(p.baseSpecies), level: p.level, gender: p.gender,
		inPlay: true,
		types: p.types.slice(), addedType: p.addedType || '',
		hp: exact ? shown.hp : null, maxhp: exact ? shown.maxhp : null, hpPercent: h.pct, hpMark: h.mark,
		fainted: !!shown.fainted,
		status: shown.status || '',
		boosts: {...shown.boosts},
		item: p.item, lastItem: p.lastItem || '', itemKnockedOff: !!p.itemKnockedOff, ateBerry: !!p.ateBerry,
		ability: p.ability, baseAbility: p.baseAbility,
		moves: p.moveSlots.map(m => m.id),
		volatiles: volatilesOf(shown),
		activeTurns: shown.activeTurns, activeMoveActions: shown.activeMoveActions,
		canMega: toID(p.canMegaEvo || ''), transformed: !!p.transformed, weighthg: p.weighthg,
		...turnState(shown),
		...withinTurn(battle, shown, {own, exact: !!trueSpreads, movePhase, viewer, faintedAs, known}),
		stats: exact && (trueSpreads || !statsHidden(battle, p)) ? {...p.storedStats} : null,
		spread: exact ? spreadOf(set) : null,
	};
}

function readSide(battle, sid, viewer, genders, trueSpreads, movePhase, {illu: oppIllu, fainted, faintedAs, known}) {
	const side = battle[sid];
	const own = sid === viewer;
	const team = side.team;
	const byIndex = new Map();
	for (const p of side.pokemon) {
		const k = team.indexOf(p.set);
		if (k < 0) throw new Error(`readState: a Pokémon of ${sid} is not on its sheet`);
		byIndex.set(k, p);
	}
	const megaUsed = side.pokemon.some(p => p.canMegaEvo === false);
	// the opponent's Illusion users: one never shown as itself is read as never seen (8.4c decision)
	const illu = own ? null : oppIllu;
	const mons = team.map((set, k) => {
		const p = byIndex.get(k);
		const gender = genders[sid][k] !== undefined ? genders[sid][k] : (p ? p.gender : '');
		const hidden = !!p && !own && illu.has(p) && !illu.get(p).revealed;
		const visible = p && !hidden && (own || p.previouslySwitchedIn > 0 || p.isActive);
		if (!visible) return sheetMon(battle, set, gender, {own, megaUsed, trueSpreads});
		const e = pokemonMon(p, set, {own, trueSpreads, battle, movePhase, viewer, faintedAs, known});
		// a Choice lock taken while disguised, the stay revealed since: shown after a move shown as itself
		if (!own && illu.has(p) && illu.get(p).lockHidden) e.volatiles = e.volatiles.filter(v => v.id !== 'choicelock');
		return e;
	});
	if (trueSpreads) {
		// test only: exact numbers for every Pokémon in the battle, seen or not
		for (const [k, p] of byIndex) {
			const m = mons[k];
			if (m.inPlay) continue;
			m.hp = p.hp;
			m.maxhp = p.maxhp;
			m.stats = {...p.storedStats};
		}
	}
	const active = side.active.map(p => (p ? team.indexOf(p.set) : null));
	if (!own) {
		// the imitated Pokémon's entry with the Illusion user p's shown state
		const shownAs = (disguise, p) => {
			const k = team.indexOf(disguise.set);
			const base = disguise.previouslySwitchedIn > 0 || disguise.isActive ?
				pokemonMon(disguise, disguise.set, {own, trueSpreads, battle, movePhase, viewer, faintedAs, known}) :
				sheetMon(battle, disguise.set, genders[sid][k] !== undefined ? genders[sid][k] : disguise.gender,
					{own, megaUsed, trueSpreads});
			const h = shownHealth(p.hp, p.maxhp);
			Object.assign(base, {
				inPlay: true, hpPercent: h.pct, hpMark: h.mark, fainted: !!p.fainted, status: p.status || '',
				// the item-given volatiles as the shown item and moves give them (hunt round 1 decisions)
				boosts: {...p.boosts},
				volatiles: disguiseVolatiles(p, base, p.isActive ? oppIllu.firstMove['abcdef'[side.active.indexOf(p)]] : ''),
				activeTurns: p.activeTurns, activeMoveActions: p.activeMoveActions, ...turnState(p),
				...withinTurn(battle, p, {own, exact: !!trueSpreads, movePhase, viewer, faintedAs, known}),
				hp: trueSpreads ? p.hp : null, maxhp: trueSpreads ? p.maxhp : null,
			});
			if (trueSpreads && !base.stats) base.stats = {...disguise.storedStats};
			mons[k] = base;
			return k;
		};
		for (let i = 0; i < side.active.length; i++) {
			const p = side.active[i];
			if (!p || !p.illusion || known.has(p)) continue; // (known: the lines showed who it is)
			active[i] = shownAs(p.illusion, p);
		}
		// 8.4c decision: an Illusion user that fainted disguised (never shown as itself; Showdown's onFaint then drops
		// its disguise) was shown as the Pokémon it imitated fainting: that one's entry (the only one a '|faint|' line
		// named while its own Pokémon has not fainted) shows its state, in the slot while it stays there. Until that
		// Pokémon is shown back on the field alive (byReturn: the Illusion user then counts as shown, and both entries
		// are read from their own Pokémon)
		for (const [z, d] of fainted) {
			const k = shownAs(d, z);
			const i = side.active.indexOf(z);
			if (i >= 0) active[i] = k;
		}
		side.active.forEach((p, i) => {
			const slot = 'abcdef'[i];
			if (!p || !p.fainted) return;
			// one of two under a name fainted here while the other stands: nobody of that name is left in this slot
			if (oppIllu.emptied && oppIllu.emptied.has(slot)) active[i] = null;
			// both have fainted: the slot is the name's, not the Illusion user's
			else if (illu.has(p) && !illu.get(p).revealed && !fainted.has(p)) {
				const k = team.findIndex(set => set.name === illu.fellIn[slot]);
				if (k >= 0) active[i] = k;
			}
		});
	}
	if (!own && !trueSpreads) hideChosen(battle, sid, active, mons);
	// on while an Illusion user is not known to have fainted: the player saw it faint as itself, or saw the Pokémon it
	// was shown as fainting come back alive (one that fainted disguised was shown as the Pokémon it imitated fainting)
	const illusion = !own && team.some((set, k) => {
		if (toID(set.ability) !== 'illusion') return false;
		const p = byIndex.get(k);
		return !(p && p.fainted && (illu.get(p).faintShown || illu.get(p).byReturn));
	});
	const conditions = Object.keys(side.sideConditions).sort().map(id => {
		const st = side.sideConditions[id];
		return {id, turns: Number.isInteger(st.duration) ? st.duration : null,
			layers: Number.isInteger(st.layers) ? st.layers : null};
	});
	return {active, megaUsed, illusion, totalFainted: side.totalFainted, conditions, mons};
}

function readState(battle, side, {trueSpreads = false} = {}) {
	if (!SIDES.includes(side)) throw new Error(`readState: unknown side ${side}`);
	const f = battle.field;
	const genders = previewGenders(battle);
	const movePhase = queueKnown(battle);
	// what the player has been shown of the opponent's Illusion users (both sides' entries read it: who hit whom)
	const oppSide = battle[side === 'p1' ? 'p2' : 'p1'];
	const illu = illusionShown(battle, oppSide);
	// fainted: whose entry shows a disguise's faint; faintedAs: the name a fainted disguise is still called by
	// known: an Illusion user still disguised that the lines have shown to be one (illusionShown's knownIn)
	const known = new Set(oppSide.active.filter((p, i) => p && illu.knownIn && illu.knownIn.has('abcdef'[i])));
	const ctx = {illu, known, fainted: faintDisguises(oppSide, illu),
		faintedAs: faintDisguises(oppSide, illu, new Set([...illu.faintNames, ...illu.besideNames]))};
	const turns = st => (st && Number.isInteger(st.duration) ? st.duration : null);
	return {
		side,
		turn: battle.turn,
		preview: battle.turn === 0,
		field: {
			weather: f.weather || '', weatherTurns: f.weather ? turns(f.weatherState) : null,
			terrain: f.terrain || '', terrainTurns: f.terrain ? turns(f.terrainState) : null,
			pseudoWeather: Object.keys(f.pseudoWeather).sort().map(id => ({id, turns: turns(f.pseudoWeather[id])})),
		},
		sides: {
			p1: readSide(battle, 'p1', side, genders, !!trueSpreads, movePhase, ctx),
			p2: readSide(battle, 'p2', side, genders, !!trueSpreads, movePhase, ctx),
		},
	};
}

/** Problems with an input's shape against SCHEMA: [{path, problem}] (empty when it fits exactly). */
function schemaProblems(input, type = SCHEMA, path = 'input') {
	const out = [];
	const bad = problem => out.push({path, problem});
	if (type === 'str') { if (typeof input !== 'string') bad('not a string'); return out; }
	if (type === 'int') { if (!Number.isInteger(input)) bad('not an integer'); return out; }
	if (type === 'int?') { if (input !== null && !Number.isInteger(input)) bad('not an integer or null'); return out; }
	if (type === 'bool') { if (typeof input !== 'boolean') bad('not a boolean'); return out; }
	if (type.nullable) return input === null ? out : schemaProblems(input, type.nullable, path);
	if (type.list) {
		if (!Array.isArray(input)) { bad('not a list'); return out; }
		input.forEach((x, i) => out.push(...schemaProblems(x, type.list, `${path}[${i}]`)));
		return out;
	}
	if (!input || typeof input !== 'object' || Array.isArray(input)) { bad('not an object'); return out; }
	const keys = type.obj.map(x => x[0]);
	for (const k of Object.keys(input)) if (!keys.includes(k)) out.push({path: `${path}.${k}`, problem: 'not in the schema'});
	for (const [k, sub] of type.obj) {
		if (!(k in input)) out.push({path: `${path}.${k}`, problem: 'missing'});
		else out.push(...schemaProblems(input[k], sub, `${path}.${k}`));
	}
	return out;
}

module.exports = {readState, INPUT_FIELDS, FIELD_SOURCES, SCHEMA, schemaProblems, shownHealth, previewGenders,
	BOOSTS, STATS5, STATS6};
