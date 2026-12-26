'use strict';
// TEST MACHINERY (docs/think-ahead-plan.md, checks LA2.2 to LA2.6 and the shadow equality of LA2): the look-ahead must see
// nothing a player is not shown. Never on a decision path: it builds battles and changes them. Every check returns counts
// and examples; the marks are the plan's (MARKS below) and are applied by the caller.
//
//   producers({decisions, seed, plant, scramble = true, untouched = 1000})      LA2.2 and LA2.5's part for the root text
//     Engine games, open sheets, no Illusion user. At every turn decision of both seats: fromGame's text (the worker's path)
//     against fromPlayer's (a BotPlayer fed the player's lines and requests only), byte for byte. `scramble`: the text
//     again after every hidden thing in the battle object has been changed (HIDDEN below), put back afterwards. For the
//     first `untouched` decisions the battle's own JSON must be the same before and after and nothing may call its toJSON.
//   twins({decisions, seed, plant, compare, rules = 'open'})                     LA2.3 (LA2.6 with rules 'closed')
//     Pairs of real games that differ only in hidden things, played in step with the same choices for as long as the
//     player's request and view lines stay byte-identical. At every turn decision in that stretch `compare` must give the
//     same for both. compare: [{name, of(rootText) -> string}]; default: the text itself, and the world built from it once
//     engine/src/lookahead/build.js exists. LA3 adds {name: 'run', of: text => JSON.stringify(la.run(text, cfg))} (may be
//     async).
//     Kinds: spread (Stat Points and natures drawn again), nudge (only stats the Pokémon's moves do not use: the views stay
//     alike for long), back (the other two brought), order (the same four, the back two swapped), seed (another battle
//     seed), later (the random numbers changed at a later decision), pending (the opponent has already sent another choice);
//     closed sheets (both players BotPlayers with V2's beliefs, teams and odds of closed_play.js): spread, nudge, back,
//     order, seed, pending, and item, ability, move (one detail of one Pokémon), sheet (one to three details of every one).
//     Also at every decision (checkHidden): no true item, ability or move that no line has named stands in the text
//     but as a guess, and the guesses are those belief/index.js makes of what was shown.
//     holds: '<ability id>' one team of every game holds that ability (producers too). from: the teams to draw from instead
//   shadow({decisions, seed})       the opponent-seat observer against that player's own observer at the same decision
//   restores({games, seed})         Observer4.restore(o.snapshot()) goes on like o; the same for Shadow
//   PLANTS                          the leaks put in on purpose; each must be reported
// With the engine (LA3; engine/src/lookahead/index.js, a fake model that answers from a hash of each block):
//   runCompare({calc, encoder, seed, plantSeed = false, rules}) -> {name: 'run', of, stats}      the complete result of la.run as
//     a comparison for `twins` and `inPlace`; settings by runCfg (about a third of the decisions at depth 2 or 3).
//     plantSeed: TEST ONLY, the run's seed is the battle's own (with the plant 'prng', which puts it into the text)
//   inPlace({decisions, seed, plant, compare})    LA2.5's stronger form: at every turn decision the battle's hidden parts
//     are changed in place (HIDDEN), the text is written again and `compare` run while they are changed; the result must
//     be that of the unchanged battle (rules 'closed': the text is the battle-free player's, and the opponent's items,
//     abilities and moves are changed too), and the battle's own JSON must be the same before and after every run
//   leaves({decisions, seed})       the world built with the truth and played with the choices really made: the block the
//     engine makes there against the real next decision's
//   fakeModel(seed, {jitter = 0}) -> {evaluate, rows}, runCfg(text, over), jsonCopy(battle)
//   reference(text, cfg, {calc, encoder, evaluate}) -> {worlds, rows, steps}      la.run written as a plain loop: one cell
//     after the other, one row at a time, battles copied through Showdown's JSON, observers through their snapshots

const crypto = require('node:crypto');
const {Teams, Dex} = require('pokemon-showdown');
const {PRNG} = require('pokemon-showdown/dist/sim/prng');
const {Battle} = require('pokemon-showdown/dist/sim/battle');
const {Game} = require('../game');
const {Rng} = require('../rng');
const {validateTeam} = require('../teams');
const {teamFromSeed, derive} = require('../teamgen');
const {Observer4, options4} = require('../obs4');
const {BotPlayer} = require('../bot/pipeline');
const {playerLines, loadCalc, loadEncoder, gameTeams} = require('./bot_inputs');
const {factPath} = require('../bot/factpath');
const {respread} = require('./botpairs');
const {fromGame, newShadow} = require('../lookahead_seam');
const {fromPlayer} = require('../lookahead/root');
const {Shadow} = require('../lookahead/shadow');
const {legalActions} = require('../actions');
const {viewLines} = require('../view');
const {readState} = require('../calc/state');

const MARKS = Object.freeze({producers: 10000, twins: 2000, shadow: 10000, shadowEqual: 0.99, restores: 200, untouched: 1000});
const DEX = Dex.mod('champions');
const SIDES = ['p1', 'p2'];
const OPP = {p1: 'p2', p2: 'p1'};
const KINDS = ['spread', 'nudge', 'back', 'order', 'seed', 'later', 'pending'];
const toID = s => String(s || '').toLowerCase().replace(/[^a-z0-9]+/g, '');
const hasIllusion = team => (typeof team === 'string' ? Teams.unpack(team) : team).some(s => toID(s.ability) === 'illusion');

// ------------------------------------------------------------------------------------------------ planted leaks
/** name -> {root(root, game, side)} (changes the text producer 2 writes) or {shadowTruth: true}. */
const PLANTS = {
	spreads: {root: (r, g, side) => { r.input = g.factInput(side, {trueSpreads: true}); }}, // the plan's LA2.4
	exactHp: {root: (r, g, side) => eachOpp(r, g, side, (m, p) => { m.hp = p.hp; })},
	unbrought: {root: (r, g, side) => { // which four were brought
		const o = g.battle[OPP[side]];
		r.input.sides[OPP[side]].brought = o.pokemon.map(p => o.team.indexOf(p.set)).sort();
	}},
	benchOrder: {root: (r, g, side) => { // only the ORDER of a list that is right in itself
		const o = g.battle[OPP[side]];
		r.input.sides[OPP[side]].unseen = o.pokemon.filter(p => !p.previouslySwitchedIn).map(p => o.team.indexOf(p.set));
	}},
	float: {root: (r, g, side) => eachOpp(r, g, side, (m, p) => { m.hpPercent += (p.hp / p.maxhp) * 1e-9; })},
	prng: {root: (r, g) => { r.timers.seed = g.battle.prng.getSeed(); }},
	pending: {root: (r, g, side) => { r.request.foe = g.battle[OPP[side]].choice.actions.map(a => a.moveid || a.choice); }},
	counters: {root: (r, g) => { // how long a sleep or a confusion will last, either side: shown to nobody
		r.timers.left = g.battle.sides.map(s => s.active.map(p => p && [p.statusState.time || 0, p.volatiles.confusion ? p.volatiles.confusion.time : 0]));
	}},
	trueBucket: {root: (r, g, side) => { // the remaining spreads cut down to the true ones: only the engine's worlds show it
		const table = require('../calc/odds').loadTable(), {rowOf} = require('../calc/odds');
		g.battle[OPP[side]].team.forEach((set, k) => {
			const row = rowOf(set.species, table);
			if (!row) return;
			const text = `${set.nature}:${['hp', 'atk', 'def', 'spa', 'spd', 'spe'].map(s => set.evs[s]).join('/')}`;
			const i = table.rows[row].findIndex(b => b.members.includes(text));
			r.remaining[k] = [i >= 0 ? i : set.evs.hp % table.rows[row].length];
		});
	}},
	shadowTruth: {shadowTruth: true}, // the opponent-seat observer fed the opponent's own lines (its exact HP)
};

function eachOpp(root, g, side, fn) {
	const o = g.battle[OPP[side]];
	for (const p of o.active) if (p && p.hp) fn(root.input.sides[o.id].mons[o.team.indexOf(p.set)], p);
}

