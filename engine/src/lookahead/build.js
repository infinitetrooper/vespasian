'use strict';
// Look-ahead, package LA1: a fresh Showdown battle standing at a player's turn decision, made from the root text's object
// and one sample of the hidden details (docs/think-ahead-plan.md sections 3.3 and 4.3). It never sees the real battle.
//
//   buildWorld(root, hidden, seed) -> {battle} | {unsupported: [name, ...]}
//     root    the parsed root text (section 4.4): side, rules, team, input, request, timers
//     hidden  world.js sampleHidden(...)
//     seed    a Showdown seed string, or a 32-bit integer; the world's only source of luck. Same root, hidden and seed:
//             the same world, byte for byte (State.serializeBattle).
//   The battle is ready for battle.choose(side, choice) by both sides: requestState 'move', both requests made by
//   Showdown itself. Its log holds the team-preview lines, '|start|' and this turn's '|turn|' line, nothing else;
//   `battle.log.length` right after building is where the simulated lines begin.
//
// How. The two sides are made directly from the sets (no team preview, no switch-in: their events would have to be undone);
// every field of the state is then written, one rule per field; last, Showdown's own Battle.endTurn makes the turn: it
// works out which moves are disabled, who is trapped and both requests, exactly as it did in the real game. State endTurn
// moves on (turn number, turns on the field, last turn's move result) is written one step back before it and checked by
// LA1.1 after it.
//
// Whatever the input or the timers hold without a rule here gives `unsupported` with its name, never a guess:
//   illusion                      either sheet holds an Illusion user (section 4.3)
//   closed-sheets:no-beliefs      closed sheets and no believed sets (hidden.sets)
//   preview, slots                not a turn decision
//   volatile:<id>                 no rule, or its start was not shown where the rule needs it ('volatile:<id>:start')
//   side:<id>, field:<id>, weather:<id>, slot:<id>, ability:<id>, transformed, forme:<id>, stats, status:<id>
//
// REVIEWED lists: the volatiles, conditions and abilities whose internal state (everything Showdown keeps in an effectState
// and reads back later) was read in the pinned source; the scan of every legal ability, item and move for such state is in
// docs/verification/look-ahead/LA1.md.

const {Dex} = require('pokemon-showdown/dist/sim/dex');
const {Teams} = require('pokemon-showdown/dist/sim/teams');
const {Battle} = require('pokemon-showdown/dist/sim/battle');
const {Side} = require('pokemon-showdown/dist/sim/side');
const {PRNG} = require('pokemon-showdown/dist/sim/prng');
const {FORMAT_SPEC} = require('../config');
const {filled} = require('./root');

const DEX = Dex.mod('champions');
const SIDES = ['p1', 'p2'];
const STATS5 = ['atk', 'def', 'spa', 'spd', 'spe'];
const FULL_IVS = Object.freeze({hp: 31, atk: 31, def: 31, spa: 31, spd: 31, spe: 31});
const BUILD_SEED = `sodium,${'0'.repeat(32)}`;
const toID = s => String(s || '').toLowerCase().replace(/[^a-z0-9]+/g, '');

class Unsupported extends Error {
	constructor(name) {
		super(`lookahead build: unsupported ${name}`);
		this.unsupported = name;
	}
}

function seedOf(seed) {
	if (typeof seed === 'string' && seed) return seed;
	if (Number.isInteger(seed)) return `sodium,${(seed >>> 0).toString(16).padStart(32, '0')}`;
	throw new Error(`buildWorld: bad seed ${seed}`);
}

// ------------------------------------------------------------------------------------------------ volatiles
// Volatiles with no state but themselves.
const PLAIN = new Set(['glaiverush', 'unburden', 'flashfire', 'focusenergy', 'aquaring', 'ingrain', 'curse', 'torment', 'smackdown',
	'minimize', 'charge', 'saltcure', 'destinybond', 'gastroacid', 'rage', 'nightmare', 'commanding']);
// Volatiles whose only state is the turns they have left, fixed by the lines.
const TIMED = new Set(['encore', 'taunt', 'disable', 'throatchop', 'healblock', 'yawn', 'perishsong', 'magnetrise', 'mustrecharge',
	'uproar', 'stall', 'twoturnmove']);
// Volatiles whose handlers read who caused them.
const SOURCED = new Set(['commanded', 'leechseed', 'yawn', 'octolock', 'partiallytrapped', 'attract', 'syrupbomb']);

