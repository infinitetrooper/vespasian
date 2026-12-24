'use strict';
// Positions for the Phase 4 encoder tests and checks (4.7b, 4.8, 4.9, 4.10, 4.12, 4.13, 4.14, 4.15, 4.25b). Each
// position is what one player is shown at one decision: {obs4 (engine/src/obs4), opts (options4: the structured
// legal list with each choice string), facts inside obs4 (the worker's fact path for that player: FactSession,
// uncached, with in-game narrowing)}. Test machinery: it drives games through engine/src/game.js like the worker does
// and is never part of the decision path.
//
//   node engine/tools/positions4.js scenario <file>
//       plays a scripted scenario (tests/phase4/positions/**.json; format in tests/phase4/scripted.py) and prints one
//       JSON object {obs4, opts, meta}
//   node engine/tools/positions4.js sample --games N --seed S [--rules open|closed] [--facts verify]
//       one JSON line {obs4, opts, meta} per decision of both seats of N random-bot games. --facts verify loads a
//       calculator build that is not approved yet (benchmarks only; without it the approved build or nothing)
//   node engine/tools/positions4.js mirror --positions N --seed S
//       one JSON line {p1: {obs4, opts}, p2: {obs4, opts}, meta} per compared position: game A (teams X, Y) and game B
//       (teams Y, X) on the same seed with every choice mirrored; p1 = A's player 1, p2 = B's player 2 (and the other
//       way round). Positions are compared only while the two games' logs are mirror images (decisions.md, "Phase 4
//       mirrored positions (4.10)"); a game whose logs stop mirroring is cut there.
//   node engine/tools/positions4.js pairs --kind K --pairs N --seed S [--rules open|closed] [--at preview|turn1|after5]
//       one JSON line {a: {obs4, opts}, b: {obs4, opts}, meta: {kind, turn, rules, differs, game}} per pair: game A
//       (teams X, Y) and game B (X, Y') on the same seed with the same choices, where Y' differs from Y in one detail
//       of one opponent entry; positions are player 1's decisions:
//         item | move | ability  (closed sheets by default) the detail is unrevealed at the position and player 1's
//                                view is identical in both games apart from the opponent's open-sheet line
//         spread                 the entry's spread (Stat Points and/or nature) differs and player 1's view is
//                                identical; --at preview (team preview), turn1 (first decision of turn 1), after5
//                                (turn 6 or later); without --at, any turn
//         spread-observed        the spread differs and the two views differ, but only in shown HP values and the
//                                order of lines within a turn (4.15b); open sheets
//         unobserved             (4.25b) identical views while the games differ in something the player was never
//                                shown: the opponent's spread, or the battle's random seed; turn 1 or later
// Seeds: every random choice comes from the --seed stream (team seeds, bot seeds, battle seeds, the detail changed).
// Teams: engine/src/teamgen's TeamGenerator when it exists (the Phase 4 generator), else Phase 1's TeamSource.

const fs = require('node:fs');
const path = require('node:path');
const {Teams, Dex} = require('pokemon-showdown');
const {Game} = require('../src/game');
const {TeamSource, validateTeam} = require('../src/teams');
const {RandomBot} = require('../src/bots/random');
const {decide} = require('../src/decide');
const {Rng} = require('../src/rng');
const {Observer4, options4} = require('../src/obs4');
const {parseArgs} = require('../src/harness/cli');

const ROOT = path.resolve(__dirname, '..', '..');
const DEX = Dex.mod('champions');
const toID = s => String(s || '').toLowerCase().replace(/[^a-z0-9]+/g, '');
const OTHER = {p1: 'p2', p2: 'p1'};

// ------------------------------------------------------------------------------------------------ shared
let session = null;
let factsMode = null;
function facts() {
	if (!session) {
		const binding = require('../src/calc/binding');
		const {FactSession} = require('../src/calc/session');
		const mode = factsMode || (fs.existsSync(path.join(ROOT, 'calc/manifest.json')) ? 'production' : 'verify');
		session = new FactSession({calc: binding.load({mode}), costCounters: false});
	}
	return session;
}

