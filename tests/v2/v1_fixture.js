'use strict';
// Test machinery of tests/v2/make_v1_fixture.py: plays the fixed games of the V1 open-sheet fixture and prints what the
// Rust encoder makes of every decision, set up as engine/tools/encoder_identity.js (and the worker) does it.
//
//   node tests/v2/v1_fixture.js --positions N --seed S [--rows]
//
// Teams from V1's generator, shuffled per game; both seats played by random bots; open sheets; facts on, from the
// calculator in verify mode with V1's bucket table; names hidden in the games the training draw hides them in. A
// position is a decision with more than one option. One JSON line per position:
//   {game, gameSeed, side, turn, preview, hidden, sha256 (of the wire block after its header)} and, with --rows, the
//   three texts the encoder was given: obs4, opts, facts
// Last line: {summary: {games, positions, forced, facts_calc_build, encoder_build, ...}}. The first N positions do not
// depend on --positions.

const crypto = require('node:crypto');
const fs = require('node:fs');
const path = require('node:path');
const {Teams} = require('pokemon-showdown');
const {parseArgs} = require('../../engine/src/harness/cli');
const {Game} = require('../../engine/src/game');
const {Rng} = require('../../engine/src/rng');
const {RandomBot} = require('../../engine/src/bots/random');
const {decide} = require('../../engine/src/decide');
const {Observer4, options4} = require('../../engine/src/obs4');
const {gameShuffle} = require('../../engine/src/shuffle');
const {FactSession} = require('../../engine/src/calc/session');
const {TeamGenerator} = require('../../engine/src/teamgen');
const {FORMAT_ID} = require('../../engine/src/config');
const {installedShowdownCommit} = require('../../engine/src/format');

const ROOT = path.resolve(__dirname, '..', '..');
const HEADER_LEN = 40; // vespasian/rsenc/wire.py; make_v1_fixture.py checks it

const say = obj => fs.writeSync(1, `${JSON.stringify(obj)}\n`);

function run({positions, seed, rows}) {
	if (!Number.isInteger(positions) || positions < 1) throw new Error('--positions must be a positive integer');
	if (!Number.isInteger(seed)) throw new Error('--seed must be an integer');
	const enc = require('../../engine/src/encoder4').load();
	const calc = require('../../engine/src/calc/binding').load({mode: 'verify'});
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
				...(rows ? {obs4: obsText, opts: optsText, facts: factsText} : {})});
			done++;
			decide(g, side, bots[side]);
		}
		facts.endGame(g);
	}
	say({summary: {games: game, positions: done, forced, header_len: HEADER_LEN, format_id: FORMAT_ID,
		showdown_commit: installedShowdownCommit(ROOT), calculator_build: calc.buildHash(), encoder: enc.info}});
}

try {
	const a = parseArgs(process.argv.slice(2));
	run({positions: a.positions, seed: a.seed, rows: !!a.rows});
} catch (e) {
	process.stderr.write(`${e.stack || e}\n`);
	process.exitCode = 1;
}
