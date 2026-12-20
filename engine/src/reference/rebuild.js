'use strict';
// TEST ONLY. A fresh Showdown battle rebuilt from the calculator's input alone (check 3.15b: "a fresh Showdown
// battle rebuilt from the calculator's input alone (true spreads supplied) gives the same reference damage
// values as the original battle for every pair"). Never loaded by the fact path (3.0e).
//
// The input is the state reader's (engine/src/calc/state.js), read with trueSpreads. Nothing else is used: no
// field of the original battle, no seed. Anything in the input this module cannot put into a battle exactly is
// refused loudly (UnsupportedInput), never skipped, so a round trip can never pass by leaving something out.
//
// rebuildBattle(input) -> Battle
//   1. Teams: each side's sheet in sheet order, each set rebuilt from its entry (sheet species, item and
//      ability; current moves; the true spread; level; gender, so Showdown draws no random gender). Team
//      preview brings the active Pokémon first (slot order), then the other entries in play, then the entries
//      with an exact HP (brought in the original; the true-spread input gives HP only to those), then the rest
//      of the sheet in order, up to four.
//   2. Forms, on both sides before any raw state is written (a form change runs Showdown's events, e.g. a new
//      ability's Intimidate): an entry whose species differs from its sheet species is Mega Evolved with
//      Showdown's own runMegaEvo when that is its Mega form, else changed with Showdown's formeChange
//      (permanent when its base species changed too).
//   3. Raw state, written straight into the battle's fields (no events): HP, fainted, status, boosts, item and
//      its history (last item, knocked off, berry eaten), ability, types, volatiles (replaced as a whole),
//      turns on the field, weight, the Mega flags, side conditions (replaced), fainted count, weather, terrain
//      and pseudo-weathers with their turns left (replaced), the turn number. Any Illusion is cleared (the
//      input shows what the player sees; Illusion never changes a damage value).
//   4. Checks: every entry's stats and max HP equal the input's (else UnsupportedInput).
//   5. The input player's view of the opponent's Illusion user written into the log (shownIllusionHistory below:
//      the state reader reads it from there), so the rebuilt battle reads back to the same input.
// Building blocks also exported: buildBattle, applyMonState, applyField, applySideConditions.

const {Teams, Dex} = require('pokemon-showdown');
const {Battle} = require('pokemon-showdown/dist/sim/battle');
const {FORMAT_SPEC} = require('../config');

class UnsupportedInput extends Error {}

const DEX = Dex.mod('champions');
const BOOSTS = ['atk', 'def', 'spa', 'spd', 'spe', 'accuracy', 'evasion'];
const STATS5 = ['atk', 'def', 'spa', 'spd', 'spe'];

function seedOf(seed) {
	if (typeof seed === 'string') return seed;
	return `sodium,${(seed >>> 0).toString(16).padStart(32, '0')}`;
}

function buildBattle({p1, p2, seed = 1, bring1 = null, bring2 = null}) {
	const battle = new Battle({formatid: FORMAT_SPEC, seed: seedOf(seed), send: () => {}});
	battle.setPlayer('p1', {name: 'P1', team: Teams.pack(p1)});
	battle.setPlayer('p2', {name: 'P2', team: Teams.pack(p2)});
	for (const [id, bring] of [['p1', bring1], ['p2', bring2]]) {
		const c = bring || `team ${[...Array(Math.min(4, (id === 'p1' ? p1 : p2).length)).keys()].map(i => i + 1).join('')}`;
		if (!battle.choose(id, c)) throw new Error(`rebuild: team preview choice '${c}' refused for ${id}`);
	}
	return battle;
}

function effectState(battle, obj) {
	const o = {};
	for (const k of Object.keys(obj)) if (obj[k] !== null && obj[k] !== undefined && obj[k] !== '') o[k] = obj[k];
	return battle.initEffectState(o);
}