function teamSource(seed) {
	let TeamGenerator = null;
	try {
		({TeamGenerator} = require('../src/teamgen'));
	} catch (e) {
		if (e.code !== 'MODULE_NOT_FOUND') throw e;
	}
	const asSets = t => (typeof t === 'string' ? Teams.unpack(t) : t);
	if (TeamGenerator) {
		const g = new TeamGenerator({seed});
		return {name: 'teamgen', next: () => {
			const t = g.next();
			return asSets(t && t.team ? t.team : t);
		}};
	}
	const src = new TeamSource({seed});
	return {name: 'phase1', next: () => asSets(src.next())};
}

const clone = x => JSON.parse(JSON.stringify(x));

/** A game with an Observer4 per watched side; positions are read through position(side). */
class Play {
	constructor({gameId, seed, teams, rules = 'open', watch = ['p1', 'p2']}) {
		this.g = new Game({gameId, seed, teams});
		facts().startGame(this.g);
		this.ob = {};
		this.from = {p1: 0, p2: 0};
		for (const s of watch) this.ob[s] = new Observer4(s, {rules});
	}

	sync(side) {
		const lines = this.g.viewLines(side, this.from[side]);
		this.from[side] += lines.length;
		this.ob[side].update(lines);
	}

	position(side) {
		this.sync(side);
		const {request, legal} = this.g.requestAndLegal(side);
		const f = JSON.parse(facts().decide(this.g, side).text);
		return {obs4: this.ob[side].observe(request, {facts: f}), opts: options4(legal), request, legal};
	}

	view(side) {
		return this.g.viewLines(side, 0);
	}

	end() {
		if (session) session.endGame(this.g);
	}
}

function out(obj) {
	process.stdout.write(`${JSON.stringify(obj)}\n`);
}

// ------------------------------------------------------------------------------------------------ scenario
function importTeam(text, what) {
	const sets = Teams.import(String(text));
	if (!sets || !sets.length) throw new Error(`${what}: the team text does not import`);
	const v = validateTeam(sets);
	if (!v.ok) throw new Error(`${what}: the validator rejects the team: ${v.problems.join('; ')}`);
	return v.team;
}

/** Plays a scripted scenario and returns {obs4, opts, meta} (also used by engine/tools/encoder_rs.js). */
function scenarioPosition(file) {
	const sc = JSON.parse(fs.readFileSync(file, 'utf8'));
	const name = sc.name || path.basename(file);
	const teams = {p1: importTeam(sc.teams.p1, `${name} p1`), p2: importTeam(sc.teams.p2, `${name} p2`)};
	const view = sc.view || 'p1';
	const p = new Play({gameId: name, seed: sc.seed, teams, rules: sc.rules || 'open', watch: [view]});
	for (const [side, choice] of sc.choices || []) {
		if (!p.g.waiting().includes(side)) {
			throw new Error(`${name}: ${side} is not asked for a choice when '${choice}' comes (waiting: ` +
				`${p.g.waiting().join(',') || 'nobody'}; log tail: ${p.view(view).slice(-8).join(' / ')})`);
		}
		const r = p.g.choose(side, choice);
		if (!r.ok) throw new Error(`${name}: ${side} '${choice}' refused: ${r.message}`);
	}
	if (!p.g.waiting().includes(view)) {
		throw new Error(`${name}: ${view} has no decision after the script (log tail: ${p.view(view).slice(-10).join(' / ')})`);
	}
	const pos = p.position(view);
	const at = sc.at === 'preview' ? 'preview' : `turn ${sc.at && sc.at.turn}`;
	if (sc.at === 'preview' ? !pos.obs4.preview : pos.obs4.preview || pos.obs4.turn !== sc.at.turn) {
		throw new Error(`${name}: the position is at ${pos.obs4.preview ? 'preview' : `turn ${pos.obs4.turn}`}, not ${at}`);
	}
	const row = {obs4: pos.obs4, opts: pos.opts, meta: {name, turn: pos.obs4.turn, preview: pos.obs4.preview, view: p.view(view)}};
	p.end();
	return row;
}

