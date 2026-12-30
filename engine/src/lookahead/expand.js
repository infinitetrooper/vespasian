'use strict';
// Look-ahead, package LA3: one simulated turn and the positions it leads to (docs/think-ahead-plan.md 4.3). Works on the
// battles build.js makes from the root text; nothing here is ever given a battle of a real game. index.js runs the search.
//
//   clone(x) -> x'                  a battle or an observer copied as it stands (engine data shared, all else copied)
//   quicken(battle) -> battle       gives a simulated battle (and its copies) a shorter way to the answer "nobody has a
//                                   handler for this event"; every other question goes to Showdown's own function
//   playTurn(battle, {p1, p2}, rng) -> 'move' | 'ended' | 'refused'
//                                   enters both choices and lets Showdown play the turn; a forced switch on the way is
//                                   answered by a uniform draw from `rng` among the legal ones. Stops as soon as both
//                                   sides owe a move ('move'), the game is over or past the turn cap ('ended'). 'refused':
//                                   a choice was not accepted; the battle is then of no use
//                                   ask = true: a forced switch with a choice in it is not drawn; the turn stops ('switch') and
//                                   goes on with playOn(battle, rng, ask) after battle.choose(owing(battle).id, ...)
//   outcome(battle, side) -> 1 | 0 | 0.5     of an ended battle
//   position(env, battle, side, observer, remaining) -> {block, n, actions, tk}
//                                   what the model is given for `side`'s decision: as the worker makes it (advanceMatch in
//                                   engine/src/worker.js). remaining: {sheet index: buckets} | null (the usage prior).
//                                   env: {calc, encoder, table, hideNames, clock}
//   seats(root, battle, hidden, rng, table) -> {mine, theirs}     the two observers in a world: mine as it was at the real
//                                   decision, the opponent's from the shadow with this world's team preview and exact HP
//   previewRequest(root, battle, spreads), exactHp(root, battle, hidden, rng), historyKey(root, side, index)    its parts

const {Dex} = require('pokemon-showdown/dist/sim/dex');
const {BasicEffect} = require('pokemon-showdown/dist/sim/dex-data');
const {RuleTable} = require('pokemon-showdown/dist/sim/dex-formats');
const {Battle} = require('pokemon-showdown/dist/sim/battle');
const {BattleQueue} = require('pokemon-showdown/dist/sim/battle-queue');
const {BattleActions} = require('pokemon-showdown/dist/sim/battle-actions');
const {Field} = require('pokemon-showdown/dist/sim/field');
const {Side} = require('pokemon-showdown/dist/sim/side');
const {Pokemon} = require('pokemon-showdown/dist/sim/pokemon');
const {PRNG, SodiumRNG, Gen5RNG} = require('pokemon-showdown/dist/sim/prng');
const {legalActions} = require('../actions');
const {viewLines} = require('../view');
const {Observer4, options4} = require('../obs4');
const {Tracker} = require('../tracker');
const {Revealed} = require('../obs4/revealed');
const {History} = require('../obs4/history');
const {DirectHits} = require('../direct_hits');
const {readState} = require('../calc/state');
const {factsText} = require('../calc/index');
const {TURN_CAP, DRAW_SCORE} = require('../config');
const {Shadow} = require('./shadow');
const {sampleSpread, hpValues} = require('./world');

const DEX = Dex.mod('champions');
const OPP = {p1: 'p2', p2: 'p1'};
const NAMES = {p1: 'P1', p2: 'P2'}; // build.js's, and the real game's
const MAX_FORCED = 40; // replacements in one turn: far above what a turn can need
const toID = s => String(s || '').toLowerCase().replace(/[^a-z0-9]+/g, '');

// ------------------------------------------------------------------------------------------------ copies
// Going through Showdown's JSON form costs more and loses things (a battle after team preview comes back with a sheet of
// four). A copy keeps every field, class and shared reference. Classes are named: an unknown one is an error, not a guess.
const COPIED = new Set([Object, Battle, BattleQueue, BattleActions, Field, Side, Pokemon, PRNG, SodiumRNG, Gen5RNG,
	Observer4, Tracker, Revealed, History, DirectHits].map(c => c.prototype));