/** Raw mon fields (the U1 building block, extended). */
function applyMonState(battle, p, st) {
	for (const k of Object.keys(st)) {
		const v = st[k];
		switch (k) {
		case 'hp': p.hp = v; break;
		case 'fainted': p.fainted = v; break;
		case 'status':
			p.status = v || '';
			p.statusState = effectState(battle, {id: p.status, target: p});
			break;
		case 'boosts':
			for (const b of Object.keys(v)) {
				if (!BOOSTS.includes(b)) throw new UnsupportedInput(`rebuild: unknown boost ${b}`);
				p.boosts[b] = v[b];
			}
			break;
		case 'item':
			if (p.item !== (v || '')) {
				p.item = v || '';
				p.itemState = effectState(battle, {id: p.item, target: p});
			}
			break;
		case 'lastItem': p.lastItem = v || ''; break;
		case 'itemKnockedOff': p.itemKnockedOff = v; break;
		case 'ateBerry': p.ateBerry = v; break;
		case 'ability':
			if (p.ability !== v) {
				p.ability = v;
				p.abilityState = effectState(battle, {id: p.ability, target: p});
			}
			break;
		case 'baseAbility': p.baseAbility = v; break;
		case 'types': p.types = v.slice(); break;
		case 'addedType': p.addedType = v || ''; break;
		case 'volatiles':
			p.volatiles = {};
			for (const x of v) {
				const metronome = x.id === 'metronome'; // the Metronome item keeps its move as lastMove
				p.volatiles[x.id] = effectState(battle, {id: x.id, target: p, layers: x.layers, bestStat: x.stat || null,
					move: metronome ? null : x.move || null, lastMove: metronome ? x.move : null,
					numConsecutive: x.count, multiplier: x.multiplier === null || x.multiplier === undefined ? null : x.multiplier / 4096});
			}
			break;
		case 'proteanUsed':
			delete p.abilityState.protean;
			delete p.abilityState.libero;
			if (v) p.abilityState[p.ability === 'libero' ? 'libero' : 'protean'] = true;
			break;
		case 'fallen':
			if (v) p.abilityState.fallen = v;
			else delete p.abilityState.fallen;
			break;
		case 'abilityCounter': // Slow Start's turns left (U7)
			if (v) p.abilityState.counter = v;
			else delete p.abilityState.counter;
			break;
		case 'berryWeaken': // Ripen (U7)
			if (v) p.abilityState.berryWeaken = true;
			else delete p.abilityState.berryWeaken;
			break;
		case 'timesAttacked': p.timesAttacked = v; break;
		case 'moveLastTurnResult': p.moveLastTurnResult = v === null ? undefined : v === 1; break;
		case 'newlySwitched': p.newlySwitched = v; break;
		case 'hurtThisTurn': p.hurtThisTurn = v ? (p.hp || 1) : null; break; // only whether it was hurt is read
		case 'statsRaisedThisTurn': p.statsRaisedThisTurn = v; break;
		case 'statsLoweredThisTurn': p.statsLoweredThisTurn = v; break;
		case 'activeTurns': p.activeTurns = v; break;
		case 'activeMoveActions': p.activeMoveActions = v; break;
		case 'weighthg': p.weighthg = v; break;
		default:
			throw new UnsupportedInput(`rebuild: mon field '${k}' is not supported`);
		}
	}
}

function applyField(battle, field) {
	const f = battle.field;
	for (const k of Object.keys(field)) {
		const v = field[k];
		switch (k) {
		case 'weather':
			f.weather = v || '';
			f.weatherState = effectState(battle, {id: f.weather, duration: field.weatherTurns});
			break;
		case 'terrain':
			f.terrain = v || '';
			f.terrainState = effectState(battle, {id: f.terrain, duration: field.terrainTurns});
			break;
		case 'weatherTurns': case 'terrainTurns': break; // set with weather / terrain
		case 'pseudoWeather':
			f.pseudoWeather = {};
			for (const x of v) f.pseudoWeather[x.id] = effectState(battle, {id: x.id, duration: x.turns});
			break;
		default:
			throw new UnsupportedInput(`rebuild: field '${k}' is not supported`);
		}
	}
}

function applySideConditions(battle, side, conditions) {
	side.sideConditions = {};
	for (const c of conditions) {
		for (const k of Object.keys(c)) {
			if (!['id', 'turns', 'layers'].includes(k)) throw new UnsupportedInput(`rebuild: side condition field '${k}'`);
		}
		side.sideConditions[c.id] = effectState(battle, {id: c.id, target: side, duration: c.turns, layers: c.layers});
	}
}

const MON_KEYS = new Set(['name', 'sheetSpecies', 'sheetItem', 'sheetAbility', 'speciesId', 'baseSpeciesId', 'level',
	'gender', 'inPlay', 'types', 'addedType', 'hp', 'maxhp', 'hpPercent', 'hpMark', 'fainted', 'status', 'boosts', 'item',
	'lastItem', 'itemKnockedOff', 'ateBerry', 'ability', 'baseAbility', 'moves', 'volatiles', 'activeTurns',
	'activeMoveActions', 'canMega', 'transformed', 'weighthg', 'proteanUsed', 'fallen', 'abilityCounter', 'berryWeaken',
	'timesAttacked',
	'moveLastTurnResult', 'newlySwitched', 'hurtThisTurn', 'statsRaisedThisTurn', 'statsLoweredThisTurn', 'willMove',
	'attackedBy', 'stats', 'spread']);
const SIDE_KEYS = new Set(['active', 'megaUsed', 'illusion', 'totalFainted', 'conditions', 'mons']);
const FIELD_KEYS = new Set(['weather', 'weatherTurns', 'terrain', 'terrainTurns', 'pseudoWeather']);
const TOP_KEYS = new Set(['side', 'turn', 'preview', 'field', 'sides']);

