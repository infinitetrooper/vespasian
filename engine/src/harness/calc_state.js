'use strict';
// TEST ONLY. Checks 3.15a, 3.15b, 3.15d and the reader's part of 3.6a: reading battle state into the calculator.
//
// compareInputToBattle(input, battle, side, {trueSpreads = false}) -> {mismatches: [{path, input, battle}]}
//   Every field of a state reader input (engine/src/calc/state.js) against the battle it was read from, field by
//   field, worked out here by separate code. Where it can, this code takes its values from somewhere other than
//   the field the reader reads: the shown HP from Showdown's own getHealth (a pure function), which opponent
//   Pokémon have been seen, the preview genders and whether a side has Mega Evolved from the player's own view
//   (Phase 1's engine/src/view.js on the battle log). The input's shape is checked against SCHEMA (no field
//   missing, none extra). An opponent side whose sheet holds an Illusion user has its "seen" rule checked
//   against the battle fields instead of the view (the view shows the disguise; counted by run()), except the
//   Illusion user itself: seen once the view has named it, and the side's Illusion marker on until the view has
//   shown it faint (user decision 2026-12-18 on check 8.4c's leaks); or, once the view has shown a Pokémon fainting
//   and then coming back onto the field (the one that fainted was the Illusion user, disguised as it), seen and
//   fainted, the marker off (hunt round 1, orchestrator decision 2026-12-20).
//   The player's view (not trueSpreads) is what the player can know (V2; docs/verification/v2/w6b.md): its own Pokémon's
//   stats are null while an opponent's hidden ones are in them (foreignStats below, from the view lines alone), else the
//   battle's; an opponent's Counter, Mirror Coat or Chilly Reception is there only once its move line was shown.
//   A species is named as the calculator lists it (a cosmetic form it does not list: the form it belongs to).
//
// run({points, seed, sources = ['random', 'maxdamage'], rebuild = true, shard = 0, shards = 1, progressPath?,
//      progressEveryS = 60, check = '3.15', runSeed?, buildHash?}) -> summary
//   Plays games with the phase's provisional teams (engine/src/calc/teams3.js), random and max-damage bots in
//   turn, and stops at every decision point (a side owing a choice with more than one legal option; team preview,
//   turn and switch decisions), both seats, until `points` points are read. Per point:
//     3.6a  the battle (Showdown's serialization, random-number state included) is byte-identical before and
//           after reading it twice (player's view, and true spreads);
//     3.15a both inputs equal the battle field by field (compareInputToBattle), and pack / unpack gives each back
//           exactly;
//     3.15b (rebuild) at a point with two Pokémon on each side: a battle rebuilt from the true-spread input alone
//           (engine/src/reference/rebuild.js) reads back to the same input, and the reference
//           (engine/src/reference/damage.js) gives the same values on it as on the original for every pair:
//           every damaging move of every standing active Pokémon against every other standing active Pokémon
//           (its partner included): kind, the 16 rolls, the 16 critical-hit rolls, the values after Showdown's
//           damage step (dealt), the type multiplier and the accuracy. A point with an opponent active under
//           Illusion is not rebuilt (its input shows the disguise by design [C12]); counted as excludedIllusion. Nor
//           is a point whose input shows a disguise's faint (an Illusion user fainted disguised, the Pokémon it was
//           shown as not shown back since; hunt round 1 decision 2026-12-21): counted as excludedIllusionFaint
//           (rebuildExclusion).
//     An input the rebuild refuses (UnsupportedInput) or any error is counted and fails the run.
//   shard / shards: this process plays only games g with g % shards === shard (for parallel formal runs).
//   examplesPath: every failure example is also appended there as it happens (one JSON line each).
//
// viewPairs({pairs, seed, plant?}) -> summary (3.15d)
//   Pairs of games at a p1 decision whose player data (request and view) is byte-identical while hidden state
//   differs: the opponent's spread, the battle's random seed, or the opponent's pending choice (Phase 1's pair
//   builder, engine/src/harness/botpairs.js, with this phase's teams), plus an added kind, 'bring': at the start
//   of turn 1, p2 led the same two but brought a different two behind them. The two inputs (player's view) must
//   be identical. plant 'peek' (the harness self-test): the reader is given the true spreads; spread pairs then
//   differ.
//
// CLI: node engine/src/harness/calc_state.js --points 1000 --seed 1 [--rebuild false] [--progressPath p]
//      node engine/src/harness/calc_state.js --mode pairs --pairs 200 --seed 1 [--plant peek]

const fs = require('node:fs');
const util = require('node:util');
const {Game} = require('../game');
const {Teams3} = require('../calc/teams3');
const {IllusionPairs, IllusionEvents, bringIllusion} = require('./illusion_teams');
const {readState, SCHEMA, schemaProblems, BOOSTS, STATS5, STATS6} = require('../calc/state');
const {packState, unpackState} = require('../calc/pack');
const {viewLines} = require('../view');
const {RandomBot} = require('../bots/random');
const {MaxDamageBot} = require('../bots/maxdamage');
const {forBots} = require('./bot_calc');
const {spreads} = require('../spreads');
const {decide} = require('../decide');
const {Rng} = require('../rng');
const {Reference, slotOf} = require('../reference/damage');
const {rebuildBattle, UnsupportedInput} = require('../reference/rebuild');
const {ProgressWriter} = require('../calc/progress');
const {candidate, KINDS} = require('./botpairs');
const {main} = require('./cli');
const {Dex} = require('pokemon-showdown');

const DEX = Dex.mod('champions');
const CHOICE = new Set(['choiceband', 'choicescarf', 'choicespecs']);
const toID = s => String(s || '').toLowerCase().replace(/[^a-z0-9]+/g, '');

// ---------------------------------------------------------------------------------------------------------
// 3.15a: field by field

