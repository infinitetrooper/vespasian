'use strict';
// Check 4.28a: the Rust encoder equals the Python encoder, byte for byte, on real games (docs/verification/phase-4.md,
// "Rust encoder"). Test machinery; never part of the decision path.
//
//   node engine/tools/encoder_identity.js --positions N --seed S [--rules both|open|closed|believed] [--reshuffleEvery K]
//        [--odds DIR] [--player MODULE] [--python PATH] [--progressPath P --check C --progressEveryS 60] [--maxDiffs 20]
//
// Plays random-bot games exactly as the worker sets them up and, at every decision of both seats, encodes the
// deciding player's position with BOTH encoders and compares the arrays Python would receive:
//   - teams from the Phase 4 generator (engine/src/teamgen), shuffled per game from the game seed with the worker's
//     own shuffle (engine/src/shuffle.js gameShuffle: team order and every set's move order);
//   - rules: 'both' (default) alternates open and closed sheets game by game;
//   - rules 'believed' (MD V2, docs/v2-plan.md 2.5 and 2.6): closed games whose observations carry beliefs. Each seat is
//     a player that sees its own lines (without a team sheet) and requests only; it gives the observation, the options and
//     the facts of the believed sheet. By default the player is the BotPlayer with its own beliefs; --player names a
//     module with player({side, team, odds, calc, factPath, table}) and loadOdds(file) instead (tests/v2/believed_play.js).
//     --odds: the folder of the pack and its two odds files (default: the tests' tiny pack). Teams come from the Phase 4
//     generator and from the pack in turn. An observation without a belief is an error, not a position;
//   - names hidden for the whole game when the encoder's per-game draw says so (hidesNames(gameSeed, 'training'),
//     the same draw as vespasian/encoder/names.py), so about 25% of games are encoded with names hidden;
//   - the Rust side gets what the worker gives it: obs4 (engine/src/obs4) and options4 as JSON text, and the facts
//     as the calculator's own JSON text (FactSession.decide(...).text, uncached, with in-game narrowing);
//   - the Python side (vespasian/rsenc/peer.py, one child process) parses the same three texts, puts the facts into
//     obs4, encodes with vespasian.encoder.Encoder4 (the answer key, hide_names as drawn), decodes the Rust wire block
//     with vespasian.rsenc.wire (what the bridge does) and compares every tensor and mask: dtype, shape and bytes.
//     A position refused by one encoder and not the other is a difference; refused by both is counted apart.
//   - every K-th decision (--reshuffleEvery, default 10; 0 = never) is also compared after
//     vespasian.encoder.shuffle_position (4.26b's reordering of both sides' Pokémon and moves, Python's own seeded
//     draw): the peer reorders, and both encoders encode the reordered position.
// `positions` counts decisions with more than one legal option (the ones a worker encodes). A forced (single-option)
// decision is handled exactly as the worker handles it (engine/src/worker.js advance / advanceMatch): the choice is
// sent at once and nothing else happens: no view lines are taken, the observer is neither updated nor asked to
// observe, no facts are computed and nothing is encoded (Observer4.observe and FactSession.decide keep state, so
// calling them on forced decisions would let the harness's positions drift from the worker's). Forced decisions are
// counted in `forced` and never compared. The header of every block is compared too: the names-hidden flag and the
// dropped-Illusion count (vespasian.rsenc.client.compare_block).
//
// One JSON summary line on stdout: {positions, forced, variants, games, open, closed, believed, guesses: {item, ability,
//   move: details the observations held as guesses}, hidden, preview,
//   differing_positions, differing_bytes, header_mismatches, dropped_illusion, refusal_mismatches, both_refused,
//   first_diffs, rust_us_per_decision, python_us_per_decision, encoder: info, seed, frozen: {format_id,
//   showdown_commit}, passed}.
// Exit 0 passed, 1 failed, 2 could not run (encoder or peer missing).
//
// Peer protocol (stdin / stdout of the peer, binary): a record = u32 BE length of the rest, u8 type, then fields,
// each a u32 BE length and its bytes.
//   1 COMPARE  [id (decimal), flags (decimal: 1 names hidden, 2 Rust refused, 4 a reshuffled variant), obs4 text,
//              opts text, facts text ('' = obs4's own facts), Rust wire block or Rust's refusal message]
//   2 SHUFFLE  [id, shuffle seed (decimal), obs4 text, opts text, facts text]
//   9 END      []
//   Replies: 3 SHUFFLED [id, obs4 text (facts inside), opts text]; 4 RESULT [id, JSON {differing_bytes, diffs,
//   py_error, rs_error, python_ns}]; 8 SUMMARY [JSON] after END.