function setOf(m) {
	if (!m.spread) throw new UnsupportedInput(`rebuild: ${m.name} has no spread (true spreads must be supplied)`);
	if (m.transformed) throw new UnsupportedInput(`rebuild: ${m.name} is transformed`);
	const sp = DEX.species.get(m.sheetSpecies);
	return {
		name: m.name, species: sp.name, item: m.sheetItem, ability: m.sheetAbility, moves: m.moves.slice(),
		nature: m.spread.nature, evs: {...m.spread.evs}, ivs: {...m.spread.ivs}, level: m.level,
		gender: m.gender || 'N',
	};
}

function rebuildBattle(input) {
	if (!input || !input.sides || !input.field) throw new UnsupportedInput('rebuild: not a state reader input');
	for (const k of Object.keys(input)) if (!TOP_KEYS.has(k)) throw new UnsupportedInput(`rebuild: input field '${k}'`);
	for (const k of Object.keys(input.field)) if (!FIELD_KEYS.has(k)) throw new UnsupportedInput(`rebuild: field '${k}'`);
	if (input.preview) throw new UnsupportedInput('rebuild: a team-preview input has no battle to rebuild');
	const teams = {}, bring = {};
	for (const s of ['p1', 'p2']) {
		const side = input.sides[s];
		for (const k of Object.keys(side)) if (!SIDE_KEYS.has(k)) throw new UnsupportedInput(`rebuild: side field '${k}'`);
		for (const m of side.mons) {
			for (const k of Object.keys(m)) if (!MON_KEYS.has(k)) throw new UnsupportedInput(`rebuild: mon field '${k}'`);
		}
		teams[s] = side.mons.map(setOf);
		if (side.active.length !== 2 || side.active.some(k => k === null)) {
			throw new UnsupportedInput(`rebuild: side ${s} does not have two Pokémon on the field`);
		}
		const order = [...side.active];
		for (const [k, m] of side.mons.entries()) if (m.inPlay && !order.includes(k)) order.push(k);
		// then the entries the true-spread input gives an exact HP (brought in the original), then the rest
		for (const [k, m] of side.mons.entries()) if (m.hp !== null && !order.includes(k)) order.push(k);
		for (let k = 0; k < side.mons.length; k++) if (!order.includes(k)) order.push(k);
		const n = Math.min(4, side.mons.length);
		if (side.mons.filter(m => m.inPlay).length > n) throw new UnsupportedInput(`rebuild: more than ${n} in play on ${s}`);
		bring[s] = `team ${order.slice(0, n).map(k => k + 1).join('')}`;
	}
	const battle = buildBattle({p1: teams.p1, p2: teams.p2, bring1: bring.p1, bring2: bring.p2});
	// Forms first, on both sides: a form change runs Showdown's events (a new ability's start, e.g. Intimidate),
	// which must not reach raw state already written.
	const placed = [];
	for (const s of ['p1', 'p2']) {
		const side = input.sides[s];
		const bs = battle[s];
		if (bs.active.map(p => bs.team.indexOf(p.set)).join() !== side.active.join()) {
			throw new UnsupportedInput(`rebuild: ${s}'s active Pokémon could not be placed`);
		}
		for (const p of bs.pokemon) {
			const m = side.mons[bs.team.indexOf(p.set)];
			if (p.species.id !== m.speciesId) {
				if (p.canMegaEvo && DEX.species.get(p.canMegaEvo).id === m.speciesId) {
					battle.actions.runMegaEvo(p);
				} else {
					const permanent = m.baseSpeciesId !== p.baseSpecies.id;
					p.formeChange(m.speciesId, null, permanent);
				}
				if (p.species.id !== m.speciesId) throw new UnsupportedInput(`rebuild: ${m.name} could not become ${m.speciesId}`);
			}
			if (p.baseSpecies.id !== m.baseSpeciesId) throw new UnsupportedInput(`rebuild: ${m.name} base species differs`);
			placed.push([s, p, m]);
		}
	}
	// Then raw state, written straight into the fields (no events).
	for (const [, p, m] of placed) {
		p.illusion = null;
		if (m.inPlay && !p.previouslySwitchedIn) p.previouslySwitchedIn = 1;
		if (m.hp === null || m.maxhp === null) throw new UnsupportedInput(`rebuild: ${m.name} has no exact HP`);
		if (p.maxhp !== m.maxhp) throw new UnsupportedInput(`rebuild: ${m.name} max HP ${p.maxhp}, input ${m.maxhp}`);
		if (!m.stats || STATS5.some(x => p.storedStats[x] !== m.stats[x])) {
			throw new UnsupportedInput(`rebuild: ${m.name} stats differ from the input`);
		}
		applyMonState(battle, p, {
			hp: m.hp, fainted: m.fainted, status: m.status, boosts: m.boosts, item: m.item, lastItem: m.lastItem,
			itemKnockedOff: m.itemKnockedOff, ateBerry: m.ateBerry, ability: m.ability, baseAbility: m.baseAbility,
			types: m.types, addedType: m.addedType, volatiles: m.volatiles, activeTurns: m.activeTurns,
			activeMoveActions: m.activeMoveActions, weighthg: m.weighthg, proteanUsed: m.proteanUsed, fallen: m.fallen,
			abilityCounter: m.abilityCounter, berryWeaken: m.berryWeaken,
			timesAttacked: m.timesAttacked, moveLastTurnResult: m.moveLastTurnResult, newlySwitched: m.newlySwitched,
			hurtThisTurn: m.hurtThisTurn, statsRaisedThisTurn: m.statsRaisedThisTurn,
			statsLoweredThisTurn: m.statsLoweredThisTurn,
		});
		if (m.fainted) {
			p.isActive = false;
			p.isStarted = false;
		}
	}
	// Within-turn state: who hit whom (attackers are this battle's own Pokémon) and Showdown's queue (a move
	// action for each Pokémon still to move; which move is not in the input, so its first move is queued).
	const monAt = (s, k) => battle[s].pokemon.find(x => battle[s].team.indexOf(x.set) === k);
	battle.queue.list = [];
	for (const [s, p, m] of placed) {
		p.attackedBy = m.attackedBy.map(a => {
			const source = monAt(a.side, a.index);
			if (!source) throw new UnsupportedInput(`rebuild: ${m.name} was hit by a Pokémon not in the battle`);
			if (a.damage === null) throw new UnsupportedInput(`rebuild: ${m.name} has a hit with no exact damage`);
			return {source, damage: a.damage, move: a.move, thisTurn: a.thisTurn, slot: a.slot,
				damageValue: a.hit ? a.damage : undefined};
		});
		if (m.willMove === null) throw new UnsupportedInput(`rebuild: whether ${m.name} still moves is not known`);
		if (m.willMove) {
			if (!m.inPlay || !battle[s].active.includes(p)) throw new UnsupportedInput(`rebuild: ${m.name} moves but is not on the field`);
			const moveid = p.moveSlots[0].id;
			battle.queue.list.push({choice: 'move', order: 200, priority: 0, fractionalPriority: 0, speed: p.speed,
				pokemon: p, moveid, targetLoc: 0, originalTarget: battle[s].foe.active[0], mega: false,
				move: battle.dex.getActiveMove(moveid)});
		}
	}
	for (const s of ['p1', 'p2']) {
		const side = input.sides[s];
		const bs = battle[s];
		if (side.megaUsed) for (const p of bs.pokemon) p.canMegaEvo = false;
		bs.totalFainted = side.totalFainted;
		applySideConditions(battle, bs, side.conditions);
	}
	applyField(battle, input.field);
	battle.turn = input.turn;
	shownIllusionHistory(battle, input);
	return battle;
}