function scenario(file) {
	out(scenarioPosition(file));
}

// ------------------------------------------------------------------------------------------------ sample
function sample({games, seed, rules = 'open'}) {
	const rng = new Rng(seed);
	const src = teamSource(rng.u32());
	for (let k = 0; k < games; k++) {
		const p = new Play({gameId: `s${k}`, seed: rng.u32(), teams: {p1: src.next(), p2: src.next()}, rules});
		const bots = {p1: new RandomBot({seed: rng.u32()}), p2: new RandomBot({seed: rng.u32()})};
		let n = 0;
		while (!p.g.ended && n < 5000) {
			for (const side of p.g.waiting()) {
				const pos = p.position(side);
				out({obs4: pos.obs4, opts: pos.opts, meta: {game: k, side, turn: pos.obs4.turn, n: n++, teams: src.name}});
				decide(p.g, side, bots[side]);
			}
		}
		p.end();
	}
}

// ------------------------------------------------------------------------------------------------ mirror
function mirrorLine(l) {
	return l.replace(/\bp([12])/g, (m, d) => `p${d === '1' ? '2' : '1'}`).replace(/\bP([12])\b/g, (m, d) => `P${d === '1' ? '2' : '1'}`);
}

// Lines Showdown always writes player 1 first (the header, the team sheets, the two sides' first switch-ins): their
// order says nothing about the game, so each run of them is compared as a set.
const SIDE_ORDERED = new Set(['player', 'poke', 'teamsize', 'showteam']);

function canon(lines) {
	const out = [];
	let run = [];
	let started = false, opening = false;
	const flush = () => {
		if (run.length) out.push(...run.sort());
		run = [];
	};
	for (const l of lines) {
		const cmd = l.split('|')[1];
		if (cmd === 'start') {
			flush();
			out.push(l);
			started = true;
			opening = true;
			continue;
		}
		if (SIDE_ORDERED.has(cmd) || (opening && cmd === 'switch')) {
			run.push(l);
			continue;
		}
		if (started) opening = false;
		flush();
		out.push(l);
	}
	flush();
	return out;
}

function mirrored(a, b) {
	if (a.length !== b.length) return false;
	const x = canon(a.map(mirrorLine)), y = canon(b);
	for (let i = 0; i < x.length; i++) if (x[i] !== y[i]) return false;
	return true;
}

/** Each set's gender fixed (the species' own, else drawn from rng), so both games show the same genders. */
function fixGenders(team, rng) {
	for (const set of team) {
		if (set.gender) continue;
		const sp = DEX.species.get(set.species);
		set.gender = sp.gender || (rng.int(2) ? 'M' : 'F');
	}
	return team;
}