/** The rule's own fields of one volatile's state ({} when it has none); throws Unsupported. */
function volatileFields(ctx, side, k, v, rec) {
	const c = (ctx.hidden.counters[side] && ctx.hidden.counters[side][k]) || {};
	const hiddenValue = x => {
		if (!Number.isInteger(x)) throw new Unsupported(`volatile:${v.id}:start`);
		return x;
	};
	if (PLAIN.has(v.id)) return {};
	switch (v.id) {
	case 'choicelock': return {move: v.move, sourceEffect: ctx.battle.dex.items.getByID(ctx.input.sides[side].mons[k].item)};
	case 'metronome': return {lastMove: v.move, numConsecutive: v.count || 0};
	case 'stall': return {counter: Math.min(729, 3 ** hiddenValue(rec && rec.count))};
	case 'encore': case 'disable': return {move: v.move};
	case 'taunt': case 'throatchop': case 'healblock': case 'yawn': case 'perishsong': case 'magnetrise': case 'mustrecharge':
	case 'uproar': case 'commanded': case 'leechseed': case 'octolock': case 'attract': return {};
	case 'confusion': return {time: hiddenValue(c.confusion)};
	case 'substitute': return {hp: hiddenValue(c.sub)};
	case 'lockedmove': return {move: v.move, trueDuration: hiddenValue(c.rampage), duration: 1};
	case 'partiallytrapped': {
		const by = rec && rec.by && ctx.input.sides[rec.by[0]].mons[rec.by[1]];
		return {duration: hiddenValue(c.trap), boundDivisor: by && by.item === 'bindingband' ? 6 : 8,
			sourceEffect: ctx.battle.dex.getActiveMove(rec.effect)};
	}
	case 'twoturnmove': return {move: v.move};
	default:
	}
	// a charging move's own volatile, beside its twoturnmove
	const two = ctx.input.sides[side].mons[k].volatiles.find(x => x.id === 'twoturnmove');
	if (two && two.move === v.id) return {targetLoc: hiddenValue(c.aim), ...(ctx.durationOf(v.id) ? {duration: 1} : {})};
	throw new Unsupported(`volatile:${v.id}`);
}

function applyVolatiles(ctx, side, k, p, m) {
	const recs = (ctx.timers.mons[side][k] || {vol: {}}).vol;
	const list = m.volatiles.map((v, i) => ({v, rec: recs[v.id] || null, i}));
	list.sort((a, b) => ((a.rec ? a.rec.seq : 1e9) - (b.rec ? b.rec.seq : 1e9)) || a.i - b.i);
	p.volatiles = {};
	for (const {v, rec} of list) {
		const own = volatileFields(ctx, side, k, v, rec);
		const st = {id: v.id, name: ctx.battle.dex.conditions.getByID(v.id).name, target: p};
		const by = rec && rec.by ? ctx.monAt(rec.by[0], rec.by[1]) : null;
		if (SOURCED.has(v.id) && !by) throw new Unsupported(`volatile:${v.id}:start`);
		st.source = by || p;
		st.sourceSlot = rec && rec.slot ? rec.slot : st.source.getSlot();
		if (rec && rec.effect && !own.sourceEffect) st.sourceEffect = ctx.battle.dex.getActiveMove(rec.effect);
		if (TIMED.has(v.id)) {
			if (!rec || !(rec.left > 0)) throw new Unsupported(`volatile:${v.id}:start`);
			st.duration = rec.left;
		}
		p.volatiles[v.id] = ctx.battle.initEffectState(Object.assign(st, own));
	}
}

// ------------------------------------------------------------------------------------------------ Pokémon
// Illusion hides who stands there. Of the other three no Pokémon of the format has the ability, so no game can show
// whether a rule for them is right.
const ABILITY_REFUSED = new Set(['illusion', 'neutralizinggas', 'gorillatactics', 'truant']);
const STATUSES = new Set(['', 'brn', 'par', 'psn', 'tox', 'slp', 'frz', 'fnt']);

function setOf(m, spread, sheet, shiny) {
	const sp = DEX.species.get(m.sheetSpecies);
	return {
		name: m.name, species: sp.name, item: sheet ? sheet.item : m.sheetItem, ability: sheet ? sheet.ability : m.sheetAbility,
		moves: (sheet ? sheet.moves : m.moves).slice(), nature: spread.nature, evs: {...spread.evs},
		ivs: {...(spread.ivs || FULL_IVS)}, level: m.level, gender: m.gender || 'N', shiny,
	};
}