/**
 * What the viewer has been shown, from its own view of the battle log. back[s]: the names shown fainting and later
 * shown coming onto the field (switch, drag or replace) with no Revival Blessing shown bringing them back in between
 * (hunt round 1 decision: the Pokémon that fainted was then the side's Illusion user, disguised as that one).
 */
function shown(battle, viewer) {
	const lines = viewLines(battle.log, viewer);
	const genders = {p1: [], p2: []};
	const seen = {p1: new Set(), p2: new Set()};
	const fainted = {p1: new Set(), p2: new Set()}; // names shown fainting
	const down = {p1: new Set(), p2: new Set()}; // shown fainting, not shown since on the field or revived
	const back = {p1: new Set(), p2: new Set()};
	// names whose stay on the field Illusion's end revealed ('|replace|') with no own move shown since
	const lockHidden = {p1: new Set(), p2: new Set()};
	// slot ('p2a') -> the first own move shown since the last switch-in there ('' none yet): the Choice lock a player
	// infers for a disguise (hunt round 1 decision)
	const firstMove = {};
	const mega = {p1: false, p2: false};
	// 'p2a' -> the name standing there; the slots where one of two shown under one name fainted while the other stood
	// (decision 2026-12-22: the one standing is the live Pokémon of that name); the names that fainted so; and the
	// name last shown fainting in each slot
	const stand = {}, gone = new Set(), beside = {p1: new Set(), p2: new Set()}, fell = {};
	// an attack's hit ends Illusion, a knockout too: an untagged '|-damage|' on a Pokémon that is not the one using the
	// move. One that faints after such a hit with no '|replace|' was the real one, so the one of that name still standing
	// is the Illusion user, and the viewer knows it from then on (told: slot -> true while it stays; toldSide)
	const struck = new Set(), told = new Set(), toldSide = {p1: false, p2: false}, toldFell = {p1: false, p2: false};
	const toldLock = {p1: false, p2: false};
	let user = null;
	const mate = slot => slot[0] + slot[1] + (slot[2] === 'a' ? 'b' : 'a');
	for (const line of lines) {
		const parts = line.split('|');
		const tag = parts[1];
		const where = /^p[12][ab]: /.test(parts[2] || '') ? parts[2].slice(0, 3) : null;
		if (!tag || tag === 'upkeep' || tag === 'turn') user = null;
		else if (tag === 'move') user = where;
		else if (tag === '-damage' && where && where !== user && parts.length === 4) struck.add(where);
		else if (where && (tag === 'switch' || tag === 'drag' || tag === 'replace')) {
			struck.delete(where);
			told.delete(where);
		}
		if (tag === 'poke') {
			const g = parts[3].split(', ').slice(1).find(x => x === 'M' || x === 'F');
			genders[parts[2]].push(g || '');
		} else if (tag === 'switch' || tag === 'drag' || tag === 'replace') {
			const m = /^(p[12])[ab]: (.*)$/.exec(parts[2]);
			if (m) {
				if (tag !== 'replace') firstMove[parts[2].slice(0, 3)] = '';
				stand[parts[2].slice(0, 3)] = m[2];
				gone.delete(parts[2].slice(0, 3));
				seen[m[1]].add(m[2]);
				if (down[m[1]].delete(m[2])) back[m[1]].add(m[2]);
				if (tag === 'replace') toldLock[m[1]] = false; // (the name's own rule from here on)
				if (tag === 'replace') lockHidden[m[1]].add(m[2]);
				else lockHidden[m[1]].delete(m[2]);
			}
		} else if (tag === 'move') {
			const m = /^(p[12])[ab]: (.*)$/.exec(parts[2]);
			const called = parts.slice(4).some(t => t.startsWith('[from]') && t !== '[from]lockedmove');
			if (m && !called && told.has(where)) toldLock[m[1]] = false;
			if (m && !called) lockHidden[m[1]].delete(m[2]);
			if (m && !called && firstMove[parts[2].slice(0, 3)] === '') firstMove[parts[2].slice(0, 3)] = toID(parts[3]);
		} else if (tag === 'faint') {
			const m = /^(p[12])[ab]: (.*)$/.exec(parts[2]);
			if (m) {
				const slot = parts[2].slice(0, 3);
				delete stand[slot];
				fell[slot] = m[2];
				if (told.has(slot)) toldFell[m[1]] = true;
				if (stand[mate(slot)] === m[2] && struck.has(slot) && !told.has(mate(slot))) {
					told.add(mate(slot));
					toldSide[m[1]] = toldLock[m[1]] = true;
					fainted[m[1]].add(m[2]);
				} else if (stand[mate(slot)] === m[2]) {
					gone.add(slot);
					beside[m[1]].add(m[2]);
				} else fainted[m[1]].add(m[2]);
				down[m[1]].add(m[2]);
			}
		} else if (tag === 'swap') {
			const a = parts[2].slice(0, 3), b = mate(a);
			if (a[2] !== 'ab'[Number(parts[3])]) {
				for (const o of [stand, fell]) [o[a], o[b]] = [o[b], o[a]];
				for (const o of [gone, struck, told]) {
					const ga = o.has(a), gb = o.has(b);
					o.delete(a);
					o.delete(b);
					if (ga) o.add(b);
					if (gb) o.add(a);
				}
				if (user === a || user === b) user = mate(user);
			}
		} else if (tag === '-heal' && parts.includes('[from] move: Revival Blessing')) {
			const m = /^(p[12])[ab]?: (.*)$/.exec(parts[2]);
			if (m) down[m[1]].delete(m[2]);
		} else if (tag === '-mega') {
			const m = /^(p[12])/.exec(parts[2]);
			if (m) mega[m[1]] = true;
		}
	}
	return {genders, seen, fainted, back, lockHidden, firstMove, mega, gone, beside, fell, told, toldSide, toldFell, toldLock};
}