function mirror({positions, seed}) {
	const rng = new Rng(seed);
	const src = teamSource(rng.u32());
	let done = 0, k = 0;
	while (done < positions) {
		if (k > positions * 50 + 100) throw new Error(`mirror: only ${done} positions in ${k} games`);
		const X = fixGenders(src.next(), rng), Y = fixGenders(src.next(), rng);
		const s = rng.u32();
		const A = new Play({gameId: `mA${k}`, seed: s, teams: {p1: X, p2: Y}});
		const B = new Play({gameId: `mB${k}`, seed: s, teams: {p1: clone(Y), p2: clone(X)}});
		const bots = {p1: new RandomBot({seed: rng.u32()}), p2: new RandomBot({seed: rng.u32()})};
		let cut = false;
		while (!A.g.ended && !B.g.ended && !cut && done < positions) {
			const wa = A.g.waiting();
			const wb = B.g.waiting();
			if (wa.length !== wb.length || wa.some(x => !wb.includes(OTHER[x]))) break;
			for (const side of wa) {
				if (!mirrored(A.view(side), B.view(OTHER[side]))) { cut = true; break; }
				const pa = A.position(side), pb = B.position(OTHER[side]);
				if (JSON.stringify(pa.legal) !== JSON.stringify(pb.legal)) { cut = true; break; }
				const pair = side === 'p1' ? {p1: pa, p2: pb} : {p1: pb, p2: pa};
				out({p1: {obs4: pair.p1.obs4, opts: pair.p1.opts}, p2: {obs4: pair.p2.obs4, opts: pair.p2.opts},
					meta: {game: k, from: side === 'p1' ? 'A' : 'B', turn: pa.obs4.turn}});
				done++;
				if (done >= positions) break;
				const d = decide(A.g, side, bots[side]);
				const r = B.g.choose(OTHER[side], d.choice);
				if (!r.ok) { cut = true; break; }
			}
		}
		A.end();
		B.end();
		k++;
	}
}

// ------------------------------------------------------------------------------------------------ pairs
const ITEM_POOL = ['Lum Berry', 'Sitrus Berry', 'Leftovers', 'Choice Scarf', 'Choice Band', 'Choice Specs', 'Assault Vest',
	'Focus Sash', 'Life Orb', 'Rocky Helmet', 'Safety Goggles', 'Mental Herb', 'Expert Belt', 'Shell Bell',
	'Wide Lens', 'Scope Lens', 'Black Glasses', 'Charcoal', 'Mystic Water', 'Miracle Seed', 'Magnet', 'Quick Claw',
	'King\'s Rock', 'Bright Powder', 'White Herb', 'Light Clay', 'Kee Berry', 'Maranga Berry'];
const NATURES = DEX.natures.all().map(n => n.name);
const STATS = ['hp', 'atk', 'def', 'spa', 'spd', 'spe'];

function randomSpread(rng) {
	const evs = {hp: 0, atk: 0, def: 0, spa: 0, spd: 0, spe: 0};
	let left = 66;
	const order = STATS.slice();
	for (let i = order.length - 1; i > 0; i--) {
		const j = rng.int(i + 1);
		[order[i], order[j]] = [order[j], order[i]];
	}
	for (const s of order) {
		const n = Math.min(32, left, rng.int(33));
		evs[s] = n;
		left -= n;
	}
	return {evs, nature: NATURES[rng.int(NATURES.length)]};
}

/** Y with one detail of entry k changed (validated); null when no valid change was found. */
function changeDetail(Y, kind, rng) {
	for (let tries = 0; tries < 40; tries++) {
		const k = rng.int(Y.length);
		const Z = clone(Y);
		const set = Z[k];
		let differs;
		if (kind === 'item') {
			const taken = new Set(Z.map(x => toID(x.item)));
			const choices = ITEM_POOL.filter(i => !taken.has(toID(i)));
			const it = choices[rng.int(choices.length)];
			differs = {entry: k, item: [set.item, it]};
			set.item = it;
		} else if (kind === 'ability') {
			const sp = DEX.species.get(set.species);
			const abilities = Object.values(sp.abilities).filter(a => toID(a) !== toID(set.ability));
			if (!abilities.length) continue;
			const ab = abilities[rng.int(abilities.length)];
			differs = {entry: k, ability: [set.ability, ab]};
			set.ability = ab;
		} else if (kind === 'move') {
			const ls = DEX.species.getLearnsetData(toID(set.species));
			const learn = ls && ls.learnset ? Object.keys(ls.learnset) : [];
			const have = new Set(set.moves.map(toID));
			const options = learn.filter(m => !have.has(m) && DEX.moves.get(m).exists);
			if (!options.length) continue;
			const j = rng.int(set.moves.length);
			const mv = DEX.moves.get(options[rng.int(options.length)]).name;
			differs = {entry: k, move: [set.moves[j], mv]};
			set.moves[j] = mv;
		} else {
			const sp = randomSpread(rng);
			differs = {entry: k, spread: [{evs: set.evs, nature: set.nature}, sp]};
			set.evs = sp.evs;
			set.nature = sp.nature;
		}
		const v = validateTeam(Z);
		if (v.ok) return {team: v.team, differs};
	}
	return null;
}

