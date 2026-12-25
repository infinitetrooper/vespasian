'use strict';
// TEST ONLY. The speed re-check's oldnew-games: the OLD tree (its code and its add-on) and this one play the same games side
// by side in one process (same teams, same seeds, same choices), and everything the per-decision fact path produces must be
// the same:
//   after EVERY action Showdown runs (battle.runAction, wrapped outside the narrowing's own hook): each player's remaining
//     buckets, the narrowing's counters, new events, errors and last error, the calls made to the calculator's narrowHit (by
//     digest), the pending order pairs, the state reader's input for both players and its packed form;
//   at EVERY decision: the legal list, the facts text and its counts;
//   at the end of every game: the session's counters (all but the clocks and the calculator's own count of computations).
// It stops at the first difference.
//
//   node engine/src/harness/speed_games.js --old <tree> --games N --seed S [--source gen|phase3|illusion|stress|norow]
//        [--names keep|strip|nick] [--bots random|prefer] [--plant kept|skip|evals|state|pack|facts|error|speeds]
//     --source  gen: the Phase 4 generator (the whole legal set); phase3: Teams3; illusion: every game holds an Illusion user
//               that is brought; stress: one move of each Pokemon replaced from STRESS_MOVES (outside the legal set on purpose);
//               norow: two Pokemon per team without a usage row
//     --names   the sheet names as generated, empty, or a nickname each
//     --bots    prefer: picks an option with a STRESS move half of the time
//     --plant   the control: this tree's answers are changed in one small way, so the run must find a difference
// Prints one JSON line {passed, where, diff, totals, ...}; exit 0 also when it did not pass: the caller judges.
const path = require('node:path');
const NEW = path.resolve(__dirname, '..', '..', '..');
const {parseArgs} = require('./cli');
const ARGS = parseArgs(process.argv.slice(2));
const arg = (name, dflt) => (ARGS[name] === undefined ? dflt : ARGS[name]);
if (typeof ARGS.old !== 'string' || !Number.isInteger(ARGS.seed) || !Number.isInteger(ARGS.games)) throw new Error('speed_games: --old, --games and --seed are needed');
const OLD = path.resolve(ARGS.old), GAMES = ARGS.games, SEED = ARGS.seed;
const SOURCE = arg('source', 'gen'), NAMES = arg('names', 'keep'), BOTS = arg('bots', 'random');
for (const [x, known] of [[SOURCE, ['gen', 'phase3', 'illusion', 'stress', 'norow']], [NAMES, ['keep', 'strip', 'nick']], [BOTS, ['random', 'prefer']]]) {
	if (!known.includes(x)) throw new Error(`speed_games: unknown setting ${x}`);
}

const STRESS_MOVES = ['Encore', 'Substitute', 'Dragon Tail', 'Circle Throw', 'Roar', 'Whirlwind', 'After You', 'Quash', 'Instruct',
	'Trick Room', 'Tailwind', 'Fake Out', 'Ally Switch', 'U-turn', 'Icy Wind', 'Rock Slide', 'Follow Me', 'Sleep Talk', 'Spore',
	'Pain Split', 'Counter', 'Metronome', 'Transform', 'Power Trick', 'Speed Swap', 'Skill Swap', 'Bullet Seed', 'Sucker Punch',
	'Thunder Wave', 'Haze', 'Baton Pass', 'Round', 'Fire Pledge', 'Water Pledge', 'Electro Ball', 'Gyro Ball', 'Dragon Darts',
	'Knock Off', 'Super Fang', 'Seismic Toss', 'Endeavor', 'Final Gambit', 'Curse', 'Belly Drum', 'Protect', 'Wide Guard',
	'Rage Powder', 'Perish Song', 'Shed Tail', 'Parting Shot', 'Teleport', 'Beat Up', 'Triple Axel', 'Population Bomb'];

function tree(root) {
	const R = p => require(path.join(root, p));
	const t = {root, R};
	t.state = R('engine/src/calc/state');
	t.pack = R('engine/src/calc/pack');
	t.odds = R('engine/src/calc/odds');
	t.Game = R('engine/src/game').Game;
	t.FactSession = R('engine/src/calc/session').FactSession;
	t.calc = R('engine/src/calc/binding').load({mode: 'verify'});
	return t;
}
const A = tree(OLD), B = tree(NEW);
if (A.Game === B.Game) throw new Error('speed_games: --old and --new are the same tree');
const {Teams, Dex} = require(require.resolve('pokemon-showdown', {paths: [OLD]}));
const {Rng} = A.R('engine/src/rng');
const DEX = Dex.mod('champions');
const toID = s => String(s || '').toLowerCase().replace(/[^a-z0-9]+/g, '');
const stress = STRESS_MOVES.filter(m => DEX.moves.get(m).exists);
const stressIds = new Set(stress.map(toID));

