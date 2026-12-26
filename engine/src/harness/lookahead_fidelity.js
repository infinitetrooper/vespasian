'use strict';
// Look-ahead checks LA1.1 and LA1.3 (docs/think-ahead-plan.md sections 7 and 8, V3). TEST ONLY: it holds real battles and,
// for LA1.3, hands their hidden truth to the builder; nothing in the worker or the bot requires it.
//
// run({games, seed, source, faithful = true, view = true, maxExamples = 2, state = false, turns = 1}) -> summary
//   Plays `games` games on teams of the team generator (engine/src/teamgen, full pool), by bots of a source: 'random',
//   'maxdamage', 'mixed' (each decision one or the other at random); default: the three in turn. At every turn decision
//   (a request to move, more than one legal option, every try of a refused choice included) of both players:
//   LA1.1 (view): the root object is made (makeRoot), sent through JSON text, hidden details are sampled
//     (sampleHidden), the world is built; then the state reader's input of the world for the player must equal the root's
//     input on every field, and the legal list of the world's request must equal the real one, in order.
//   LA1.3 (faithful): once per turn and player view, the world is built with hidden := the truth (truthHidden) and the
//     real battle's generator state at that moment; the choices really made from there to the next turn (or the end of the
//     game), refused ones included, are entered in the same order; the lines the world writes must equal the real game's
//     (both players' lines: the log with every |split| pair, wall-clock lines left out).
//     With turns > 1 a world that matched is played on with the choices really made for turns - 1 more turns (never
//     rebuilt), counted apart in faithful.later: {2: {checked, exact}, 3: ...}.
//     With forward > 0 every sampled world is also played on for that many turns with random legal choices of both sides:
//     forward: {worlds, turns, refused, crashes: [...]}; a crash or a side left with no accepted choice is a crash.
//     With rare: true two moves of every Pokémon are replaced by moves the generator's teams hardly ever hold (RARE_MOVES),
//     and some items by the Metronome, to reach rules no ordinary game reaches. Not part of a mark.
//     With holds: '<ability id>' one team of every game (p1 and p2 in turn) holds a Pokémon with that ability, taken from
//     random legal teams (harness/legal_teams.js); for commander two games in three also give it the partner it needs, a Dondozo; for opportunist the other
//     team gets Pokémon that raise their stats. The counts of
//     such a run are about turns with the ability on the field: covered 'ability:<id>', and `shown`, the turns in which a
//     line names the ability at work.
//   summary: {games, turns, decisions, oneOption, illusion: {games, decisions}, unsupported: {total, byName, examples},
//     view: {checked, different, fields, examples}, legal: {checked, different, examples},
//     support: {checked, outside, byName, examples}   the true counters and HP must be among what sampleHidden can draw
//     covered: {<kind>:<id>: n}   turn decisions checked in LA1.3 that held this status, volatile, condition or forme
//     faithful: {checked, exact, different, byClass, examples, refused}, buildMs: {mean, p50, p95}, ...}
//   Games with an Illusion user are played and counted apart (illusion), as section 4.3 never looks ahead there;
//   unsupported.share leaves them out, unsupported.shareWithIllusion counts them.
//
// makeRoot(game, side, narrowing) -> the root object with exactly section 4.4's names (observer and shadow null: the
//   builder does not read them).
// truthHidden(battle, side, root) -> what sampleHidden would have had to draw to hit the truth
// stateDiff(real, world) -> [{path, real, world}]   development aid: the two battles' whole serialised state compared,
//   the parts that cannot matter left out (STATE_SKIP below, each with its reason)

const {performance} = require('node:perf_hooks');
const {Dex} = require('pokemon-showdown/dist/sim/dex');
const {State} = require('pokemon-showdown/dist/sim/state');
const {Game} = require('../game');
const {legalActions} = require('../actions');
const {readState} = require('../calc/state');
const {FactSession} = require('../calc/session');
const {teamFromSeed} = require('../teamgen');
const {RandomBot} = require('../bots/random');
const {MaxDamageBot} = require('../bots/maxdamage');
const {forBots} = require('./bot_calc');
const {spreads} = require('../spreads');
const {Rng} = require('../rng');
const {validateTeam} = require('../teams');
const {readTimers} = require('../lookahead/timers');
const {sampleHidden, hpValues, HiddenError} = require('../lookahead/world');
const {buildWorld} = require('../lookahead/build');

