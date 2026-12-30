'use strict';
// The look-ahead engine (docs/think-ahead-plan.md 4.3, package LA3). Its only door is a text and a callback: it is never
// given a game or a battle.
//
//   const la = require('./lookahead').open({calc, encoder, evaluate, table = null, odds = null, hideNames = false, timing = null,
//                                         rust = null});
//     calc, encoder   the process's calculator and encoder handles (shared; the calculator's bucket table is loaded here,
//                     once, and never by a run)
//     table           the seat's own bucket table (its model's input profile, engine/src/calc/odds.js loadTable); default:
//                     the shipped one. It decides the spreads that are sampled and the facts of every simulated position. The
//                     calculator holds one table in a process, whatever the number of handles (calc/core/src/hidden.rs): seats
//                     with different odds need tables that are views of one combined table (calc/odds.js loadTables); a
//                     second table is refused here
//     odds            the profile's set odds (engine/src/belief loadSetOdds): needed for closed sheets, else unused
//     hideNames       the encoder's switch, as for the game's own decisions
//     rust            {engine, player}: the simulated turns run on the Rust engine (rust.js); player: that engine's own player, which
//                     stands at the decision. Worlds are still made here. A world it cannot take, and turns at depth 2 and 3, are
//                     played on Showdown as without it; the results are the same (harness/lookahead_rust.js)
//     timing          {ms: {}, now = performance.now}: collects the time spent by part (benchmark only)
//     evaluate(rows) -> Promise<answers>, one answer a row, in order:
//       {want: 'value', block, n, m: 0}      -> {v}                 win chance of the player to move in `block`
//       {want: 'policy', block, n, m}        -> {top}               its m best options [[legal index, logp], ...], best first
//       {want: 'both', block, n, m}          -> {v, top}
//       {want: 'predict', block, n, tk, m, opp: {block, n, tk}} -> {top}    the prediction head: over the options of `opp`
//   la.run(rootText, cfg) -> Promise<result>, with .abort()
//     rootText   section 4.4 (root.js)
//     cfg        {depth: 1-3, cand: [legal index], value: the raw model's win chance at the root, opp_width = 3, worlds = 1,
//                 opp_model = 'seat' | 'predict', max_leaves = 150, budget_ms = 0, seed, preview = 0, preview_worlds = 0};
//                 other keys are ignored. A team-preview root (open sheets) is searched with depth := preview (1: both
//                 choices are entered and Showdown sends the leads in; 2, 3: turns are then played on as below) and
//                 worlds := preview_worlds, or `worlds` when that is 0. Its worlds are made by preview.js
//     result     {cand, worlds: [{opp: [choice], sigma: [number], table: [[number | null]]}], rows, steps, finished, refused,
//                 cut, skipped, ms, rust}
//       table    my win chance by candidate and opponent option; null: that cell was not looked at
//       steps    simulated turns; finished: cells whose game ended (no model row); refused: cells that took a value from
//                earlier because the simulated battle refused a choice
//       cut      null | 'max_leaves' | 'budget': why there are nulls (or fewer worlds)
//       rust     worlds whose turns ran on the Rust engine
//       skipped  null | 'unsupported:<what>' ('unsupported:preview-closed': team preview with closed sheets) | 'budget' (no
//                candidate has a complete row) | 'no-candidates' | 'aborted'
//     abort()    drops the run: it resolves at once with skipped 'aborted' and asks nothing more
//     A failure of the model or of the engine rejects; the caller then plays as at depth 0.
//
// A run is synchronous and determined by (rootText, cfg) but for the answers of `evaluate`: their order and time change
// nothing. budget_ms alone reads the clock. Only `ms` differs from run to run. Runs share no state and can overlap; every
// cell ends with a pause for the event loop.
//
// Rows: the opponent's seat once a world, then at most 1 + 2 (depth - 1) a cell. max_leaves counts every cell at that
// most, so what is opened does not depend on how games end; cells are opened world by world, candidate by candidate.