// ------------------------------------------------------------------------------------------------ one game, producer 2
/** The worker's per-game state (engine/src/worker.js advanceMatch): narrowing, one Observer4 and one Shadow a seat. */
class Seats {
	constructor(game, calc, {plant = null, sides = SIDES} = {}) {
		const {FactSession} = require('../calc/session');
		this.g = game;
		this.plant = plant ? PLANTS[plant] : null;
		if (plant && !this.plant) throw new Error(`unknown plant ${plant}`);
		this.session = new FactSession({calc, costCounters: false});
		this.session.startGame(game);
		this.obs = {};
		this.shadow = {};
		this.from = {};
		for (const s of sides) {
			this.obs[s] = new Observer4(s);
			this.shadow[s] = newShadow(s);
			this.from[s] = 0;
		}
	}

	/** A model decision of `side` (more than one option): the observers read what is new. */
	observe(side, request) {
		const view = this.g.viewLines(side, this.from[side]);
		if (this.plant && this.plant.shadowTruth) {
			const theirs = this.g.viewLines(OPP[side], this.from[side]);
			this.shadow[side].ob.update(theirs);
		} else this.shadow[side].update(view);
		this.from[side] += view.length;
		this.obs[side].update(view);
		return this.obs[side].observe(request, {facts: null});
	}

	narrowing(side) {
		return this.session.games.get(this.g).narrowing(side);
	}

	text(side) {
		return fromGame(this.g, side, this.obs[side], this.shadow[side], this.narrowing(side),
			{plant: this.plant && this.plant.root});
	}
}

/** Facts are not part of the root text: a BotPlayer that leaves them out, everything else as the bot runs it. */
const noFacts = () => ({...factPath(), factsText: () => ({text: '{"fields":["notComputed","kind"],"groups":{}}', notComputed: 0})});

/** What a closed-sheet player of V2 plays with: its odds files (the tiny pack's), and teams and changes for the checks. */
let closedKit = null;
function forClosed() {
	if (!closedKit) {
		const {setup, packTeams} = require('./closed_play');
		const legal = require('./legal_teams');
		const pack = packTeams().filter(t => !hasIllusion(t));
		const universe = legal.load();
		closedKit = {...setup(), universe, team: (rng, from = null) => ((from || (rng.int(2) ? 'pack' : 'legal')) === 'pack' ? pack[rng.int(pack.length)] : legal.randomTeam(universe, rng))};
	}
	return closedKit;
}

function botFor(game, side, calc, rules = 'open') {
	const kit = rules === 'closed' ? forClosed() : null;
	const bot = new BotPlayer({team: game.packedTeams[side], rules: 'open', calc, encoder: null, factPath: noFacts(),
		...(kit && {table: kit.table, beliefs: {odds: kit.odds}})});
	if (rules === 'closed') bot.setRules('closed');
	let fed = 0;
	bot.catchUp = () => {
		const lines = playerLines(game, side, fed);
		fed += lines.length;
		bot.feed(rules === 'closed' ? lines.filter(l => !l.startsWith('|showteam|')) : lines);
	};
	return bot;
}

/** Random play that switches by choice only now and then, so games have long stretches of fighting. */
function pick(legal, rng, {stay = 0.8, avoid = null} = {}) {
	let list = legal.actions.map(a => a.choice);
	if (legal.kind === 'move' && rng.int(1000) < stay * 1000) {
		const kept = list.filter(c => !c.includes('switch'));
		if (kept.length) list = kept;
	}
	if (avoid) {
		const kept = list.filter(c => !avoid(c));
		if (kept.length) list = kept;
	}
	return list[rng.int(list.length)];
}

function firstDifference(a, b) {
	let i = 0;
	while (i < a.length && a[i] === b[i]) i++;
	return {at: i, a: a.slice(Math.max(0, i - 60), i + 60), b: b.slice(Math.max(0, i - 60), i + 60)};
}

/** The first differing paths of two texts of the same shape. */
function differingPaths(a, b, max = 5) {
	const {diffPaths} = require('./bot_inputs');
	return diffPaths(JSON.parse(a), JSON.parse(b), 'root', [], max).map(d => d.path);
}

// ------------------------------------------------------------------------------------------------ hidden state, changed
/**
 * Everything a player is not shown that the battle object holds, each changed in place to another possible value:
 * name -> (game, viewer, rng) -> undo. The shown state stays (the same percentage and colour for another exact HP).
 */
const HIDDEN = {
	spreads: (g, me, rng) => undoAll(g.battle[OPP[me]].team.flatMap(set => [
		set1(set, 'nature', ['Hardy', 'Brave', 'Timid', 'Calm'].find(n => n !== set.nature)),
		set1(set, 'evs', {hp: rng.int(33), atk: rng.int(33), def: rng.int(33), spa: rng.int(33), spd: rng.int(33), spe: rng.int(33)}),
	])),
	stats: (g, me, rng) => undoAll(g.battle[OPP[me]].pokemon.flatMap(p => [
		set1(p, 'storedStats', shift(p.storedStats, rng)), set1(p, 'baseStoredStats', shift(p.baseStoredStats, rng)), set1(p, 'speed', p.speed + 7)])),
	hp: (g, me, rng) => undoAll(g.battle[OPP[me]].pokemon.flatMap(p => {
		if (!p.hp) return [];
		const shown = p.getHealth().shared, maxhp = p.maxhp + 1 + rng.int(30), other = [];
		for (let h = 1; h <= maxhp; h++) if (shownAs(h, maxhp) === shown.split(' ')[0]) other.push(h);
		if (!other.length) return [];
		const max0 = p.maxhp;
		return [set1(p, 'hp', other[rng.int(other.length)]), set1(p, 'maxhp', maxhp), set1(p, 'baseMaxhp', p.baseMaxhp + maxhp - max0)];
	})),
	prng: (g, me, rng) => set1(g.battle, 'prng', new PRNG([1, 2, 3, rng.u32() & 0xffff].join(','))),
	counters: (g, me, rng) => undoAll(g.battle.sides.flatMap(s => s.pokemon.flatMap(p => [
		...(p.status === 'slp' ? [set1(p.statusState, 'time', 1 + rng.int(3)), set1(p.statusState, 'startTime', 1 + rng.int(3))] : []),
		...(p.volatiles.confusion ? [set1(p.volatiles.confusion, 'time', 1 + rng.int(4))] : []),
		...(p.volatiles.lockedmove ? [set1(p.volatiles.lockedmove, 'trueDuration', 1 + rng.int(3))] : []),
		...(p.volatiles.partiallytrapped ? [set1(p.volatiles.partiallytrapped, 'duration', 1 + rng.int(6))] : []),
		...(p.volatiles.substitute ? [set1(p.volatiles.substitute, 'hp', 1 + rng.int(40))] : []),
	]))),
	damage: (g, me, rng) => undoAll(g.battle[OPP[me]].pokemon.flatMap(p => [set1(p, 'lastDamage', rng.int(100)),
		...p.attackedBy.map(a => set1(a, 'damage', 1 + rng.int(100)))])),
	bench: (g, me) => { // another two unseen Pokémon behind, or the unseen ones in another order
		const o = g.battle[OPP[me]];
		const unseen = o.pokemon.map((p, i) => i).filter(i => !o.pokemon[i].previouslySwitchedIn && !o.pokemon[i].isActive);
		const left = o.team.filter(set => !o.pokemon.some(p => p.set === set));
		const list = o.pokemon.slice();
		const {Pokemon} = require('pokemon-showdown/dist/sim/pokemon');
		if (!unseen.length) return undoAll([]);
		if (unseen.length === 2) [list[unseen[0]], list[unseen[1]]] = [list[unseen[1]], list[unseen[0]]];
		if (left.length) {
			const p = new Pokemon(left[0], o);
			p.position = unseen[0];
			list[unseen[0]] = p;
		}
		return set1(o, 'pokemon', list);
	},
	choice: (g, me) => { // the opponent has already chosen
		const o = g.battle[OPP[me]];
		return set1(o, 'choice', {...o.choice, actions: [{choice: 'move', pokemon: o.active[0], moveid: 'protect', targetLoc: 1}]});
	},
};