const fs = require('node:fs');
const path = require('node:path');
const {spawn} = require('node:child_process');
const {performance} = require('node:perf_hooks');
const {Teams} = require('pokemon-showdown');
const {parseArgs} = require('../src/harness/cli');

const ROOT = path.resolve(__dirname, '..', '..');
const OUTSTANDING = 64;

// ------------------------------------------------------------------------------------------------ peer
class Peer {
	constructor(python) {
		this.p = spawn(python, ['-m', 'vespasian.rsenc.peer'], {cwd: ROOT, stdio: ['pipe', 'pipe', 'inherit']});
		this.buf = Buffer.alloc(0);
		this.waiters = new Map(); // id -> {resolve, reject}
		this.summary = null;
		this.exited = new Promise(res => this.p.on('exit', (code, sig) => {
			for (const w of this.waiters.values()) w.reject(new Error(`the Python peer exited (${code ?? sig}) with replies owed`));
			this.waiters.clear();
			res({code, sig});
		}));
		this.p.on('error', e => {
			for (const w of this.waiters.values()) w.reject(e);
			this.waiters.clear();
		});
		this.p.stdout.on('data', d => this._data(d));
	}

	_data(d) {
		this.buf = Buffer.concat([this.buf, d]);
		for (;;) {
			if (this.buf.length < 4) return;
			const n = this.buf.readUInt32BE(0);
			if (this.buf.length < 4 + n) return;
			const rec = this.buf.subarray(4, 4 + n);
			this.buf = this.buf.subarray(4 + n);
			const type = rec[0];
			const fields = [];
			for (let off = 1; off < rec.length;) {
				const len = rec.readUInt32BE(off);
				fields.push(rec.subarray(off + 4, off + 4 + len));
				off += 4 + len;
			}
			if (type === 8) {
				this.summary = JSON.parse(fields[0].toString('utf8'));
				continue;
			}
			const id = fields[0].toString('utf8');
			const w = this.waiters.get(id);
			if (!w) throw new Error(`peer: a reply for unknown id ${id}`);
			this.waiters.delete(id);
			w.resolve(type === 3 ? {obs4: fields[1].toString('utf8'), opts: fields[2].toString('utf8')}
				: JSON.parse(fields[1].toString('utf8')));
		}
	}

	send(type, id, fields) {
		const parts = [Buffer.from([type])];
		for (const f of [String(id), ...fields]) {
			const b = Buffer.isBuffer(f) ? f : Buffer.from(String(f), 'utf8');
			const h = Buffer.alloc(4);
			h.writeUInt32BE(b.length, 0);
			parts.push(h, b);
		}
		const body = Buffer.concat(parts);
		const head = Buffer.alloc(4);
		head.writeUInt32BE(body.length, 0);
		this.p.stdin.write(Buffer.concat([head, body]));
		return new Promise((resolve, reject) => this.waiters.set(String(id), {resolve, reject}));
	}

	async end() {
		const body = Buffer.from([9]);
		const head = Buffer.alloc(4);
		head.writeUInt32BE(1, 0);
		this.p.stdin.end(Buffer.concat([head, body]));
		const ex = await this.exited;
		if (ex.code !== 0) throw new Error(`the Python peer exited with ${ex.code ?? ex.sig}`);
		return this.summary;
	}
}