/** The Pokémon's form as it stands: a Mega Evolution or another form, written as Showdown's formeChange leaves it. */
function applyForm(ctx, p, m) {
	if (p.baseSpecies.id !== m.baseSpeciesId) p.baseSpecies = ctx.battle.dex.species.get(m.baseSpeciesId);
	p.species = p.baseSpecies;
	p.details = p.getUpdatedDetails(); // (a change of forme that is not for good leaves them)
	if (p.species.id !== m.speciesId || p.species !== p.baseSpecies) {
		const sp = ctx.battle.dex.species.get(m.speciesId);
		if (toID(sp.baseSpecies) !== toID(DEX.species.get(m.sheetSpecies).baseSpecies)) throw new Unsupported(`forme:${m.speciesId}`);
		p.species = sp;
	}
	const stats = ctx.battle.spreadModify(p.species.baseStats, p.set);
	p.baseStoredStats = stats;
	for (const s of STATS5) p.storedStats[s] = stats[s];
	p.maxhp = p.baseMaxhp = ctx.battle.statModify(p.baseSpecies.baseStats, p.set, 'hp');
}

function applyMon(ctx, side, k, p, m) {
	const {battle} = ctx;
	const t = ctx.timers.mons[side][k] || null;
	const own = side === ctx.me;
	if (m.transformed) throw new Unsupported('transformed');
	applyForm(ctx, p, m);
	if (own) {
		if (m.maxhp !== null && (!m.stats || m.maxhp !== p.maxhp || STATS5.some(s => m.stats[s] !== p.storedStats[s]))) throw new Unsupported('stats');
		p.hp = m.hp;
	} else p.hp = m.fainted ? 0 : ctx.hidden.hp[k];
	p.fainted = m.fainted;
	const slot = ctx.input.sides[side].active.indexOf(k);
	p.isActive = p.isStarted = slot >= 0 && !m.fainted;
	p.previouslySwitchedIn = own ? (t ? 1 : 0) : m.inPlay ? 1 : 0;

	if (!STATUSES.has(m.status)) throw new Unsupported(`status:${m.status}`);
	p.status = m.status;
	const st = {id: m.status, target: p};
	if (m.status && m.status !== 'fnt' && !m.fainted) { // (one that fainted keeps its status in name only)
		const rec = t && t.status;
		if (!rec || rec.id !== m.status) throw new Unsupported(`status:${m.status}:start`);
		st.source = (rec.by && ctx.monAt(rec.by[0], rec.by[1])) || p;
		if (m.status === 'slp') {
			st.time = (ctx.hidden.counters[side][k] || {}).sleep;
			if (!Number.isInteger(st.time)) throw new Unsupported('status:slp:start');
			st.startTime = st.time + rec.seen;
		} else if (m.status === 'frz') {
			st.startTime = 3;
			st.time = Math.max(1, 3 - rec.seen);
		} else if (m.status === 'tox') st.stage = Math.max(0, rec.stage);
	}
	p.statusState = battle.initEffectState(st);

	Object.assign(p.boosts, m.boosts);
	if (p.item !== m.item) p.item = m.item;
	p.itemState = battle.initEffectState({id: p.item, target: p});
	p.lastItem = m.lastItem;
	p.itemKnockedOff = m.itemKnockedOff;
	p.ateBerry = m.ateBerry;
	p.types = m.types.slice();
	p.addedType = m.addedType;
	p.apparentType = p.types.join('/');
	p.weighthg = m.weighthg;
	p.baseAbility = m.baseAbility;
	applyAbility(ctx, p, m, t);

	for (const ms of p.moveSlots) {
		const used = t ? t.pp[ms.id] || 0 : 0;
		ms.pp = Math.max(0, ms.maxpp - used);
		ms.used = !!t && t.used.includes(ms.id);
	}
	if (own) ownPP(ctx, p, slot);
	if (t && t.lastMove && p.isActive) {
		p.lastMove = p.lastMoveUsed = battle.dex.getActiveMove(t.lastMove);
		const c = ctx.hidden.counters[side][k];
		p.lastMoveTargetLoc = c && c.aim ? c.aim : t.lastAim;
	}
	p.timesAttacked = m.timesAttacked;
	p.newlySwitched = m.inPlay ? m.newlySwitched : true; // (Showdown's value for one that never came in)
	p.activeMoveActions = m.activeMoveActions;
	p.canMegaEvo = m.canMega ? DEX.species.get(m.canMega).name : ctx.input.sides[side].megaUsed ? false : null;
	p.speed = p.storedStats.spe;
	return slot;
}