function sameExceptSheet(a, b) {
	const f = l => !l.startsWith('|showteam|p2|');
	const x = a.filter(f), y = b.filter(f);
	return x.length === y.length && x.every((l, i) => l === y[i]);
}

/** Lines normalised for 4.15b: shown HP values replaced, and each turn's lines sorted (order within a turn). */
function structure(lines) {
	const blocks = [[]];
	for (const l of lines) {
		if (l.startsWith('|turn|')) blocks.push([]);
		blocks[blocks.length - 1].push(l.replace(/\b\d+\/\d+[a-z]*/g, 'HP').replace(/\|0 fnt/g, '|HP fnt'));
	}
	return blocks.map(b => b.sort().join('\n')).join('\n|turn\n');
}

function unrevealed(play, differs) {
	const e = play.ob.p1.rev.entry('p2', differs.entry);
	if (differs.item) return !e.item;
	if (differs.ability) return !e.ability;
	if (differs.move) return !e.moves.has(toID(differs.move[0])) && !e.moves.has(toID(differs.move[1]));
	return true;
}

function atMatches(at, obs4, firstOfTurn) {
	if (!at) return true;
	if (at === 'preview') return obs4.preview;
	if (at === 'turn1') return !obs4.preview && obs4.turn === 1 && firstOfTurn;
	if (at === 'after5') return !obs4.preview && obs4.turn > 5;
	throw new Error(`pairs: unknown --at ${at}`);
}