/** With closed sheets the opponent's sheet is hidden too: in the team, and on every Pokémon. */
const HIDDEN_SHEET = {
	items: (g, me) => undoAll(g.battle[OPP[me]].team.map(set => set1(set, 'item', set.item === 'Leftovers' ? 'Lum Berry' : 'Leftovers'))
		.concat(g.battle[OPP[me]].pokemon.map(p => set1(p, 'item', p.item === 'leftovers' ? 'lumberry' : 'leftovers')))),
	abilities: (g, me) => undoAll(g.battle[OPP[me]].team.map(set => set1(set, 'ability', set.ability === 'Pressure' ? 'Sturdy' : 'Pressure'))
		.concat(g.battle[OPP[me]].pokemon.map(p => set1(p, 'ability', p.ability === 'pressure' ? 'sturdy' : 'pressure')))),
	moves: (g, me) => undoAll(g.battle[OPP[me]].team.map(set => set1(set, 'moves', ['Protect', 'Taunt', 'Tailwind', 'Substitute']))),
};

function set1(o, k, v) {
	const had = Object.hasOwn(o, k), old = o[k];
	o[k] = v;
	return Object.assign(() => { if (had) o[k] = old; else delete o[k]; }, {n: 1});
}
/** One undo of several changes; its `n` is how many there were (0: there was nothing of that kind to change). */
const undoAll = list => Object.assign(() => { for (const u of list.slice().reverse()) u(); }, {n: list.length});
const shift = (stats, rng) => Object.fromEntries(Object.entries(stats).map(([k, v]) => [k, v + 1 + rng.int(20)]));
function shownAs(hp, max) {
	const pct = Math.floor(100 * hp / max) || 1;
	return `${pct}/100${pct === 20 ? (hp * 5 > max ? 'y' : 'r') : pct === 50 ? (hp * 2 > max ? 'g' : 'y') : ''}`;
}

/** The teams, one of them with a holder of the ability `id` put in (harness/lookahead_fidelity.js `holds`). */
function held(teams, id, seed, k) {
	if (!id) return teams;
	const un = Object.fromEntries(SIDES.map(s => [s, typeof teams[s] === 'string' ? Teams.unpack(teams[s]) : teams[s]]));
	return require('./lookahead_fidelity').holding(un, id, SIDES[k % 2], new Rng(derive(seed, 600000 + k)));
}

// ------------------------------------------------------------------------------------------------ LA2.2, LA2.5
function producers({decisions = MARKS.producers, seed = 1, plant = null, scramble = true, untouched = MARKS.untouched, maxGames = Infinity, holds = null,
	calc = loadCalc(), onText = null, onDifferent = null, stop = () => false} = {}) {
	const t0 = Date.now();
	const r = {decisions: 0, different: 0, games: 0, illusionGames: 0, byPath: {}, examples: [],
		scrambled: 0, scrambledDifferent: 0, scrambledBy: {}, scrambledThings: {}, untouched: 0, touched: 0, battleJson: 0,
		narrowingErrors: 0, narrowedDecisions: 0, refusedDecisions: 0, turns: {}, bytes: {sum: 0, max: 0}, ms: {fromGame: 0, fromPlayer: 0}, plant, seed};
	const {toJSON} = Battle.prototype;
	for (let gi = 0; r.decisions < decisions && r.games < maxGames && !stop(); gi++) {
		const teams = held(gameTeams(seed, gi, 'generator'), holds, seed, gi);
		if (hasIllusion(teams.p1) || hasIllusion(teams.p2)) {
			r.illusionGames++;
			continue;
		}
		const g = new Game({gameId: `la2-${seed}-${gi}`, seed: derive(seed, 100000 + gi), teams});
		const rng = new Rng(derive(seed, 200000 + gi));
		const rngHidden = new Rng(derive(seed, 300000 + gi));
		const seats = new Seats(g, calc, {plant});
		const bots = {p1: botFor(g, 'p1', calc), p2: botFor(g, 'p2', calc)};
		r.games++;
		while (!g.ended && r.decisions < decisions) {
			const waiting = g.waiting();
			const side = waiting[rng.int(waiting.length)]; // either seat can be the first to answer
			const {request, legal} = g.requestAndLegal(side);
			const refused = g._refused[side].slice();
			bots[side].catchUp();
			bots[side].decide(request, {refused});
			if (legal.actions.length > 1) seats.observe(side, request);
			if (legal.actions.length > 1 && legal.kind === 'move') {
				const guard = r.untouched < untouched;
				const before = guard ? JSON.stringify(g.battle.toJSON()) : null;
				if (guard) g.battle.toJSON = function () { r.battleJson++; return toJSON.call(this); };
				const a0 = performance.now();
				const a = seats.text(side);
				const a1 = performance.now();
				if (guard) {
					delete g.battle.toJSON;
					r.untouched++;
					if (JSON.stringify(g.battle.toJSON()) !== before) r.touched++;
				}
				const b0 = performance.now();
				const b = fromPlayer(bots[side], request, {refused});
				r.ms.fromPlayer += performance.now() - b0;
				r.ms.fromGame += a1 - a0;
				r.bytes.sum += a.length;
				r.bytes.max = Math.max(r.bytes.max, a.length);
				r.decisions++;
				r.turns[Math.min(20, g.battle.turn)] = (r.turns[Math.min(20, g.battle.turn)] || 0) + 1;
				if (refused.length) r.refusedDecisions++;
				if (seats.narrowing(side).stats.ruledOut) r.narrowedDecisions++;
				if (onText) onText({text: a, game: g, side, rng, seats});
				if (a !== b) {
					r.different++;
					const paths = differingPaths(a, b);
					const p = (paths[0] || 'text only').replace(/\[\d+\]/g, '[]');
					r.byPath[p] = (r.byPath[p] || 0) + 1;
					const e = {game: gi, side, turn: g.battle.turn, paths, ...firstDifference(a, b)};
					if (onDifferent) onDifferent(e);
					if (r.examples.length < 10) r.examples.push(e);
				}
				if (scramble) {
					const undo = Object.entries(HIDDEN).map(([name, f]) => {
						const u = f(g, side, rngHidden);
						if (u.n) r.scrambledThings[name] = (r.scrambledThings[name] || 0) + 1;
						return u;
					});
					let c;
					try { c = seats.text(side); } finally { undoAll(undo)(); }
					r.scrambled++;
					if (c !== a) {
						r.scrambledDifferent++;
						for (const [name, f] of Object.entries(HIDDEN)) { // which hidden thing it was
							const u = f(g, side, rngHidden);
							try {
								if (seats.text(side) !== a) r.scrambledBy[name] = (r.scrambledBy[name] || 0) + 1;
							} finally { u(); }
						}
						if (r.examples.length < 10) r.examples.push({scrambled: true, game: gi, side, turn: g.battle.turn, paths: differingPaths(a, c)});
					}
				}
			}
			const choice = pick(legal, rng);
			bots[side].chose(choice, request);
			g.choose(side, choice);
		}
		for (const s of SIDES) r.narrowingErrors += bots[s].stats.narrowingErrors;
		r.narrowingErrors += seats.session.games.get(g).errors;
		seats.session.endGame(g);
	}
	r.bytes.mean = Math.round(r.bytes.sum / Math.max(1, r.decisions));
	r.ms = {fromGame: r.ms.fromGame / Math.max(1, r.decisions), fromPlayer: r.ms.fromPlayer / Math.max(1, r.decisions)};
	r.seconds = (Date.now() - t0) / 1000;
	return r;
}

// ------------------------------------------------------------------------------------------------ LA2.3, LA2.6
/** The world built from a root text, whole (null until LA1's files are there). */
function worldOf(rules = 'open') {
	let build, world;
	try {
		build = require('../lookahead/build');
		world = require('../lookahead/world');
	} catch (e) {
		if (e.code === 'MODULE_NOT_FOUND') return null;
		throw e;
	}
	return {name: 'world', of: text => {
		const root = JSON.parse(text);
		let hidden;
		try {
			hidden = world.sampleHidden(root, new Rng(derive(12345, text.length)),
				rules === 'closed' ? {table: forClosed().table, odds: forClosed().odds, world: 1 + text.length % 2} : {});
		} catch (e) {
			worldCounts.unsupported++;
			return `no world: ${e.message}`;
		}
		const w = build.buildWorld(root, hidden, '1,2,3,4');
		worldCounts[w.battle ? 'built' : 'unsupported']++;
		return w.battle ? JSON.stringify(w.battle.toJSON()) : `unsupported: ${JSON.stringify(w.unsupported)}`;
	}};
}

