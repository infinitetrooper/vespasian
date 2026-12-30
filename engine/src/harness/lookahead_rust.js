'use strict';
// Look-ahead's simulated turns on the Rust engine (engine/src/lookahead/rust.js) against the ones on Showdown (expand.js): saved
// games are played again, and at every decision of a turn, for both players, one imagined world goes on in both engines from the
// same choices and the same luck. They must agree on how the turn ends, on every line either player is shown, and on the input
// rows of the position it leads to, byte for byte. docs/look-ahead.md has the results.
//
//   await run({file, from = 0, games = 25, cells = 2, whole = 0, seed = 1, rules = 'open'}) -> report
//     file      saved games: seed, both teams, and the choices, tab by tab (docs/verification/v3/engine.md)
//     cells     pairs of choices tried at a decision, drawn from all legal ones
//     whole     1: at every decision, team preview too, the whole look-ahead runs on both engines instead, with a stand-in for the
//               model whose answers follow from every byte of a row, and must give the same tables
//   report: {decisions, unsupported, refusedByRust: {why: n}, cells, ends: {move, ended, refused}, endDifferent, linesDifferent,
//            blocksDifferent, whole: {same, different, skipped, onRust: worlds}, us: {js, rust}: median microseconds of a cell, examples}
// CLI: node engine/src/harness/lookahead_rust.js --file ... --from 0 --games 25 [--rules closed]

const crypto = require('node:crypto');
const fs = require('node:fs');
const path = require('node:path');
const {Teams} = require('pokemon-showdown');
const {Game} = require('../game');
const {Rng} = require('../rng');
const {setup, player, breathe} = require('./closed_play');
const {fromPlayer} = require('../lookahead/root');
const {sampleHidden, HiddenError} = require('../lookahead/world');
const {buildWorld} = require('../lookahead/build');
const {worldText} = require('../lookahead/translate');
const rust = require('../lookahead/rust');
const expand = require('../lookahead/expand');
const closed = require('../lookahead/closed');
const {legalActions} = require('../actions');
const {main} = require('./cli');

const {open} = require('../lookahead');
const PACK = path.resolve(__dirname, '../../..', 'data/packs/md-v2');
const SIDES = ['p1', 'p2'], OPP = {p1: 'p2', p2: 'p1'};
const median = xs => (xs.length ? Math.round(xs.sort((a, b) => a - b)[xs.length >> 1]) : null);

function kitOf() {
	const files = {buckets: path.join(PACK, 'buckets.json.gz'), sets: path.join(PACK, 'sets.json.gz')};
	return {...setup({table: files.buckets, sets: files.sets}), rust: rust.load(files)};
}

function worldOf(kit, root, seed) {
	const rng = new Rng(seed);
	let hidden;
	try {
		hidden = sampleHidden(root, rng, {table: kit.table, odds: kit.odds, world: 1 + seed % 3});
	} catch (e) {
		if (e instanceof HiddenError) return {unsupported: [e.message]};
		throw e;
	}
	const built = buildWorld(root, hidden, seed);
	if (!built.unsupported && root.beliefs && !closed.sameOptions(root, built.battle)) return {unsupported: ['closed-sheets:options']};
	return {...built, hidden, seats: built.battle && (root.beliefs ? closed.seats(root, built.battle, hidden, rng, {table: kit.table, odds: kit.odds}) :
		expand.seats(root, built.battle, hidden, rng, kit.table))};
}

const firstOther = (a, b) => {
	const i = a.findIndex((x, k) => x !== b[k]);
	return i < 0 ? (a.length === b.length ? null : [`(${a.length} lines)`, `(${b.length} lines)`]) : [a[i], b[i]];
};

