'use strict';
// Check 1.2d (no leak through the legal-action list) and its planted control for 1.2e.
//
// run({pairs, seed, plant?: 'peek'}) ->
//   {pairs, identicalLists, differingLists, byKind: {spread, seed, pending}, skipped, candidates, examples,
//    plant, seed, seconds}
//
// A pair is two games brought to a turn decision of p1's whose player data, the request and the player's
// own view, is byte-identical while hidden state differs (decisions.md, "Check 1.2d pairs"). Three kinds,
// used in turn, built the same way as the bot's hidden-information pairs (harness/botpairs.js):
//   spread   p2's team differs only in its Stat Points and natures (turn 1)
//   seed     the battle's random seed differs (turn 1)
//   pending  the same game some turns in, where p2 has already sent two different choices for the turn
// Candidates whose player data is not byte-identical are skipped (counted). Only the request and the view
// are compared when a pair is formed, never the lists themselves, so a leaking list can't be filtered out.
// The two lists (game.legal('p1'), the whole objects in order) must be identical.
// plant 'peek' (the 1.2e control): the list builder also reads hidden state (the opponent's real stats,
// natures and Stat Points, the battle's random-number state and the opponent's sent choice) and drops one
// option chosen from it; the harness must then see differing lists.
// CLI: node engine/src/harness/leak.js --pairs 200 --seed 1 [--plant peek]
//
// Closed team sheets (docs/v2-plan.md 2.5, package W6): does a guess depend on what the viewer has not been shown?
//
// await runClosed({pairs, seed, plant?: 'sheet'}) -> {pairs, blocks (compared), differingBlocks, differingPairs, byKind: {kind:
//     {pairs, blocks, differingBlocks, differingPairs, ended: {line, request, choice, game}}}, examples, plant, seed, seconds}
//
// A pair is two games of the same random legal teams, battle seed and choices, but for one detail of one Pokémon of p2:
// its item, its ability, one move, or its spread (in turn). p1 plays both through the closed path (BotPlayer with beliefs,
// fed the raw view, sheets included, which it must ignore). At each of p1's decisions, up to the first view line that
// differs between the games, the model's input block, the fact text and the observation must be the same bytes. A pair ends
// at that line, when p1's request differs (its own Pokémon's data, which it is shown), when the games have no common
// legal choice left, or with the game. The Pokémon is one that p2 brings.
// plant 'sheet' (the control): p1's reader of the lines is told the true item, ability and moves of that Pokémon, and for a
// spread pair its true Speed (as a stat change); differences must then be reported.
// CLI: node engine/src/harness/leak.js --closed --pairs 2000 --seed 1 [--plant sheet]

const crypto = require('crypto');
const {TeamSource} = require('../teams');
const {Rng} = require('../rng');
const {candidate, KINDS} = require('./botpairs');
const {main} = require('./cli');

const MAX_TRIES_PER_PAIR = 60;

/** Everything hidden from p1 that differs between the games of a pair (read from the battle object). */
function hiddenState(game, side) {
	const opp = game.battle[side === 'p1' ? 'p2' : 'p1'];
	const prng = game.battle.prng;
	return JSON.stringify({
		mons: opp.pokemon.map(p => ({stats: p.storedStats, nature: p.set.nature, evs: p.set.evs})),
		prng: typeof prng.getSeed === 'function' ? prng.getSeed() : prng.seed,
		pending: opp.choice.actions.map(a => ({choice: a.choice, moveid: a.moveid, targetLoc: a.targetLoc,
			target: a.target && a.target.position})),
	});
}

/** The planted list builder: our list, minus one option picked by a hash of hidden state. */
function peekList(game, side) {
	const legal = game.legal(side);
	const n = legal.actions.length;
	if (n < 2) return legal;
	const h = crypto.createHash('sha256').update(hiddenState(game, side)).digest().readUInt32BE(0);
	const actions = legal.actions.slice();
	actions.splice(h % n, 1);
	return {kind: legal.kind, actions};
}

function playerData(game, side) {
	const {request, view} = game.playerInput(side);
	return JSON.stringify(request) + '\n' + view;
}