/** The digests of the calls the calculator's narrowHit answered, in order. */
function record(t) {
	const nh = t.calc.narrowHitPacked.bind(t.calc);
	t.calls = [];
	t.calc.narrowHitPacked = (packed, req, row, remaining, observation) => {
		const h = require('node:crypto').createHash('sha1').update(JSON.stringify([Array.from(packed.ints), packed.strings,
			Array.from(req), row, remaining, Array.from(observation.length === undefined ? [JSON.stringify(observation)] : observation)])).digest('hex');
		const r = nh(packed, req, row, remaining, observation);
		t.calls.push(h);
		return r;
	};
}
record(A); record(B);

// ---- self-test: --plant <kind> changes the NEW tree's answers in one small way; the run must then FAIL ----------
const PLANT = arg('plant', null);
let plantCount = 0;
const every = n => (++plantCount % n === 0);
function plant(t, kind) {
	const {calc, pack, state} = t;
	const {Narrowing} = t.R('engine/src/calc/narrow');
	if (kind === 'kept') { // one bucket more ruled out, now and then
		const apply = Narrowing.prototype._apply;
		Narrowing.prototype._apply = function (k, kept, info) {
			if (every(40)) { const i = kept.indexOf(true); const j = kept.lastIndexOf(true); if (i >= 0 && i !== j) { kept = kept.slice(); kept[j] = false; } }
			return apply.call(this, k, kept, info);
		};
	} else if (kind === 'speeds') { // the count of Speeds asked in an order event
		const apply = Narrowing.prototype._apply;
		Narrowing.prototype._apply = function (k, kept, info) {
			if (info.type === 'order' && every(25)) info = {...info, speeds: info.speeds + 1};
			return apply.call(this, k, kept, info);
		};
	} else if (kind === 'evals') { // the evaluations counter
		const nh = calc.narrowHitPacked.bind(calc);
		calc.narrowHitPacked = (...a) => { const r = nh(...a); if (r.evaluations && every(30)) r.evaluations++; return r; };
	} else if (kind === 'state') { // one field of the state reader's input
		const rs = state.readState;
		const twist = (b, side, o) => { const input = rs(b, side, o); if (every(500)) input.sides.p1.mons[0].activeTurns++; return input; };
		state.readState = twist;
		t.Game.prototype.factInput = function (side, opts = {}) { return twist(this.battle, side, opts); };
	} else if (kind === 'pack') { // one int of the packed form
		const ps = pack.packState;
		pack.packState = input => { const p = ps(input); if (every(300)) p.ints[p.ints.length - 1] ^= 1; return p; };
	} else if (kind === 'facts') { // the facts text
		const fp = calc.factsPacked.bind(calc);
		calc.factsPacked = (...a) => { const r = fp(...a); if (every(50)) r.text = r.text.replace(/\d/, d => String((Number(d) + 1) % 10)); return r; };
	} else if (kind === 'error') { // an observation that fails only in the new tree
		const nh = calc.narrowHitPacked.bind(calc);
		calc.narrowHitPacked = (...a) => { if (every(60)) throw new Error('planted'); return nh(...a); };
	} else if (kind === 'skip') { // an order observation silently not made
		const oo = Narrowing.prototype.observeOrder;
		Narrowing.prototype.observeOrder = function (x) { if (every(30)) return {skipped: 'planted'}; return oo.call(this, x); };
	} else throw new Error(`speed_games: unknown plant ${kind}`);
}
if (PLANT) plant(B, PLANT);