const SHARED = new Set([DEX.constructor, RuleTable].map(c => c.prototype)); // the engine's data: never changed by a battle

// Two functions of a Pokémon are closures over the Pokémon they were made for (sim/pokemon.js); a copy needs its own, made
// from the same source. Every other function a battle holds uses the `this` it is called on (tested).
const BOUND = ['getHealth', 'getFullDetails'];
const makers = {};
function bind(pokemon, from) {
	for (const name of BOUND) {
		const make = makers[name] || (makers[name] = new Function(`'use strict'; return ${from[name]};`));
		pokemon[name] = make.call(pokemon);
	}
}

function clone(root) {
	const seen = new Map();
	const copy = x => {
		if (x === null || typeof x !== 'object') return x;
		const had = seen.get(x);
		if (had !== undefined) return had;
		const proto = Object.getPrototypeOf(x);
		let out;
		if (proto === Array.prototype) {
			const n = x.length;
			out = new Array(n);
			seen.set(x, out);
			for (let i = 0; i < n; i++) out[i] = copy(x[i]);
			return out;
		}
		if (!COPIED.has(proto)) {
			if (SHARED.has(proto)) return x;
			if (x instanceof BasicEffect && !Object.hasOwn(x, 'hit')) return x; // a move in use (`hit`) is a battle's own copy
			if (proto === Map.prototype) {
				seen.set(x, out = new Map());
				for (const [k, v] of x) out.set(copy(k), copy(v));
				return out;
			}
			if (proto === Set.prototype) {
				seen.set(x, out = new Set());
				for (const v of x) out.add(copy(v));
				return out;
			}
			if (proto === Uint8Array.prototype) {
				seen.set(x, out = x.slice());
				return out;
			}
			if (proto !== null && !(x instanceof BasicEffect)) throw new Error(`look-ahead: cannot copy a ${x.constructor && x.constructor.name}`);
		}
		out = proto === Object.prototype ? {} : Object.create(proto);
		seen.set(x, out);
		for (const k of Object.keys(x)) out[k] = copy(x[k]);
		if (proto === Pokemon.prototype) bind(out, x);
		return out;
	};
	return copy(root);
}

// ------------------------------------------------------------------------------------------------ a faster event search
// A turn asks tens of thousands of times which effects of a Pokémon handle an event, and nearly always none does. Whether
// an effect of the engine's data has a handler of that name never changes, so it is remembered by the effect's id (data of
// the pinned engine, nothing of a battle). Saves about a fifth of a turn; the turn is the same, line for line (tested).
const findHandlers = Battle.prototype.findPokemonEventHandlers;
const handled = new Map(); // callback name -> {conditions, abilities, items: Map(id -> has it), species: Map(species -> has it)}

function has(known, dex, kind, id, name) {
	let yes = known[kind].get(id);
	if (yes === undefined) known[kind].set(id, yes = dex[kind].getByID(id)[name] !== undefined);
	return yes;
}

function findPokemonEventHandlers(pokemon, name, getKey) {
	if (getKey || name === 'onSwitchIn') return findHandlers.call(this, pokemon, name, getKey); // (getCallback's special cases)
	let known = handled.get(name);
	if (!known) handled.set(name, known = {conditions: new Map(), abilities: new Map(), items: new Map(), species: new Map()});
	const {dex} = this, {baseSpecies} = pokemon;
	let any = (pokemon.status !== '' && has(known, dex, 'conditions', pokemon.status, name)) || has(known, dex, 'abilities', pokemon.ability, name) ||
		has(known, dex, 'items', pokemon.item, name);
	if (!any) {
		any = known.species.get(baseSpecies);
		if (any === undefined) known.species.set(baseSpecies, any = baseSpecies[name] !== undefined);
	}
	if (!any) for (const id in pokemon.volatiles) if ((any = has(known, dex, 'conditions', id, name))) break;
	if (!any) for (const id in pokemon.side.slotConditions[pokemon.position]) if ((any = has(known, dex, 'conditions', id, name))) break;
	return any ? findHandlers.call(this, pokemon, name) : [];
}