/** The facts every position gets: the workers' fact path, in the mode the workers use. */
function factSession() {
	const {FactSession} = require('../src/calc/session');
	const mode = require('../src/calc/mode').calcMode();
	return new FactSession({calc: require('../src/calc/binding').load({mode}), costCounters: false});
}

// ------------------------------------------------------------------------------------------------ games
function teamSource(seed) {
	const {TeamGenerator} = require('../src/teamgen');
	const g = new TeamGenerator({seed});
	return () => {
		const t = g.next();
		const team = t && t.team ? t.team : t;
		return typeof team === 'string' ? team : Teams.pack(team);
	};
}

function defaultPython() {
	if (process.env.VESPASIAN_PYTHON) return process.env.VESPASIAN_PYTHON;
	const venv = path.join(ROOT, '.venv', 'bin', 'python');
	return fs.existsSync(venv) ? venv : 'python3';
}

/** What the seats of a believed game need, loaded once: see the header. */
function believedPlayers(dir, module) {
	const {factPath, loadCalc} = require('../src/bot/factpath');
	const fp = factPath();
	const table = fp.odds.loadTable(path.join(dir, 'buckets.json.gz'));
	const calc = loadCalc(require('../src/calc/mode').calcMode());
	const sets = path.join(dir, 'sets.json.gz');
	if (module) {
		const m = require(path.resolve(module));
		const odds = m.loadOdds(sets);
		return (side, team) => m.player({side, team, odds, calc, factPath: fp, table});
	}
	const {BotPlayer} = require('../src/bot/pipeline');
	const odds = require('../src/belief').loadSetOdds(sets);
	return (side, team) => {
		const bot = new BotPlayer({side, team, rules: 'closed', calc, factPath: fp, table, beliefs: {odds}});
		return {
			feed: lines => bot.feed(lines),
			decide(request, refused) {
				const d = bot.decide(request, {refused});
				return d.n <= 1 ? {n: d.n} : {n: d.n, obs4: JSON.stringify(d.obs4), opts: JSON.stringify(d.opts4), facts: d.facts};
			},
			chose: (choice, request) => bot.chose(choice, request),
		};
	};
}