// ---- teams -----------------------------------------------------------------------------------------------------
function teamSource() {
	const rng = new Rng(SEED >>> 0);
	if (SOURCE === 'phase3' || SOURCE === 'illusion') {
		const {Teams3} = A.R('engine/src/calc/teams3');
		const normal = new Teams3({seed: rng.u32()});
		if (SOURCE === 'phase3') return {pair: () => ({p1: normal.next(), p2: normal.next()})};
		const {IllusionPairs} = A.R('engine/src/harness/illusion_teams');
		const ill = new IllusionPairs({seed: SEED, normal});
		return {pair: gi => ill.pair(gi)};
	}
	const {TeamGenerator} = A.R('engine/src/teamgen');
	const gen = new TeamGenerator({seed: rng.u32()});
	const next = () => JSON.parse(JSON.stringify(gen.next().team));
	if (SOURCE === 'gen') return {pair: () => ({p1: next(), p2: next()})};
	if (SOURCE === 'norow') { // two Pokemon of each team replaced by species without a usage row (as the tests' fillers)
		const frng = new Rng((SEED ^ 0x2545f491) >>> 0);
		const fillers = [['Pikachu', ['Thunderbolt', 'Fake Out', 'Protect', 'Volt Tackle']], ['Raichu', ['Thunderbolt', 'Brick Break', 'Protect', 'Nuzzle']],
			['Eevee', ['Quick Attack', 'Bite', 'Protect', 'Double-Edge']], ['Ditto', ['Transform']]];
		// with an Illusion user in front and the fillers last: a disguise as a Pokemon without a row reaches the
		// narrowing's own no-row answers (the in-game hook leaves out a hidden Pokemon whose true entry has no row)
		const fill = team => {
			for (const i of [team.length - 1, team.length - 2]) {
				const [species, moves] = fillers[frng.int(fillers.length)];
				team[i] = {...team[i], name: '', species, item: '', ability: species === 'Ditto' ? 'Limber' : 'Run Away', moves: moves.slice()};
			}
			team[0] = {...team[0], name: '', species: 'Zoroark-Hisui', item: '', ability: 'Illusion', moves: ['Shadow Ball', 'Protect', 'Nasty Plot', 'Bitter Malice']};
			return team;
		};
		return {pair: gi => ({p1: fill(next()), p2: fill(next()), forcedSide: gi % 2 ? 'p2' : 'p1'})};
	}
	const srng = new Rng((SEED ^ 0x51ed270b) >>> 0);
	const twist = team => {
		for (const set of team) {
			const m = stress[srng.int(stress.length)];
			if (!set.moves.map(toID).includes(toID(m))) set.moves[srng.int(set.moves.length)] = m;
		}
		return team;
	};
	return {pair: () => ({p1: twist(next()), p2: twist(next())})};
}
function named(team, side) {
	if (NAMES === 'keep') return team;
	return team.map((set, i) => ({...set, name: NAMES === 'strip' ? '' : `Nick ${side}${i}`}));
}

// ---- one side of the comparison --------------------------------------------------------------------------------
const norm = (s, root) => (s === null || s === undefined ? s : String(s).split('\n')[0].split(root).join('<root>'));
function start(t, gameId, seed, teams, session) {
	const g = new t.Game({gameId, seed, teams});
	const n = session.startGame(g);
	const trace = [];
	const seenEvents = {p1: 0, p2: 0};
	const battle = g.battle;
	const inner = battle.runAction;
	const digest = what => {
		const d = {what, turn: battle.turn, snap: {}, stats: {}, events: {}, errors: n.errors, lastError: norm(n.lastError, t.root)};
		for (const v of ['p1', 'p2']) {
			const nv = n.narrow[v];
			d.snap[v] = nv.snapshot();
			d.stats[v] = {...nv.stats};
			d.events[v] = nv.events.slice(seenEvents[v]);
			seenEvents[v] = nv.events.length;
		}
		d.calls = t.calls.splice(0);
		d.pending = n.pendingOrder.map(o => ({v: o.v, yMove: o.yMove, hiddenFirst: o.hiddenFirst, hiddenIndex: o.hiddenIndex,
			hSlot: o.hSlot, mSlot: o.mSlot, ySlot: o.ySlot, moves: o.moves, seen: o.seen, firstShown: o.firstShown, encored: o.encored}));
		d.inputs = {};
		d.packed = {};
		for (const v of ['p1', 'p2']) {
			let input;
			try {
				input = t.state.readState(battle, v);
			} catch (e) {
				d.inputs[v] = `threw: ${norm(e.message, t.root)}`;
				continue;
			}
			d.inputs[v] = input;
			try {
				const ts = t.state.readState(battle, v, {trueSpreads: true});
				(d.trueInputs || (d.trueInputs = {}))[v] = require('node:crypto').createHash('sha1').update(JSON.stringify(ts)).digest('hex');
			} catch (e) {
				(d.trueInputs || (d.trueInputs = {}))[v] = `threw: ${norm(e.message, t.root)}`;
			}
			try {
				const p = t.pack.packState(input);
				d.packed[v] = {ints: Array.from(p.ints), strings: p.strings, statsAt: p.statsAt};
			} catch (e) {
				d.packed[v] = `threw: ${norm(e.message, t.root)}`;
			}
		}
		return JSON.stringify(d);
	};
	battle.runAction = function (action) {
		const r = inner.call(this, action);
		trace.push(digest(`${action.choice}${action.pokemon ? ` ${action.pokemon.side.id}${action.pokemon.position}` : ''}${action.move ? ` ${action.move.id}` : ''}`));
		return r;
	};
	return {t, g, n, trace, session};
}