/**
 * The slots whose Pokémon has stats made from the other side's, which `viewer` cannot know, from its view lines alone:
 * Transform copies the stats of the one it names, Power Split, Guard Split and Speed Swap make both of theirs from the two.
 * They go with the Pokémon on Ally Switch and end when it leaves, faints or changes form. Read as a history of who
 * gave what to whom: slot -> the sides whose numbers its Pokémon's stats rest on.
 */
function foreignStats(battle, viewer) {
	const rests = new Map(); // 'p1a' -> 'p1', 'p2' or 'p1p2'
	const of = slot => rests.get(slot) || slot.slice(0, 2);
	const both = (a, b) => ['p1', 'p2'].filter(s => a.includes(s) || b.includes(s)).join('');
	for (const line of viewLines(battle.log, viewer)) {
		const [, tag, who = '', what = '', ...rest] = line.split('|');
		const slot = (/^(p[12][ab]): /.exec(who) || [])[1];
		if (!slot) continue;
		switch (tag) {
		case 'switch': case 'drag': case 'faint': case 'detailschange': case '-formechange':
			rests.delete(slot);
			break;
		case '-transform':
			rests.set(slot, of(what.slice(0, 3)));
			break;
		case 'swap': {
			const mate = slot.slice(0, 2) + (slot[2] === 'a' ? 'b' : 'a');
			if ('ab'[Number(what)] !== mate[2]) break;
			const [mine, other] = [of(slot), of(mate)];
			rests.set(slot, other);
			rests.set(mate, mine);
			break;
		}
		case '-activate': {
			if (!['move: Power Split', 'move: Guard Split', 'move: Speed Swap'].includes(what)) break;
			const partner = rest.map(t => (/^\[of\] (p[12][ab]): /.exec(t) || [])[1]).find(Boolean);
			const mixed = both(of(slot), of(partner));
			rests.set(slot, mixed);
			rests.set(partner, mixed);
			break;
		}
		default:
		}
	}
	return new Set([...rests].filter(([slot, from]) => from !== slot.slice(0, 2)).map(([slot]) => slot));
}

/** The moves the Pokémon in `slot` was shown to use since the turn began. */
function shownThisTurn(battle, viewer, slot) {
	const lines = viewLines(battle.log, viewer);
	const start = lines.map(l => l.startsWith('|turn|')).lastIndexOf(true);
	return lines.slice(start + 1).filter(l => l.startsWith(`|move|${slot}: `)).map(l => toID(l.split('|')[3]));
}

// The calculator's own list of species; a cosmetic form that is not on it goes by the form it belongs to.
const LISTED = require('../../../calc/data/dex.json').species;
function listed(sp) {
	return Object.hasOwn(LISTED, sp.id) || !DEX.species.get(sp.id).isCosmeticForme ? sp.id : toID(DEX.species.get(sp.id).baseSpecies);
}

function healthOf(p) {
	const shared = p.getHealth().shared; // '54/100y', '100/100', '0 fnt', '20/100r brn'
	if (/^0 fnt/.test(shared)) return {pct: 0, mark: ''};
	const m = /^(\d+)\/100([gyr]?)/.exec(shared);
	if (!m) throw new Error(`unexpected shown health ${shared}`);
	return {pct: Number(m[1]), mark: m[2]};
}

function sheetMega(set, megaUsed) {
	if (megaUsed) return '';
	const sp = DEX.species.get(set.species);
	const item = DEX.items.get(set.item);
	const ms = item.megaStone;
	if (!ms) return '';
	let t = ms[sp.name];
	if (t && DEX.species.get(t).gen >= 9) return toID(t);
	t = ms[sp.baseSpecies];
	return t && t !== sp.name ? toID(t) : '';
}

function vols(p) {
	return Object.keys(p.volatiles).sort().map(id => {
		const v = p.volatiles[id];
		return {id, layers: typeof v.layers === 'number' ? v.layers : null, stat: v.bestStat || '',
			move: v.move || (id === 'metronome' ? v.lastMove || '' : ''),
			count: typeof v.numConsecutive === 'number' ? v.numConsecutive : null,
			multiplier: typeof v.multiplier === 'number' ? v.multiplier * 4096 : null};
	});
}

// What the battle's fields say for the per-Pokémon turn state (the shown Pokémon's, under Illusion).
function turnOf(p) {
	const last = p.moveLastTurnResult;
	return {
		proteanUsed: Boolean(p.abilityState.protean) || Boolean(p.abilityState.libero),
		fallen: p.abilityState.fallen || 0, abilityCounter: p.abilityState.counter || 0,
		berryWeaken: Boolean(p.abilityState.berryWeaken), timesAttacked: p.timesAttacked,
		moveLastTurnResult: last === undefined || last === null ? null : last ? 1 : 0,
		newlySwitched: p.newlySwitched, hurtThisTurn: Boolean(p.hurtThisTurn),
		statsRaisedThisTurn: p.statsRaisedThisTurn, statsLoweredThisTurn: p.statsLoweredThisTurn,
	};
}
const NO_TURN = {proteanUsed: false, fallen: 0, abilityCounter: 0, berryWeaken: false, timesAttacked: 0,
	moveLastTurnResult: null, newlySwitched: false,
	hurtThisTurn: false, statsRaisedThisTurn: false, statsLoweredThisTurn: false, willMove: 0};

// The player knows who still moves this turn unless, in this turn's log, a Pokémon has come in and no move has
// been tried and the turn has not ended (Showdown runs switches before moves; a queued opponent switch is hidden).
function queueShown(log) {
	let start = 0;
	for (let i = log.length - 1; i >= 0; i--) if (/^\|turn\|/.test(log[i])) { start = i + 1; break; }
	const since = log.slice(start);
	return since.some(l => /^\|(move|cant|upkeep)\|/.test(l)) || !since.some(l => /^\|(switch|drag)\|/.test(l));
}