function pairs({kind, pairs: want, seed, rules, at}) {
	const KINDS = ['item', 'move', 'ability', 'spread', 'spread-observed', 'unobserved'];
	if (!KINDS.includes(kind)) throw new Error(`pairs: --kind must be one of ${KINDS.join(', ')}`);
	const detail = ['item', 'move', 'ability'].includes(kind);
	rules = rules || (detail ? 'closed' : 'open');
	const rng = new Rng(seed);
	const src = teamSource(rng.u32());
	let done = 0, k = 0;
	const perGame = at === 'preview' || at === 'turn1' ? 1 : 2;
	while (done < want) {
		if (k > want * 400 + 200) throw new Error(`pairs ${kind}: only ${done} pairs in ${k} games`);
		const X = src.next(), Y = src.next();
		const s = rng.u32();
		const sub = kind === 'unobserved' ? (k % 2 ? 'seed' : 'spread') : kind === 'spread-observed' ? 'spread' : kind;
		let Y2 = Y, s2 = s, differs;
		if (sub === 'seed') {
			do s2 = rng.u32(); while (s2 === s);
			differs = {seed: [s, s2]};
		} else {
			const c = changeDetail(Y, sub, rng);
			if (!c) { k++; continue; }
			Y2 = c.team;
			differs = c.differs;
		}
		const A = new Play({gameId: `pA${k}`, seed: s, teams: {p1: X, p2: Y}, rules, watch: ['p1']});
		const B = new Play({gameId: `pB${k}`, seed: s2, teams: {p1: clone(X), p2: Y2}, rules, watch: ['p1']});
		const bots = {p1: new RandomBot({seed: rng.u32()}), p2: new RandomBot({seed: rng.u32()})};
		let got = 0, lastTurn = -1;
		let wait = rng.int(4); // eligible positions passed over before the next one is taken: spreads them over the game
		while (!A.g.ended && !B.g.ended && got < perGame && done < want) {
			const wa = A.g.waiting(), wb = B.g.waiting();
			if (wa.join() !== wb.join() || !wa.length) break;
			let diverged = false;
			for (const side of wa) {
				if (side === 'p1') {
					const va = A.view('p1'), vb = B.view('p1');
					const same = sameExceptSheet(va, vb);
					const pa = A.position('p1'), pb = B.position('p1');
					const firstOfTurn = pa.obs4.turn !== lastTurn;
					lastTurn = pa.obs4.turn;
					let eligible = false;
					if (kind === 'spread-observed') {
						const sameShape = structure(va) === structure(vb) && JSON.stringify(pa.legal) === JSON.stringify(pb.legal);
						eligible = !same && sameShape;
						diverged = !sameShape;
					} else if (same && JSON.stringify(pa.request) === JSON.stringify(pb.request)) {
						if (detail) eligible = unrevealed(A, differs) && unrevealed(B, differs);
						else if (kind === 'unobserved') eligible = !pa.obs4.preview;
						else eligible = atMatches(at, pa.obs4, firstOfTurn);
					} else {
						diverged = true;
					}
					let take = false;
					if (eligible) {
						if (at === 'preview' || at === 'turn1') take = true;
						else if (wait-- <= 0) {
							take = true;
							wait = rng.int(4);
						}
					}
					if (take) {
						out({a: {obs4: pa.obs4, opts: pa.opts}, b: {obs4: pb.obs4, opts: pb.opts},
							meta: {kind, turn: pa.obs4.turn, preview: pa.obs4.preview, rules, differs, game: k}});
						done++;
						got++;
						if (done >= want || got >= perGame) break;
					}
					if (diverged) break;
				}
				const d = decide(A.g, side, bots[side]);
				const r = B.g.choose(side, d.choice);
				if (!r.ok) { diverged = true; break; }
			}
			if (diverged) break;
		}
		A.end();
		B.end();
		k++;
	}
}

// ------------------------------------------------------------------------------------------------ main
function run(argv) {
	const [cmd, ...rest] = argv;
	if (cmd === 'scenario') {
		if (rest.length !== 1) throw new Error('usage: positions4.js scenario <file>');
		return scenario(rest[0]);
	}
	const a = parseArgs(rest);
	// 4.0a: the frozen values this run uses (Game asserts the format id), on stderr so stdout stays one JSON row a line
	const {FORMAT_ID, SHOWDOWN_COMMIT} = require('../src/config');
	process.stderr.write(`frozen ${JSON.stringify({format_id: FORMAT_ID, showdown_commit: SHOWDOWN_COMMIT})}\n`);
	const need = (k) => {
		if (!Number.isInteger(a[k])) throw new Error(`positions4.js ${cmd}: --${k} must be an integer`);
		return a[k];
	};
	if (a.rules !== undefined && a.rules !== 'open' && a.rules !== 'closed') throw new Error('--rules must be open or closed');
	if (a.facts !== undefined && (cmd !== 'sample' || a.facts !== 'verify')) throw new Error('--facts takes verify, for sample');
	if (a.facts) factsMode = a.facts;
	if (cmd === 'sample') return sample({games: need('games'), seed: need('seed'), rules: a.rules || 'open'});
	if (cmd === 'mirror') return mirror({positions: need('positions'), seed: need('seed')});
	if (cmd === 'pairs') return pairs({kind: a.kind, pairs: need('pairs'), seed: need('seed'), rules: a.rules, at: a.at});
	throw new Error('usage: positions4.js scenario <file> | sample ... | mirror ... | pairs ...');
}

if (require.main === module) {
	try {
		run(process.argv.slice(2));
	} catch (e) {
		process.stderr.write(`${e.stack || e.message}\n`);
		process.exit(1);
	}
}

module.exports = {run, scenarioPosition, mirrorLine, structure, randomSpread, changeDetail};