function firstDiff(a, b, at = '') {
	if (a === b) return null;
	if (typeof a !== typeof b || a === null || b === null || typeof a !== 'object') return {at, old: a, new: b};
	if (Array.isArray(a) !== Array.isArray(b)) return {at, old: a, new: b};
	const keys = new Set([...Object.keys(a), ...Object.keys(b)]);
	for (const k of keys) {
		const d = firstDiff(a[k], b[k], `${at}.${k}`);
		if (d) return d;
	}
	return null;
}

const tot = {games: 0, actions: 0, decisions: 0, factDecisions: 0, observations: 0, ruledOut: 0, resets: 0, evaluations: 0,
	notComputedObservations: 0, noRow: 0, narrowingErrors: 0, hitEvents: 0, orderEvents: 0, skippedEvents: 0,
	lines: {drag: 0, substitute: 0, encore: 0, replace: 0, illusionGames: 0, orderMoves: 0, cant: 0, namedGames: 0}};
const builds = {newBuild: B.calc.buildHash(), oldBuild: A.calc.buildHash()};
function done(more) {
	process.stdout.write(JSON.stringify({passed: false, where: null, diff: null, ...more, ...builds, source: SOURCE, names: NAMES, bots: BOTS,
		plant: PLANT, seed: SEED, games: GAMES, platform: `${process.platform}-${process.arch}`, totals: tot,
		seconds: Math.round((Date.now() - t0) / 1000)}) + '\n', () => process.exit(0));
}
class Difference extends Error {}
function fail(where, diff) {
	const text = JSON.stringify(diff === undefined ? null : diff) || 'null';
	const e = new Difference('a difference');
	e.found = {where, diff: text.length > 4000 ? text.slice(0, 4000) : JSON.parse(text)};
	throw e;
}