function quicken(battle) {
	battle.findPokemonEventHandlers = findPokemonEventHandlers;
	return battle;
}

// ------------------------------------------------------------------------------------------------ one turn
/** The side that owes a forced switch now, or null. */
function owing(battle) {
	if (battle.ended || battle.requestState !== 'switch') return null;
	return battle.sides.find(s => s.activeRequest && !s.activeRequest.wait && s.activeRequest.forceSwitch && !s.isChoiceDone()) || null;
}

function forcedSwitch(battle, side, rng) {
	const {actions} = legalActions(side.activeRequest);
	while (actions.length) {
		const [a] = actions.splice(rng.int(actions.length), 1);
		if (battle.choose(side.id, a.choice)) return true;
	}
	return false;
}

function playTurn(battle, choices, rng, ask = false) {
	for (const s of ['p1', 'p2']) if (!battle.choose(s, choices[s])) return 'refused';
	return playOn(battle, rng, ask);
}

/** The rest of a turn. ask: stops at a forced switch with a choice in it ('switch'; owing() tells whose). */
function playOn(battle, rng, ask = false) {
	// asked again after every single answer: the last one lets the turn end, and both sides then owe a move of their own
	for (let n = 0, side; (side = owing(battle)); n++) {
		if (ask && legalActions(side.activeRequest).actions.length > 1) return 'switch';
		if (n >= MAX_FORCED || !forcedSwitch(battle, side, rng)) return 'refused';
	}
	if (battle.ended || battle.turn > TURN_CAP) return 'ended';
	if (battle.requestState !== 'move') throw new Error(`look-ahead: a turn ended in the state ${battle.requestState || 'none'}`);
	return 'move';
}

function outcome(battle, side) {
	if (!battle.ended || !battle.winner) return DRAW_SCORE; // (not ended: past the turn cap)
	return battle.winner === NAMES[side] ? 1 : 0;
}

// ------------------------------------------------------------------------------------------------ a position for the model
/** The 12 token keys of an observation (engine/src/worker.js tokenKeys). */
function tokenKeys(obs) {
	return ['own', 'opp'].flatMap(s => Array.from({length: 6}, (_, i) => (obs[s][i] ? `${s}:${obs[s][i].key}` : '')));
}

function position(env, battle, side, observer, remaining) {
	const {clock} = env;
	const request = battle[side].activeRequest;
	const {actions, kind} = legalActions(request);
	const narrowing = remaining ? {remaining: k => remaining[k]} : null;
	const facts = clock('facts', () => factsText(env.calc, readState(battle, side), {narrowing, table: env.table}).text);
	const [obs, text, opts] = clock('observe', () => {
		const o = observer.observe(request, {facts: null});
		return [o, JSON.stringify(o), JSON.stringify(options4({kind, actions}))];
	});
	const block = clock('encode', () => env.encoder.encodeText(text, opts, facts, env.hideNames));
	return {block, n: actions.length, actions, tk: tokenKeys(obs)};
}

/** The lines `side` is shown of what was added to the log. */
function shown(battle, from, side) {
	return viewLines(battle.log.slice(from), side);
}

// ------------------------------------------------------------------------------------------------ the opponent's seat
/** A sheet entry's key in the history of its own side's observer. */
function historyKey(root, side, index) {
	return `own:${toID(DEX.species.get(root.input.sides[side].mons[index].sheetSpecies).baseSpecies)}`;
}