// What the battle's fields say for the within-turn state (queue and who hit it). The attacker as the viewer saw it:
// under Illusion the Pokémon it imitates; one that fainted disguised (Showdown dropped the disguise) the Pokémon it
// was shown as fainting, until the viewer was shown otherwise (faintedAs; hunt round 1 decision 2026-12-21).
function withinOf(battle, p, {exact, known, viewer, faintedAs = new Map(), told = new Set()}) {
	const moves = !p.fainted && battle.queue.list.some(a => a.choice === 'move' && a.pokemon === p);
	return {
		willMove: exact || known ? (moves ? 1 : 0) : null,
		attackedBy: p.attackedBy.map(a => {
			const src = a.source;
			let set = src.set;
			if (src.side.id !== viewer && src.isActive && told.has(slotOf(src))) set = src.set;
			else if (src.side.id !== viewer && src.illusion) set = src.illusion.set;
			else if (src.side.id !== viewer && faintedAs.has(src)) set = faintedAs.get(src).set;
			return {side: src.side.id, index: src.side.team.indexOf(set), move: a.move, slot: a.slot,
				thisTurn: a.thisTurn, hit: typeof a.damageValue === 'number', damage: exact ? a.damage : null};
		}),
	};
}

function spreadOfSet(set) {
	const evs = {}, ivs = {};
	for (const s of STATS6) {
		evs[s] = (set.evs && set.evs[s]) || 0;
		ivs[s] = set.ivs && set.ivs[s] !== undefined ? set.ivs[s] : 31;
	}
	return {nature: set.nature || '', evs, ivs};
}

/** The expected entry for a sheet set: from its Pokémon (`p`) or from the sheet alone. */
function expectedMon(set, p, {own, exact, gender, megaUsed, shownP, within}) {
	if (p) {
		const s = shownP || p;
		const h = healthOf(s);
		const e = {
			name: set.name, sheetSpecies: listed(DEX.species.get(set.species)), sheetItem: toID(set.item),
			sheetAbility: toID(set.ability), speciesId: listed(p.species), baseSpeciesId: listed(p.baseSpecies), level: p.level,
			gender: p.gender, inPlay: true, types: [...p.types], addedType: p.addedType,
			hp: exact ? s.hp : null, maxhp: exact ? s.maxhp : null, hpPercent: h.pct, hpMark: h.mark,
			fainted: s.fainted, status: s.status, boosts: {}, item: p.item, lastItem: p.lastItem,
			itemKnockedOff: p.itemKnockedOff, ateBerry: p.ateBerry, ability: p.ability, baseAbility: p.baseAbility,
			moves: p.moveSlots.map(x => x.id), volatiles: vols(s), activeTurns: s.activeTurns,
			activeMoveActions: s.activeMoveActions, canMega: p.canMegaEvo ? toID(p.canMegaEvo) : '',
			transformed: p.transformed, weighthg: p.weighthg, ...turnOf(s), ...withinOf(within.battle, s, within),
			stats: exact ? Object.fromEntries(STATS5.map(x => [x, p.storedStats[x]])) : null,
			spread: exact ? spreadOfSet(set) : null,
		};
		for (const b of BOOSTS) e.boosts[b] = s.boosts[b];
		return e;
	}
	const sp = DEX.species.get(set.species);
	return {
		name: set.name, sheetSpecies: listed(sp), sheetItem: toID(set.item), sheetAbility: toID(set.ability),
		speciesId: listed(sp), baseSpeciesId: listed(sp), level: set.level, gender, inPlay: false,
		types: [...sp.types], addedType: '', hp: null, maxhp: null, hpPercent: own ? null : 100, hpMark: '',
		fainted: false, status: '', boosts: {atk: 0, def: 0, spa: 0, spd: 0, spe: 0, accuracy: 0, evasion: 0},
		item: toID(set.item), lastItem: '', itemKnockedOff: false, ateBerry: false, ability: toID(set.ability),
		baseAbility: toID(set.ability), moves: set.moves.map(toID), volatiles: [], activeTurns: 0,
		activeMoveActions: 0, canMega: sheetMega(set, megaUsed), transformed: false, weighthg: sp.weighthg,
		...NO_TURN, attackedBy: [], stats: null, spread: own || exact ? spreadOfSet(set) : null,
	};
}

function diff(a, b, path, out) {
	if (util.isDeepStrictEqual(a, b)) return;
	if (Array.isArray(a) && Array.isArray(b) && a.length === b.length) {
		a.forEach((x, i) => diff(x, b[i], `${path}[${i}]`, out));
		return;
	}
	if (a && b && typeof a === 'object' && typeof b === 'object' && !Array.isArray(a) && !Array.isArray(b)) {
		for (const k of new Set([...Object.keys(a), ...Object.keys(b)])) diff(a[k], b[k], `${path}.${k}`, out);
		return;
	}
	out.push({path, input: a, battle: b});
}