const SIDES = ['p1', 'p2'];
const OPP = {p1: 'p2', p2: 'p1'};
const SOURCES = ['random', 'maxdamage', 'mixed'];

const DEX = Dex.mod('champions');
const RARE_MOVES = ['outrage', 'thrash', 'petaldance', 'focusenergy', 'charge', 'curse', 'aquaring', 'ingrain', 'magnetrise',
	'saltcure', 'syrupbomb', 'attract', 'destinybond', 'gastroacid', 'minimize', 'smackdown', 'torment', 'uproar', 'substitute',
	'leechseed', 'safeguard', 'spikes', 'gravity', 'magicroom', 'wonderroom', 'mistyterrain', 'perishsong', 'yawn', 'rest', 'sleeptalk',
	'confuseray', 'encore', 'batonpass', 'stockpile', 'wish', 'healingwish', 'skillswap', 'soak', 'octolock', 'futuresight', 'fairylock',
	'reflecttype', 'trick', 'endure', 'lastresort', 'fly', 'dig', 'courtchange', 'spite', 'shedtail', 'trickortreat', 'worryseed']
	.map(id => Dex.mod('champions').moves.get(id)).filter(m => m.exists && !m.isNonstandard).map(m => m.name);

function withRareMoves(team, rng) {
	return team.map(m => {
		const moves = m.moves.slice();
		const spare = RARE_MOVES.filter(x => !moves.includes(x));
		for (let i = 0; i < 2 && moves.length > i + 1; i++) moves[moves.length - 1 - i] = spare.splice(rng.int(spare.length), 1)[0];
		return {...m, moves, item: /ite( [XY])?$/.test(m.item) || rng.int(6) ? m.item : 'Metronome'};
	});
}

const abilityId = s => Dex.toID(s.ability);
const pools = new Map();
/** `n` sets that satisfy `ok`, from random legal teams (the generator gives none of these three abilities). */
function poolOf(name, ok, n = 24) {
	if (!pools.has(name)) {
		const legal = require('./legal_teams');
		const universe = legal.load(), rng = new Rng(1), out = [];
		for (let i = 0; out.length < n; i++) {
			if (i > 400000) throw new Error(`no ${n} legal sets with ${name}`);
			out.push(...legal.randomTeam(universe, rng).filter(ok));
		}
		pools.set(name, out.slice(0, n));
	}
	return pools.get(name);
}

const raises = m => m.moves.some(x => /^(self|adjacentAllyOrSelf|allies)$/.test(DEX.moves.get(x).target) && Object.values(DEX.moves.get(x).boosts || {}).some(n => n > 0));

/** Both teams of a game, `s`'s with a holder of the ability. Opportunist's foe gets something to copy: two Pokémon that raise their
 *  own stats, or now and then a Tatsugiri with its Dondozo, which can raise them after the end of a turn. */
function holding(teams, id, s, rng) {
	const o = OPP[s];
	const foe = id !== 'opportunist' ? null : rng.int(4) ? withHolder(teams[o], 'raises', rng, [poolOf('raises', raises), poolOf('raises', raises)]) :
		withHolder(teams[o], 'commander', rng);
	return {...teams, [s]: withHolder(teams[s], id, rng) || teams[s], ...(foe && {[o]: foe})};
}

/** The team with a holder of the ability (and for Commander, in two games of three, a Dondozo) put in; always legal. */
function withHolder(team, id, rng, need = [poolOf(id, m => abilityId(m) === id)]) {
	if (id === 'commander' && rng.int(3)) need.push(poolOf('Dondozo', m => /^dondozo$/i.test(m.species)));
	for (let t = 0; t < 500; t++) {
		const out = team.slice();
		const at = rng.int(out.length);
		need.forEach((pool, i) => { out[(at + i) % out.length] = rng.pick(pool); });
		const v = validateTeam(out);
		if (v.ok) return v.team;
	}
	return null;
}

class MixedBot {
	constructor(a, b, rng) {
		Object.assign(this, {a, b, rng});
	}