/** The worlds a comparison built, and those LA1 refuses (both twins must agree on that too). */
const worldCounts = {built: 0, unsupported: 0};

const defaultCompare = (rules = 'open') => [{name: 'root', of: text => text}, worldOf(rules)].filter(Boolean);

/** Stat Points moved between stats nothing in the set uses: the lines stay the same for a long time. */
function nudge(team, rng) {
	const out = team.map(set => {
		const evs = {...set.evs};
		const cats = new Set(set.moves.map(m => DEX.moves.get(m).category));
		const uses = set.moves.map(toID);
		const free = [];
		if (!cats.has('Physical')) free.push('atk');
		if (!cats.has('Special')) free.push('spa');
		if (uses.includes('bodypress')) free.length = 0;
		for (const s of free) evs[s] = evs[s] ? Math.max(0, evs[s] - 1 - rng.int(evs[s])) : 0;
		if (!free.length || rng.int(3) === 0) { // and now and then one point of a stat that can matter
			const s = ['def', 'spd', 'atk', 'spa'][rng.int(4)];
			if (evs[s]) evs[s]--;
			else return {...set, evs: {...evs, hp: Math.max(0, evs.hp - 1)}};
		} else {
			for (const s of free) if (evs[s] === set.evs[s] && total(evs) < 66) evs[s]++;
		}
		return {...set, evs};
	});
	const v = validateTeam(out);
	return v.ok && Teams.pack(v.team) !== Teams.pack(team) ? v.team : null;
}
const total = evs => Object.values(evs).reduce((a, b) => a + b, 0);

/** One to three details (item, ability, move, spread) of every Pokémon changed; a legal team, or null. */
function resheet(team, rng) {
	const {changed} = require('./leak');
	const {universe} = forClosed();
	let out = team;
	for (let k = 0; k < team.length; k++) {
		for (let n = 1 + rng.int(3); n > 0; n--) out = changed(out, k, CLOSED_KINDS[rng.int(CLOSED_KINDS.length)], universe, rng) || out;
	}
	return out === team ? null : out;
}
const CLOSED_KINDS = ['item', 'ability', 'move', 'spread'];

const playerData = (g, side, rules) => {
	const {request, view} = g.playerInput(side);
	return JSON.stringify(request) + '\n' + (rules === 'closed' ? view.split('\n').filter(l => !l.startsWith('|showteam|')).join('\n') : view);
};

async function twins({decisions = MARKS.twins, seed = 1, plant = null, rules = 'open', compare = defaultCompare(rules), kinds = null, holds = null, from = null,
	calc = loadCalc(), maxPairs = Infinity} = {}) {
	const closed = rules === 'closed';
	const plantRoot = plant && (closed ? CLOSED_PLANTS : PLANTS)[plant];
	if (plant && !plantRoot) throw new Error(`unknown plant ${plant}`);
	const t0 = Date.now();
	const worlds0 = {...worldCounts};
	const list = kinds || (closed ? ['spread', 'nudge', 'back', 'order', 'seed', 'pending', 'item', 'ability', 'move', 'sheet', 'sheet'] : KINDS);
	const count = () => Object.fromEntries([...new Set(list)].map(k => [k, 0]));
	const r = {decisions: 0, different: 0, pairs: 0, pairsWithDecisions: 0, pairsDiverged: 0, notMade: 0, byKind: count(), laterTurns: count(),
		differentBy: {}, differentKind: count(), examples: [], deepest: 0, rules, plant, seed, compared: compare.map(c => c.name),
		revealedChecked: 0, revealedLeaks: 0, hiddenDetails: 0, guessesRight: 0};
	for (let k = 0; r.decisions < decisions && r.pairs < maxPairs; k++) {
		const kind = list[k % list.length];
		const rng = new Rng(derive(seed, 500000 + k));
		const me = SIDES[rng.int(2)], opp = OPP[me];
		const teams = held(from ? {p1: rng.pick(from), p2: rng.pick(from)} : closed ? {p1: forClosed().team(rng), p2: forClosed().team(rng)} :
			gameTeams(derive(seed, 7), k, 'generator'), holds, seed, k);
		if (hasIllusion(teams.p1) || hasIllusion(teams.p2)) continue;
		let other = teams[opp];
		if (kind === 'spread' && !closed) other = respread(other, rng);
		else if (kind === 'nudge') other = nudge(other, rng);
		else if (kind === 'sheet') other = resheet(other, rng);
		else if (closed && CLOSED_KINDS.includes(kind)) other = require('./leak').changed(other, rng.int(6), kind, forClosed().universe, rng);
		if (other && hasIllusion(other)) continue;
		if (!other) {
			r.notMade++;
			continue;
		}
		// (a gender the team leaves open is drawn from the battle's seed and shown at team preview: such a pair would part at once)
		if (kind === 'seed') {
			for (const s of SIDES) teams[s] = gendered(teams[s], rng);
			other = teams[opp];
		}
		const s0 = rng.u32();
		const g = [new Game({gameId: `t${k}a`, seed: s0, teams}),
			new Game({gameId: `t${k}b`, seed: kind === 'seed' ? (s0 ^ 0x5bd1e995) >>> 0 : s0, teams: {...teams, [opp]: other}})];
		const state = g.map(x => (rules === 'closed' ? botFor(x, me, calc, 'closed') : new Seats(x, calc, {plant, sides: [me]})));
		const changeAt = kind === 'later' ? 1 + rng.int(6) : -1;
		r.pairs++;
		let compared = 0, diverged = false;
		for (let step = 0; step < 400 && !g[0].ended && !g[1].ended; step++) {
			if (playerData(g[0], me, rules) !== playerData(g[1], me, rules)) {
				diverged = true;
				break;
			}
			const waiting = [g[0].waiting(), g[1].waiting()];
			// the opponent answers first now and then (always in 'pending'): its choice is then there, and hidden
			const both = waiting[0].length === 2 && waiting[1].length === 2;
			const oppFirst = both && (kind === 'pending' || rng.int(4) === 0);
			const side = both ? (oppFirst ? opp : me) : waiting[0][0];
			if (!waiting[0].includes(side) || !waiting[1].includes(side)) {
				diverged = true; // (one of them owes a hidden forced choice the other does not)
				break;
			}
			const q = g.map(x => x.requestAndLegal(side));
			if (side === opp) {
				if (!act(g, opp, q, kind, rng, closed)) { diverged = true; break; }
				if (!g[0].waiting().includes(me) || !g[1].waiting().includes(me)) continue;
				if (playerData(g[0], me, rules) !== playerData(g[1], me, rules)) { diverged = true; break; }
				if (oppFirst) await mine();
				continue;
			}
			await mine();
		}
		async function mine() {
			const q = g.map(x => x.requestAndLegal(me));
			const legal = q[0].legal;
			const at = legal.kind === 'move' && legal.actions.length > 1;
			let texts = null;
			if (rules === 'closed') {
				state.forEach((bot, i) => {
					bot.catchUp();
					bot.decide(q[i].request, {refused: g[i]._refused[me].slice()});
				});
				if (at) {
					texts = state.map((bot, i) => fromPlayer(bot, q[i].request, {refused: g[i]._refused[me].slice(),
						plant: plantRoot && (root => plantRoot(root, g[i], me))}));
					texts.forEach((text, i) => checkHidden(r, text, g[i], me));
				}
			} else {
				if (legal.actions.length > 1) state.forEach((s, i) => s.observe(me, q[i].request));
				if (at && g[0].battle.turn === changeAt) g[1].battle.prng = new PRNG(`9,9,${k & 0xffff},9`);
				if (at) texts = state.map(s => s.text(me));
			}
			if (at) {
				compared++;
				r.decisions++;
				r.byKind[kind]++;
				if (g[0].battle.turn > 1) r.laterTurns[kind]++;
				r.deepest = Math.max(r.deepest, g[0].battle.turn);
				let bad = false;
				for (const c of compare) {
					const a = await c.of(texts[0]), b = await c.of(texts[1]);
					if (a === b) continue;
					bad = true;
					r.differentBy[c.name] = (r.differentBy[c.name] || 0) + 1;
					if (r.examples.length < 10) {
						r.examples.push({pair: k, kind, side: me, turn: g[0].battle.turn, compared: c.name,
							paths: c.name === 'root' ? differingPaths(a, b) : [], ...firstDifference(a, b)});
					}
				}
				if (bad) {
					r.different++;
					r.differentKind[kind]++;
				}
			}
			const choice = pick(legal, rng, {stay: 0.9});
			if (rules === 'closed') state.forEach((bot, i) => bot.chose(choice, q[i].request));
			g.forEach(x => x.choose(me, choice)); // (a refusal is the same in both, or the requests differ next time)
		}
		if (compared) r.pairsWithDecisions++;
		if (diverged) r.pairsDiverged++;
		if (rules !== 'closed') state.forEach((s, i) => s.session.endGame(g[i]));
	}
	r.worlds = {built: worldCounts.built - worlds0.built, unsupported: worldCounts.unsupported - worlds0.unsupported};
	r.seconds = (Date.now() - t0) / 1000;
	return r;
}