function compareInputToBattle(input, battle, side, {trueSpreads = false} = {}) {
	const mismatches = [];
	for (const p of schemaProblems(input, SCHEMA)) mismatches.push({path: p.path, input: p.problem, battle: 'schema'});
	if (mismatches.length) return {mismatches, illusionSides: 0};
	const view = shown(battle, side);
	const f = battle.field;
	const dur = st => (st && typeof st.duration === 'number' ? st.duration : null);
	const expected = {
		side, turn: battle.turn, preview: battle.turn === 0,
		field: {
			weather: f.weather, weatherTurns: f.weather ? dur(f.weatherState) : null,
			terrain: f.terrain, terrainTurns: f.terrain ? dur(f.terrainState) : null,
			pseudoWeather: Object.keys(f.pseudoWeather).sort().map(id => ({id, turns: dur(f.pseudoWeather[id])})),
		},
		sides: {},
	};
	let illusionSides = 0;
	const isIllusion = set => toID(set.ability) === 'illusion';
	// hunt round 1 decision: a Pokémon shown fainting came back onto the field alive (not the Illusion user itself):
	// the one that fainted was the Illusion user, so the player has been shown it (fainted)
	const backOf = s => battle[s].team.some(isIllusion) && [...view.back[s]].some(name =>
		battle[s].team.some(set => set.name === name && !isIllusion(set)));
	// 8.4c decision: an Illusion user the view never named that fainted was shown as the Pokémon it imitated fainting
	// (a '|faint|' line naming one whose Pokémon has not fainted): Map Illusion user -> that Pokémon
	const faintedAs = new Map();
	const calledAs = new Map(); // the same for who hit whom, also when another of that name stands
	const opp = side === 'p1' ? 'p2' : 'p1';
	for (const p of battle[opp].pokemon) {
		if (!p.fainted || !isIllusion(p.set) || view.seen[opp].has(p.set.name) || view.toldSide[opp] || backOf(opp)) continue;
		const alive = battle[opp].pokemon.filter(d => d !== p && !d.fainted);
		const named = alive.filter(d => view.fainted[opp].has(d.set.name));
		if (named.length === 1) faintedAs.set(p, named[0]);
		const called = alive.filter(d => view.fainted[opp].has(d.set.name) || view.beside[opp].has(d.set.name));
		if (called.length === 1) calledAs.set(p, called[0]);
	}
	const foreign = foreignStats(battle, side);
	const readied = (p, volatiles) => volatiles.filter(v => !['counter', 'mirrorcoat', 'chillyreception'].includes(v.id) ||
		shownThisTurn(battle, side, slotOf(p)).includes(v.id));
	for (const s of ['p1', 'p2']) {
		const bs = battle[s];
		const own = s === side;
		const exact = own || trueSpreads;
		const megaUsed = view.mega[s];
		const within = {battle, exact, known: queueShown(battle.log), viewer: side, faintedAs: calledAs, told: view.told};
		const objOf = set => bs.pokemon.find(p => p.set === set) || null;
		const illusionSheet = bs.team.some(set => toID(set.ability) === 'illusion');
		if (!own && illusionSheet) illusionSides++;
		const backFromFaint = backOf(s);
		const mons = bs.team.map((set, k) => {
			const p = objOf(set);
			let visible;
			if (own) visible = !!p;
			// the Illusion user itself (8.4c decision): seen once the view has named it (a disguised switch-in names
			// the imitated Pokémon; Illusion's end is a '|replace|' naming it)
			else if (toID(set.ability) === 'illusion') visible = !!p && (view.seen[s].has(set.name) || view.toldSide[s] || backFromFaint);
			else if (illusionSheet) visible = !!p && (p.previouslySwitchedIn > 0 || p.isActive);
			// U13 (3.15a at every scenario state): a name two sheet entries share (only in scenario fixtures; real
			// teams have one of each species) does not tell from the log which of the two was shown, so the battle
			// fields decide, as for an Illusion sheet
			else if (bs.team.filter(x => x.name === set.name).length > 1) visible = !!p && (p.previouslySwitchedIn > 0 || p.isActive);
			else visible = view.seen[s].has(set.name);
			if (visible && !p) throw new Error(`${s} ${set.name} was shown but has no Pokémon in the battle`);
			const e = expectedMon(set, visible ? p : null, {own, exact, gender: view.genders[s][k], megaUsed, within});
			// what the player cannot know of a Pokémon on the field (its own stats; an opponent's move got ready unseen)
			if (own && !trueSpreads && p && p.isActive && foreign.has(slotOf(p))) e.stats = null;
			if (!own && !trueSpreads && visible && p.isActive && battle.requestState) e.volatiles = readied(p, e.volatiles);
			// a revealed Illusion user's Choice lock from its disguised moves: shown after an own move shown as itself
			if (!own && visible && isIllusion(set) && (view.lockHidden[s].has(set.name) || view.toldLock[s])) {
				e.volatiles = e.volatiles.filter(v => v.id !== 'choicelock');
			}
			if (exact && p && !visible) {
				e.hp = p.hp;
				e.maxhp = p.maxhp;
				e.stats = Object.fromEntries(STATS5.map(x => [x, p.storedStats[x]]));
			}
			// cross-check of the sheet's Mega form against Showdown's own value for a brought Pokémon not yet seen
			if (!visible && p && !megaUsed && e.canMega !== (p.canMegaEvo ? toID(p.canMegaEvo) : '')) {
				mismatches.push({path: `sides.${s}.mons[${k}].canMega(sheet vs Showdown)`, input: e.canMega,
					battle: p.canMegaEvo});
			}
			return e;
		});
		const active = bs.active.map(p => (p ? bs.team.indexOf(p.set) : null));
		if (!own) {
			// the lines said "this one is the Illusion user" (shown() above): the battle must agree
			bs.active.forEach((p, i) => {
				if (view.told.has(s + 'ab'[i]) && !(p && isIllusion(p.set))) {
					mismatches.push({path: `sides.${s}.active[${i}] told to be the Illusion user`, input: true, battle: p && p.name});
				}
			});
			// 8.4c decision: an Illusion user the view never named that fainted was shown as the Pokémon it imitated
			// fainting (a '|faint|' line naming one whose Pokémon has not fainted): checked as a disguise below
			const disguiseOf = p => (view.told.has(slotOf(p)) && p.isActive ? null : p.illusion || faintedAs.get(p) || null);
			const fallen = bs.pokemon.filter(p => !bs.active.includes(p) && disguiseOf(p));
			[...bs.active, ...fallen].forEach((p, i) => {
				const d = p && disguiseOf(p);
				if (!d) return;
				const k = bs.team.indexOf(d.set);
				const dVisible = d.previouslySwitchedIn > 0 || d.isActive;
				const e = expectedMon(d.set, dVisible ? d : null, {own, exact, gender: view.genders[s][k], megaUsed,
					within});
				const h = healthOf(p);
				// the item-given volatiles as the player infers them from the shown Pokémon's item (hunt round 1
				// decisions): not the Illusion user's own; a Choice lock on the first own move shown in this stay
				const volatiles = (trueSpreads || !p.isActive || !battle.requestState ? vols(p) : readied(p, vols(p))).filter(v => v.id !== 'choicelock' && (v.id !== 'metronome' || e.item === 'metronome'));
				const lockMove = i < bs.active.length ? view.firstMove[`${s}${'abcdef'[i]}`] : '';
				if (lockMove && CHOICE.has(e.item) && e.ability !== 'klutz') {
					volatiles.push({id: 'choicelock', layers: null, stat: '', move: lockMove, count: null, multiplier: null});
					volatiles.sort((a, b) => (a.id < b.id ? -1 : a.id > b.id ? 1 : 0));
				}
				Object.assign(e, {inPlay: true, hpPercent: h.pct, hpMark: h.mark, fainted: p.fainted, status: p.status,
					boosts: {...p.boosts}, volatiles, activeTurns: p.activeTurns,
					activeMoveActions: p.activeMoveActions, ...turnOf(p), ...withinOf(battle, p, within),
					hp: exact ? p.hp : null,
					maxhp: exact ? p.maxhp : null});
				if (exact && !dVisible && objOf(d.set)) e.stats = {...d.storedStats};
				mons[k] = e;
				if (i < bs.active.length) active[i] = k;
			});
			if (illusionSheet) bs.active.forEach((p, i) => {
				const slot = s + 'ab'[i];
				if (!p || !p.fainted) return;
				if (view.gone.has(slot)) active[i] = null;
				else if (isIllusion(p.set) && !view.seen[s].has(p.set.name) && !view.toldSide[s] && !backFromFaint && !faintedAs.has(p)) {
					active[i] = bs.team.findIndex(set => set.name === view.fell[slot]);
				}
			});
		}
		expected.sides[s] = {
			active, megaUsed,
			// on until the view has shown an Illusion user faint as itself (8.4c decision), or the Pokémon it was shown as
			// fainting come back (hunt round 1 decision)
			illusion: !own && bs.team.some(set => toID(set.ability) === 'illusion' &&
				!(objOf(set) && objOf(set).fainted && (view.fainted[s].has(set.name) || view.toldFell[s] || backFromFaint))),
			totalFainted: bs.totalFainted,
			conditions: Object.keys(bs.sideConditions).sort().map(id => ({id, turns: dur(bs.sideConditions[id]),
				layers: typeof bs.sideConditions[id].layers === 'number' ? bs.sideConditions[id].layers : null})),
			mons,
		};
	}
	diff(input, expected, 'input', mismatches);
	return {mismatches, illusionSides};
}

