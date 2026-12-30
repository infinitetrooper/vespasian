'use strict';
// The one place where a real battle is near the look-ahead (docs/think-ahead-plan.md 4.4, producer 2). It hands over text.
//
//   fromGame(game, side, observer, shadow, narrowing, {profile = null}) -> string
//       the root text of `side`'s present turn or team-preview decision, from the worker's open-sheet path: game (engine/src/game.js),
//       the seat's Observer4 after it has observed this decision, its Shadow (engine/src/lookahead/shadow.js) fed the
//       same view lines, and its Narrowing (InGameNarrowing.narrowing(side)). Only the game's view-limited readers are
//       used: factInput, request, viewLines, and the player's own packed team. The battle is not touched.
//   newShadow(side, {rules}) -> Shadow
//   forWorker({w, calc, encoder, facts, games, pending, send, sendBlock}) -> la      the worker's side of the frames `la`,
//       `la_val`, `la_eval` and `la_done` (plan 4.5). worker.js calls it at the first game frame with `la`, and then
//       la.start(st, m.la)      a game in which some seat looks ahead ({p1: settings or null, p2: ...})
//       la.on(m)                a frame `la` or `la_val`
//       la.hold(st, msg)        a finished game: true when advice is still being worked out; msg is then sent after it
//       la.drop(st)             a discarded game: nothing more is sent for it
//       Each seat looks ahead with its own input profile (V2, engine/src/profiles.js): its view of the spread odds and, in a
//       closed game, its set odds. A seat of a closed game that plays by guesses is a BotPlayer (st.seats), and its text
//       comes from producer 1; one with 'neutral' inputs is 'unsupported:closed'.
//       A look-ahead that cannot be made or that fails is reported in `la_done` as skipped 'unsupported:<what>' or
//       'error:<message>'; the game is never touched.
//       Check LA2.5 (the real battle is untouched) is made from outside: engine/src/harness/lookahead_probe.js.
//
// The look-ahead's modules are loaded at the first call, never by requiring this file. Closed-sheet seats are
// BotPlayers and use producer 1 (engine/src/lookahead/root.js fromPlayer): the game's own reader knows the whole sheet.

let root = null, Shadow = null;
function load() {
	if (!root) {
		root = require('./lookahead/root');
		({Shadow} = require('./lookahead/shadow'));
	}
}

function newShadow(side, {rules = 'open'} = {}) {
	load();
	return new Shadow(side, {rules});
}

function fromGame(game, side, observer, shadow, narrowing, {profile = null, plant = null} = {}) {
	load();
	if (observer.rules !== 'open') throw new Error('look-ahead: closed-sheet seats use fromPlayer (the game reader knows the whole sheet)');
	const {request, legal} = game.requestAndLegal(side);
	if (!request || !['move', 'preview'].includes(legal.kind)) throw new Error('look-ahead: only turn and team-preview decisions are looked ahead');
	const input = game.factInput(side);
	return root.rootText({side, rules: 'open', profile, team: game.packedTeams[side], input, request, refused: game._refused[side],
		remaining: root.remainingOf(narrowing, input), observer, shadow, lines: game.viewLines(side),
		plant: plant && (r => plant(r, game, side))}); // plant: TEST ONLY (harness/lookahead_leak.js)
}

// ------------------------------------------------------------------------------------------------ in the worker
function forWorker({w, calc, encoder, facts, games, pending, send, sendBlock}) {
	load();
	const {open} = require('./lookahead');
	const waiting = new Map(); // row id -> {run, resolve}
	let ids = 0;

	function start(st, la) {
		st.la = {cfg: la, shadow: {}, read: {p1: 0, p2: 0}, runs: new Set(), held: null};
	}

	/** What the seat's inputs are made with: {name, table, odds}; without profiles the process's own table. */
	function inputsOf(st, side) {
		const p = st.inputs && st.inputs.of[side];
		return p ? {name: p.name, table: p.table, odds: p.odds} : {name: null, table: facts.table, odds: null};
	}

	/** The seat's root text. An open seat's shadow reads the view lines that are new since the seat's last look-ahead. */
	function textOf(st, side, profile) {
		const seat = st.seats[side]; // (it stands at this decision: it reads on only once the seat has chosen)
		if (seat) return root.fromPlayer(seat.bot, seat.request, {refused: st.game._refused[side], profile});
		const {shadow, read} = st.la;
		if (!shadow[side]) shadow[side] = newShadow(side);
		const lines = st.game.viewLines(side, read[side]);
		read[side] += lines.length;
		shadow[side].update(lines);
		return fromGame(st.game, side, st.obs[side], shadow[side], facts.games.get(st.game).narrowing(side), {profile});
	}

	/** Rows for the model, each in a frame of its own: Python puts the rows of all games into shared batches. */
	function ask(run, rows) {
		return Promise.all(rows.map(r => new Promise(resolve => {
			const id = ++ids;
			waiting.set(id, {run, resolve});
			const head = {t: 'la_eval', w, g: run.m.g, s: run.m.s, q: run.m.q, id, want: r.want, n: r.n, m: r.m};
			if (r.want !== 'predict') sendBlock(head, r.block);
			else sendBlock({...head, tk: r.tk, on: r.opp.n, otk: r.opp.tk, split: r.block.length}, Buffer.concat([r.block, r.opp.block]));
		})));
	}

	function look(m) {
		const p = pending.get(m.q);
		if (!p || p.g !== m.g || p.s !== m.s) return; // its game is over here
		const {st} = p;
		const run = {m, st, dead: false, search: null};
		const done = r => {
			for (const [id, x] of waiting) if (x.run === run) waiting.delete(id);
			if (run.dead) return;
			st.la.runs.delete(run);
			send({t: 'la_done', w, g: m.g, s: m.s, q: m.q, cand: m.cand, worlds: [], rows: 0, steps: 0, cut: null, ms: 0, ...r});
			if (st.la.held && !st.la.runs.size) send(st.la.held);
		};
		const failed = e => {
			process.stderr.write(`worker ${w}: game ${m.g}: look-ahead failed: ${e.stack}\n`);
			done({skipped: `error:${String(e.message).slice(0, 300)}`});
		};
		st.la.runs.add(run);
		try {
			if (!facts || !encoder) return done({skipped: 'unsupported:no-facts'});
			if (st.rules !== 'open' && !st.seats[m.s]) return done({skipped: 'unsupported:closed'}); // neutral inputs: no guesses
			const {name, table, odds} = inputsOf(st, m.s);
			const text = textOf(st, m.s, name);
			run.search = open({calc, encoder, table, odds, hideNames: !!st.hidden, evaluate: rows => ask(run, rows)})
				.run(text, {...st.la.cfg[m.s], cand: m.cand, prior: m.prior || null, value: m.value, seed: m.seed});
			run.search.then(done).catch(failed);
		} catch (e) {
			failed(e);
		}
	}

	function on(m) {
		if (m.t === 'la') return look(m);
		const x = waiting.get(m.id);
		if (!x || x.run.m.q !== m.q) return; // its run is over (budget, an error, a discarded game)
		waiting.delete(m.id);
		x.resolve({v: m.v, top: m.top});
	}

	function hold(st, msg) {
		if (!st.la.runs.size) return false;
		st.la.held = msg;
		return true;
	}

	function drop(st) {
		for (const run of st.la.runs) {
			run.dead = true;
			if (run.search) run.search.abort();
		}
		st.la.runs.clear();
	}

	return {start, on, hold, drop};
}

module.exports = {fromGame, newShadow, forWorker};