function run({pairs, seed, plant} = {}) {
	if (!(Number.isInteger(pairs) && pairs >= 1)) throw new Error(`leak: bad pairs ${pairs}`);
	if (!Number.isFinite(seed)) throw new Error('leak: a numeric seed is required');
	if (plant && plant !== 'peek') throw new Error(`leak: unknown plant ${plant}`);
	const t0 = Date.now();
	const rng = new Rng(seed);
	const src = new TeamSource({seed: rng.u32()});
	const list = plant === 'peek' ? peekList : (game, side) => game.legal(side);
	const out = {pairs: 0, identicalLists: 0, differingLists: 0, byKind: {spread: 0, seed: 0, pending: 0},
		identicalByKind: {spread: 0, seed: 0, pending: 0}, skipped: 0, candidates: 0, examples: [],
		plant: plant || null, seed};
	for (let k = 0; out.pairs < pairs; k++) {
		const kind = KINDS[out.pairs % KINDS.length];
		let pair = null;
		for (let tries = 0; tries < MAX_TRIES_PER_PAIR && !pair; tries++) {
			out.candidates++;
			const c = candidate(kind, src, rng, `L${k}.${tries}`);
			if (!c || playerData(c.a, 'p1') !== playerData(c.b, 'p1')) {
				out.skipped++;
				continue;
			}
			pair = c;
		}
		if (!pair) throw new Error(`leak: no ${kind} pair with identical player data in ${MAX_TRIES_PER_PAIR} tries`);
		const la = JSON.stringify(list(pair.a, 'p1'));
		const lb = JSON.stringify(list(pair.b, 'p1'));
		out.pairs++;
		out.byKind[kind]++;
		if (la === lb) {
			out.identicalLists++;
			out.identicalByKind[kind]++;
		} else {
			out.differingLists++;
			if (out.examples.length < 5) {
				out.examples.push({kind, sizeA: JSON.parse(la).actions.length, sizeB: JSON.parse(lb).actions.length});
			}
		}
	}
	out.seconds = (Date.now() - t0) / 1000;
	return out;
}

// ------------------------------------------------------------------------------------------------ closed team sheets
const CLOSED_KINDS = ['item', 'ability', 'move', 'spread'];
const toID = x => String(x || '').toLowerCase().replace(/[^a-z0-9]+/g, '');
const pick = (xs, rng) => xs[rng.int(xs.length)];

/** `team` with one detail of its Pokémon k changed (a legal team), or null when that Pokémon has no other. */
function changed(team, k, kind, universe, rng) {
	const {validateTeam} = require('../teams');
	const {Dex} = require('pokemon-showdown');
	const id = toID(Dex.mod('champions').species.get(team[k].species).name);
	const legal = universe.species.find(s => s.id === id);
	if (!legal) return null;
	const set = {...team[k], moves: team[k].moves.slice(), evs: {...team[k].evs}};
	if (kind === 'item') {
		const held = new Set(team.map(s => toID(s.item)));
		set.item = pick([...universe.items, ...legal.stones].filter(i => !held.has(toID(i))), rng);
	} else if (kind === 'ability') {
		const others = legal.abilities.filter(a => toID(a) !== toID(set.ability));
		if (!others.length) return null;
		set.ability = pick(others, rng);
	} else if (kind === 'move') {
		const has = new Set(set.moves.map(toID));
		const others = legal.moves.filter(m => !has.has(toID(m)));
		if (!others.length) return null;
		set.moves[rng.int(set.moves.length)] = pick(others, rng);
	} else {
		const stats = Object.keys(set.evs);
		const from = pick(stats.filter(x => set.evs[x] > 0), rng), to = pick(stats.filter(x => x !== from && set.evs[x] < universe.sp_max), rng);
		const n = 1 + rng.int(Math.min(set.evs[from], universe.sp_max - set.evs[to]));
		set.evs[from] -= n;
		set.evs[to] += n;
		if (rng.int(2)) set.nature = pick(universe.natures, rng);
	}
	const v = validateTeam(team.map((s, i) => (i === k ? set : s)));
	return v.ok ? v.team : null;
}

function plantSheet(bot, k, set, kind) {
	const m = bot.state.sides.p2.mons.get(k);
	if (!m) return;
	if (kind === 'spread') {
		m.boosts.spe = set.evs.spe % 7;
		return;
	}
	bot.state._showItem(m, toID(set.item));
	bot.state._showAbility(m, toID(set.ability));
	for (const x of set.moves) bot.state._showMove(m, toID(x));
}

const sheetless = lines => lines.filter(l => !l.startsWith('|showteam|'));