async function run({positions, seed, rules = 'both', odds = path.join(ROOT, 'tests/v2/fixtures/tiny-pack'), player = null, reshuffleEvery = 10, python = defaultPython(),
	progressPath = null, check = '4.28a', progressEveryS = 60, maxDiffs = 20}) {
	if (!Number.isInteger(positions) || positions < 1) throw new Error('--positions must be a positive integer');
	if (!Number.isInteger(seed)) throw new Error('--seed must be an integer');
	if (!['both', 'open', 'closed', 'believed'].includes(rules)) throw new Error('--rules must be both, open, closed or believed');
	let enc;
	try {
		enc = require('../src/encoder4').load();
	} catch (e) {
		throw Object.assign(new Error(`the Rust encoder is not available: ${e.message.split('\n')[0]}`), {exit: 2});
	}
	const {Game} = require('../src/game');
	const {Rng} = require('../src/rng');
	const {RandomBot} = require('../src/bots/random');
	const {decide} = require('../src/decide');
	const {Observer4, options4} = require('../src/obs4');
	const {gameShuffle} = require('../src/shuffle');
	const {FORMAT_ID} = require('../src/config');
	const {installedShowdownCommit} = require('../src/format');
	const believed = rules === 'believed';
	const facts = believed ? null : factSession();
	const makePlayer = believed ? believedPlayers(path.resolve(odds), player) : null;
	const prog = progressPath ? new (require('../src/calc/progress').ProgressWriter)(progressPath,
		{check, runSeed: seed, target: positions, buildHash: enc.info.buildHash, everyS: progressEveryS}) : null;

	const peer = new Peer(python);
	const r = {positions: 0, forced: 0, variants: 0, games: 0, open: 0, closed: 0, believed: 0,
		guesses: {item: 0, ability: 0, move: 0}, hidden: 0, preview: 0,
		differing_positions: 0, differing_bytes: 0, header_mismatches: 0, dropped_illusion: 0, refusal_mismatches: 0,
		both_refused: 0, first_diffs: [],
		rust_ns: 0, python_ns: 0, facts_calls: 0};
	const pending = new Set();
	let nextId = 0;
	const tally = (res, ctx) => {
		r.python_ns += res.python_ns || 0;
		const pyErr = res.py_error || null;
		const rsErr = res.rs_error || null;
		if (pyErr && rsErr) r.both_refused++;
		else if (pyErr || rsErr) r.refusal_mismatches++;
		r.header_mismatches += res.header_mismatches || 0;
		r.dropped_illusion += res.dropped_illusion || 0;
		if (res.differing_bytes > 0 || res.header_mismatches > 0 || (!!pyErr !== !!rsErr)) {
			r.differing_positions++;
			r.differing_bytes += res.differing_bytes || 0;
			if (r.first_diffs.length < maxDiffs) r.first_diffs.push({...ctx, diffs: res.diffs, py_error: pyErr, rs_error: rsErr});
		}
	};
	const compare = (ctx, hidden, obsText, optsText, factsText) => {
		let block = null, rsErr = null;
		const t = performance.now();
		try {
			block = enc.encodeText(obsText, optsText, factsText, hidden);
		} catch (e) {
			rsErr = String(e.message || e);
		}
		r.rust_ns += Math.round((performance.now() - t) * 1e6);
		const flags = (hidden ? 1 : 0) | (rsErr ? 2 : 0) | (ctx.variant ? 4 : 0);
		const id = nextId++;
		const p = peer.send(1, id, [String(flags), obsText, optsText, factsText || '', rsErr ? rsErr : block])
			.then(res => {
				pending.delete(p);
				tally(res, ctx);
			});
		pending.add(p);
		return p;
	};

	const rng = new Rng(seed >>> 0);
	const drawTeam = teamSource(rng.u32());
	let packTeam = null;
	if (believed) {
		const {TeamGenerator} = require('../src/teamgen');
		const {loadSource} = require('../src/teamgen/pack');
		const g = new TeamGenerator({seed: rng.u32(), source: loadSource(`pack:${path.resolve(odds, 'pack.json.gz')}`)});
		packTeam = () => {
			const t = g.next().team;
			return typeof t === 'string' ? t : Teams.pack(t);
		};
	}
	const nextTeam = () => (packTeam && k % 2 ? packTeam() : drawTeam());
	let k = 0;
	let decisionsSeen = 0;
	while (r.positions < positions) {
		const gameSeed = rng.u32();
		const sheet = rules === 'both' ? (k % 2 === 0 ? 'open' : 'closed') : rules;
		const hidden = enc.hidesNames(String(gameSeed), 'training');
		const teams = gameShuffle({p1: nextTeam(), p2: nextTeam()}, gameSeed);
		const g = new Game({gameId: `id${k}`, seed: gameSeed, teams});
		if (facts) facts.startGame(g);
		const seats = believed ? {p1: makePlayer('p1', teams.p1), p2: makePlayer('p2', teams.p2)} : null;
		const ob = seats ? null : {p1: new Observer4('p1', {rules: sheet}), p2: new Observer4('p2', {rules: sheet})};
		const from = {p1: 0, p2: 0};
		const bots = {p1: new RandomBot({seed: rng.u32()}), p2: new RandomBot({seed: rng.u32()})};
		r.games++;
		let n = 0;
		while (!g.ended && n < 5000 && r.positions < positions) {
			for (const side of g.waiting()) {
				const {request, legal} = g.requestAndLegal(side);
				let seen = null;
				if (seats) {
					const shown = g.viewLines(side, from[side]);
					from[side] += shown.length;
					seats[side].feed(shown.filter(l => !l.startsWith('|showteam|')));
					seen = seats[side].decide(request, g._refused ? g._refused[side] : []);
					if (seen.n !== legal.actions.length) throw new Error(`game ${gameSeed}: the player sees ${seen.n} options, not ${legal.actions.length}`);
				}
				if (legal.actions.length === 1) {
					// as the worker: the only option is sent at once; nothing is observed, computed or encoded
					g.choose(side, legal.actions[0].choice);
					if (seats) seats[side].chose(legal.actions[0].choice, request);
					r.forced++;
					n++;
					break; // the battle may have moved on: look again (as the worker does)
				}
				const factsText = seats ? seen.facts : facts.decide(g, side).text;
				r.facts_calls++;
				let obs4;
				if (seats) {
					obs4 = JSON.parse(seen.obs4);
					if (!obs4.opp.some(m => m.belief)) throw new Error(`game ${gameSeed}: an observation without a belief`);
					for (const m of obs4.opp) {
						if (!m.belief) continue;
						if (m.item === null) r.guesses.item++;
						if (m.ability === null) r.guesses.ability++;
						r.guesses.move += m.belief.moves.length;
					}
				} else {
					const lines = g.viewLines(side, from[side]);
					from[side] += lines.length;
					ob[side].update(lines);
					obs4 = ob[side].observe(request, {facts: null});
				}

				const ctx = {game: k, gameSeed, side, turn: obs4.turn, preview: !!obs4.preview, rules: sheet, hidden, n};
				const obsText = JSON.stringify(obs4);
				const optsText = seats ? seen.opts : JSON.stringify(options4(legal));
				compare(ctx, hidden, obsText, optsText, factsText);
				r.positions++;
				r[sheet]++;
				if (hidden) r.hidden++;
				if (obs4.preview) r.preview++;
				decisionsSeen++;
				if (reshuffleEvery > 0 && decisionsSeen % reshuffleEvery === 0) {
					const sid = nextId++;
					const sh = await peer.send(2, sid, [String((Math.imul(seed >>> 0, 1000003) + decisionsSeen) >>> 0), obsText, optsText,
						factsText]);
					r.variants++;
					compare({...ctx, variant: true}, hidden, sh.obs4, sh.opts, null);
				}
				while (pending.size >= OUTSTANDING) await Promise.race(pending);
				if (prog) prog.update(r.positions, {mismatches: r.differing_positions});
				const d = decide(g, side, bots[side]);
				if (seats) seats[side].chose(d.choice, request);
				n++;
			}
		}
		if (facts) facts.endGame(g);
		k++;
	}
	await Promise.all(pending);
	const peerSummary = await peer.end();
	if (prog) prog.close(r.positions, {mismatches: r.differing_positions});
	const compared = r.positions + r.variants;
	const out = {
		...r, rust_us_per_decision: compared ? r.rust_ns / compared / 1000 : 0,
		python_us_per_decision: compared ? r.python_ns / compared / 1000 : 0, compared, peer: peerSummary,
		encoder: enc.info, seed, rules, reshuffleEvery,
		frozen: {format_id: FORMAT_ID, showdown_commit: installedShowdownCommit(ROOT)},
	};
	delete out.rust_ns;
	delete out.python_ns;
	out.passed = out.positions >= positions && out.differing_positions === 0 && out.differing_bytes === 0 &&
		out.header_mismatches === 0 && out.refusal_mismatches === 0 && !!peerSummary && peerSummary.compared === compared;
	return out;
}

if (require.main === module) {
	let a;
	try {
		a = parseArgs(process.argv.slice(2));
	} catch (e) {
		process.stderr.write(`${e.message}\n`);
		process.exit(2);
	}
	run({positions: a.positions, seed: a.seed, rules: a.rules || 'both', ...(a.odds ? {odds: a.odds} : {}), player: a.player || null,
		reshuffleEvery: a.reshuffleEvery === undefined ? 10 : a.reshuffleEvery, python: a.python || defaultPython(),
		progressPath: a.progressPath || null, check: a.check || '4.28a', progressEveryS: a.progressEveryS || 60,
		maxDiffs: a.maxDiffs || 20})
		.then(out => {
			process.stdout.write(`${JSON.stringify(out)}\n`);
			process.exit(out.passed ? 0 : 1);
		})
		.catch(e => {
			process.stderr.write(`${e.stack || e.message}\n`);
			process.exit(e.exit || 2);
		});
}

module.exports = {run, factSession};