/** One pair of choices from one world in both engines. */
function cell(kit, r, {root, built, world, choices, seed, note}) {
	const me = root.side, env = {calc: kit.calc, encoder: kit.encoder, table: kit.table, hideNames: false, clock: (_, f) => f()};
	let t = process.hrtime.bigint();
	const battle = expand.clone(built.battle), from = battle.log.length;
	const end = expand.playTurn(battle, choices, new Rng(seed));
	let block = null;
	const lines = SIDES.map(s => expand.shown(battle, from, s));
	if (end === 'move') {
		const seat = built.seats.mine.copy ? built.seats.mine.copy() : expand.clone(built.seats.mine);
		seat.update(lines[SIDES.indexOf(me)]);
		block = (seat.position ? seat.position(env, battle, root.remaining) : expand.position(env, battle, me, seat, root.remaining)).block;
	}
	r.us.js.push(Number(process.hrtime.bigint() - t) / 1e3);
	t = process.hrtime.bigint();
	const c = world.cell(seed, true);
	const score = c.play(choices.p1, choices.p2);
	const got = score ? null : c.position(SIDES.indexOf(me));
	r.us.rust.push(Number(process.hrtime.bigint() - t) / 1e3);
	r.cells++;
	r.ends[end]++;
	const same = score === null ? end === 'move' : !score.length ? end === 'refused' : end === 'ended' && score[SIDES.indexOf(me)] === expand.outcome(battle, me);
	if (!same) {
		r.endDifferent++;
		return note('end', {end, score});
	}
	if (end === 'refused') return null;
	for (const [i] of SIDES.entries()) {
		const d = firstOther(lines[i].filter(l => l && !/^\|t:\|/.test(l)), c.lines(i).filter(l => l && !/^\|t:\|/.test(l)));
		if (d) {
			r.linesDifferent++;
			return note('lines', {seen: SIDES[i], showdown: d[0], rust: d[1]});
		}
	}
	if (block && !block.equals(got.block)) {
		r.blocksDifferent++;
		const at = [...block.keys()].filter(i => block[i] !== got.block[i]);
		note('block', {bytes: at.length, first: at.slice(0, 6).map(i => kit.place(block, i)), sizes: [block.length, got.block.length]});
	}
	return null;
}

/** A stand-in for the model. */
function answers(rows) {
	return rows.map(({want, block, n, m}) => {
		const h = crypto.createHash('sha256').update(block).digest();
		const top = Array.from({length: Math.min(n, 64)}, (_, i) => [i, -(((h[i % 32] * 31 + i * 7) % 97) / 20) - 0.01]).sort((a, b) => b[1] - a[1] || a[0] - b[0]);
		return {...(want !== 'policy' && {v: h.readUInt32BE(28) / 2 ** 32}), ...(want !== 'value' && {top: top.slice(0, m)})};
	});
}

/** The whole look-ahead at one decision on both engines. */
async function whole(kit, r, seat, text, n, seed, note) {
	const cfg = {depth: 1, worlds: 2, preview: 3, preview_worlds: 1, max_leaves: 400, value: 0.5, seed: `w${seed}`, cand: Array.from({length: Math.min(3, n)}, (_, i) => Math.floor(i * n / 3))};
	const shared = {calc: kit.calc, encoder: kit.encoder, table: kit.table, odds: kit.odds, evaluate: async rows => answers(rows)};
	const a = await open(shared).run(text, cfg);
	const b = await open({...shared, rust: {engine: kit.rust, player: seat.rust}}).run(text, cfg);
	const {ms: jsMs, rust: none, ...js} = a, {ms, rust: used, ...got} = b;
	r.whole.onRust += used;
	if (js.skipped) r.whole.skipped++;
	const same = JSON.stringify(js) === JSON.stringify(got);
	r.whole[same ? 'same' : 'different']++;
	if (used) r.us.js.push(1000 * jsMs), r.us.rust.push(1000 * ms);
	if (!same) note('whole', {showdown: JSON.stringify(js).slice(0, 300), rust: JSON.stringify(got).slice(0, 300)});
}