const crypto = require('node:crypto');
const {performance} = require('node:perf_hooks');
const {Rng} = require('../rng');
const {legalActions} = require('../actions');
const odds = require('../calc/odds');
const factdata = require('../calc/factdata');
const {refuseBattle} = require('./root');
const {sampleHidden, HiddenError} = require('./world');
const {buildWorld} = require('./build');
const {clone, quicken, playTurn, outcome, position, shown, seats} = require('./expand');
const {previewWorld} = require('./preview');
const {worldText, teamsOf} = require('./translate');
const {Observer4} = require('../obs4');
const {Shadow} = require('./shadow');

const OPP = {p1: 'p2', p2: 'p1'};
const SIDE = {p1: 0, p2: 1};
const TRIM = 20; // a rollout plays only options with at least 1/20 of the favourite's probability (sampling.trimmed) ...
const ROLL_WIDTH = TRIM; // ... of which there are at most 20
const pause = () => new Promise(resolve => setImmediate(resolve));

// ------------------------------------------------------------------------------------------------ settings
const DEFAULTS = {opp_width: 3, worlds: 1, opp_model: 'seat', max_leaves: 150, budget_ms: 0, preview: 0, preview_worlds: 0};

function settings(cfg) {
	refuseBattle(cfg, 'the settings');
	const c = {...DEFAULTS, ...cfg};
	const whole = (key, low, high) => {
		if (!Number.isInteger(c[key]) || c[key] < low || c[key] > high) throw new Error(`look-ahead: ${key} must be ${low} to ${high}, got ${c[key]}`);
	};
	whole('depth', 1, 3);
	whole('opp_width', 1, 6);
	whole('worlds', 1, 4);
	whole('max_leaves', 1, 400);
	whole('budget_ms', 0, 60000);
	whole('preview', 0, 3);
	whole('preview_worlds', 0, 16);
	if (!['seat', 'predict'].includes(c.opp_model)) throw new Error(`look-ahead: unknown opp_model ${c.opp_model}`);
	if (!['string', 'number'].includes(typeof c.seed) || c.seed === '') throw new Error('look-ahead: a seed is required');
	if (!(c.value >= 0 && c.value <= 1)) throw new Error(`look-ahead: value must be the root's win chance, got ${c.value}`);
	if (!Array.isArray(c.cand) || c.cand.some(i => !Number.isInteger(i) || i < 0) || new Set(c.cand).size !== c.cand.length) {
		throw new Error('look-ahead: cand must be different legal indices');
	}
	return c;
}

/** The random streams of one world: the simulated battle's own luck, the hidden details, the rollout's draws, the seats'. */
function streams(seed, world) {
	const h = crypto.createHash('sha256').update(`vespasian/la|${seed}|${world}`).digest();
	return {battle: `sodium,${h.toString('hex', 0, 16)}`, hidden: h.readUInt32BE(16), play: h.readUInt32BE(20), seats: h.readUInt32BE(24)};
}

// ------------------------------------------------------------------------------------------------ answers of the model
function checked(rows, answers) {
	const bad = what => { throw new Error(`look-ahead: the model's answer ${what}`); };
	if (!Array.isArray(answers) || answers.length !== rows.length) bad(`has ${answers && answers.length} rows for ${rows.length}`);
	rows.forEach(({want, n, opp}, i) => {
		const {v, top} = answers[i] || {};
		if ((want === 'value' || want === 'both') && !(v >= 0 && v <= 1)) bad(`${i} has the win chance ${v}`);
		const size = opp ? opp.n : n;
		if (want !== 'value' && !(Array.isArray(top) && top.length && top.every(([k, lp]) => Number.isInteger(k) && k >= 0 && k < size && lp <= 1e-6))) {
			bad(`${i} has no usable policy`);
		}
	});
	return answers;
}

/** One option by the model's policy, those far below its favourite left out. */
function draw(actions, answer, rng) {
	if (!answer) return actions[0].choice; // the only one
	const top = answer.top[0][1];
	const p = answer.top.map(([, lp]) => Math.exp(lp - top)).map(x => (x * TRIM >= 1 ? x : 0));
	let u = rng.float() * p.reduce((a, b) => a + b, 0);
	let pick = 0;
	for (let i = 0; i < p.length; i++) {
		if (!p[i]) continue;
		pick = i;
		u -= p[i];
		if (u < 0) break;
	}
	return actions[answer.top[pick][0]].choice;
}