function applyAbility(ctx, p, m, t) {
	if (ABILITY_REFUSED.has(m.ability)) throw new Unsupported(`ability:${m.ability}`);
	// Both keep the raises of a foe until the next move, switch-in or end of turn, where they are used up. Only a raise
	// after the end of a turn can still wait at a decision; it is not in the input, so that decision is refused.
	if (p.isActive && ctx.timers.raised.includes(p.side.id === 'p1' ? 'p2' : 'p1')) {
		if (m.ability === 'opportunist') throw new Unsupported('ability:opportunist');
		if (m.item === 'mirrorherb') throw new Unsupported('item:mirrorherb');
	}
	if (t && t.bond) p.bondTriggered = true; // Battle Bond works once a game, and its line says when
	p.ability = m.ability;
	const st = ctx.battle.initEffectState({id: p.ability, target: p});
	p.abilityState = st;
	if (m.proteanUsed) st[m.ability === 'libero' ? 'libero' : 'protean'] = true;
	if (m.fallen) st.fallen = m.fallen;
	if (m.abilityCounter) {
		if (m.ability !== 'slowstart') throw new Unsupported(`ability:${m.ability}`);
		st.counter = m.abilityCounter;
	}
	if (m.berryWeaken) st.berryWeaken = true;
	if (p.isActive) {
		if (m.ability === 'unnerve') st.unnerved = true;
		else if (m.ability === 'trace') st.seek = true;
		else if (m.ability === 'gluttony') st.gluttony = true;
		else if (m.ability === 'cudchew' && m.ateBerry) throw new Unsupported('ability:cudchew');
	}
	if (t && m.ability === 'supersweetsyrup') p.syrupTriggered = true;
	if (m.baseSpeciesId === 'palafinhero') p.heroMessageDisplayed = p.isActive;
}

/** My own Pokémon's PP where my request shows it (an active one that is not locked into a move). */
function ownPP(ctx, p, slot) {
	const a = slot >= 0 && ctx.root.request && ctx.root.request.active ? ctx.root.request.active[slot] : null;
	if (!a || !a.moves) return;
	for (const mv of a.moves) {
		if (!Number.isInteger(mv.pp)) continue;
		const ms = p.moveSlots.find(x => x.id === mv.id);
		if (ms) ms.pp = mv.pp;
	}
}

function applyHits(ctx, p, m) {
	p.attackedBy = m.attackedBy.map(a => {
		const source = ctx.monAt(a.side, a.index);
		if (!source) throw new Unsupported('attacked-by');
		const damage = a.damage === null ? 0 : a.damage;
		return {source, damage, move: a.move, thisTurn: a.thisTurn, slot: a.slot, damageValue: a.hit ? damage : undefined};
	});
}

// ------------------------------------------------------------------------------------------------ field and sides
const WEATHERS = new Set(['', 'raindance', 'sunnyday', 'sandstorm', 'snowscape']);
const TERRAINS = new Set(['', 'electricterrain', 'grassyterrain', 'mistyterrain', 'psychicterrain']);
const PSEUDO = new Set(['trickroom', 'gravity', 'magicroom', 'wonderroom', 'fairylock']);
const SIDE_CONDITIONS = new Set(['tailwind', 'reflect', 'lightscreen', 'auroraveil', 'safeguard', 'spikes', 'toxicspikes',
	'stealthrock', 'stickyweb']);

function conditionState(ctx, id, target, by, extra) {
	const st = {id, ...(target ? {target} : {})};
	const src = by ? ctx.monAt(by[0], by[1]) : null;
	if (src) {
		st.source = src;
		st.sourceSlot = src.getSlot();
	}
	for (const f of Object.keys(extra)) if (extra[f] !== null && extra[f] !== undefined) st[f] = extra[f];
	return ctx.battle.initEffectState(st);
}

function bySeq(list, recs) {
	const at = x => (recs[x.id] ? recs[x.id].seq : 1e9);
	return list.map((x, i) => ({x, i})).sort((a, b) => at(a.x) - at(b.x) || a.i - b.i).map(e => e.x);
}