	decide(x) {
		return (this.rng.int(2) ? this.a : this.b).decide(x);
	}
}

function makeBot(source, rng, calc) {
	const random = () => new RandomBot({seed: rng.u32()});
	const strong = () => new MaxDamageBot({seed: rng.u32(), spreads, calc});
	if (source === 'random') return random();
	if (source === 'maxdamage') return strong();
	return new MixedBot(random(), strong(), new Rng(rng.u32()));
}

function makeRoot(game, side, narrowing) {
	const input = game.factInput(side);
	return {v: 1, side, rules: 'open', profile: null, team: game.packedTeams[side], input, request: game.request(side),
		remaining: narrowing.snapshot(), observer: null, shadow: null, timers: readTimers(game._views[side], side, input),
		beliefs: null};
}

/** The hidden details as they truly are (harness only). */
function truthHidden(battle, side) {
	const opp = battle[OPP[side]];
	const idx = p => p.side.team.indexOf(p.set);
	const order = opp.pokemon.map(idx);
	const sp = {}, hp = {}, maxhp = {};
	for (const p of opp.pokemon) {
		sp[idx(p)] = {nature: p.set.nature, evs: {...p.set.evs}};
		hp[idx(p)] = p.hp;
		maxhp[idx(p)] = p.maxhp;
	}
	const counters = {p1: {}, p2: {}};
	for (const s of battle.sides) {
		for (const p of s.pokemon) {
			const c = {};
			if (p.status === 'slp') c.sleep = p.statusState.time;
			const v = p.volatiles;
			if (v.confusion) c.confusion = v.confusion.time;
			if (v.partiallytrapped) c.trap = v.partiallytrapped.duration;
			if (v.lockedmove) c.rampage = v.lockedmove.trueDuration;
			if (v.substitute) c.sub = v.substitute.hp;
			if (v.twoturnmove) c.aim = (v[v.twoturnmove.move] || {}).targetLoc || 0;
			if (Object.keys(c).length) counters[s.id][idx(p)] = c;
		}
	}
	return {order, sets: null, spreads: sp, hp, maxhp, counters};
}

const WATCHED = new Set(['opportunist', 'commander', 'battlebond']); // the abilities a run with `holds` is about

/** What a state holds, by name, for the coverage count. */
function inThe(input) {
	const out = new Set();
	for (const s of SIDES) {
		const side = input.sides[s];
		for (const c of side.conditions) out.add(`side:${c.id}`);
		for (const m of side.mons) {
			if (m.status && m.inPlay && !m.fainted) out.add(`status:${m.status}`);
			for (const v of m.volatiles) out.add(`volatile:${v.id}`);
			if (side.active.includes(side.mons.indexOf(m)) && !m.fainted && WATCHED.has(m.ability)) out.add(`ability:${m.ability}`);
			if (m.inPlay && m.baseSpeciesId !== m.sheetSpecies) out.add('mega');
		}
	}
	const f = input.field;
	if (f.weather) out.add(`weather:${f.weather}`);
	if (f.terrain) out.add(`terrain:${f.terrain}`);
	for (const c of f.pseudoWeather) out.add(`field:${c.id}`);
	return out;
}

/** The paths at which two JSON-like values differ. */
function differences(a, b, path = '', out = []) {
	if (out.length > 200) return out;
	if (Object.is(a, b)) return out;
	if (a && b && typeof a === 'object' && typeof b === 'object' && Array.isArray(a) === Array.isArray(b)) {
		for (const k of new Set([...Object.keys(a), ...Object.keys(b)])) differences(a[k], b[k], path ? `${path}.${k}` : k, out);
		return out;
	}
	out.push({path, real: a, world: b});
	return out;
}

const STATE_SKIP = [
	/^(log|inputLog|sentLogPos|sentRequests|prngSeed|formatData|messageLog|hints|lastMoveLine|debugMode|deserialized)/, // records only
	/effectOrder$/, /^speedOrder/, // counted from another start; their order is checked by the play-out
	/^(activeMove|activePokemon|activeTarget|effect|event|lastMove|lastDamage|lastSuccessfulMove|quickClaw|midTurn)/, // set anew by the next action
	/\.set\./, /avatar$/,
	/\.(speed|staleness|pendingStaleness|volatileStaleness|knownType|lastDamage|subFainted|faintQueued)$/, // recomputed, or the endless-battle clause's
];