async function run({file, from = 0, games = 25, cells = 2, whole: all = 0, seed = 1, rules = 'open'}) {
	const kit = {...kitOf(), place: require('./inputs_identity').place};
	const r = {decisions: 0, unsupported: {}, refusedByRust: {}, cells: 0, ends: {move: 0, ended: 0, refused: 0}, endDifferent: 0,
		linesDifferent: 0, blocksDifferent: 0, whole: {same: 0, different: 0, skipped: 0, onRust: 0}, us: {js: [], rust: [], build: [], world: []}, examples: []};
	const count = (o, k) => { o[k] = (o[k] || 0) + 1; };
	for (const [gi, text] of fs.readFileSync(file, 'utf8').trim().split('\n').slice(from, from + games).entries()) {
		const [battleSeed, p1, p2, ...choices] = text.split('\t');
		const game = new Game({gameId: 'la', seed: parseInt(battleSeed.slice(-8), 16), teams: {p1: Teams.unpack(p1), p2: Teams.unpack(p2)}});
		const rng = new Rng(seed * 1000 + from + gi);
		const seats = Object.fromEntries(SIDES.map((s, i) => [s, {bot: player(kit, s, game.packedTeams[s], {rules}), read: 0,
			rust: kit.rust.player(i, game.packedTeams[s], rules === 'closed', false)}]));
		for (const step of choices) {
			if (game.ended) break;
			const side = step.slice(0, 2), choice = step.slice(3), seat = seats[side];
			const lines = game.viewLines(side, seat.read), request = game.request(side), refused = game._refused[side].slice();
			seat.read += lines.length;
			seat.bot.feed(lines);
			seat.rust.lines(lines);
			const d = seat.bot.decide(request, {refused});
			if (seat.rust.ask(JSON.stringify(request), refused) !== d.legal.length) throw new Error('the players list other choices');
			if (d.legal.length > 1) seat.rust.rows();
			const note = (what, x) => {
				if (r.examples.length < 30) r.examples.push({what, game: from + gi, side, turn: game.battle.turn, ...x});
			};
			if (all && d.n > 1 && ['move', 'preview'].includes(d.kind)) {
				r.decisions++;
				await whole(kit, r, seat, fromPlayer(seat.bot, request, {refused}), d.n, rng.u32(), note);
			} else if (d.kind === 'move' && d.n > 1) {
				r.decisions++;
				const root = JSON.parse(fromPlayer(seat.bot, request, {refused})), s = rng.u32();
				let t = process.hrtime.bigint();
				const built = worldOf(kit, root, s);
				r.us.build.push(Number(process.hrtime.bigint() - t) / 1e3);
				if (built.unsupported) count(r.unsupported, built.unsupported[0]);
				else {
					let world = null;
					t = process.hrtime.bigint();
					try {
						world = seat.rust.world(worldText(built.battle), `sodium,${(s >>> 0).toString(16).padStart(32, '0')}`);
					} catch (e) {
						count(r.refusedByRust, e.message);
						note('refused', {why: e.message});
					}
					r.us.world.push(Number(process.hrtime.bigint() - t) / 1e3);
					const theirs = legalActions(built.battle[OPP[side]].activeRequest).actions;
					if (world) {
						const listed = world.choices(SIDES.indexOf(OPP[side]));
						if (listed.join('|') !== theirs.map(a => a.choice).join('|')) {
							r.endDifferent++;
							note('choices', {showdown: theirs.length, rust: listed.length});
						}
						for (let i = 0; i < cells; i++) {
							const pair = {[side]: i ? d.legal[rng.int(d.legal.length)] : choice, [OPP[side]]: theirs[rng.int(theirs.length)].choice};
							cell(kit, r, {root, built, world, choices: pair, seed: s, note: (what, x) => note(what, {...x, pair})});
						}
					}
				}
			}
			seat.bot.chose(choice, request);
			seat.rust.chose(d.legal.indexOf(choice));
			if (!game.choose(side, choice).ok && !game._refused[side].length) throw new Error(`game ${from + gi}: ${choice} was not accepted`);
		}
		await breathe();
	}
	r.us = Object.fromEntries(Object.entries(r.us).map(([k, v]) => [k, median(v)]));
	return r;
}

module.exports = {run};
if (require.main === module) main(run);
