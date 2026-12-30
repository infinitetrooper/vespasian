'use strict';
// Whole games of today's path (Showdown, engine/src/game.js, the bot's reader, calc/ and encoder/), written down for the comparison with
// V3's games in Rust (python -m vespasian.rsbattles.identity, which plays them again). The games are those of inputs_identity.js, with the
// same teams and the same players, and two kinds more: `trap`, whose Shadow Tag and Imprison make Showdown refuse choices, and now and
// then `long`, without an attack, which mostly end at the turn cap. A quarter are evaluation games.
//
//   node engine/src/harness/battles_games.js --games N --seed S     one line of JSON per game on stdout:
//     {spec:      vespasian/rsbattles/pool.py's game, without an id,
//      kind, events,
//      asks:      [{s, rq, q, n, kind, a, hidden, tk, sha}] every decision with more than one choice, in the order of match mode (worker.js):
//                 a is what was chosen, sha the sha256 of the input rows. sha null: today's encoder refuses the position (a screen of
//                 unknown length)
//      end:       the end frame of worker.js, with the record}
//   A game that today's path can't finish gives {spec, kind, failed: why} instead, and is not one of the N.

const crypto = require('node:crypto');
const {Teams} = require('pokemon-showdown');
const {Game} = require('../game');
const {Rng} = require('../rng');
const {gameShuffle} = require('../shuffle');
const {parseArgs} = require('./cli');
const {Seat, breathe} = require('./closed_play');
const {kitOf, drawTeams, rarest, strongest, MODES, TEAMS, EVENTS, SCREEN} = require('./inputs_identity');

const SIDES = ['p1', 'p2'];
const KINDS = [...TEAMS, 'trap'];
const LONG = 60; // one game in so many
const HARMLESS = ['Recover', 'Helping Hand', 'Calm Mind', 'Iron Defense'];

/** A player of today's: like worker.js's BelievedSeat, for open sheets too. */
class Player extends Seat {
	constructor(kit, game, side, {closed, hidden}) {
		super({...kit, encoder: {encodeText: (obs, opts, facts) => kit.encoder.encodeText(obs, opts, facts, hidden)}}, game, side,
			{rules: closed ? 'closed' : 'open'});
	}

	look() {
		try {
			return super.look();
		} catch (e) {
			if (!SCREEN.test(e.message)) throw e;
			const {kind, actions} = this.game.requestAndLegal(this.side).legal;
			return {kind, legal: actions.map(x => x.choice), n: actions.length, block: null, tk: null};
		}
	}
}

function teamsOf(kit, kind, rng) {
	const teams = drawTeams(kit, ['trap', 'long'].includes(kind) ? 'pack' : kind, rng);
	const change = (set, i) => {
		if (kind === 'long') return {...set, moves: HARMLESS};
		if (kind !== 'trap') return set;
		return {...set, ability: i % 3 ? set.ability : 'Shadow Tag', moves: i % 2 ? [...set.moves.filter(m => m !== 'Imprison').slice(0, 3), 'Imprison'] : set.moves};
	};
	return Object.fromEntries(SIDES.map(s => [s, Teams.pack(teams[s].map(change))]));
}

function play(kit, {closed, kind}, rng) {
	const teams = teamsOf(kit, kind, rng), training = rng.int(4) > 0;
	const seed = rng.u32(), hidden = kit.encoder.hidesNames(seed, training ? 'training' : 'evaluation');
	const spec = {seed, teams: SIDES.map(s => teams[s]), closed, training, shuffle: true, record: true};
	try {
		return {spec, kind, ...played(kit, {kind, teams, seed, closed, hidden}, rng)};
	} catch (e) {
		return {spec, kind, failed: e.stack.split('\n').slice(0, 3).join(' ')};
	}
}

function played(kit, {kind, teams, seed, closed, hidden}, rng) {
	const game = new Game({gameId: 'battle', seed, teams: gameShuffle(teams, seed)});
	const players = Object.fromEntries(SIDES.map(s => [s, new Player(kit, game, s, {closed, hidden})]));
	const greedy = {p1: rng.int(2) === 1, p2: rng.int(2) === 1}; // (else at random)
	const asks = [], trace = [], waits = {p1: null, p2: null};
	const choose = (s, choice, rq, more) => {
		const r = players[s].choose(choice);
		trace.push({s, rq, choice, outcome: r.ok ? 'accepted' : r.kind, ...more});
	};
	while (!game.ended) {
		let forced = false;
		for (const s of game.waiting()) {
			if (waits[s]) continue;
			const d = players[s].look(), rq = game.roundOf(s);
			forced = d.n === 1;
			if (forced) {
				choose(s, d.legal[0], rq, {forced, q: null});
				break;
			}
			const best = kind === 'rare' ? rarest : strongest;
			const a = greedy[s] && rng.int(10) ? best({...d, request: players[s].request}, rng) : rng.int(d.n);
			const q = asks.length + 1;
			asks.push({s, rq, q, n: d.n, kind: d.kind, a, hidden, tk: d.tk, sha: d.block && crypto.createHash('sha256').update(d.block).digest('hex')});
			waits[s] = {q, a, rq, choice: d.legal[a]};
		}
		if (forced) continue;
		for (const s of SIDES.filter(x => waits[x]).sort((x, y) => waits[x].q - waits[y].q)) {
			const {q, a, rq, choice} = waits[s];
			waits[s] = null;
			choose(s, choice, rq, {forced: false, q, a});
		}
	}
	const {winner, draw, turns, reason} = game.result;
	const {gameId, ...record} = game.record();
	return {events: Object.keys(EVENTS).filter(e => game.battle.log.some(l => EVENTS[e].test(l))), asks,
		end: {t: 'end', reason, result: {winner, draw, turns}, decisions: trace.length, trace, record}};
}

async function main({games, seed}) {
	const kit = kitOf(), rng = new Rng(seed);
	for (let i = 0, whole = 0; whole < games; i++) {
		const game = play(kit, {closed: MODES[i % MODES.length] !== 'open', 
			kind: i % LONG === LONG - 1 ? 'long' : KINDS[Math.floor(i / MODES.length) % KINDS.length]}, rng);
		whole += !game.failed;
		if (i - whole > games / 100 + 1) throw new Error(`too many games fail: ${game.failed}`);
		if (!process.stdout.write(`${JSON.stringify(game)}\n`)) await new Promise(done => process.stdout.once('drain', done));
		await breathe();
	}
}

if (require.main === module) main(parseArgs(process.argv.slice(2)));