function stateDiff(real, world) {
	const plain = b => JSON.parse(JSON.stringify(State.serializeBattle(b)));
	return differences(plain(real), plain(world)).filter(d => !STATE_SKIP.some(rx => rx.test(d.path)));
}

const linesOf = log => log.filter(l => !l.startsWith('|t:|'));

/** A short name for where two line lists part: the first differing line's kind on each side. */
function classOf(real, world) {
	let i = 0;
	while (i < real.length && i < world.length && real[i] === world[i]) i++;
	const kind = l => (l === undefined ? 'end' : l.split('|').slice(1, 2)[0] || 'blank');
	const a = real[i], b = world[i];
	const ka = kind(a), kb = kind(b);
	const dull = lines => lines.map(l => l.replace(', shiny', '')).join('\n');
	if (dull(real) === dull(world)) return {at: i, name: 'only ", shiny" in the details', real: [a], world: [b]};
	return {at: i, name: ka === kb ? `${ka}: another ${ka === 'move' ? 'mover, move or target' : 'value'}` : `${ka} / ${kb}`, real: real.slice(Math.max(0, i - 4), i + 3),
		world: world.slice(Math.max(0, i - 1), i + 3)};
}

class Tally {
	constructor(max) {
		this.max = max;
		this.by = {};
		this.examples = {};
	}

	add(name, example) {
		this.by[name] = (this.by[name] || 0) + 1;
		const list = this.examples[name] || (this.examples[name] = []);
		if (list.length < this.max && example) list.push(example());
	}

	sorted() {
		return Object.fromEntries(Object.entries(this.by).sort((a, b) => b[1] - a[1]));
	}
}