// ------------------------------------------------------------------------------------------------ the engine
const holds = new Map(); // calculator add-on -> the identity of the bucket table look-ahead uses it with
const copyOf = x => (x.copy ? x.copy() : clone(x)); // (a closed seat, or an observer)
function open({calc, encoder, evaluate, table: given = null, odds: setOdds = null, hideNames = false, timing = null, rust = null}) {
	for (const [k, x] of Object.entries({calc, encoder, table: given, odds: setOdds, timing, rust})) refuseBattle(x, k);
	if (typeof evaluate !== 'function') throw new Error('look-ahead: evaluate must be a function');
	const table = given || odds.loadTable();
	const held = holds.get(calc.addonPath);
	if (held !== undefined && held !== odds.identity(table)) throw new Error('look-ahead: this process\'s calculator holds another bucket table');
	holds.set(calc.addonPath, odds.identity(table));
	factdata.attach(calc, table);
	const clock = !timing ? (_, f) => f() : (part, f) => {
		const now = timing.now || (() => performance.now());
		const t = now();
		const x = f();
		timing.ms[part] = (timing.ms[part] || 0) + now() - t;
		return x;
	};
	const env = {calc, encoder, table, hideNames: !!hideNames, clock};
	const at = (battle, side, seen, remaining) => (seen.position ? seen.position(env, battle, remaining) : position(env, battle, side, seen, remaining));
	const ask = async rows => checked(rows, await evaluate(rows));

	function run(rootText, cfg) {
		if (typeof rootText !== 'string') throw new Error('look-ahead: the root must be a text');
		const c = settings(cfg);
		const stop = {why: null};
		const stopped = new Promise(resolve => {
			stop.now = why => {
				if (stop.why) return;
				stop.why = why;
				resolve();
			};
		});
		const promise = search(rootText, c, stop, stopped);
		promise.abort = () => stop.now('aborted');
		return promise;
	}

	/** A world with its observers and the opponent's position in it, or {unsupported}. */
	function makeWorld(root, c, w) {
		const s = streams(c.seed, w);
		if (root.request.teamPreview) {
			// team preview: Showdown's own battle at both players' preview, the opponent's spreads drawn (preview.js)
			if (root.rules !== 'open' || root.beliefs) return {unsupported: 'preview-closed'};
			return clock('world', () => ({battle: quicken(previewWorld(root, new Rng(s.hidden), s.battle, table).battle), hidden: null, streams: s}));
		}
		if (root.beliefs && !setOdds) return {unsupported: 'closed-sheets:no-odds'};
		return clock('world', () => {
			let hidden;
			try {
				hidden = sampleHidden(root, new Rng(s.hidden), {table, world: w, odds: setOdds});
			} catch (e) {
				if (e instanceof HiddenError) return {unsupported: e.message};
				throw e;
			}
			const built = buildWorld(root, hidden, s.battle);
			if (built.unsupported) return {unsupported: built.unsupported[0]};
			if (root.beliefs && !require('./closed').sameOptions(root, built.battle)) return {unsupported: 'closed-sheets:options'};
			return {battle: quicken(built.battle), hidden, streams: s};
		});
	}

	/** The world on the Rust engine, as this player imagines it; null when it stays on Showdown. */
	function onRust(root, c, {battle, streams: {battle: seed}}) {
		if (!rust || (c.depth > 1 && !root.request.teamPreview)) return null;
		try {
			return clock('world', () => (root.request.teamPreview ? rust.engine.preview(teamsOf(battle), seed, rust.player) : rust.player.world(worldText(battle), seed)));
		} catch { // (a rule it does not have, or a number it has no room for: `rust` in the result counts the worlds it took)
			return null;
		}
	}

	/** The opponent's position in a world and the model row that asks for its mix (none: it has one option). */
	function seatOf(root, c, world) {
		const {battle, hidden} = world;
		Object.assign(world, clock('seat', () => {
			// (at team preview both observers stand where the real ones do: the opponent's reads its own request below)
			if (root.request.teamPreview) return {mine: Observer4.restore(root.observer), theirs: Shadow.restore(root.shadow).seat()};
			const rng = new Rng(world.streams.seats);
			return root.beliefs ? require('./closed').seats(root, battle, hidden, rng, {table, odds: setOdds}) : seats(root, battle, hidden, rng, table);
		}));
		const opp = OPP[root.side];
		const theirs = at(battle, opp, world.theirs, null);
		world.actions = theirs.actions;
		if (theirs.n < 2) return null;
		const m = Math.min(c.opp_width, theirs.n);
		if (c.opp_model === 'seat') return {want: 'policy', block: theirs.block, n: theirs.n, m};
		const mine = at(battle, root.side, copyOf(world.mine), root.remaining);
		return {want: 'predict', block: mine.block, n: mine.n, tk: mine.tk, m, opp: {block: theirs.block, n: theirs.n, tk: theirs.tk}};
	}

	async function search(rootText, c, stop, stopped) {
		const t0 = performance.now();
		const out = {cand: c.cand, worlds: [], rows: 0, steps: 0, finished: 0, refused: 0, cut: null, skipped: null, ms: 0, rust: 0};
		const timer = c.budget_ms ? setTimeout(() => stop.now('budget'), c.budget_ms) : null;
		const halted = () => {
			if (c.budget_ms && performance.now() - t0 >= c.budget_ms) stop.now('budget');
			return stop.why !== null;
		};
		let short = false; // max_leaves left something out
		const send = rows => {
			out.rows += rows.length;
			const p = ask(rows);
			p.catch(() => {}); // (awaited below, or not at all once the run has stopped)
			return p;
		};
		const wait = list => Promise.race([Promise.all(list), stopped]);

		async function look() {
			await pause(); // the caller goes on first
			if (!c.cand.length) {
				out.skipped = 'no-candidates';
				return;
			}
			if (halted()) return;
			const root = clock('world', () => JSON.parse(rootText));
			const me = root.side, opp = OPP[me];
			const legal = legalActions(root.request, {exclude: root.refused}).actions;
			if (c.cand.some(i => i >= legal.length)) throw new Error(`look-ahead: a candidate is not in the legal list of ${legal.length}`);
			if (root.request.teamPreview) c = {...c, depth: c.preview || 1, worlds: c.preview_worlds || c.worlds};

			// the worlds and the opponent's options in each
			const perCell = 1 + 2 * (c.depth - 1);
			const worlds = [], mixes = [];
			let unsupported = null;
			for (let w = 1; w <= c.worlds; w++) {
				if (worlds.length + 1 + perCell > c.max_leaves) {
					short = true;
					break;
				}
				const world = makeWorld(root, c, w);
				if (world.unsupported) {
					unsupported = world.unsupported;
					continue;
				}
				world.rust = onRust(root, c, world);
				if (world.rust) out.rust++;
				const row = seatOf(root, c, world);
				worlds.push(world);
				mixes.push(row ? send([row]) : null);
				await pause();
				if (halted()) return;
			}
			if (!worlds.length && unsupported) {
				out.skipped = `unsupported:${unsupported}`;
				return;
			}
			let left = c.max_leaves - mixes.filter(Boolean).length;
			const answers = await wait(mixes);
			if (halted()) return;

			// one simulated turn for every cell
			let cells = [];
			worlds.forEach((world, w) => {
				const top = answers[w] ? answers[w][0].top.slice(0, c.opp_width) : [[0, 0]];
				const p = top.map(([, lp]) => Math.exp(lp - top[0][1]));
				const sum = p.reduce((a, b) => a + b, 0);
				const table = c.cand.map(() => top.map(() => null));
				out.worlds.push({opp: top.map(([i]) => world.actions[i].choice), sigma: p.map(x => x / sum), table});
				c.cand.forEach((i, a) => top.forEach(([k], j) => {
					if (left < perCell) {
						short = true;
						return;
					}
					left -= perCell;
					cells.push({world, choices: {[me]: legal[i].choice, [opp]: world.actions[k].choice}, fallback: c.value,
						set: v => { if (!stop.why) table[a][j] = v; }});
				}));
			});

			for (let turn = 1; turn <= c.depth && cells.length; turn++) {
				const last = turn === c.depth;
				const asked = [], live = [];
				for (const cell of cells) {
					const rows = step(cell, turn, last);
					if (rows) {
						const p = send(rows);
						live.push(cell);
						asked.push(p.then(a => { // a leaf's value is in the table when it arrives (budget_ms)
							if (last) cell.set(a[0].v);
							else cell.answers = a;
						}));
						asked.at(-1).catch(() => {});
					}
					await pause();
					if (halted()) return;
				}
				await wait(asked);
				if (halted()) return;
				cells = live;
				if (!last) for (const cell of cells) decide(cell);
			}

			/** Plays the cell's next turn; the rows to ask, or null when its value is known. */
			function step(cell, turn, last) {
				const {world} = cell;
				if (world.rust) return stepRust(cell, turn, last);
				if (turn === 1) {
					clock('copy', () => { cell.battle = clone(world.battle); });
					cell.rng = new Rng(world.streams.play); // the same draws in every cell
				}
				const {battle} = cell;
				const from = battle.log.length;
				const end = clock('step', () => playTurn(battle, cell.choices, cell.rng));
				out.steps++;
				if (end !== 'move') {
					out[end === 'ended' ? 'finished' : 'refused']++;
					cell.set(end === 'ended' ? outcome(battle, me) : cell.fallback);
					return null;
				}
				clock('observe', () => {
					if (turn === 1) cell.mine = copyOf(world.mine);
					cell.mine.update(shown(battle, from, me));
					if (last) return;
					if (turn === 1) cell.theirs = copyOf(world.theirs);
					cell.theirs.update(shown(battle, from, opp));
				});
				const mine = at(battle, me, cell.mine, root.remaining);
				return rowsOf(cell, mine, last ? null : at(battle, opp, cell.theirs, null));
			}

			/** The same on the Rust engine. */
			function stepRust(cell, turn, last) {
				if (turn === 1) {
					cell.turn = clock('copy', () => cell.world.rust.cell(cell.world.streams.play, false));
					cell.rng = {float: () => cell.turn.draw()};
				}
				const score = clock('step', () => cell.turn.play(cell.choices.p1, cell.choices.p2));
				out.steps++;
				if (score) {
					out[score.length ? 'finished' : 'refused']++;
					cell.set(score.length ? score[SIDE[me]] : cell.fallback);
					return null;
				}
				const seat = side => {
					const {choices, places, block} = clock('position', () => cell.turn.position(SIDE[side]));
					return {block, n: choices.length, actions: choices.map(choice => ({choice})), tk: places};
				};
				return rowsOf(cell, seat(me), last ? null : seat(opp));
			}

			/** The rows of a position both sides have come to; without the opponent's it is the last. */
			function rowsOf(cell, mine, theirs) {
				if (!theirs) {
					cell.battle = cell.mine = cell.theirs = cell.turn = null; // (many leaves can be waiting)
					return [{want: 'value', block: mine.block, n: mine.n, m: 0}];
				}
				cell.actions = [mine.actions, theirs.actions];
				const rows = [{want: 'both', block: mine.block, n: mine.n, m: Math.min(ROLL_WIDTH, mine.n)}];
				if (theirs.n > 1) rows.push({want: 'policy', block: theirs.block, n: theirs.n, m: Math.min(ROLL_WIDTH, theirs.n)});
				return rows;
			}

			/** Both seats choose the cell's next move from the model's policy. */
			function decide(cell) {
				const [mine, theirs = null] = cell.answers;
				cell.fallback = mine.v;
				cell.choices = {[me]: draw(cell.actions[0], mine, cell.rng), [opp]: draw(cell.actions[1], theirs, cell.rng)};
			}
		}

		try {
			await look();
		} finally {
			clearTimeout(timer);
			stop.now('done'); // nothing changes the result from here on
		}
		if (stop.why === 'aborted') out.skipped = 'aborted';
		else {
			out.cut = stop.why === 'budget' ? 'budget' : short ? 'max_leaves' : null;
			const complete = out.worlds.some(w => w.table.some(row => row.every(v => v !== null)));
			if (!out.skipped && !complete) out.skipped = 'budget';
		}
		out.ms = performance.now() - t0;
		return out;
	}

	return {run};
}

module.exports = {open};