/** The team with every gender written down, so that another battle seed does not draw another one. */
function gendered(team, rng) {
	return (typeof team === 'string' ? Teams.unpack(team) : team).map(set => ({...set, gender: set.gender || DEX.species.get(set.species).gender || 'MF'[rng.int(2)]}));
}

/** The opponent's choice in both games: the same one; what differs (its four, their order, a sent choice) by the kind. */
function act(g, opp, q, kind, rng, closed = false) {
	if (q[0].legal.kind !== q[1].legal.kind) return false;
	if (q[0].legal.kind === 'preview') {
		const order = shuffled([1, 2, 3, 4, 5, 6], rng);
		const [a, b, c, d, e, f] = order;
		const other = kind === 'back' ? [a, b, e, f] : kind === 'order' ? [a, b, d, c] : [a, b, c, d];
		return g[0].choose(opp, `team ${[a, b, c, d].join('')}`).ok && g[1].choose(opp, `team ${other.join('')}`).ok;
	}
	const has = g.map((x, i) => new Set(q[i].legal.actions.map(a => a.choice)));
	const moveOf = (i, pos, n) => ((q[i].request.active[pos].moves[n - 1] || {}).id);
	const mon = (i, c) => (closed && q[i].request.active ? c.split(', ').map((x, pos) => x.replace(/^move (\d)/, (_, n) => `move ${moveOf(i, pos, n)}`))
		.join(', ') : c).replace(/switch (\d)/g, (_, n) => `switch ${q[i].request.side.pokemon[n - 1].ident}`);
	const inB = new Map([...has[1]].map(c => [mon(1, c), c]));
	for (let t = 0; t < 40; t++) {
		const c = pick(q[0].legal, rng, {stay: 0.97, avoid: closed ? x => !inB.has(mon(0, x)) : null});
		// by what it names: the same Pokémon stands elsewhere in the list when the order behind differs
		let d = inB.get(mon(0, c));
		if (kind === 'pending') d = pick(q[1].legal, rng, {stay: 0.97});
		if (kind === 'back' && !d) d = has[1].has(c) ? c : null;
		if (!d) continue;
		if (!g[0].choose(opp, c).ok) continue;
		return g[1].choose(opp, d).ok;
	}
	return false;
}

function shuffled(list, rng) {
	const a = list.slice();
	for (let i = a.length - 1; i > 0; i--) {
		const j = rng.int(i + 1);
		[a[i], a[j]] = [a[j], a[i]];
	}
	return a;
}

/**
 * LA2.6: no true item, ability or move of the opponent that no line has named is in the text but as a guess
 * (beliefs.sets), field by field; and the guesses are those of belief/index.js for exactly what was shown.
 */
function checkHidden(r, text, g, me) {
	const opp = OPP[me];
	const root = JSON.parse(text);
	const {readerFrom} = require('../lookahead/shadow');
	const {believeTeam} = require('../belief');
	// (lines about the opponent; and Trick's line that my Pokémon now holds what the opponent's held names no opponent)
	const swap = new RegExp(`^\\|-item\\|${me}[ab]: .*\\|\\[from\\] move: (Trick|Switcheroo)`);
	const lines = g.viewLines(me).filter(l => !l.startsWith('|showteam|') && !l.startsWith('|poke|') && (l.includes(opp) || swap.test(l))).join('\n');
	const sheet = Teams.unpack(g.packedTeams[opp]);
	const reader = readerFrom(root.beliefs.reader), mine = Observer4.restore(root.observer), theirs = Shadow.restore(root.shadow);
	const leak1 = x => {
		r.revealedLeaks++;
		if (r.examples.length < 10) r.examples.push({...x, side: me, turn: g.battle.turn});
	};
	r.revealedChecked++;
	sheet.forEach((set, k) => {
		const m = root.input.sides[opp].mons[k], shown = root.beliefs.shown[k];
		const rm = reader.sides[opp].mons.get(k) || {stay: {moves: []}, shMoves: [], moves: []};
		const held = {item: [m.item, m.sheetItem, m.lastItem, shown.item, reader.sides[opp].sheet[k].item, rm.item, rm.shItem, rm.stay.item, rm.lastItem],
			ability: [m.ability, m.sheetAbility, m.baseAbility, shown.ability, reader.sides[opp].sheet[k].ability, rm.ability, rm.shAbility, rm.stay.ability],
			move: [...m.moves, ...shown.moves, ...reader.sides[opp].sheet[k].moves, ...rm.moves, ...rm.shMoves, ...rm.stay.moves,
				...m.volatiles.map(v => v.move)]};
		for (const ob of [mine, theirs.ob]) {
			const own = ob.t.sides[opp].sheet[k];
			held.item.push(own.item, ...[...ob.t.sides[opp].mons.values()].filter(x => x.sheet === own).map(x => x.item));
			held.ability.push(own.ability, ...[...ob.t.sides[opp].mons.values()].filter(x => x.sheet === own).map(x => x.ability));
			held.move.push(...own.moves);
		}
		held.sheetAbility = [m.sheetAbility, shown.ability, reader.sides[opp].sheet[k].ability, mine.t.sides[opp].sheet[k].ability, theirs.ob.t.sides[opp].sheet[k].ability];
		const only = DEX.species.get(set.species), one = Object.keys(only.abilities).length === 1; // (the species shows it)
		const guess = root.beliefs.sets[k];
		for (const [what, name] of [['item', DEX.items.get(set.item).name], ...(one ? [] : [['ability', DEX.abilities.get(set.ability).name]]),
			...set.moves.map(x => ['move', DEX.moves.get(x).name])]) {
			if (!name || lines.includes(name)) continue;
			r.hiddenDetails++;
			if ([guess.item, guess.ability, ...guess.moves].includes(toID(name))) r.guessesRight++;
			// (a Mega Evolution with one ability shows that one; its first ability, on the sheet, is then still hidden)
			const form = Object.values(DEX.species.get(m.speciesId).abilities);
			const where = what === 'ability' && m.speciesId !== m.sheetSpecies && form.length === 1 && form[0] === name ? 'sheetAbility' : what;
			if (held[where].map(toID).includes(toID(name))) leak1({unrevealed: what, name, entry: k});
		}
	});
	const again = believeTeam(forClosed().odds, root.beliefs.shown, {gasSeen: root.beliefs.gasSeen})
		.map(b => ({item: b.item, ability: b.ability, moves: b.moves.map(x => x.id)}));
	if (JSON.stringify(again) !== JSON.stringify(root.beliefs.sets)) leak1({guesses: 'not those of what was shown'});
}

