'use strict';
// Test machinery of tests/v2/make_v1_fixture.py: plays the fixed games of the V1 open-sheet fixture and prints what the
// Rust encoder makes of every decision, set up as engine/tools/encoder_identity.js (and the worker) does it.
//
//   node tests/v2/v1_fixture.js --positions N --seed S [--rows] [--blocks] [--code DIR]
//
// Teams from V1's generator, shuffled per game; both seats played by random bots; open sheets; facts on, from the
// calculator in verify mode with V1's bucket table; names hidden in the games the training draw hides them in. A
// position is a decision with more than one option. One JSON line per position:
//   {game, gameSeed, side, turn, preview, hidden, sha256 (of the wire block after its header)} and, with --rows, the
//   three texts the encoder was given: obs4, opts, facts; with --blocks also n (the number of options), opts_sha256 and
//   the wire block itself, in base64 (vespasian/league/choices.py)
// --code DIR takes the engine, calculator and encoder of another checkout, built there, instead of this one's.
// Last line: {summary: {games, positions, forced, facts_calc_build, encoder_build, ...}}. The first N positions do not
// depend on --positions.

const crypto = require('node:crypto');
const fs = require('node:fs');
const path = require('node:path');
const {parseArgs} = require('../../engine/src/harness/cli');

const ARGS = parseArgs(process.argv.slice(2));
const ROOT = ARGS.code ? path.resolve(ARGS.code) : path.resolve(__dirname, '..', '..');
const code = require('node:module').createRequire(path.join(ROOT, 'package.json'));
const {Teams} = code('pokemon-showdown');
const {Game} = code('./engine/src/game');
const {Rng} = code('./engine/src/rng');
const {RandomBot} = code('./engine/src/bots/random');
const {decide} = code('./engine/src/decide');
const {Observer4, options4} = code('./engine/src/obs4');
const {gameShuffle} = code('./engine/src/shuffle');
const {FactSession} = code('./engine/src/calc/session');
const {TeamGenerator} = code('./engine/src/teamgen');
const {FORMAT_ID} = code('./engine/src/config');
const {installedShowdownCommit} = code('./engine/src/format');

const HEADER_LEN = 40; // vespasian/rsenc/wire.py; make_v1_fixture.py checks it

const say = obj => fs.writeSync(1, `${JSON.stringify(obj)}\n`);

function run({positions, seed, rows, blocks}) {
	if (!Number.isInteger(positions) || positions < 1) throw new Error('--positions must be a positive integer');
	if (!Number.isInteger(seed)) throw new Error('--seed must be an integer');
	const enc = code('./engine/src/encoder4').load();
	const calc = code('./engine/src/calc/binding').load({mode: 'verify'});
	const facts = new FactSession({calc, costCounters: false});
	const rng = new Rng(seed >>> 0);
	const gen = new TeamGenerator({seed: rng.u32()});
	const team = () => {
		const t = gen.next().team;
		return typeof t === 'string' ? t : Teams.pack(t);
	};
	let done = 0, forced = 0, game = 0;
	for (; done < positions; game++) {
		const gameSeed = rng.u32();
		const hidden = enc.hidesNames(String(gameSeed), 'training');
		const g = new Game({gameId: `v1f${game}`, seed: gameSeed, teams: gameShuffle({p1: team(), p2: team()}, gameSeed)});
		facts.startGame(g);
		const ob = {p1: new Observer4('p1', {rules: 'open'}), p2: new Observer4('p2', {rules: 'open'})};
		const from = {p1: 0, p2: 0};
		const bots = {p1: new RandomBot({seed: rng.u32()}), p2: new RandomBot({seed: rng.u32()})};
		for (let n = 0; !g.ended && done < positions; n++) {
			if (n >= 5000) throw new Error(`game ${game} (seed ${gameSeed}) does not end`);
			const side = g.waiting()[0];
			const {request, legal} = g.requestAndLegal(side);
			if (legal.actions.length === 1) { // as the worker: sent at once, nothing observed or encoded
				g.choose(side, legal.actions[0].choice);
				forced++;
				continue;
			}
			const factsText = facts.decide(g, side).text;
			const lines = g.viewLines(side, from[side]);
			from[side] += lines.length;
			ob[side].update(lines);
			const obs = ob[side].observe(request, {facts: null});
			const obsText = JSON.stringify(obs);
			const optsText = JSON.stringify(options4(legal));
			const block = enc.encodeText(obsText, optsText, factsText, hidden);
			const sha256 = crypto.createHash('sha256').update(block.subarray(HEADER_LEN)).digest('hex');
			say({game, gameSeed, side, turn: obs.turn, preview: !!obs.preview, hidden, sha256,
				...(rows ? {obs4: obsText, opts: optsText, facts: factsText} : {}),
				...(blocks ? {n: legal.actions.length, block: Buffer.from(block).toString('base64'),
					opts_sha256: crypto.createHash('sha256').update(optsText).digest('hex')} : {})});
			done++;
			decide(g, side, bots[side]);
		}
		facts.endGame(g);
	}
	say({summary: {games: game, positions: done, forced, header_len: HEADER_LEN, format_id: FORMAT_ID,
		showdown_commit: installedShowdownCommit(ROOT), calculator_build: calc.buildHash(), encoder: enc.info}});
}

try {
	run({positions: ARGS.positions, seed: ARGS.seed, rows: !!ARGS.rows, blocks: !!ARGS.blocks});
} catch (e) {
	process.stderr.write(`${e.stack || e}\n`);
	process.exitCode = 1;
}
