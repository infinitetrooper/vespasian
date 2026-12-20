'use strict';
// Check 1.6c, last rule: the max-damage bot decides identically in pairs of positions that differ only in
// hidden information. Also a CLI printing one JSON summary:
//   node engine/src/harness/botpairs.js --pairs 200 --seed 123 [--plant peek] [--spreadsModule engine/src/spreads.js]
//
// run({pairs, seed, plant?: 'peek', spreads?}) -> {pairs, identical, differing, byKind, skipped, examples, ...}
//   A pair is two games brought to a decision point of p1's where everything p1 has been shown (its
//   request, its view and its legal list) is byte-identical, while hidden state differs. Three kinds, used
//   in turn (the same kinds as the list-leak check 1.2d):
//     spread   p2's team differs only in its Stat Points and natures (turn 1)
//     seed     the battle's random seed differs (turn 1)
//     pending  the same game, a few turns in, where p2 has already sent two different choices for the turn
//   Each bot is also handed factInput (the player's calculator input, Game.factInput; 3.8, U14), as decide.js
//   hands it, so a leak through the state reader would show as a differing pair too.
//   A candidate whose p1 data is not byte-identical (e.g. switch-in abilities ordered by a different
//   Speed) is skipped and another is drawn; skips are counted. In each pair two fresh bots with the same
//   seed decide; the pair is "identical" when both choices and both rankings ({choice, score} lists) are
//   equal.
//   plant 'peek': the harness self-test. The bot is given the opponent's TRUE spreads, read from the
//   battle (hidden information), as its assumed spreads; the harness must then see differing pairs.
//   spreads: the honest bot's spread provider (default: the fixed DEFAULT_SPREAD; the production provider
//   from the stats table is wired in U5 and passed here by the formal run).

const {Game} = require('../game');
const {TeamSource, validateTeam} = require('../teams');
const {RandomBot} = require('../bots/random');
const {MaxDamageBot, defaultSpreads} = require('../bots/maxdamage');
const {decide} = require('../decide');
const {Rng} = require('../rng');

const KINDS = ['spread', 'seed', 'pending'];
const NATURES = ['Hardy', 'Lonely', 'Brave', 'Adamant', 'Naughty', 'Bold', 'Docile', 'Relaxed', 'Impish', 'Lax',
	'Timid', 'Hasty', 'Serious', 'Jolly', 'Naive', 'Modest', 'Mild', 'Quiet', 'Bashful', 'Rash', 'Calm', 'Gentle',
	'Sassy', 'Careful', 'Quirky'];
const STATS = ['hp', 'atk', 'def', 'spa', 'spd', 'spe'];
const MAX_TRIES_PER_PAIR = 60;
const MAX_PENDING_TURNS = 8;

/** The same team with every set's nature changed and its Stat Points re-drawn (66 in all, <= 32 each). */
function respread(team, rng) {
	for (let attempt = 0; attempt < 20; attempt++) {
		const copy = team.map(set => {
			const natures = NATURES.filter(n => n !== set.nature);
			const evs = {hp: 0, atk: 0, def: 0, spa: 0, spd: 0, spe: 0};
			let left = 66;
			while (left > 0) {
				const open = STATS.filter(s => evs[s] < 32);
				const s = open[rng.int(open.length)];
				const add = Math.min(left, 32 - evs[s], 1 + rng.int(16));
				evs[s] += add;
				left -= add;
			}
			return {...set, nature: natures[rng.int(natures.length)], evs};
		});
		const v = validateTeam(copy);
		if (v.ok) return v.team;
	}
	return null;
}

/** Re-sends a game's recorded choices (refused ones included) into a fresh game. */
function replayInto(game, choices) {
	for (const c of choices) game.choose(c.side, c.choice);
}

function input(game, side) {
	const {request, view} = game.playerInput(side);
	const legal = game.legal(side);
	return {request, view, legal, exclude: [], factInput: () => game.factInput(side)};
}

function sameInput(x, y) {
	return x.view === y.view && JSON.stringify(x.request) === JSON.stringify(y.request) &&
		JSON.stringify(x.legal) === JSON.stringify(y.legal);
}

/** p1 waits for a turn choice (not a preview or a forced switch). */
function atTurn(game) {
	return !game.ended && game.waiting().includes('p1') && game.legal('p1').kind === 'move';
}

/** Plays a game's preview with seeded random players, so both games of a pair can replay it. */
function playPreview(game, rng) {
	const bots = {p1: new RandomBot({seed: rng.u32()}), p2: new RandomBot({seed: rng.u32()})};
	while (!game.ended && game.waiting().length && game.legal(game.waiting()[0]).kind === 'preview') {
		for (const side of game.waiting()) decide(game, side, bots[side]);
	}
}