/** Leaks put in on purpose into a closed player's text: name -> (root, game, side). */
const CLOSED_PLANTS = {
	believedItem: (r, g, side) => eachSheet(r, g, side, (set, k) => { r.beliefs.sets[k].item = toID(set.item); }), // a guess that knows
	believedMoves: (r, g, side) => eachSheet(r, g, side, (set, k) => { r.beliefs.sets[k].moves = set.moves.map(toID); }),
	believedAbility: (r, g, side) => eachSheet(r, g, side, (set, k) => { r.beliefs.sets[k].ability = toID(set.ability); }),
	inputItem: (r, g, side) => eachSheet(r, g, side, (set, k) => { r.input.sides[OPP[side]].mons[k].sheetItem = toID(set.item); }), // as if shown
	trueBucket: (r, g, side) => {
		const {table} = forClosed(), {rowOf} = require('../calc/odds');
		eachSheet(r, g, side, (set, k) => {
			const n = table.rows[rowOf(set.species, table)].length;
			r.remaining[k] = [Object.values(set.evs).reduce((a, x) => a * 33 + x, 0) % n];
		});
	},
	prng: PLANTS.prng.root,
};
function eachSheet(root, g, side, fn) {
	g.battle[OPP[side]].team.forEach(fn);
}

// ------------------------------------------------------------------------------------------------ the shadow
const exactHP = l => {
	const p = l.split('|');
	const at = {switch: 4, drag: 4, '-damage': 3, '-heal': 3, '-sethp': 3}[p[1]];
	if (!at || !p[at]) return null;
	const m = /^(\d+)(?:\/(\d+))?/.exec(p[at]);
	return m ? {slot: p[2], now: Number(m[1]), max: m[2] ? Number(m[2]) : null} : null;
};

/**
 * The shadow, put into the true position (that seat's own request, its team-preview request, and with hpAt the exact HP
 * behind the HP lines), against that player's own observer. equal: with the exact HP; equalPlain: with the percentages
 * alone. Blocks: the Rust encoder's bytes with the facts of that seat's view under the prior narrowing (the same in both).
 */
function shadow({decisions = MARKS.shadow, seed = 1, calc = loadCalc(), encoder = loadEncoder(), maxGames = Infinity, onDiff = null} = {}) {
	const t0 = Date.now();
	const {factsText} = require('../calc/index');
	const table = require('../calc/odds').loadTable();
	const r = {decisions: 0, equal: 0, equalPlain: 0, byCause: {}, byCausePlain: {}, examples: [], games: 0, illusionGames: 0, seed};
	for (let gi = 0; r.decisions < decisions && r.games < maxGames; gi++) {
		const teams = gameTeams(seed, gi, 'generator');
		if (hasIllusion(teams.p1) || hasIllusion(teams.p2)) {
			r.illusionGames++;
			continue;
		}
		const g = new Game({gameId: `la2s-${seed}-${gi}`, seed: derive(seed, 100000 + gi), teams});
		const rng = new Rng(derive(seed, 200000 + gi));
		const seats = {obs: {p1: new Observer4('p1'), p2: new Observer4('p2')}, shadow: {p1: newShadow('p1'), p2: newShadow('p2')},
			from: {p1: 0, p2: 0}, g};
		const preview = {p1: g.request('p1'), p2: g.request('p2')};
		r.games++;
		while (!g.ended && r.decisions < decisions) {
			const waiting = g.waiting();
			const q = {};
			for (const s of waiting) {
				q[s] = g.requestAndLegal(s);
				if (q[s].legal.actions.length > 1 && !g._refused[s].length) Seats.prototype.observe.call(seats, s, q[s].request);
			}
			if (waiting.length === 2 && waiting.every(s => q[s].legal.kind === 'move' && q[s].legal.actions.length > 1)) {
				for (const me of SIDES) {
					const opp = OPP[me];
					const truth = g.viewLines(opp).map(l => ({l, h: exactHP(l)})).filter(x => x.h && x.h.slot.startsWith(opp)).map(x => x.h);
					const json = ob => JSON.stringify(ob.observe(q[opp].request, {facts: null}));
					const want = json(seats.obs[opp]);
					const got = json(seats.shadow[me].seat({preview: preview[opp], hpAt: i => truth[i]}));
					const plain = json(seats.shadow[me].seat({preview: preview[opp]}));
					let facts = null;
					const block = o => {
						if (!facts) facts = factsText(calc, g.factInput(opp), {narrowing: null, table}).text;
						return encoder.encodeText(o, JSON.stringify(options4(q[opp].legal)), facts, false);
					};
					const same = o => o === want || Buffer.compare(block(o), block(want)) === 0;
					r.decisions++;
					if (same(got)) r.equal++;
					else note(r.byCause, got, want, {game: gi, me, turn: g.battle.turn});
					if (same(plain)) r.equalPlain++;
					else note(r.byCausePlain, plain, want, null);
				}
			}
			for (const s of waiting) {
				if (!g.waiting().includes(s)) continue;
				g.choose(s, pick(g.legal(s), rng));
			}
		}
	}
	function note(by, a, b, ex) {
		const {diffPaths} = require('./bot_inputs');
		const paths = [...new Set(diffPaths(JSON.parse(a), JSON.parse(b), 'obs', [], 40).map(d => d.path.replace(/\[\d+\]/g, '[]')))];
		const key = [...new Set(paths.map(p => p.replace(/\.(own|opp)\.[ab]\./, '.*.*.').replace(/mons\.(own|opp):[a-z0-9]+/, 'mons.*')
			.replace(/moves\[\]\.pp$|moves\[\]\.maxpp$/, 'moves[].pp')))].sort().join(' + ');
		by[key] = (by[key] || 0) + 1;
		if (ex && onDiff) onDiff({...ex, paths});
		if (ex && r.examples.length < 10) r.examples.push({...ex, paths, diff: diffPaths(JSON.parse(a), JSON.parse(b), 'obs', [], 3)});
	}
	r.share = r.equal / Math.max(1, r.decisions);
	r.sharePlain = r.equalPlain / Math.max(1, r.decisions);
	r.seconds = (Date.now() - t0) / 1000;
	return r;
}

// ------------------------------------------------------------------------------------------------ restore
function restores({games = MARKS.restores, seed = 1, illusion = 0.2} = {}) {
	const r = {games: 0, illusionGames: 0, observations: 0, different: 0, restored: 0, snapshotChanged: 0, examples: [], seed};
	const again = x => JSON.parse(JSON.stringify(x));
	for (let gi = 0; gi < games; gi++) {
		const rng = new Rng(derive(seed, 200000 + gi));
		const kind = rng.int(1000) < illusion * 1000 ? 'illusion' : 'generator';
		const g = new Game({gameId: `la2r-${seed}-${gi}`, seed: derive(seed, 100000 + gi), teams: gameTeams(seed, gi, kind)});
		const rules = gi % 3 === 2 ? 'closed' : 'open';
		const st = Object.fromEntries(SIDES.map(s => [s, {from: 0, ob: new Observer4(s, {rules}), copy: new Observer4(s, {rules}),
			sh: new Shadow(s, {rules}), shCopy: new Shadow(s, {rules})}]));
		r.games++;
		if (kind === 'illusion') r.illusionGames++;
		while (!g.ended) {
			const side = g.waiting()[0];
			const {request, legal} = g.requestAndLegal(side);
			const x = st[side];
			const view = g.viewLines(side, x.from);
			x.from += view.length;
			x.ob.update(view);
			x.sh.update(view);
			for (const l of view) x.copy.update([l]); // one line at a time: batches must not matter
			for (const l of view) x.shCopy.update([l]);
			const a = JSON.stringify(x.ob.observe(request)), b = JSON.stringify(x.copy.observe(request));
			const snap = JSON.stringify(x.ob.snapshot()), snap2 = JSON.stringify(x.copy.snapshot());
			r.observations++;
			if (a !== b || snap !== snap2 || JSON.stringify(x.sh.snapshot()) !== JSON.stringify(x.shCopy.snapshot())) {
				r.different++;
				if (r.examples.length < 5) r.examples.push({game: gi, side, turn: g.battle.turn, ...firstDifference(a === b ? snap : a, a === b ? snap2 : b)});
			}
			if (rng.int(3) === 0) {
				const s1 = again(x.ob.snapshot());
				x.copy = Observer4.restore(s1);
				x.shCopy = Shadow.restore(again(x.sh.snapshot()));
				if (JSON.stringify(s1) !== snap) r.snapshotChanged++;
				r.restored++;
			}
			g.choose(side, pick(legal, rng, {stay: 0.5}));
		}
	}
	return r;
}