function applyField(ctx) {
	const {battle, input, timers} = ctx;
	const f = battle.field, w = input.field;
	if (!WEATHERS.has(w.weather)) throw new Unsupported(`weather:${w.weather}`);
	if (!TERRAINS.has(w.terrain)) throw new Unsupported(`field:${w.terrain}`);
	if (w.weather) {
		f.weather = w.weather;
		f.weatherState = conditionState(ctx, w.weather, f, timers.field.weather && timers.field.weather.by, {duration: w.weatherTurns});
	}
	if (w.terrain) {
		f.terrain = w.terrain;
		f.terrainState = conditionState(ctx, w.terrain, f, timers.field.terrain && timers.field.terrain.by, {duration: w.terrainTurns});
	}
	for (const x of bySeq(w.pseudoWeather, timers.field.pseudo)) {
		if (!PSEUDO.has(x.id)) throw new Unsupported(`field:${x.id}`);
		const rec = timers.field.pseudo[x.id];
		f.pseudoWeather[x.id] = conditionState(ctx, x.id, f, rec && rec.by, {duration: x.turns});
	}
}

function applySide(ctx, s) {
	const side = ctx.battle[s], from = ctx.input.sides[s], recs = ctx.timers.sides[s].conditions;
	side.sideConditions = {};
	for (const c of bySeq(from.conditions, recs)) {
		if (!SIDE_CONDITIONS.has(c.id)) throw new Unsupported(`side:${c.id}`);
		side.sideConditions[c.id] = conditionState(ctx, c.id, side, recs[c.id] && recs[c.id].by, {duration: c.turns, layers: c.layers});
	}
	side.totalFainted = from.totalFainted;
	side.pokemonLeft = side.pokemon.filter(p => !p.fainted).length;
	const faints = ctx.timers.sides[s].faints;
	side.faintedThisTurn = faints.length && faints[faints.length - 1] === ctx.input.turn - 1 ? side.pokemon.find(p => p.fainted) || null : null;
}

// ------------------------------------------------------------------------------------------------ the world
/** My own four in the request's order, as sheet indexes. */
function ownOrder(root, mons) {
	return root.request.side.pokemon.map(rp => {
		const name = rp.ident.replace(/^p[12][ab]?: /, '');
		const k = mons.findIndex(m => m.name.slice(0, 20) === name);
		if (k < 0) throw new Unsupported('slots');
		return k;
	});
}

function newBattle(seed) {
	const battle = new Battle({formatid: FORMAT_SPEC, seed, send: () => {}, deserialized: true});
	battle.format.onBegin?.call(battle);
	for (const rule of battle.ruleTable.keys()) {
		if (!'+*-!'.includes(rule.charAt(0))) battle.dex.formats.get(rule).onBegin?.call(battle);
	}
	return battle;
}