function run(opts = {}) {
	const {games = 10, seed = 1, source = null, faithful = true, view = true, maxExamples = 2, state = false, only = null, first = 0, turns = 1, forward = 0, rare = false, holds = null,
		calc: given = null} = opts;
	const calc = given || require('../calc/binding').load({mode: 'verify'});
	const botCalc = forBots(!!given, calc);
	const session = new FactSession({calc, costCounters: false});
	const t0 = performance.now();
	const S = {games: 0, turns: 0, decisions: 0, oneOption: 0, illusion: {games: 0, decisions: 0}, crashes: []};
	const unsupported = new Tally(maxExamples), fields = new Tally(maxExamples), faith = new Tally(maxExamples), states = new Tally(maxExamples);
	const V = {checked: 0, different: 0}, L = {checked: 0, different: 0, examples: []};
	const F = {checked: 0, exact: 0, different: 0, refused: 0, unsupported: 0, later: {}};
	const support = new Tally(maxExamples), covered = {}, shown = {};
	const P = {checked: 0, outside: 0};
	const W = {worlds: 0, turns: 0, refused: 0, crashes: []};
	const buildMs = [], timersMs = [], sampleMs = [];

	for (let g = 0; g < games; g++) {
		const rng = new Rng((seed * 1000003 + first + g) >>> 0);
		const src = source || SOURCES[(first + g) % SOURCES.length];
		const teams = {p1: teamFromSeed(rng.u32()).team, p2: teamFromSeed(rng.u32()).team};
		if (rare) for (const s of SIDES) teams[s] = withRareMoves(teams[s], rng);
		if (holds) {
			Object.assign(teams, holding(teams, holds, SIDES[(first + g) % 2], rng));
		}
		const game = new Game({gameId: `la1.${first + g}`, seed: rng.u32(), teams});
		const narrow = session.startGame(game);
		const bots = {p1: makeBot(src, rng, botCalc), p2: makeBot(src, rng, botCalc)};
		const sampleRng = new Rng(rng.u32());
		const illusion = SIDES.some(s => teams[s].some(m => /^illusion$/i.test(m.ability)));
		if (only !== null && first + g !== only) continue;
		S.games++;
		if (illusion) S.illusion.games++;
		let carried = []; // worlds of earlier turns still being played on
		let open = null; // the turn being played: {logFrom, choices, worlds}
		const closeTurn = () => {
			if (!open) return;
			const real = linesOf(game.battle.log.slice(open.logFrom));
			for (const id of WATCHED) {
				const name = Dex.abilities.get(id).name;
				if (real.some(l => l.includes(`ability: ${name}`) || l.startsWith('|-ability|') && l.includes(`|${name}|`))) shown[id] = (shown[id] || 0) + 1;
			}
			const next = [];
			for (const w of open.worlds) {
				const depth = w.depth || 1;
				const where = {game: first + g, turn: open.turn, side: w.side, source: src, ...(depth > 1 ? {depth} : {})};
				const count = depth === 1 ? F : F.later[depth] || (F.later[depth] = {checked: 0, exact: 0});
				count.checked++;
				let world;
				try {
					const from = w.battle.log.length;
					for (const c of open.choices) {
						const s = w.battle[c.side];
						const ok = !w.battle.ended && w.battle.choose(c.side, c.choice);
						if (ok !== (c.outcome === 'accepted')) {
							F.refused++;
							break;
						}
						if (!ok && s.requestState && !w.battle.ended) s.clearChoice();
					}
					world = linesOf(w.battle.log.slice(from));
				} catch (e) {
					world = [`|crash|${e.stack}`];
				}
				if (real.join('\n') === world.join('\n')) {
					count.exact++;
					if (depth < turns) next.push({...w, depth: depth + 1, diff: null});
				} else {
					if (depth === 1) F.different++;
					const c = classOf(real, world);
					faith.add(depth === 1 ? c.name : `turn ${depth} on: ${c.name}`, () => ({...where, real: c.real, world: c.world, choices: open.choices.map(x => `${x.side} ${x.choice}`),
						state: w.diff}));
				}
			}
			open = null;
			carried = next;
		};

		while (!game.ended) {
			const waiting = game.waiting();
			if (!waiting.length) throw new Error(`game ${first + g}: nobody to move`);
			const turnStart = SIDES.every(s => (game.battle[s].activeRequest || {}).active) && waiting.length === 2 && !open;
			if (turnStart) {
				S.turns++;
				open = {turn: game.battle.turn, logFrom: game.battle.log.length, choices: [], worlds: carried};
				if (faithful && !illusion) {
					for (const side of SIDES) {
						const root = JSON.parse(JSON.stringify(makeRoot(game, side, narrow.narrowing(side))));
						const truth = truthHidden(game.battle, side);
						const at = {game: first + g, turn: open.turn, viewer: side};
						checkSupport(root, truth, at);
						for (const n of inThe(root.input)) covered[n] = (covered[n] || 0) + 1;
						const w = buildWorld(root, truth, game.battle.prng.getSeed());
						if (w.unsupported) {
							F.unsupported++;
							for (const n of w.unsupported) faith.add(`unsupported ${n}`, () => at);
							continue;
						}
						let diff = null;
						if (state) {
							diff = stateDiff(game.battle, w.battle);
							for (const d of diff) {
								states.add(d.path.replace(/\.\d+(?=\.|$)/g, '.#'), () => ({game: first + g, turn: open.turn, viewer: side, ...d}));
							}
							diff = diff.slice(0, 12);
						}
						open.worlds.push({side, battle: w.battle, diff});
					}
				}
			}
			for (const side of waiting) {
				const exclude = [];
				for (;;) {
					const {request, legal} = game.requestAndLegal(side);
					if (legal.kind === 'move') {
						if (legal.actions.length <= 1) S.oneOption++;
						else {
							S.decisions++;
							if (illusion) S.illusion.decisions++;
							else if (view) checkView(game, side, legal, narrow.narrowing(side), {game: first + g, turn: game.battle.turn, side, source: src});
						}
					}
					const {choice} = bots[side].decide({request, view: game.view(side), legal, exclude: exclude.slice(), factInput: () => game.factInput(side)});
					const turnNow = open;
					const r = game.choose(side, choice);
					if (turnNow) turnNow.choices.push({side, choice, outcome: r.ok ? 'accepted' : r.kind});
					if (r.ok) break;
					exclude.push(choice);
				}
				if (game.ended) break;
			}
			const b = game.battle;
			if (game.ended || (b.requestState === 'move' && game.waiting().length === 2)) closeTurn();
		}
		session.endGame(game);
	}

	/** The truth must be one of the draws: its counters among 60 samples', its HP among those the percentage allows. */
	function checkSupport(root, truth, at) {
		const opp = OPP[root.side];
		for (const p of truth.order) {
			const m = root.input.sides[opp].mons[p];
			if (!m.inPlay || m.fainted) continue;
			P.checked++;
			if (!hpValues(m.hpPercent, m.hpMark, truth.maxhp[p]).includes(truth.hp[p])) {
				P.outside++;
				support.add('hp', () => ({...at, mon: p, hp: truth.hp[p], max: truth.maxhp[p], shown: `${m.hpPercent}${m.hpMark}`}));
			}
		}
		const wanted = [];
		for (const s of SIDES) {
			for (const [k, c] of Object.entries(truth.counters[s])) {
				if (root.input.sides[s].mons[k].fainted) continue;
				for (const f of ['sleep', 'confusion', 'trap', 'rampage']) if (c[f] !== undefined) wanted.push([s, k, f, c[f]]);
			}
		}
		if (!wanted.length) return;
		const rng = sampleRngOf({game: at.game, turn: at.turn, side: at.viewer}, seed + 1);
		let drawn;
		try {
			drawn = Array.from({length: 60}, () => sampleHidden(root, rng).counters);
		} catch (e) {
			if (e instanceof HiddenError) return; // counted as unsupported by checkView
			throw e;
		}
		for (const [s, k, f, v] of wanted) {
			P.checked++;
			const values = new Set(drawn.map(c => (c[s][k] || {})[f]));
			if (values.has(v)) continue;
			P.outside++;
			support.add(f, () => ({...at, mon: `${s} ${k}`, truth: v, drawn: [...values], timers: root.timers.mons[s][k]}));
		}
	}

	function checkView(game, side, legal, narrowing, where) {
		let t = performance.now();
		const root = makeRoot(game, side, narrowing);
		const text = JSON.stringify(root);
		const parsed = JSON.parse(text);
		t = performance.now();
		readTimers(game._views[side], side, parsed.input);
		timersMs.push(performance.now() - t);
		let hidden, w;
		try {
			t = performance.now();
			hidden = sampleHidden(parsed, sampleRngOf(where, seed));
			sampleMs.push(performance.now() - t);
			t = performance.now();
			w = buildWorld(parsed, hidden, 12345);
			buildMs.push(performance.now() - t);
		} catch (e) {
			if (e instanceof HiddenError) w = {unsupported: [e.message]};
			else {
				S.crashes.push({...where, error: String(e.stack).slice(0, 600)});
				return;
			}
		}
		if (w.unsupported) {
			for (const n of w.unsupported) unsupported.add(n, () => where);
			return;
		}
		V.checked++;
		const d = differences(root.input, readState(w.battle, side));
		if (d.length) {
			V.different++;
			for (const n of new Set(d.map(x => x.path.replace(/\.\d+(?=\.|$)/g, '.#')))) {
				fields.add(n, () => ({...where, ...d.find(x => x.path.replace(/\.\d+(?=\.|$)/g, '.#') === n)}));
			}
		}
		L.checked++;
		const theirs = legalActions(JSON.parse(JSON.stringify(w.battle[side].activeRequest)));
		const real = legalActions(root.request);
		if (JSON.stringify(theirs) !== JSON.stringify(real)) {
			L.different++;
			if (L.examples.length < maxExamples) {
				L.examples.push({...where, real: real.actions.length, world: theirs.actions.length, request: root.request.active,
					worldRequest: w.battle[side].activeRequest.active});
			}
		}
		if (!forward) return;
		W.worlds++;
		try {
			const r = playOn(w.battle, forward, sampleRngOf(where, seed + 2));
			W.turns += r.turns;
			W.refused += r.refused;
		} catch (e) {
			if (W.crashes.length < 20) W.crashes.push({...where, error: String(e.stack).slice(0, 600)});
		}
	}

	const total = Object.values(unsupported.by).reduce((a, b) => a + b, 0);
	const looked = S.decisions - S.illusion.decisions;
	const stats = xs => {
		const v = xs.slice().sort((a, b) => a - b);
		const at = q => (v.length ? Number(v[Math.min(v.length - 1, Math.floor(q * v.length))].toFixed(3)) : null);
		return {n: v.length, mean: v.length ? Number((v.reduce((a, b) => a + b, 0) / v.length).toFixed(3)) : null, p50: at(0.5), p95: at(0.95)};
	};
	return {...S, seed, first, seconds: Math.round((performance.now() - t0) / 1000),
		unsupported: {total, share: looked ? total / looked : 0,
			shareWithIllusion: S.decisions ? (total + S.illusion.decisions) / S.decisions : 0, byName: unsupported.sorted(), examples: unsupported.examples},
		view: {...V, fields: fields.sorted(), examples: fields.examples}, legal: L, ...(forward ? {forward: W} : {}),
		support: {...P, byName: support.sorted(), examples: support.examples},
		covered: Object.fromEntries(Object.entries(covered).sort((a, b) => b[1] - a[1])),
		shown,
		faithful: {...F, share: F.checked ? F.exact / F.checked : null, byClass: faith.sorted(), examples: faith.examples},
		...(state ? {state: {byPath: states.sorted(), examples: states.examples}} : {}),
		buildMs: stats(buildMs), sampleMs: stats(sampleMs), timersMs: stats(timersMs)};
}