/** The opponent's team-preview request in this world, as Showdown writes it; spreads: of all six. */
function previewRequest(root, battle, spreads) {
	const opp = OPP[root.side];
	const {mons} = root.input.sides[opp];
	const {team} = battle[opp];
	const pokemon = mons.map((m, k) => {
		const sp = DEX.species.get(m.sheetSpecies);
		const set = {...team[k], nature: spreads[k].nature, evs: spreads[k].evs};
		const {hp, ...stats} = battle.spreadModify(sp.baseStats, set);
		const max = battle.statModify(sp.baseStats, set, 'hp');
		return {
			ident: `${opp}: ${m.name.slice(0, 20)}`,
			details: `${sp.name}, L${m.level}${m.gender ? `, ${m.gender}` : ''}${set.shiny ? ', shiny' : ''}`,
			condition: `${max}/${max}`,
			active: k < battle[opp].active.length,
			stats,
			moves: set.moves.map(toID),
			baseAbility: toID(set.ability),
			item: toID(set.item),
			ability: toID(set.ability),
		};
	});
	return {teamPreview: true, maxChosenTeamSize: battle.ruleTable.pickedTeamSize, side: {name: NAMES[opp], id: opp, pokemon}};
}

const actionsOf = T => [T.actions.own.a, T.actions.own.b, T.actions.opp.a, T.actions.opp.b];

/**
 * Exact HP behind the shown HP lines the shadow still keeps, for this world's spreads: the last line of a Pokémon is its HP
 * in the world; an earlier one a value that shows the same percentage, above the one after it where the lines say it was
 * hurt. A line whose Pokémon the shadow no longer tells has none (the percentage is then used).
 */
function exactHp(root, battle, hidden, rng) {
	const opp = OPP[root.side];
	const {hp, hpNow} = root.shadow;
	const side = battle[opp];
	const mons = new Map(side.pokemon.map(p => [historyKey(root, opp, side.team.indexOf(p.set)), p]));
	const values = {}, of = {};
	const read = i => /^(\d+)\/100([yrg]?)/.exec(hp[i] || '');
	const draw = (i, above) => {
		const m = read(i), p = mons.get(of[i]);
		if (i in values || !m || !p) return;
		const fit = hpValues(Number(m[1]), m[2], p.maxhp);
		const more = fit.filter(h => h > above);
		const from = more.length ? more : fit;
		if (from.length) values[i] = {now: from[rng.int(from.length)], max: p.maxhp};
	};
	for (const [key, i] of Object.entries(hpNow)) {
		of[i] = key;
		const m = read(i), p = mons.get(key);
		if (m && p && hpValues(Number(m[1]), m[2], p.maxhp).includes(p.hp)) values[i] = {now: p.hp, max: p.maxhp};
	}
	// the damage steps, the latest line first: [line before, line after] of one Pokémon
	const steps = [];
	const history = Observer4.restore(root.shadow.ob).history;
	for (const T of [history.turn, ...history.last]) {
		if (!T) continue;
		for (const A of actionsOf(T)) {
			for (const d of A.damage) {
				const [s, x] = d.target.split(':');
				for (const [a, b] of d.steps || []) steps.push({a, b, at: s === 'own' ? T.actions.own[x].actor : null});
			}
		}
	}
	steps.sort((x, y) => y.b - x.b);
	for (const {a, b, at} of steps) {
		const key = of[b] || (at && !at.includes('#') ? at : null);
		if (!key) continue;
		of[b] = key;
		draw(b, 0);
		if (a === null) continue;
		if (!of[a]) of[a] = key;
		draw(a, values[b] ? values[b].now : 0);
	}
	for (const i of Object.keys(hp).map(Number).sort((x, y) => x - y)) draw(i, 0);
	return {values, hpAt: i => values[i] || null};
}

/** Spreads of the opponent's six: those of the four in the world, and draws for the two left behind. */
function allSpreads(root, hidden, rng, table) {
	const {mons} = root.input.sides[OPP[root.side]];
	return mons.map((m, k) => hidden.spreads[k] || sampleSpread(m.sheetSpecies, root.remaining[k], rng, table));
}

function seats(root, battle, hidden, rng, table) {
	const spreads = allSpreads(root, hidden, rng, table);
	const {hpAt} = exactHp(root, battle, hidden, rng);
	return {
		mine: Observer4.restore(root.observer),
		theirs: Shadow.restore(root.shadow).seat({preview: previewRequest(root, battle, spreads), hpAt}),
	};
}

module.exports = {clone, quicken, playTurn, playOn, owing, outcome, position, shown, seats, allSpreads, previewRequest, exactHp, historyKey};