function build(root, hidden, seed) {
	const {timers} = root;
	const me = root.side;
	if (root.rules === 'closed' && !hidden.sets) throw new Unsupported('closed-sheets:no-beliefs');
	const input = hidden.sets ? closedInput(root, hidden.sets) : root.input;
	if (input.preview || !root.request || !root.request.active) throw new Unsupported('preview');
	for (const s of SIDES) {
		const sd = input.sides[s];
		if (sd.illusion || sd.mons.some(m => m.sheetAbility === 'illusion' || m.ability === 'illusion')) throw new Unsupported('illusion');
		if (sd.active.length !== 2 || sd.active.includes(null)) throw new Unsupported('slots');
	}
	if (timers.slots.length) throw new Unsupported(`slot:${timers.slots[0]}`);
	if (timers.statsMixed) throw new Unsupported('stats');

	const battle = newBattle(BUILD_SEED);
	const at = {p1: new Map(), p2: new Map()};
	const ctx = {root, input, timers, hidden, me, battle, monAt: (s, k) => at[s].get(k) || null,
		durationOf: id => battle.dex.conditions.getByID(id).duration || null};
	const myTeam = Teams.unpack(root.team);
	const orders = {};
	SIDES.forEach((s, n) => {
		const mons = input.sides[s].mons;
		const own = s === me;
		const sets = mons.map((m, k) => {
			if (own) {
				const mine = myTeam[k];
				return {...mine, name: m.name, evs: {...mine.evs}, ivs: {...FULL_IVS, ...mine.ivs}, gender: m.gender || 'N', level: m.level,
					moves: mine.moves.slice()};
			}
			return setOf(m, hidden.spreads[k] || {nature: 'Hardy', evs: {hp: 0, atk: 0, def: 0, spa: 0, spd: 0, spe: 0}},
				hidden.sets ? hidden.sets[k] : null, timers.sides[s].shiny.includes(k));
		});
		const order = orders[s] = own ? ownOrder(root, mons) : hidden.order;
		if (input.sides[s].active.some((k, i) => order[i] !== k)) throw new Unsupported('slots');
		const side = new Side(n === 0 ? 'P1' : 'P2', battle, n, order.map(k => sets[k]));
		side.team = sets;
		battle.sides[n] = side;
		order.forEach((k, i) => at[s].set(k, side.pokemon[i]));
	});
	battle.sides[0].foe = battle.sides[1];
	battle.sides[1].foe = battle.sides[0];
	battle.started = true;

	// the order in which abilities started, then everything else: Showdown's effectOrder counts up as effects start
	const all = [];
	for (const s of SIDES) for (const k of orders[s]) all.push([s, k, (timers.mons[s][k] || {came: 0}).came]);
	all.sort((a, b) => a[2] - b[2]);
	for (const [s, k] of all) {
		const p = at[s].get(k);
		const slot = applyMon(ctx, s, k, p, input.sides[s].mons[k]);
		if (slot >= 0) battle[s].active[slot] = p;
	}
	for (const [s, k] of all) {
		const p = at[s].get(k), m = input.sides[s].mons[k];
		applyVolatiles(ctx, s, k, p, m);
		applyHits(ctx, p, m);
	}
	for (const s of SIDES) applySide(ctx, s);
	applyField(ctx);

	// one step back, then Showdown's own turn start
	battle.turn = input.turn - 1;
	for (const s of SIDES) {
		for (const p of battle[s].active) {
			const m = input.sides[s].mons[orders[s][p.position]];
			p.moveThisTurnResult = m.moveLastTurnResult === null ? undefined : m.moveLastTurnResult === 1;
			p.activeTurns = m.activeTurns - (p.fainted ? 0 : 1);
		}
	}
	battle.log = previewLog(input);
	battle.endTurn();
	for (const [s, k] of all) {
		const p = at[s].get(k), m = input.sides[s].mons[k];
		p.newlySwitched = m.inPlay ? m.newlySwitched : true;
		p.statsRaisedThisTurn = m.statsRaisedThisTurn;
		p.statsLoweredThisTurn = m.statsLoweredThisTurn;
		if (!battle[s].active.includes(p)) {
			p.moveLastTurnResult = m.moveLastTurnResult === null ? undefined : m.moveLastTurnResult === 1;
			p.activeTurns = m.activeTurns;
		}
	}
	// an option refused at this decision has already changed my request
	if (root.request.update) battle[me].activeRequest.active = JSON.parse(JSON.stringify(root.request.active));

	battle.inputLog = [];
	battle.sentLogPos = battle.log.length;
	battle.prng = new PRNG(seed);
	battle.prngSeed = seed;
	return battle;
}

/** What the state reader reads from a log: the genders shown at team preview, and that a turn has begun. */
function previewLog(input) {
	const out = [];
	for (const s of SIDES) {
		for (const m of input.sides[s].mons) {
			out.push(`|poke|${s}|${DEX.species.get(m.sheetSpecies).name}, L${m.level}${m.gender ? `, ${m.gender}` : ''}|`);
		}
	}
	out.push('|start');
	return out;
}

/**
 * Closed sheets: the input with this world's sets for what is hidden. A Choice item among them has locked a Pokémon that
 * has moved in this stay (the player's own input cannot say so while the item is hidden).
 */
function closedInput(root, sets) {
	const input = filled(root.input, sets);
	const opp = root.side === 'p1' ? 'p2' : 'p1';
	const sd = input.sides[opp];
	for (const k of sd.active) {
		if (k === null) continue;
		const m = sd.mons[k], t = root.timers.mons[opp][k];
		const known = root.input.sides[opp].mons[k].item;
		if (known !== null && known !== root.beliefs.shown[k].item) continue; // (one it was given: not locked before it moves)
		if (!/^choice(band|scarf|specs)$/.test(m.item) || m.fainted || !t) continue;
		const [move] = t.used;
		if (t.used.length !== 1 || !m.moves.includes(move) || m.volatiles.some(v => v.id === 'choicelock')) continue;
		m.volatiles = [...m.volatiles, {id: 'choicelock', layers: null, stat: '', move, count: null, multiplier: null}].sort((a, b) => (a.id < b.id ? -1 : 1));
	}
	return input;
}

function buildWorld(root, hidden, seed) {
	const s = seedOf(seed);
	try {
		return {battle: build(root, hidden, s)};
	} catch (e) {
		if (e instanceof Unsupported) return {unsupported: [e.unsupported]};
		throw e;
	}
}

module.exports = {buildWorld, closedInput, Unsupported};