// ---------------------------------------------------------------------------------------------------------
// 3.15b: round trip

const PAIR_FIELDS = ['kind', 'rolls', 'critRolls', 'dealt', 'critDealt', 'typeMod', 'accuracy'];

function standing(battle) {
	const out = [];
	for (const s of ['p1', 'p2']) for (const p of battle[s].active) if (p && !p.fainted && p.hp) out.push(p);
	return out;
}

/** Every (attacker, damaging move, target) among the standing active Pokémon of a battle. */
function pairsOf(battle) {
	const out = [];
	const st = standing(battle);
	for (const att of st) {
		for (const slot of att.moveSlots) {
			const mv = battle.dex.moves.get(slot.id);
			if (mv.category === 'Status') continue;
			for (const tgt of st) if (tgt !== att) out.push({attacker: slotOf(att), target: slotOf(tgt), move: mv.id});
		}
	}
	return out;
}

/**
 * Why a position is left out of 3.15b (null: rebuilt). 'illusion': an active Pokémon under Illusion (its input shows
 * the disguise by design [C12]). 'illusionFaint' (hunt round 1 decision 2026-12-21): the input shows a disguise's faint
 * (8.4c decision): an opponent entry shown fainted whose Pokémon has not fainted, on a sheet with an Illusion user;
 * a battle rebuilt from the input alone cannot give that history back.
 */
function rebuildExclusion(battle, inputT, side) {
	if (['p1', 'p2'].some(s => battle[s].active.some(p => p && p.illusion))) return 'illusion';
	const opp = side === 'p1' ? 'p2' : 'p1';
	const bs = battle[opp];
	if (!bs.team.some(set => toID(set.ability) === 'illusion')) return null;
	const shownDown = inputT.sides[opp].mons.some((m, k) => {
		const p = bs.pokemon.find(x => x.set === bs.team[k]);
		return p && m.fainted !== !!p.fainted; // (or the reverse: it fainted under the name of one still standing)
	});
	return shownDown ? 'illusionFaint' : null;
}

function roundTrip(battle, inputT, side) {
	const r = {pairs: 0, mismatches: 0, reread: 0, examples: []};
	const rebuilt = rebuildBattle(inputT);
	const reread = readState(rebuilt, side, {trueSpreads: true});
	if (!util.isDeepStrictEqual(reread, inputT)) {
		r.reread++;
		const d = [];
		diff(reread, inputT, 'input', d);
		r.examples.push({type: 'reread differs', fields: d.slice(0, 8)});
	}
	const r0 = new Reference(battle), r1 = new Reference(rebuilt);
	for (const q of pairsOf(battle)) {
		const x = r0.damage(q), y = r1.damage(q);
		r.pairs++;
		const bad = PAIR_FIELDS.filter(k => !util.isDeepStrictEqual(x[k], y[k]));
		if (bad.length) {
			r.mismatches++;
			r.examples.push({type: 'reference differs', ...q, fields: bad,
				original: Object.fromEntries(bad.map(k => [k, x[k]])), rebuilt: Object.fromEntries(bad.map(k => [k, y[k]]))});
		}
	}
	return r;
}