// ------------------------------------------------------------------------------------------------ LA3: the engine in the checks
const sha = (...parts) => {
	const h = crypto.createHash('sha256');
	for (const p of parts) h.update(p);
	return h.digest();
};

/** A model that is a seeded hash of the block: values anywhere in (0, 1), a policy with a clear favourite. */
function fakeModel(seed, {jitter = 0} = {}) {
	const rows = [];
	const evaluate = async asked => {
		rows.push(...asked);
		const out = asked.map(({want, block, n, m, opp}) => {
			const h = sha(`${seed}|`, block, ...(opp ? [opp.block] : []));
			const rng = new Rng(h.readUInt32BE(0));
			const v = rng.float();
			if (want === 'value') return {v};
			const w = Array.from({length: opp ? opp.n : n}, () => -Math.log(1 - rng.float()) * 3);
			const sum = Math.log(w.reduce((a, x) => a + Math.exp(x), 0));
			const top = w.map((x, i) => [i, x - sum]).sort((a, b) => b[1] - a[1] || a[0] - b[0]).slice(0, m);
			return want === 'both' ? {v, top} : {top};
		});
		if (jitter) await new Promise(ok => setTimeout(ok, sha(`${rows.length}`)[0] % jitter)); // answers in another order
		return out;
	};
	return {evaluate, rows};
}

/** Settings for a run, made from what the text shows of the decision. */
function runCfg(text, over = {}, {plantSeed = false} = {}) {
	const root = JSON.parse(text);
	const n = legalActions(root.request, {exclude: root.refused}).actions.length;
	const h = sha(JSON.stringify(root.request), `${root.input.turn}`);
	const rng = new Rng(h.readUInt32BE(0));
	const cand = shuffled(Array.from({length: n}, (_, i) => i), rng).slice(0, 6);
	const depth = [1, 1, 1, 1, 1, 1, 2, 2, 2, 3][rng.int(10)];
	return {depth, cand, value: rng.float(), opp_width: 3, worlds: 1, opp_model: 'seat', max_leaves: 150, budget_ms: 0,
		seed: plantSeed ? root.timers.seed : h.toString('hex', 4, 12), ...over};
}

function runCompare({calc = loadCalc(), encoder = loadEncoder(), seed = 1, plantSeed = false, over = {}, rules = 'open'} = {}) {
	const kit = rules === 'closed' ? forClosed() : null;
	const la = require('../lookahead').open({calc, encoder, evaluate: fakeModel(seed).evaluate, ...(kit && {table: kit.table, odds: kit.odds})});
	const stats = {runs: 0, byDepth: {}, skipped: {}, cells: 0, rows: 0};
	return {name: 'run', stats, of: async text => {
		const cfg = runCfg(text, {...(kit && {worlds: 1 + text.length % 2}), ...over}, {plantSeed});
		const r = await la.run(text, cfg);
		stats.runs++;
		stats.byDepth[cfg.depth] = (stats.byDepth[cfg.depth] || 0) + 1;
		if (r.skipped) stats.skipped[r.skipped] = (stats.skipped[r.skipped] || 0) + 1;
		stats.rows += r.rows;
		stats.cells += r.worlds.reduce((a, w) => a + w.table.flat().filter(v => v !== null).length, 0);
		return JSON.stringify({...r, ms: 0});
	}};
}

async function inPlace({decisions = 1000, seed = 1, plant = null, compare, rules = 'open', calc = loadCalc()} = {}) {
	const closed = rules === 'closed';
	const plantRoot = plant && closed ? CLOSED_PLANTS[plant] : null;
	if (closed && plant && !plantRoot) throw new Error(`unknown plant ${plant}`);
	const hidden = closed ? {...HIDDEN, ...HIDDEN_SHEET} : HIDDEN;
	const t0 = Date.now();
	const r = {decisions: 0, different: 0, touched: 0, differentBy: {}, changed: {}, games: 0, turns: 0, examples: [], rules, plant, seed};
	const state = g => JSON.stringify(g.battle.toJSON());
	for (let gi = 0; r.decisions < decisions; gi++) {
		const teamRng = new Rng(derive(seed, 400000 + gi));
		const teams = closed ? {p1: forClosed().team(teamRng), p2: forClosed().team(teamRng)} : gameTeams(seed, gi, 'generator');
		if (hasIllusion(teams.p1) || hasIllusion(teams.p2)) continue;
		const g = new Game({gameId: `la3-${seed}-${gi}`, seed: derive(seed, 100000 + gi), teams});
		const rng = new Rng(derive(seed, 200000 + gi)), rngHidden = new Rng(derive(seed, 300000 + gi));
		const seats = closed ? null : new Seats(g, calc, {plant});
		const bots = closed ? Object.fromEntries(SIDES.map(s => [s, botFor(g, s, calc, 'closed')])) : null;
		r.games++;
		while (!g.ended && r.decisions < decisions) {
			const waiting = g.waiting();
			const side = waiting[rng.int(waiting.length)];
			const {request, legal} = g.requestAndLegal(side);
			const refused = g._refused[side].slice();
			if (closed) {
				bots[side].catchUp();
				bots[side].decide(request, {refused});
			} else if (legal.actions.length > 1) seats.observe(side, request);
			const write = () => (closed ? fromPlayer(bots[side], request, {refused, plant: plantRoot && (root => plantRoot(root, g, side))}) : seats.text(side));
			if (legal.actions.length > 1 && legal.kind === 'move') {
				r.decisions++;
				if (g.battle.turn > 1) r.turns++;
				const results = [];
				const undo = [];
				for (const changed of [false, true]) {
					if (changed) {
						for (const [name, f] of Object.entries(hidden)) {
							const u = f(g, side, rngHidden);
							if (u.n) r.changed[name] = (r.changed[name] || 0) + 1;
							undo.push(u);
						}
					}
					try {
						const before = changed ? null : state(g); // (a changed battle is not one Showdown could write)
						const seedBefore = g.battle.prng.getSeed(), logBefore = g.battle.log.length;
						const text = write();
						const got = [];
						for (const c of compare) got.push(await c.of(text));
						results.push(got);
						if ((before !== null && state(g) !== before) || g.battle.prng.getSeed() !== seedBefore || g.battle.log.length !== logBefore) r.touched++;
					} finally {
						if (changed) undoAll(undo)();
					}
				}
				const bad = compare.filter((c, i) => results[0][i] !== results[1][i]);
				for (const c of bad) r.differentBy[c.name] = (r.differentBy[c.name] || 0) + 1;
				if (bad.length) {
					r.different++;
					const i = compare.indexOf(bad[0]);
					if (r.examples.length < 5) r.examples.push({game: gi, side, turn: g.battle.turn, compared: bad[0].name, ...firstDifference(results[0][i], results[1][i])});
				}
			}
			const choice = pick(legal, rng);
			if (closed) bots[side].chose(choice, request);
			g.choose(side, choice);
		}
		if (seats) seats.session.endGame(g);
	}
	r.seconds = (Date.now() - t0) / 1000;
	return r;
}

/** A battle through Showdown's own JSON form, with the sheet of six that form loses put back. */
function jsonCopy(battle) {
	const out = Battle.fromJSON(JSON.stringify(battle.toJSON()));
	delete out.formatid; // (a field only the written form has)
	battle.sides.forEach((side, n) => {
		out.sides[n].team = side.team.map(set => {
			const i = side.pokemon.findIndex(p => p.set === set);
			return i >= 0 ? out.sides[n].pokemon[i].set : JSON.parse(JSON.stringify(set));
		});
	});
	return out;
}