/**
 * Step 5: what the input's player was shown of the opponent's Illusion user, written into the battle log (the
 * state reader reads it from there since the 8.4c leak fix: state.js illusionShown). The input holds it exactly: the
 * Illusion user's entry is in play only once a line named it as itself, and the side's Illusion marker is off only
 * once a '|faint|' line named it (one Illusion user per team: Species Clause, and only the Zoroark line has the
 * ability), or, for both, once the Pokémon it was shown as fainting was shown coming back (hunt round 1; the reader
 * then counts the Illusion user as shown and fainted, so the same two lines give the same input). So an in-play
 * Illusion entry gets a '|replace|' line naming it (as Illusion's end writes it) and, with the marker off, a '|faint|'
 * line naming it. The lines name the Pokémon only (the reader reads nothing else of them).
 */
function shownIllusionHistory(battle, input) {
	const opp = input.side === 'p1' ? 'p2' : 'p1';
	const side = input.sides[opp];
	for (const m of side.mons) {
		if (m.sheetAbility !== 'illusion') continue;
		const p = battle[opp].pokemon.find(x => x.set.name === m.name);
		if (m.inPlay) battle.log.push(`|replace|${opp}a: ${m.name}|${p ? p.details : m.speciesId}`);
		if (!side.illusion) {
			if (!m.fainted) throw new UnsupportedInput(`rebuild: ${opp}'s Illusion marker is off but ${m.name} has not fainted`);
			battle.log.push(`|faint|${opp}a: ${m.name}`);
		}
	}
}

module.exports = {rebuildBattle, buildBattle, applyMonState, applyField, applySideConditions, UnsupportedInput};