// ---------------------------------------------------------------------------------------------------------

function makeBots(source, rng, calc) {
	if (source === 'maxdamage') {
		return {p1: new MaxDamageBot({seed: rng.u32(), spreads, calc}), p2: new MaxDamageBot({seed: rng.u32(), spreads, calc})};
	}
	return {p1: new RandomBot({seed: rng.u32()}), p2: new RandomBot({seed: rng.u32()})};
}

function run({points, seed, sources = ['random', 'maxdamage'], rebuild = true, shard = 0, shards = 1,
	examplesPath = null, progressPath = null, progressEveryS = 60, check = '3.15', runSeed = null, buildHash = null,
	illusion = false} = {}) {
	if (!(Number.isInteger(points) && points >= 1)) throw new Error(`calc_state: bad points ${points}`);
	if (!Number.isFinite(seed)) throw new Error('calc_state: a numeric seed is required');
	if (typeof sources === 'string') sources = sources.split(',');
	if (rebuild === 'false') rebuild = false;
	const t0 = Date.now();
	const rng = new Rng(seed);
	const teams = new Teams3({seed: rng.u32()});
	// the focused Illusion re-check (2026-12-21): every game holds an Illusion user (harness/illusion_teams.js)
	const ill = illusion ? new IllusionPairs({seed, normal: teams}) : null;
	const events = illusion ? new IllusionEvents() : null;
	const out = {points: 0, bySeat: {p1: 0, p2: 0}, byKind: {preview: 0, move: 0, switch: 0}, games: 0,
		readerChanged: 0, fieldMismatches: 0, fieldMismatchPoints: 0, packMismatches: 0, illusionSideReads: 0,
		roundTrip: {positions: 0, pairs: 0, mismatches: 0, rereadMismatches: 0, unsupported: 0, excludedIllusion: 0,
			excludedIllusionFaint: 0},
		errors: 0, examples: [], seed, shard, shards};
	const example = e => {
		if (out.examples.length < 30) out.examples.push(e);
		if (examplesPath) fs.appendFileSync(examplesPath, JSON.stringify({shard, ...e}) + '\n');
	};
	const bad = () => out.readerChanged + out.fieldMismatchPoints + out.packMismatches + out.roundTrip.mismatches +
		out.roundTrip.rereadMismatches + out.roundTrip.unsupported;
	const prog = progressPath ? new ProgressWriter(progressPath, {check, runSeed, target: points, buildHash,
		everyS: progressEveryS}) : null;
	function onePoint(g, side, kind) {
		const b = g.battle;
		out.points++;
		out.bySeat[side]++;
		out.byKind[kind]++;
		const before = JSON.stringify(b.toJSON());
		const input = g.factInput(side);
		const inputT = g.factInput(side, {trueSpreads: true});
		if (JSON.stringify(b.toJSON()) !== before) {
			out.readerChanged++;
			example({type: 'reader changed the battle', gameId: g.gameId, side, turn: b.turn});
		}
		let pointBad = false;
		for (const [inp, ts] of [[input, false], [inputT, true]]) {
			const c = compareInputToBattle(inp, b, side, {trueSpreads: ts});
			out.illusionSideReads += c.illusionSides;
			if (c.mismatches.length) {
				out.fieldMismatches += c.mismatches.length;
				pointBad = true;
				example({type: 'field mismatch', gameId: g.gameId, side, turn: b.turn, trueSpreads: ts,
					fields: c.mismatches.slice(0, 8)});
			}
			if (!util.isDeepStrictEqual(unpackState(packState(inp)), inp)) {
				out.packMismatches++;
				example({type: 'pack round trip differs', gameId: g.gameId, side, turn: b.turn});
			}
		}
		if (pointBad) out.fieldMismatchPoints++;
		if (!rebuild || inputT.preview) return;
		const sides = ['p1', 'p2'];
		if (sides.some(s => b[s].active.some(p => !p))) return;
		const excluded = rebuildExclusion(b, inputT, side);
		if (excluded) {
			out.roundTrip[excluded === 'illusion' ? 'excludedIllusion' : 'excludedIllusionFaint']++;
			return;
		}
		out.roundTrip.positions++;
		try {
			const r = roundTrip(b, inputT, side);
			out.roundTrip.pairs += r.pairs;
			out.roundTrip.mismatches += r.mismatches;
			out.roundTrip.rereadMismatches += r.reread;
			for (const e of r.examples) example({...e, gameId: g.gameId, side, turn: b.turn});
		} catch (e) {
			if (e instanceof UnsupportedInput) {
				out.roundTrip.unsupported++;
				example({type: 'rebuild refused', gameId: g.gameId, side, turn: b.turn, message: e.message});
			} else throw e;
		}
		if (JSON.stringify(b.toJSON()) !== before) {
			out.readerChanged++;
			example({type: 'round trip changed the live battle', gameId: g.gameId, side, turn: b.turn});
		}
	}
	const halted = () => !!(prog && prog.stopped); // checkpoint stop (formal calls and hunt slices; progress.js)
	for (let gi = 0; out.points < points && !halted(); gi++) {
		const pair = ill ? ill.pair(gi) : null;
		const gameSeed = rng.u32(), t1 = pair ? pair.p1 : teams.next(), t2 = pair ? pair.p2 : teams.next();
		const source = sources[gi % sources.length];
		const botSeed = rng.u32();
		if (gi % shards !== shard) continue;
		const g = new Game({gameId: `st${gi}`, seed: gameSeed, teams: {p1: t1, p2: t2}});
		const bots = makeBots(source, new Rng(botSeed), forBots(true));
		if (pair) bots[pair.forcedSide] = bringIllusion(bots[pair.forcedSide], pair[pair.forcedSide]);
		out.games++;
		while (!g.ended && out.points < points && !halted()) {
			for (const side of g.waiting()) {
				const legal = g.legal(side);
				if (legal.actions.length > 1 && out.points < points && !halted()) {
					try {
						onePoint(g, side, legal.kind === 'preview' ? 'preview' : (legal.kind === 'move' ? 'move' : 'switch'));
					} catch (e) {
						out.errors++;
						example({type: 'error', gameId: g.gameId, side, turn: g.battle.turn, message: String(e && e.stack || e)});
					}
					if (prog) prog.update(out.points, {mismatches: bad(), errors: out.errors});
				}
			}
			for (const side of g.waiting()) {
				decide(g, side, bots[side]);
				if (g.ended) break;
			}
			if (events) events.step(g.battle);
		}
		if (events) events.end(g.battle); // a game cut at the point count: its events so far
	}
	if (prog) prog.close(out.points, {mismatches: bad(), errors: out.errors});
	out.seconds = (Date.now() - t0) / 1000;
	out.teams = teams.stats;
	if (ill) out.illusion = {teams: ill.stats, forcedTeams: ill.forced.stats, events: events.counts};
	out.passed = out.points >= points && bad() === 0 && out.errors === 0 && out.fieldMismatches === 0 &&
		(!rebuild || out.roundTrip.pairs > 0);
	return out;
}