/** The model's block for a side of a battle, made as the worker makes a decision's. */
function blockOf(battle, side, observer, remaining, {calc, encoder}) {
	const {factsText} = require('../calc/index');
	const request = JSON.parse(JSON.stringify(battle[side].activeRequest));
	const legal = legalActions(request);
	const narrowing = remaining && {remaining: k => (remaining[k] ? remaining[k].slice() : null)};
	const facts = factsText(calc, readState(battle, side), {narrowing, table: require('../calc/odds').loadTable()}).text;
	const obs = observer.observe(request, {facts: null});
	return {block: encoder.encodeText(JSON.stringify(obs), JSON.stringify(options4(legal)), facts, false), n: legal.actions.length, legal};
}

async function reference(text, cfg, {calc, encoder, evaluate}) {
	const {buildWorld} = require('../lookahead/build');
	const {sampleHidden} = require('../lookahead/world');
	const {seats} = require('../lookahead/expand');
	const out = {worlds: [], rows: 0, steps: 0};
	const ask = async (side, want, pos, m) => {
		out.rows++;
		return (await evaluate([{want, block: pos.block, n: pos.n, m}]))[0];
	};
	const root = JSON.parse(text);
	const me = root.side, opp = OPP[me];
	const mine = legalActions(root.request, {exclude: root.refused}).actions;
	for (let w = 1; w <= cfg.worlds; w++) {
		const h = sha(`vespasian/la|${cfg.seed}|${w}`);
		const hidden = sampleHidden(root, new Rng(h.readUInt32BE(16)), {world: w});
		const {battle} = buildWorld(root, hidden, `sodium,${h.toString('hex').slice(0, 32)}`);
		const obs = seats(root, battle, hidden, new Rng(h.readUInt32BE(24)), require('../calc/odds').loadTable());
		const seat = blockOf(battle, opp, obs.theirs, null, {calc, encoder});
		const top = seat.n > 1 ? (await ask(opp, 'policy', seat, Math.min(cfg.opp_width, seat.n))).top : [[0, 0]];
		const odds = top.map(([, lp]) => Math.exp(lp - top[0][1]));
		const world = {opp: top.map(([i]) => seat.legal.actions[i].choice), sigma: odds.map(x => x / odds.reduce((a, b) => a + b, 0)), table: []};
		out.worlds.push(world);
		for (const i of cfg.cand) {
			const row = [];
			world.table.push(row);
			for (const theirs of world.opp) {
				const b = jsonCopy(battle);
				const rng = new Rng(h.readUInt32BE(20));
				const ob = {[me]: Observer4.restore(obs.mine.snapshot()), [opp]: Observer4.restore(obs.theirs.snapshot())};
				let next = {[me]: mine[i].choice, [opp]: theirs}, value = null, known = cfg.value;
				for (let turn = 1; value === null; turn++) {
					const from = b.log.length;
					out.steps++;
					let ok = b.choose('p1', next.p1) && b.choose('p2', next.p2);
					while (ok && !b.ended && b.requestState === 'switch') {
						const s = b.sides.find(x => !x.isChoiceDone());
						const list = legalActions(JSON.parse(JSON.stringify(s.activeRequest))).actions;
						ok = b.choose(s.id, list[rng.int(list.length)].choice);
					}
					if (!ok) value = known;
					else if (b.ended) value = b.winner ? Number(b.winner === (me === 'p1' ? 'P1' : 'P2')) : 0.5;
					else if (b.turn > 150) value = 0.5;
					else {
						for (const s of SIDES) ob[s].update(viewLines(b.log.slice(from), s));
						const a = blockOf(b, me, ob[me], root.remaining, {calc, encoder});
						if (turn === cfg.depth) value = (await ask(me, 'value', a, 0)).v;
						else {
							const o = blockOf(b, opp, ob[opp], null, {calc, encoder});
							const pa = await ask(me, 'both', a, Math.min(20, a.n));
							const po = o.n > 1 ? await ask(opp, 'policy', o, Math.min(20, o.n)) : {top: [[0, 0]]};
							known = pa.v;
							const sample = (pos, {top: list}) => {
								const kept = list.filter(([, lp]) => Math.exp(lp - list[0][1]) * 20 >= 1);
								let u = pos.n > 1 || pos === a ? rng.float() * kept.reduce((s, [, lp]) => s + Math.exp(lp - list[0][1]), 0) : 0;
								for (const [k, lp] of kept) {
									u -= Math.exp(lp - list[0][1]);
									if (u < 0) return pos.legal.actions[k].choice;
								}
								return pos.legal.actions[kept[kept.length - 1][0]].choice;
							};
							next = {[me]: sample(a, pa)};
							next[opp] = sample(o, po);
						}
					}
				}
				row.push(value);
			}
		}
	}
	return out;
}

/** Turns without a replacement (the engine draws those itself): the engine's leaf in the true world against the real block. */
function leaves({decisions = 200, seed = 1, calc = loadCalc(), encoder = loadEncoder()} = {}) {
	const {buildWorld} = require('../lookahead/build');
	const {factsText} = require('../calc/index');
	const expand = require('../lookahead/expand');
	const {truthHidden} = require('./lookahead_fidelity');
	const table = require('../calc/odds').loadTable();
	const env = {calc, encoder, table, hideNames: false, clock: (_, f) => f()};
	const r = {checked: 0, different: 0, replaced: 0, unsupported: 0, examples: []};
	for (let gi = 0; r.checked < decisions; gi++) {
		const teams = gameTeams(seed, gi, 'generator');
		if (hasIllusion(teams.p1) || hasIllusion(teams.p2)) continue;
		const g = new Game({gameId: `la3l-${seed}-${gi}`, seed: derive(seed, 100000 + gi), teams});
		const rng = new Rng(derive(seed, 200000 + gi));
		const seats = new Seats(g, calc);
		let open = null; // {side: {block, battle, observer, remaining}} the worlds of the turn being played
		while (!g.ended && r.checked < decisions) {
			const waiting = g.waiting();
			const q = Object.fromEntries(waiting.map(s => [s, g.requestAndLegal(s)]));
			const turn = waiting.length === 2 && q.p1.legal.kind === 'move';
			for (const s of waiting) {
				const obs = seats.observe(s, q[s].request);
				if (!turn || !open || !open[s]) continue;
				const {battle, observer, remaining} = open[s];
				const got = expand.position(env, battle, s, observer, remaining);
				const facts = factsText(calc, g.factInput(s), {narrowing: {remaining: k => remaining[k]}, table}).text;
				const want = encoder.encodeText(JSON.stringify(obs), JSON.stringify(options4(q[s].legal)), facts, false);
				r.checked++;
				if (!got.block.equals(want)) {
					r.different++;
					if (r.examples.length < 5) r.examples.push({game: gi, side: s, turn: g.battle.turn});
				}
			}
			open = null;
			if (!turn) {
				for (const s of waiting) if (g.waiting().includes(s)) g.choose(s, pick(g.legal(s), rng));
				continue;
			}
			const worlds = {};
			for (const s of SIDES) {
				if (q[s].legal.actions.length < 2) continue;
				const root = JSON.parse(seats.text(s));
				const w = buildWorld(root, truthHidden(g.battle, s), g.battle.prng.getSeed());
				if (w.battle) worlds[s] = {battle: expand.clone(w.battle), observer: Observer4.restore(root.observer), remaining: root.remaining};
				else r.unsupported++;
			}
			const choices = {};
			for (const s of SIDES) {
				do choices[s] = pick(g.legal(s), rng); while (!g.choose(s, choices[s]).ok);
			}
			if (g.ended || g.battle.requestState !== 'move') {
				r.replaced++;
				continue;
			}
			for (const [s, w] of Object.entries(worlds)) {
				const from = w.battle.log.length;
				const end = expand.playTurn(w.battle, choices, new Rng(1));
				if (end !== 'move') throw new Error(`leaves: game ${gi}, turn ${g.battle.turn}: the world's turn was ${end}`);
				w.observer.update(viewLines(w.battle.log.slice(from), s));
			}
			open = worlds;
		}
		seats.session.endGame(g);
	}
	return r;
}

module.exports = {producers, twins, shadow, restores, PLANTS, CLOSED_PLANTS, forClosed, gendered, nudge, resheet, checkHidden, HIDDEN, KINDS, MARKS, Seats, botFor, pick, defaultCompare, worldOf, hasIllusion,
	fakeModel, runCfg, runCompare, inPlace, jsonCopy, reference, leaves};