/** One candidate pair of games of the given kind, both at a p1 turn decision; null if none was reached. */
function candidate(kind, src, rng, k) {
	const t1 = src.next(), t2 = src.next();
	const seed = rng.u32();
	const id = `bp${k}`;
	if (kind === 'spread') {
		const t2b = respread(t2, rng);
		if (!t2b) return null;
		const a = new Game({gameId: `${id}a`, seed, teams: {p1: t1, p2: t2}});
		const b = new Game({gameId: `${id}b`, seed, teams: {p1: t1, p2: t2b}});
		playPreview(a, rng);
		replayInto(b, a.choices);
		return atTurn(a) && atTurn(b) ? {a, b} : null;
	}
	if (kind === 'seed') {
		let seedB = rng.u32();
		if (seedB === seed) seedB = (seedB + 1) >>> 0;
		const a = new Game({gameId: `${id}a`, seed, teams: {p1: t1, p2: t2}});
		const b = new Game({gameId: `${id}b`, seed: seedB, teams: {p1: t1, p2: t2}});
		playPreview(a, rng);
		replayInto(b, a.choices);
		return atTurn(a) && atTurn(b) ? {a, b} : null;
	}
	// pending: a few turns of seeded random play, then p2 sends two different choices.
	const a = new Game({gameId: `${id}a`, seed, teams: {p1: t1, p2: t2}});
	playPreview(a, rng);
	const turns = rng.int(MAX_PENDING_TURNS + 1);
	const bots = {p1: new RandomBot({seed: rng.u32()}), p2: new RandomBot({seed: rng.u32()})};
	let played = 0, turnPoints = 0;
	while (!a.ended && played < 4 * MAX_PENDING_TURNS) {
		const w = a.waiting();
		if (w.length === 2 && atTurn(a)) {
			if (turnPoints >= turns) break;
			turnPoints++;
		}
		for (const side of w) decide(a, side, bots[side]);
		played++;
	}
	if (a.ended || a.waiting().length !== 2 || !atTurn(a)) return null;
	const b = new Game({gameId: `${id}b`, seed, teams: {p1: t1, p2: t2}});
	replayInto(b, a.choices);
	const p2opts = a.legal('p2').actions.map(x => x.choice);
	if (p2opts.length < 2) return null;
	const order = p2opts.map(c => [rng.u32(), c]).sort((x, y) => x[0] - y[0]).map(x => x[1]);
	let chosenA = null;
	for (const c of order) {
		if (a.choose('p2', c).ok) { chosenA = c; break; }
	}
	if (!chosenA) return null;
	let chosenB = null;
	for (const c of order) {
		if (c !== chosenA && b.choose('p2', c).ok) { chosenB = c; break; }
	}
	if (!chosenB || !atTurn(a) || !atTurn(b)) return null;
	return {a, b};
}

/** The opponent's true spreads, read from the battle: hidden information (the 'peek' plant only). */
function peekSpreads(game, side) {
	const bySpecies = new Map();
	for (const p of game.battle[side].pokemon) {
		const spread = {nature: p.set.nature, evs: {...p.set.evs}};
		bySpecies.set(p.species.name, spread);
		bySpecies.set(p.baseSpecies.name, spread);
		bySpecies.set(p.set.species, spread);
	}
	return name => bySpecies.get(name) || null;
}

function run({pairs, seed, plant, spreads} = {}) {
	if (!(Number.isInteger(pairs) && pairs >= 1)) throw new Error(`botpairs: bad pairs ${pairs}`);
	if (!Number.isFinite(seed)) throw new Error('botpairs: a numeric seed is required');
	if (plant && plant !== 'peek') throw new Error(`botpairs: unknown plant ${plant}`);
	const rng = new Rng(seed);
	const src = new TeamSource({seed: rng.u32()});
	const honest = typeof spreads === 'function' ? spreads : defaultSpreads;
	const out = {pairs: 0, identical: 0, differing: 0, byKind: {spread: 0, seed: 0, pending: 0},
		identicalByKind: {spread: 0, seed: 0, pending: 0}, skipped: 0, candidates: 0, plant: plant || null,
		seed, examples: []};
	const t0 = Date.now();
	for (let k = 0; out.pairs < pairs; k++) {
		const kind = KINDS[out.pairs % KINDS.length];
		let pair = null;
		for (let tries = 0; tries < MAX_TRIES_PER_PAIR && !pair; tries++) {
			out.candidates++;
			const c = candidate(kind, src, rng, `${k}.${tries}`);
			if (!c) { out.skipped++; continue; }
			const ia = input(c.a, 'p1'), ib = input(c.b, 'p1');
			if (!sameInput(ia, ib)) { out.skipped++; continue; }
			pair = {c, ia, ib};
		}
		if (!pair) throw new Error(`botpairs: no ${kind} pair with identical player data in ${MAX_TRIES_PER_PAIR} tries`);
		const botSeed = rng.u32();
		const make = game => new MaxDamageBot({seed: botSeed, spreads: plant === 'peek' ? peekSpreads(game, 'p2') : honest});
		const da = make(pair.c.a).decide(pair.ia);
		const db = make(pair.c.b).decide(pair.ib);
		const same = da.choice === db.choice && JSON.stringify(da.ranked) === JSON.stringify(db.ranked);
		out.pairs++;
		out.byKind[kind]++;
		if (same) {
			out.identical++;
			out.identicalByKind[kind]++;
		} else {
			out.differing++;
			if (out.examples.length < 5) out.examples.push({kind, choiceA: da.choice, choiceB: db.choice});
		}
	}
	out.seconds = (Date.now() - t0) / 1000;
	return out;
}

module.exports = {run, respread, candidate, KINDS};

if (require.main === module) {
	const args = process.argv.slice(2);
	const opt = name => {
		const i = args.indexOf(`--${name}`);
		return i >= 0 ? args[i + 1] : undefined;
	};
	// --spreadsModule <path>: the honest bot's spread provider (the formal 1.6c run passes
	// engine/src/spreads.js, the production provider); loaded the way games.js loads it.
	let spreads;
	if (opt('spreadsModule')) {
		const m = require(require('path').resolve(opt('spreadsModule')));
		spreads = typeof m === 'function' ? m : m.spreads;
		if (typeof spreads !== 'function') throw new Error(`${opt('spreadsModule')} exports no spreads function`);
	}
	const r = run({pairs: Number(opt('pairs') || 200), seed: Number(opt('seed') || 1), plant: opt('plant'), spreads});
	process.stdout.write(`${JSON.stringify(r)}\n`);
}