// ---------------------------------------------------------------------------------------------------------
// 3.15d: view pairs

function playerData(game, side) {
	const {request, view} = game.playerInput(side);
	return JSON.stringify(request) + '\n' + view;
}

const MAX_TRIES_PER_PAIR = 60;
const VIEW_KINDS = [...KINDS, 'bring'];

/**
 * An added pair kind ('bring'): the same teams and seed, both at the start of turn 1, where p2 led the same two
 * Pokémon but brought a different two behind them (which the opponent's back two are is hidden from p1).
 */
function bringCandidate(src, rng, k) {
	const t1 = src.next(), t2 = src.next();
	const seed = rng.u32();
	const idx = [0, 1, 2, 3, 4, 5];
	for (let i = idx.length - 1; i > 0; i--) {
		const j = rng.int(i + 1);
		[idx[i], idx[j]] = [idx[j], idx[i]];
	}
	const [l1, l2, a1, a2, b1, b2] = idx.map(i => i + 1);
	const p1choice = 'team 1234';
	const a = new Game({gameId: `vb${k}a`, seed, teams: {p1: t1, p2: t2}});
	const b = new Game({gameId: `vb${k}b`, seed, teams: {p1: t1, p2: t2}});
	for (const [g, back] of [[a, `${a1}${a2}`], [b, `${b1}${b2}`]]) {
		if (!g.choose('p1', p1choice).ok || !g.choose('p2', `team ${l1}${l2}${back}`).ok) return null;
	}
	const atTurn = g => !g.ended && g.waiting().includes('p1') && g.legal('p1').kind === 'move';
	return atTurn(a) && atTurn(b) ? {a, b} : null;
}

function viewPairs({pairs, seed, plant = null} = {}) {
	if (!(Number.isInteger(pairs) && pairs >= 1)) throw new Error(`calc_state: bad pairs ${pairs}`);
	if (!Number.isFinite(seed)) throw new Error('calc_state: a numeric seed is required');
	if (plant && plant !== 'peek') throw new Error(`calc_state: unknown plant ${plant}`);
	const t0 = Date.now();
	const rng = new Rng(seed);
	const src = new Teams3({seed: rng.u32()});
	const read = (g, side) => g.factInput(side, plant === 'peek' ? {trueSpreads: true} : {});
	const out = {pairs: 0, identical: 0, differing: 0, byKind: {spread: 0, seed: 0, pending: 0, bring: 0},
		identicalByKind: {spread: 0, seed: 0, pending: 0, bring: 0}, skipped: 0, candidates: 0, examples: [], plant,
		seed};
	for (let k = 0; out.pairs < pairs; k++) {
		const kind = VIEW_KINDS[out.pairs % VIEW_KINDS.length];
		let pair = null;
		for (let tries = 0; tries < MAX_TRIES_PER_PAIR && !pair; tries++) {
			out.candidates++;
			const c = kind === 'bring' ? bringCandidate(src, rng, `${k}.${tries}`) : candidate(kind, src, rng, `S${k}.${tries}`);
			if (!c || playerData(c.a, 'p1') !== playerData(c.b, 'p1')) {
				out.skipped++;
				continue;
			}
			pair = c;
		}
		if (!pair) throw new Error(`calc_state: no ${kind} pair in ${MAX_TRIES_PER_PAIR} tries`);
		out.pairs++;
		out.byKind[kind]++;
		const x = read(pair.a, 'p1'), y = read(pair.b, 'p1');
		if (util.isDeepStrictEqual(x, y)) {
			out.identical++;
			out.identicalByKind[kind]++;
		} else {
			out.differing++;
			const d = [];
			diff(x, y, 'input', d);
			if (out.examples.length < 10) out.examples.push({kind, turn: pair.a.battle.turn, fields: d.slice(0, 6)});
		}
	}
	out.seconds = (Date.now() - t0) / 1000;
	out.passed = out.pairs >= pairs && out.identical === out.pairs;
	return out;
}

module.exports = {compareInputToBattle, run, viewPairs, roundTrip, rebuildExclusion, pairsOf, shown};
if (require.main === module) {
	main(args => (args.mode === 'pairs' ? viewPairs(args) : run(args)));
}