/** Plays a world for up to `turns` turns, both sides choosing legal options at random. */
function playOn(battle, turns, rng) {
	const from = battle.turn;
	let refused = 0;
	while (!battle.ended && battle.turn < from + turns) {
		const waiting = SIDES.filter(s => battle[s].requestState && !battle[s].isChoiceDone());
		if (!waiting.length) throw new Error('nobody to move');
		for (const s of waiting) {
			const exclude = [];
			for (;;) {
				const legal = legalActions(JSON.parse(JSON.stringify(battle[s].activeRequest)), {exclude});
				if (!legal.actions.length) throw new Error(`no option accepted: ${exclude.join(' / ')}`);
				const {choice} = rng.pick(legal.actions);
				if (battle.choose(s, choice)) break;
				battle[s].clearChoice();
				exclude.push(choice);
				refused++;
			}
			if (battle.ended) break;
		}
	}
	return {turns: battle.turn - from, refused};
}

/** A stream of its own per decision, so one decision can be repeated alone. */
function sampleRngOf(where, seed) {
	return new Rng((seed * 7919 + where.game * 104729 + where.turn * 1299709 + (where.side === 'p1' ? 0 : 15485863)) >>> 0);
}

/** Adds up the summaries of runs over different games. */
function merge(parts) {
	const out = JSON.parse(JSON.stringify(parts[0]));
	const add = (a, b) => {
		for (const k of Object.keys(b)) {
			if (typeof b[k] === 'number') a[k] = (a[k] || 0) + b[k];
			else if (Array.isArray(b[k])) a[k] = (a[k] || []).concat(b[k]).slice(0, 6);
			else if (b[k] && typeof b[k] === 'object') a[k] = add(a[k] || {}, b[k]);
		}
		return a;
	};
	const cost = {};
	for (const m of ['buildMs', 'sampleMs', 'timersMs']) {
		const n = parts.reduce((a, p) => a + p[m].n, 0);
		cost[m] = {n, mean: parts.reduce((a, p) => a + p[m].n * p[m].mean, 0) / (n || 1), p50: parts.map(p => p[m].p50), p95: parts.map(p => p[m].p95)};
	}
	for (const p of parts.slice(1)) add(out, p);
	const looked = out.decisions - out.illusion.decisions;
	out.unsupported.share = out.unsupported.total / looked;
	out.unsupported.shareWithIllusion = (out.unsupported.total + out.illusion.decisions) / out.decisions;
	out.faithful.share = out.faithful.exact / out.faithful.checked;
	return Object.assign(out, cost, {seed: parts[0].seed, first: parts[0].first, seconds: Math.max(...parts.map(p => p.seconds))});
}

module.exports = {run, holding, merge, makeRoot, truthHidden, playOn, differences, stateDiff, makeBot, SOURCES};