const src = teamSource();
const rng = new Rng((SEED ^ 0x9e3779b9) >>> 0);
const sA = new A.FactSession({calc: A.calc, costCounters: true}), sB = new B.FactSession({calc: B.calc, costCounters: true});
const t0 = Date.now();
function play() {
	for (let gi = 0; gi < GAMES; gi++) {
		const pair = src.pair(gi);
		const teams = {p1: Teams.pack(named(pair.p1, 'a')), p2: Teams.pack(named(pair.p2, 'b'))};
		const forcedPos = pair.forcedSide ? pair[pair.forcedSide].findIndex(s => toID(s.ability) === 'illusion') + 1 : 0;
		const seed = rng.u32();
		const a = start(A, `speed_games${SEED}-${gi}`, seed, teams, sA), b = start(B, `speed_games${SEED}-${gi}`, seed, teams, sB);
		const where = x => ({game: gi, seed, source: SOURCE, names: NAMES, turn: a.g.battle.turn, ...x});
		let compared = 0;
		const sync = () => {
			if (a.trace.length !== b.trace.length) fail(where({what: 'number of actions'}), {old: a.trace.length, new: b.trace.length});
			for (; compared < a.trace.length; compared++) {
				tot.actions++;
				if (a.trace[compared] !== b.trace[compared]) {
					const x = JSON.parse(a.trace[compared]), y = JSON.parse(b.trace[compared]);
					fail(where({what: `after action ${compared}: ${x.what}`}), firstDiff(x, y));
				}
			}
		};
		while (!a.g.ended) {
			if (b.g.ended) fail(where({what: 'ended'}), {old: false, new: true});
			const wa = a.g.waiting(), wb = b.g.waiting();
			if (JSON.stringify(wa) !== JSON.stringify(wb)) fail(where({what: 'waiting'}), {old: wa, new: wb});
			const side = wa[0];
			const la = a.g.requestAndLegal(side), lb = b.g.requestAndLegal(side);
			if (JSON.stringify(la) !== JSON.stringify(lb)) fail(where({what: 'request and legal', side}), firstDiff(la, lb));
			let actions = la.legal.actions;
			tot.decisions++;
			if (actions.length > 1) {
				tot.factDecisions++;
				let fa, fb;
				try { fa = a.session.decide(a.g, side); } catch (e) { fa = {threw: norm(e.message, A.root)}; }
				try { fb = b.session.decide(b.g, side); } catch (e) { fb = {threw: norm(e.message, B.root)}; }
				if (JSON.stringify(fa) !== JSON.stringify(fb)) {
					let d = firstDiff(fa, fb);
					if (d && d.at === '.text') { try { d = {text: firstDiff(JSON.parse(fa.text), JSON.parse(fb.text))}; } catch (e) { /* keep */ } }
					fail(where({what: 'facts at a decision', side}), d);
				}
			}
			if (forcedPos && la.legal.kind === 'preview' && side === pair.forcedSide) {
				const keep = actions.filter(x => x.bring && x.bring.includes(forcedPos));
				if (keep.length) actions = keep;
			}
			let pick = actions[rng.int(actions.length)];
			if (BOTS === 'prefer' && rng.int(2) === 0) {
				const liked = actions.filter(x => stress.some(m => x.choice.includes(` ${toID(m)}`)) ||
					(la.request.active || []).some((act, i) => (act.moves || []).some((mv, j) => stressIds.has(mv.id) &&
						new RegExp(`(^|, )${i === 0 ? '' : '[^,]*, '}move ${j + 1}( |,|$)`).test(x.choice))));
				if (liked.length) pick = liked[rng.int(liked.length)];
			}
			const ra = a.g.choose(side, pick.choice), rb = b.g.choose(side, pick.choice);
			if (JSON.stringify(ra) !== JSON.stringify(rb)) fail(where({what: 'choose', side}), {old: ra, new: rb});
			sync();
		}
		if (!b.g.ended) fail(where({what: 'ended'}), {old: true, new: false});
		const strip = c => { const o = {...c}; delete o.ns; o.lastNarrowingError = norm(o.lastNarrowingError, ''); return o; };
		const na = a.n.stats, nb = b.n.stats;
		for (const v of ['p1', 'p2']) {
			for (const k of ['observations', 'ruledOut', 'resets', 'evaluations', 'notComputedObservations', 'noRow']) tot[k] += na[v][k];
			for (const e of a.n.narrow[v].events) {
				if (e.skipped) tot.skippedEvents++;
				else if (e.type === 'hit') tot.hitEvents++;
				else tot.orderEvents++;
			}
		}
		tot.narrowingErrors += na.errors;
		if (na.errors !== nb.errors) fail(where({what: 'errors at the end'}), {old: na.errors, new: nb.errors});
		const log = a.g.battle.log;
		const has = rx => log.some(l => rx.test(l));
		tot.lines.drag += log.filter(l => l.startsWith('|drag|')).length;
		tot.lines.substitute += log.filter(l => /\|-start\|[^|]*\|Substitute/.test(l)).length;
		tot.lines.encore += log.filter(l => /\|-start\|[^|]*\|(move: )?Encore/.test(l)).length;
		tot.lines.replace += log.filter(l => l.startsWith('|replace|')).length;
		tot.lines.cant += log.filter(l => l.startsWith('|cant|')).length;
		tot.lines.orderMoves += log.filter(l => /^\|move\|[^|]*\|(After You|Quash|Instruct|Round|Fire Pledge|Water Pledge|Grass Pledge)\|/.test(l)).length;
		if ([...pair.p1, ...pair.p2].some(s => toID(s.ability) === 'illusion')) tot.lines.illusionGames++;
		if (has(/^\|poke\|/) && NAMES === 'nick') tot.lines.namedGames++;
		a.session.endGame(a.g);
		b.session.endGame(b.g);
		const ca = strip(a.session.counters), cb = strip(b.session.counters);
		delete ca.computations; delete cb.computations; // the calculator's own count of damage computations: fewer is the point of the speed work
		if (JSON.stringify(ca) !== JSON.stringify(cb)) fail(where({what: 'session counters'}), firstDiff(ca, cb));
		tot.games++;
	}
}
try {
	play();
	done({passed: true});
} catch (e) {
	if (!(e instanceof Difference)) throw e;
	done(e.found);
}