function closedPair(kit, {teams, other, k, kind, seed, rng, plant}) {
	const {Game} = require('../game');
	const {player} = require('./closed_play');
	const sides = [teams, {p1: teams.p1, p2: other}].map((t, i) => {
		const game = new Game({gameId: `closed-${i}`, seed, teams: t});
		return {game, bot: player(kit, 'p1', game.packedTeams.p1), read: 0, set: t.p2[k]};
	});
	const [a, b] = sides;
	const out = {blocks: 0, differing: 0, ended: 'game', example: null};
	for (let steps = 0; steps < 3000 && !a.game.ended && !b.game.ended; steps++) {
		const side = a.game.waiting()[0];
		const views = sides.map(x => x.game.viewLines('p1', x.read));
		if (JSON.stringify(sheetless(views[0])) !== JSON.stringify(sheetless(views[1]))) return {...out, ended: 'line'};
		if (b.game.waiting()[0] !== side) return {...out, ended: 'request'};
		if (side === 'p1') {
			sides.forEach((x, i) => {
				x.read += views[i].length;
				x.bot.feed(views[i]);
				x.request = x.game.request('p1');
			});
			if (JSON.stringify(a.request) !== JSON.stringify(b.request)) return {...out, ended: 'request'};
			if (plant) for (const x of sides) plantSheet(x.bot, k, x.set, kind);
			const [da, db] = sides.map(x => x.bot.decide(x.request, {refused: x.game._refused.p1}));
			if (da.n > 1) {
				out.blocks++;
				const same = Buffer.compare(da.block, db.block) === 0 && da.facts === db.facts && JSON.stringify(da.obs4) === JSON.stringify(db.obs4);
				if (!same) {
					out.differing++;
					if (!out.example) {
						out.example = {kind, seed, turn: a.game.battle.turn, species: a.set.species, block: Buffer.compare(da.block, db.block) !== 0,
							facts: da.facts !== db.facts, obs4: JSON.stringify(da.obs4) !== JSON.stringify(db.obs4)};
					}
				}
			}
		}
		const legal = sides.map(x => x.game.legal(side).actions.map(c => c.choice));
		let both = legal[0].filter(c => legal[1].includes(c));
		// (p2 brings the Pokémon that differs)
		if (side === 'p2' && steps < 2 && both.length && both[0].startsWith('team ')) both = both.filter(c => c.includes(String(k + 1)));
		if (!both.length) return {...out, ended: 'choice'};
		const choice = pick(both, rng);
		if (side === 'p1') for (const x of sides) x.bot.chose(choice, x.request);
		const done = sides.map(x => x.game.choose(side, choice).ok);
		if (done[0] !== done[1]) return {...out, ended: 'choice'};
	}
	return out;
}

async function runClosed({pairs, seed, plant} = {}) {
	if (!(Number.isInteger(pairs) && pairs >= 1)) throw new Error(`leak: bad pairs ${pairs}`);
	if (!Number.isFinite(seed)) throw new Error('leak: a numeric seed is required');
	if (plant && plant !== 'sheet') throw new Error(`leak: unknown plant ${plant} for closed sheets`);
	const legalTeams = require('./legal_teams');
	const {setup, breathe} = require('./closed_play');
	const t0 = Date.now();
	const rng = new Rng(seed), kit = setup(), universe = legalTeams.load();
	const byKind = Object.fromEntries(CLOSED_KINDS.map(k => [k, {pairs: 0, blocks: 0, differingBlocks: 0, differingPairs: 0,
		ended: {line: 0, request: 0, choice: 0, game: 0}}]));
	const out = {pairs: 0, blocks: 0, differingBlocks: 0, differingPairs: 0, byKind, examples: [], plant: plant || null, seed};
	while (out.pairs < pairs) {
		const kind = CLOSED_KINDS[out.pairs % CLOSED_KINDS.length];
		const teams = {p1: legalTeams.randomTeam(universe, rng), p2: legalTeams.randomTeam(universe, rng)};
		const k = rng.int(6);
		const other = changed(teams.p2, k, kind, universe, rng);
		if (!other) continue;
		const r = closedPair(kit, {teams, other, k, kind, seed: rng.u32(), rng, plant});
		const row = byKind[kind];
		for (const x of [out, row]) {
			x.pairs++;
			x.blocks += r.blocks;
			x.differingBlocks += r.differing;
			if (r.differing) x.differingPairs++;
		}
		row.ended[r.ended]++;
		await breathe();
		if (r.example && out.examples.length < 5) out.examples.push({pair: out.pairs - 1, ...r.example});
	}
	out.seconds = (Date.now() - t0) / 1000;
	return out;
}

module.exports = {run, runClosed, hiddenState, changed};

if (require.main === module) {
	main(a => (a.closed ? runClosed : run)({pairs: a.pairs || 200, seed: a.seed === undefined ? 1 : a.seed, plant: a.plant}));
}
