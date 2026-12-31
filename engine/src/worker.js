'use strict';
// Simulator worker (checks 1.5, 1.7): a TCP client of the Python bridge (vespasian/bridge/server.py).
//
// usage: node engine/src/worker.js '<json config>'
//   config: {mode: 'play' | 'echo' | 'match', worker (index 0-7), gen (incarnation of that slot), host, port,
//            seed (32-bit integer), games (games or echo slots in flight), teams (team pool size, play),
//            quota (echo: requests to issue), fault (echo: null | 'drop' | 'duplicate' | 'crosswire'),
//            faultEvery (echo, default 1000), lostMs (a request with no reply after this long is lost),
//            statsEveryMs (default 1000), watchdogMs (play: per-game wall-clock watchdog, default 60000; 600000
//            with facts),
//            facts (Phase 3, optional): {mode: 'production' | 'verify', addon?, manifest?},
//            obs4 (Phase 4, optional, play mode): {rules: 'open' | 'closed'},
//            encoder (Phase 4, optional, play and match modes): {rules: 'open' | 'closed', purpose: 'training' |
//            'evaluation', echo: bool}},
//            eventShortcut (optional, play and match modes): 'on' (default) | 'off' | 'check',
//            countSteps (Phase 5, optional, match mode with games: 1): end frames carry steps, copies and record,
//            profiles, defaultProfile (V2, optional, match mode with encoder and facts): {name: {buckets, sets, closed}} and
//            a name (engine/src/profiles.js)
//   obs4 (check 4.16, the encoder in the decision path): the team pool comes from the Phase 4 generator
//   (engine/src/teamgen) and every decide frame also carries `obs4` (engine/src/obs4: the deciding player's
//   observation, built from its own view lines and request, with facts: null; the facts travel once, in the
//   frame's `facts` field, and Python puts them back before encoding) and `opts4` (options4: the structured legal
//   list with choice strings). vespasian/bench/throughput4.py encodes both with the Phase 4 encoder.
//   facts: the fact calculator (engine/src/calc/binding.js) is loaded at start-up, before the worker connects or
//   plays anything. If it cannot be loaded the worker writes a clear message naming the fact calculator and the
//   cause to stderr and exits with code 4: it never plays on without facts (check 3.17d).
//   Play mode with facts (U12, check 3.7): every decision with more than one legal option carries the deciding
//   player's facts, the whole C10/C11 scope computed here, uncached (engine/src/calc/session.js: the state
//   reader, the calculator, the in-game narrowing of both players), in the decide frame's `facts` field
//   (engine/src/calc/wire.js). The counters gain factDecisions and factErrors, and each stats frame carries
//   `facts`: the session's counters (fact count, 'not computed' count, the cost split in nanoseconds).
//   An error while computing facts discards the game as a crash (counted in factErrors): a decision never
//   goes out without its facts.
//   encoder (check 4.28, decisions.md "Phase 4 encoder in Rust, inside the game workers"): implies obs4 (the Phase 4
//   team generator and observer, with encoder.rules). The Rust encoder (engine/src/encoder4) is loaded at start-up
//   like the calculator (a failure: exit 4, nothing played). Every decide frame is a binary 'VESB' frame: a JSON head
//   {t, w, g, s, q, f, kind, n, hidden} and the wire block (the decision's finished arrays). Names are hidden for a
//   whole game when hidesNames(game seed, purpose) says so (evaluation never). With echo (tests and identity runs
//   only) the head also carries gs (the game seed), obs4, opts4 and facts; without it no observation, option list,
//   view, request, legal-action list or facts cross the bridge. The hello frame carries encoder: its info (schema
//   identity and build), so the bridge can refuse a worker whose schema differs. A position the encoder refuses
//   discards the game as a crash (counted in encodeErrors); the counters gain encodeCalls and encodeNs (the Rust
//   encode calls and their nanoseconds, measured inside the add-on).
//   encoder in match mode (self-play, training and evaluation games): the game frame's teams are shuffled first
//   (shuffle: gameShuffle from the game seed, as without the encoder), then every 'py' side gets a Phase 4 observer
//   (Observer4) instead of Phase 2's, and its decisions with more than one option are encoded in Rust from the
//   shuffled game's observation, exactly as in play mode. With facts in the config the worker also runs a fact session
//   (engine/src/calc/session.js) for these games, so the facts go into the arrays. The game frame may carry purpose
//   ('training' | 'evaluation') and rules ('open' | 'closed') for that game; without them the config's encoder values
//   apply. Names are hidden for the whole game when hidesNames(game frame seed, purpose) says so. Decide frames are
//   'VESB' frames with the head {t, w, g, s, q, f, kind, rq, n, hidden} (echo adds gs, obs4, opts4 and facts); no
//   observation, option list, view, request, legal-action list or facts cross the bridge. Bot sides and forced
//   decisions are unchanged (never encoded, never bridged). Trace entries of choices Python answered gain a: the
//   index Python sent (so the trajectory builder can check answers and read labels without the legal lists).
//   Phase 5 (decisions.md "Phase 5 opponent-prediction arrays from Rust frames"): in match mode with the encoder every
//   decide head also carries tk, the 12 token keys of the deciding player's observation in the encoder's token order
//   ('own:<key>' for its own Pokémon 0-5, 'opp:<key>' for the opponent's, '' for an empty token; key = base species
//   id), so Python can move the opponent's options into the learner's tokens (vespasian/model5/opp.py).
//   readback (check 9.11): with the environment variable VESPASIAN_READBACK_DIR set (the Phase 9 soak sets it on the
//   supervisor; every worker of the run inherits it), the worker loads engine/src/readback.js and writes what it
//   really runs to DIR/worker-<w>-gen<gen>-pid<pid>.json every 60 s and at its stop: the format id read back from
//   each running battle, the calculator build it loaded and its manifest check, and the calls into Showdown's own
//   damage function while the fact session runs (must be 0). Counters only; without the variable nothing changes.
//   eventShortcut ('on' (the default) | 'off' | 'check'; play and match modes; decisions.md "Showdown event lookup speed
//   work"): whether Showdown finds an event's handlers through engine/src/eventshortcut.js. The handlers are the same
//   either way; 'check' (tests) compares them at every event, and a difference discards the game as a crash. The ready
//   frame carries the mode in use. An unknown mode: exit 4, nothing played.
//   look-ahead (docs/think-ahead-plan.md 4.5; match mode with the encoder and facts): a game frame with
//   la: {p1: settings or null, p2: ...} turns it on for those seats. The frames `la`, `la_val` (from Python), `la_eval` and
//   `la_done` (to Python) are handled by engine/src/lookahead_seam.js, which is loaded at the first such game and never
//   before. `advice` look-aheads run beside the game; its end frame waits for them. With countSteps such a game's end frame
//   counts its own battle's steps and copies, and la: {battles, steps} those of the simulated ones.
//   countSteps (check 5.12b/c; match mode, one game in flight: config games must be 1, else the worker exits with code
//   4): every end frame also carries steps (engine steps the worker process made during that game: Battle
//   commitChoices calls, on any Battle object), copies (Battle objects other than the game's own, Battle.fromJSON and
//   Battle.prototype.toJSON calls during the game) and record (the game's replay record), counted by
//   engine/src/stepcount.js, the same counter engine/tools/steps5.js uses when it replays the record.
//   profiles (docs/v2-plan.md 2.7): the game frame may carry inputs: {p1, p2}, the profile of each player (default:
//   defaultProfile). In an open game each player's facts and narrowing use its own profile's spread odds. In a closed game
//   a player whose profile says closed: 'believed' is served by the bot's own reader of the lines (BelievedSeat), one that
//   says 'neutral' as without profiles. Its decide frames have the same head, and echo shows what that reader made. The
//   stats frames gain closed: {decisions, ns, narrowingErrors} (those players' decisions with more than one option, the
//   time their inputs took, and their narrowing's errors in ended games). Without profiles nothing is different, and
//   a game frame with inputs is refused.
//
// Frames (engine/src/protocol.js). Worker -> Python:
//   {t:'hello', w, gen, pid, mode}            once, on connect
//   {t:'ready', w, gen, setupMs, teamStats, eventShortcut?}   after the team pool is built (play) / at once (echo)
//   {t:'begin', w, g}                         a game started (play)
//   {t:'decide', w, g, s, q, f, kind, view, request, actions}
//        a decision with more than one legal option. q is a sequence number unique within this worker
//        incarnation (strictly increasing); f = decisions answered locally (one legal option) since this
//        worker's previous frame; view = the player's new view lines since its previous decide for this
//        game; request = Showdown's request for that side (what the player is shown); actions = the legal
//        list's choice strings. (Echo mode sends the same shape with synthetic content.)
//   {t:'end', w, g, f, reason, result, decisions}   a game finished ('win'|'tie'|'turncap') or was
//        discarded ('crash'|'hang'|'lost')
//   {t:'stats', w, gen, f, c, rss, heapUsed, heapTotal, external, sockBuffered, pending, games, resolved}
//                                             every statsEveryMs; c = cumulative counters; the rest are
//                                             memory and queue sizes (diagnostics for check 1.7b)
//   {t:'done', w, gen, f, c}                  echo: every request issued has been answered or declared lost
//
// Mode 'match' (Phase 2): Python chooses every game. Differences from 'play':
//   Python -> worker {t:'game', g, seed, teams: {p1, p2} (packed), players: {p1, p2} each 'py' | 'random' |
//        'maxdamage', botSeeds: {p1, p2}, shuffle, record?}; the game starts at once (or at 'go' if it
//        arrived before). shuffle: team order and each Pokémon's move order are shuffled from the game seed.
//   worker -> Python {t:'begin', w, g};
//     {t:'decide', w, g, s, q, f, kind, rq, view, obs, opts, actions, request} only for 'py' sides with more
//        than one option; rq = the decision round (game.js roundOf); obs = engine/src/obs.js's observation
//        of that side; opts[i] = the structured form of actions[i] (engine/src/opts.js);
//     {t:'end', w, g, f, reason, result, decisions, trace: [{s, rq, choice, outcome, forced, q}], record?}
//        trace = every choice either side sent, in order (bots' and forced ones too; q is set only for
//        choices Python answered); record = the game's replay record when the game frame asked for it.
//   Bots: Phase 1's random bot and max-damage bot (with the production spreads provider, engine/src/
//   spreads.js), seeded from botSeeds. A bot or forced decision never crosses the bridge.
//   lostMs defaults to 600000 and watchdogMs to 1800000 in this mode (Python may pause its answers, e.g.
//   while it trains); both can be set in the config.
// Python -> worker:
//   {t:'go'}                                  start (play: games; echo: requests; match: scheduled games)
//   {t:'act', w, g, s, q, a}                  the reply to decide q: index a into its actions
//   {t:'stop'}                                finish: send final stats and exit
//
// Every reply is checked against the outstanding request with the same q: its game id and side must
// match and its index must be in range. No outstanding request with that q: 'duplicated' if q was
// answered before, otherwise 'crosswired'. Wrong game or side: 'crosswired'. A request with no reply
// after lostMs: 'lost' (play: its game is discarded).
//
// Decisions are counted as Phase 0 counted S0 (tools/phase0/inv05_worker.js): every choice sent to the
// battle by either side, forced (single-option) ones and refused attempts included. Forced decisions
// are answered here and never cross the bridge (agreed default); `bridged` counts the others.
//
// Echo mode planted faults (negative controls for check 1.5c), applied to the reply path once per
// faultEvery replies: 'drop' discards a reply; 'duplicate' processes a reply twice; 'crosswire' hands a
// reply to another outstanding game.

const net = require('net');
const {performance} = require('perf_hooks');
const {encode, encodeBody, encodeBodyWithBlock, FrameDecoder} = require('./protocol');

const cfg = JSON.parse(process.argv[2] || '{}');
const W = cfg.worker | 0;
const GEN = cfg.gen | 0;
const MODE = cfg.mode || 'play';
const IN_FLIGHT = cfg.games || 32;
const LOST_MS = cfg.lostMs || (MODE === 'echo' ? 5000 : MODE === 'match' ? 600000 : 30000);
const STATS_MS = cfg.statsEveryMs || 1000;
// play mode with facts (U12): a game runs about 10 times longer in wall-clock time (32 games share the worker), so
// the hang watchdog's default is 10 minutes instead of 1 (a 150-turn game took over 60 s and was discarded as a hang)
const WATCHDOG_MS = cfg.watchdogMs || (MODE === 'match' ? 1800000 : cfg.facts ? 600000 : 60000);
const FAULT = cfg.fault || null;
const FAULT_EVERY = cfg.faultEvery || 1000;
const MAX_DECISIONS_PER_GAME = 20000;
const ENC4 = (MODE === 'play' || MODE === 'match') && cfg.encoder ? cfg.encoder : null;
const COUNT_STEPS = MODE === 'match' && !!cfg.countSteps;
let STEPS = null; // engine/src/stepcount.js, with COUNT_STEPS
let LA = null; // the look-ahead, from the first game that uses it
const OBS4 = MODE === 'play' && (cfg.obs4 || ENC4) ? (cfg.obs4 || {rules: ENC4.rules || 'open'}) : null;
let ENCODER = null; // the Rust encoder handle (engine/src/encoder4), with ENC4
let Observer4 = null, options4 = null;
let PROFILES = null; // engine/src/profiles.js, with cfg.profiles
const CLOSED = {decisions: 0, ns: 0, narrowingErrors: 0};

const C = {
	decisions: 0, forced: 0, bridged: 0, refusedUnavailable: 0, refusedInvalid: 0,
	gamesStarted: 0, gamesFinished: 0, draws: 0, turncaps: 0, crashes: 0, hangs: 0,
	issued: 0, replies: 0, ok: 0, lost: 0, duplicated: 0, crosswired: 0, badIndex: 0, faultsPlanted: 0,
	factDecisions: 0, factErrors: 0, encodeErrors: 0, encodeCalls: 0, encodeNs: 0,
};
let forcedSinceFrame = 0;
let q = 0;
const pending = new Map(); // q -> {g, s, sentAt, n, ...}
const resolved = new Map(); // recently answered q -> {g, s} (bounded; for duplicate vs cross-wired)
const RESOLVED_KEEP = 65536;
let sock = null;
let running = false;
let stopping = false;
const outQueue = [];
let flushScheduled = false;

// ------------------------------------------------------------------ socket
// factsText: the decide frame's `facts` as JSON text, written by the calculator (U12); it goes into the frame as it
// is, as the last field (the same object JSON.stringify would write with msg.facts set)
function send(obj, factsText = null) {
	if (obj.t !== 'hello') {
		obj.f = forcedSinceFrame;
		forcedSinceFrame = 0;
	}
	if (factsText === null) {
		outQueue.push(encode(obj));
	} else {
		const head = JSON.stringify(obj);
		outQueue.push(encodeBody(`${head.slice(0, -1)},"facts":${factsText}}`));
	}
	if (!flushScheduled) {
		flushScheduled = true;
		setImmediate(flush);
	}
}
// a 'VESB' frame: obj's JSON (factsText spliced in as above) as the head, and the wire block
function sendBlock(obj, block, factsText = null) {
	obj.f = forcedSinceFrame;
	forcedSinceFrame = 0;
	const head = JSON.stringify(obj);
	outQueue.push(encodeBodyWithBlock(factsText === null ? head : `${head.slice(0, -1)},"facts":${factsText}}`, block));
	if (!flushScheduled) {
		flushScheduled = true;
		setImmediate(flush);
	}
}
function flush() {
	flushScheduled = false;
	if (!outQueue.length || !sock) return;
	const buf = outQueue.length === 1 ? outQueue[0] : Buffer.concat(outQueue);
	outQueue.length = 0;
	sock.write(buf);
}

function sendStats(t = 'stats') {
	const m = process.memoryUsage();
	const msg = {t, w: W, gen: GEN, c: {...C}, rss: m.rss, heapUsed: m.heapUsed, heapTotal: m.heapTotal,
		external: m.external, sockBuffered: sock ? sock.writableLength : 0, pending: pending.size,
		games: games.size, resolved: resolved.size};
	if (FACTS) msg.facts = FACTS.countersWith([...games.values()].map(x => x.game).filter(Boolean));
	if (PROFILES) msg.closed = {...CLOSED};
	if (ENCODER) {
		const {calls, ns} = ENCODER.encodeTake();
		C.encodeCalls += calls;
		C.encodeNs += ns;
		msg.c.encodeCalls = C.encodeCalls;
		msg.c.encodeNs = C.encodeNs;
	}
	send(msg);
}

function finishAndExit(code = 0) {
	stopping = true;
	running = false;
	if (RB) RB.write();
	sendStats('stats');
	flush();
	if (sock) sock.end(() => process.exit(code));
	setTimeout(() => process.exit(code), 2000).unref();
}

// ------------------------------------------------------------------ reply checking (both modes)
function takeReply(m) {
	C.replies++;
	const p = pending.get(m.q);
	if (!p) {
		// No outstanding request with this q. A second reply to a request already answered (same game
		// and side) is duplicated; anything else (another game's ids, or a q never issued) is cross-wired.
		// Past the bounded memory, any q already issued counts as duplicated.
		const r = resolved.get(m.q);
		if (r) {
			if (r.g === m.g && r.s === m.s) C.duplicated++;
			else C.crosswired++;
		} else if (Number.isInteger(m.q) && m.q >= 1 && m.q <= q) {
			C.duplicated++;
		} else {
			C.crosswired++;
		}
		return null;
	}
	if (p.g !== m.g || p.s !== m.s || m.w !== W) {
		C.crosswired++;
		return null;
	}
	if (!(Number.isInteger(m.a) && m.a >= 0 && m.a < p.n)) {
		C.badIndex++;
		return null;
	}
	pending.delete(m.q);
	resolved.set(m.q, {g: p.g, s: p.s});
	if (resolved.size > RESOLVED_KEEP) resolved.delete(resolved.keys().next().value);
	C.ok++;
	return p;
}

// ------------------------------------------------------------------ echo mode
let echoSlots = null;
let faultCounter = 0;
let doneSent = false;

function echoIssue(slot) {
	if (!running || C.issued >= cfg.quota) return;
	const n = 2 + ((slot.k * 7 + C.issued) % 63);
	const actions = [];
	for (let i = 0; i < n; i++) actions.push(`move ${1 + (i % 4)} ${1 + (i % 2)}, move ${1 + ((i >> 2) % 4)} ${-1 - (i % 2)}`);
	const myQ = ++q;
	slot.gen++;
	const g = `e${W}.${GEN}.${slot.k}.${slot.gen}`;
	const s = (slot.gen & 1) ? 'p1' : 'p2';
	pending.set(myQ, {g, s, n, sentAt: performance.now(), slot});
	C.issued++;
	send({t: 'decide', w: W, g, s, q: myQ, kind: 'move', view: [`|echo|${W}|${myQ}`],
		request: {echo: true, rqid: myQ, side: {id: s}}, actions});
}

function echoMaybeDone() {
	if (!doneSent && C.issued >= cfg.quota && pending.size === 0) {
		doneSent = true;
		send({t: 'done', w: W, gen: GEN, c: {...C}});
	}
}

function echoOnReply(m) {
	faultCounter++;
	const planted = FAULT && faultCounter % FAULT_EVERY === FAULT_EVERY >> 1;
	if (planted) {
		C.faultsPlanted++;
		if (FAULT === 'drop') return; // the reply never arrives
		if (FAULT === 'duplicate') echoHandle(m); // the same reply arrives twice
		if (FAULT === 'crosswire') {
			// the reply is handed to a different outstanding game
			for (const [oq, p] of pending) {
				if (oq !== m.q) { m = {...m, g: p.g, s: p.s}; break; }
			}
		}
	}
	echoHandle(m);
}
function echoHandle(m) {
	const p = takeReply(m);
	if (p) echoIssue(p.slot);
	echoMaybeDone();
}

function echoStart() {
	echoSlots = [];
	for (let k = 0; k < IN_FLIGHT; k++) echoSlots.push({k, gen: 0});
	for (const slot of echoSlots) echoIssue(slot);
	echoMaybeDone();
}

// ------------------------------------------------------------------ play mode
let Game, TeamSource, Rng, Teams;
let pool = null;
let rng = null;
let gameCounter = 0;
const games = new Map(); // gameId -> state

function setupPlay() {
	const t0 = performance.now();
	({Game} = require('./game'));
	({TeamSource} = require('./teams'));
	({Rng} = require('./rng'));
	({Teams} = require('pokemon-showdown'));
	rng = new Rng(cfg.seed >>> 0);
	const teamSeed = (cfg.seed ^ 0x5bd1e995) >>> 0;
	let src;
	if (OBS4) {
		({Observer4, options4} = require('./obs4'));
		const {TeamGenerator} = require('./teamgen');
		const gen = new TeamGenerator({seed: teamSeed});
		src = {next: () => gen.next().team, get stats() { return gen.stats; }};
	} else {
		src = new TeamSource({seed: teamSeed});
	}
	pool = [];
	const nTeams = cfg.teams || 100;
	for (let i = 0; i < nTeams; i++) pool.push(Teams.pack(src.next()));
	return {setupMs: performance.now() - t0, teamStats: src.stats};
}

function newGame() {
	if (!running) return;
	const a = rng.int(pool.length);
	let b = rng.int(pool.length - 1);
	if (b >= a) b++;
	const gameId = `${W}.${GEN}.${++gameCounter}`;
	const st = {gameId, game: null, pending: {p1: null, p2: null}, viewFrom: {p1: 0, p2: 0},
		decisions: 0, startedAt: performance.now()};
	try {
		st.seed = rng.u32();
		st.game = new Game({gameId, seed: st.seed, teams: {p1: pool[a], p2: pool[b]}});
	} catch (e) {
		C.crashes++;
		process.stderr.write(`worker ${W}: game ${gameId} failed to start: ${e.stack}\n`);
		setImmediate(newGame);
		return;
	}
	if (FACTS) FACTS.startGame(st.game);
	if (OBS4) st.ob = {p1: new Observer4('p1', {rules: OBS4.rules || 'open'}), p2: new Observer4('p2', {rules: OBS4.rules || 'open'})};
	if (ENCODER) st.hidden = ENCODER.hidesNames(st.seed, ENC4.purpose || 'training');
	games.set(gameId, st);
	if (RB) RB.noteGame(st.game);
	C.gamesStarted++;
	send({t: 'begin', w: W, g: gameId});
	advance(st);
}

function discard(st, reason, why = '') {
	if (!games.has(st.gameId)) return;
	if (reason === 'crash' || reason === 'hang') {
		// Logged with its replay record (seed, teams, choices), so the game can be replayed [A14].
		let rec = null;
		try { rec = st.game && st.game.record(); } catch (e) { rec = `record failed: ${e.message}`; }
		process.stderr.write(`worker ${W}: game ${st.gameId} discarded (${reason}${why ? ': ' + why : ''}) ` +
			`${JSON.stringify(rec)}\n`);
	}
	games.delete(st.gameId);
	if (FACTS && st.game) FACTS.endGame(st.game);
	for (const s of ['p1', 'p2']) if (st.pending[s] !== null) pending.delete(st.pending[s]);
	if (reason === 'crash') C.crashes++;
	if (reason === 'hang') C.hangs++;
	send({t: 'end', w: W, g: st.gameId, reason, result: null, decisions: st.decisions});
	if (running) setImmediate(newGame);
}

function finished(st) {
	games.delete(st.gameId);
	if (FACTS) FACTS.endGame(st.game);
	const r = st.game.result;
	C.gamesFinished++;
	if (r.draw) C.draws++;
	if (r.reason === 'turncap') C.turncaps++;
	send({t: 'end', w: W, g: st.gameId, reason: r.reason,
		result: {winner: r.winner, draw: r.draw, turns: r.turns}, decisions: st.decisions});
	if (running) newGame();
}

function countAttempt(st, r) {
	C.decisions++;
	st.decisions++;
	if (!r.ok) {
		if (r.kind === 'unavailable') C.refusedUnavailable++;
		else C.refusedInvalid++;
	}
}

/** Plays the game forward until it ends or every side that owes a choice is waiting on Python. */
function advance(st) {
	const g = st.game;
	try {
		for (;;) {
			if (g.ended) return finished(st);
			if (st.decisions > MAX_DECISIONS_PER_GAME) return discard(st, 'hang');
			const waiting = g.waiting();
			if (!waiting.length) return discard(st, 'crash', 'no side owes a choice'); // a running game always waits
			let progressed = false;
			for (const side of waiting) {
				if (st.pending[side] !== null) continue;
				const {request, legal} = g.requestAndLegal(side);
				const n = legal.actions.length;
				if (n === 0) return discard(st, 'crash', `empty legal list for ${side}`);
				if (n === 1) {
					const r = g.choose(side, legal.actions[0].choice);
					countAttempt(st, r);
					C.forced++;
					forcedSinceFrame++;
					progressed = true;
					break; // the battle may have moved on: look again
				}
				let facts;
				if (FACTS) {
					try {
						facts = FACTS.decide(g, side).text;
					} catch (e) {
						C.factErrors++;
						process.stderr.write(`worker ${W}: game ${st.gameId}: facts failed: ${e.stack}\n`);
						return discard(st, 'crash', 'facts failed');
					}
					C.factDecisions++;
				}
				const myQ = ++q;
				st.pending[side] = myQ;
				pending.set(myQ, {g: st.gameId, s: side, n, sentAt: performance.now(), st, legal});
				C.issued++;
				const view = g.viewLines(side, st.viewFrom[side]);
				st.viewFrom[side] += view.length;
				if (ENCODER) {
					st.ob[side].update(view);
					const obs4 = JSON.stringify(st.ob[side].observe(request, {facts: null}));
					const opts4 = JSON.stringify(options4(legal));
					let block;
					try {
						block = ENCODER.encodeTimed(obs4, opts4, facts === undefined ? null : facts, st.hidden);
					} catch (e) {
						C.encodeErrors++;
						pending.delete(myQ);
						st.pending[side] = null;
						C.issued--;
						process.stderr.write(`worker ${W}: game ${st.gameId}: the encoder refused a position: ${e.message}\n`);
						return discard(st, 'crash', 'encode failed');
					}
					const head = {t: 'decide', w: W, g: st.gameId, s: side, q: myQ, kind: legal.kind, n, hidden: st.hidden};
					if (ENC4.echo) {
						head.gs = st.seed;
						head.obs4 = JSON.parse(obs4);
						head.opts4 = JSON.parse(opts4);
						sendBlock(head, block, facts === undefined ? null : facts);
					} else {
						sendBlock(head, block);
					}
					continue;
				}
				const msg = {t: 'decide', w: W, g: st.gameId, s: side, q: myQ, kind: legal.kind, view,
					request, actions: legal.actions.map(x => x.choice)};
				if (OBS4) {
					st.ob[side].update(view);
					msg.obs4 = st.ob[side].observe(request, {facts: null});
					msg.opts4 = options4(legal);
				}
				send(msg, facts === undefined ? null : facts);
			}
			if (!progressed) return; // every waiting side is now waiting on Python
		}
	} catch (e) {
		process.stderr.write(`worker ${W}: game ${st.gameId} crashed: ${e.stack}\n`);
		return discard(st, 'crash');
	}
}

function playOnReply(m) {
	const p = takeReply(m);
	if (!p) return;
	const st = p.st;
	if (!games.has(st.gameId)) return;
	st.pending[p.s] = null;
	try {
		const r = st.game.choose(p.s, p.legal.actions[m.a].choice);
		countAttempt(st, r);
		C.bridged++;
	} catch (e) {
		process.stderr.write(`worker ${W}: game ${st.gameId} crashed on a reply: ${e.stack}\n`);
		return discard(st, 'crash');
	}
	advance(st); // a refused choice [C1] is asked again from the updated list
}

function playStart() {
	for (let i = 0; i < IN_FLIGHT; i++) newGame();
}

// ------------------------------------------------------------------ match mode (Phase 2)
let Observer, structuredOptions, RandomBot, MaxDamageBot, prodSpreads, decideFn, gameShuffle;
let botCalc = null; // null: the max-damage bot loads its own calculator (bots/maxdamage.js botCalculator)
const matchQueue = []; // game frames that arrived before 'go'

function setupMatch() {
	const t0 = performance.now();
	({Game} = require('./game'));
	({Rng} = require('./rng'));
	({Teams} = require('pokemon-showdown'));
	({Observer} = require('./obs'));
	({structuredOptions} = require('./opts'));
	({RandomBot} = require('./bots/random'));
	({MaxDamageBot} = require('./bots/maxdamage'));
	({decide: decideFn} = require('./decide'));
	({gameShuffle} = require('./shuffle'));
	if (ENC4) ({Observer4, options4} = require('./obs4'));
	if (COUNT_STEPS) {
		STEPS = require('./stepcount');
		STEPS.install(); // before any battle exists
	}
	// development only (vespasian/league/model_api.py, facts_option): the max-damage bot gets the verify-mode calculator too
	if (require('./calc/mode').switchOn()) {
		botCalc = require('./harness/bot_calc').forBots(!(CALC && CALC.mode === 'verify'), CALC);
	}
	prodSpreads = require('./spreads').spreads;
	prodSpreads('Garchomp'); // load the stats table now, not inside the first game
	return {setupMs: performance.now() - t0, teamStats: null};
}

function startMatchGame(m) {
	const gameId = String(m.g);
	if (games.has(gameId)) {
		process.stderr.write(`worker ${W}: game ${gameId} scheduled twice; ignored\n`);
		return;
	}
	const players = m.players || {};
	const st = {gameId, game: null, pending: {p1: null, p2: null}, viewFrom: {p1: 0, p2: 0}, decisions: 0,
		startedAt: performance.now(), players, bots: {}, obs: {}, seats: {}, trace: [], wantRecord: !!m.record || COUNT_STEPS,
		stepsBefore: STEPS ? STEPS.snapshot() : null};
	try {
		for (const s of ['p1', 'p2']) {
			if (!['py', 'random', 'maxdamage'].includes(players[s])) throw new Error(`bad player ${players[s]} for ${s}`);
		}
		if (ENCODER) {
			st.seed = m.seed >>> 0;
			st.purpose = m.purpose || ENC4.purpose || 'training';
			st.rules = m.rules || ENC4.rules || 'open';
			if (!['open', 'closed'].includes(st.rules)) throw new Error(`bad rules ${st.rules}`);
			st.hidden = ENCODER.hidesNames(st.seed, st.purpose); // refuses an unknown purpose
		}
		if (m.inputs && !PROFILES) throw new Error('the game names inputs, but this worker has no profiles');
		const inputs = PROFILES ? PROFILES.forGame({players, inputs: m.inputs, rules: st.rules}) : null;
		let teams = m.teams;
		if (m.shuffle) teams = gameShuffle(teams, m.seed); // before the battle: every observation is of the shuffled teams
		const seeds = m.botSeeds || {};
		for (const s of ['p1', 'p2']) {
			if (players[s] === 'random') st.bots[s] = new RandomBot({seed: (seeds[s] >>> 0) || 0});
			else if (players[s] === 'maxdamage') st.bots[s] = new MaxDamageBot({seed: (seeds[s] >>> 0) || 0, spreads: prodSpreads,
				calc: botCalc});
			else st.obs[s] = ENCODER ? new Observer4(s, {rules: st.rules}) : new Observer(s);
		}
		st.game = new Game({gameId, seed: m.seed >>> 0, teams});
		if (inputs) {
			st.inputs = inputs;
			for (const side of ['p1', 'p2']) {
				if (!inputs.believed[side]) continue;
				st.seats[side] = new BelievedSeat({profile: inputs.believed[side], calc: CALC, encoder: ENCODER, game: st.game, side,
					hidden: st.hidden});
			}
			if (inputs.viewers.length) FACTS.startGame(st.game, inputs);
		} else if (FACTS) {
			FACTS.startGame(st.game);
		}
	} catch (e) {
		C.crashes++;
		process.stderr.write(`worker ${W}: game ${gameId} failed to start: ${e.stack}\n`);
		send({t: 'end', w: W, g: gameId, reason: 'crash', result: null, decisions: 0, trace: []});
		return;
	}
	games.set(gameId, st);
	if (m.la) { // some seat looks ahead: the only place that loads it
		if (!LA) LA = require('./lookahead_seam').forWorker({w: W, calc: CALC, encoder: ENCODER, facts: FACTS, games, pending, send, sendBlock});
		LA.start(st, m.la);
		if (STEPS) STEPS.watch(st.game.battle);
	}
	if (RB) RB.noteGame(st.game);
	C.gamesStarted++;
	send({t: 'begin', w: W, g: gameId});
	advanceMatch(st);
}

function matchDiscard(st, reason, why = '') {
	if (!games.has(st.gameId)) return;
	let rec = null;
	try { rec = st.game && st.game.record(); } catch (e) { rec = `record failed: ${e.message}`; }
	if (reason === 'crash' || reason === 'hang') {
		process.stderr.write(`worker ${W}: game ${st.gameId} discarded (${reason}${why ? ': ' + why : ''}) ` +
			`${JSON.stringify(rec)}\n`);
	}
	games.delete(st.gameId);
	endFacts(st);
	for (const s of ['p1', 'p2']) if (st.pending[s] !== null) pending.delete(st.pending[s]);
	if (reason === 'crash') C.crashes++;
	if (reason === 'hang') C.hangs++;
	if (st.la) LA.drop(st);
	const msg = {t: 'end', w: W, g: st.gameId, reason, result: null, decisions: st.decisions, trace: st.trace};
	if (STEPS && st.stepsBefore) Object.assign(msg, stepFields(st));
	if (st.wantRecord && rec && typeof rec === 'object') msg.record = rec;
	send(msg);
}

function endFacts(st) {
	if (FACTS && st.game) FACTS.endGame(st.game);
	for (const seat of Object.values(st.seats)) CLOSED.narrowingErrors += seat.narrowingErrors;
}

function matchFinished(st) {
	games.delete(st.gameId);
	endFacts(st);
	const r = st.game.result;
	C.gamesFinished++;
	if (r.draw) C.draws++;
	if (r.reason === 'turncap') C.turncaps++;
	const msg = {t: 'end', w: W, g: st.gameId, reason: r.reason, result: {winner: r.winner, draw: r.draw, turns: r.turns},
		decisions: st.decisions, trace: st.trace};
	if (STEPS) Object.assign(msg, stepFields(st));
	if (st.wantRecord) msg.record = st.game.record();
	if (st.la && LA.hold(st, msg)) return;
	send(msg);
}

/** countSteps: the engine steps and battle copies this process made since the game started (one game at a time). */
function stepFields(st) {
	const d = st.la ? STEPS.ownSince(st.game.battle, st.stepsBefore) : STEPS.since(st.stepsBefore);
	if (st.la) return d;
	return {steps: d.steps, copies: d.copies};
}

/** The inputs of a player on the bot's path (every decision, a forced one too), or null once the game is discarded. */
function believedLook(st, side) {
	const t0 = process.hrtime.bigint();
	let d;
	try {
		d = st.seats[side].look();
	} catch (e) {
		if (e.encoder) C.encodeErrors++;
		else C.factErrors++;
		process.stderr.write(`worker ${W}: game ${st.gameId}: ${e.encoder ? `the encoder refused a position: ${e.message}` :
			`the closed inputs failed: ${e.stack}`}\n`);
		matchDiscard(st, 'crash', e.encoder ? 'encode failed' : 'facts failed');
		return null;
	}
	if (d.n > 1) {
		C.factDecisions++;
		CLOSED.decisions++;
		CLOSED.ns += Number(process.hrtime.bigint() - t0);
	}
	return d;
}

/** Sends a choice and writes it to the trace (a: the index Python answered, encoder mode only). */
function matchChoose(st, side, choice, rq, forced, myQ, a = null) {
	if (st.seats[side]) st.seats[side].chose(choice);
	if (st.la) LA.chose(st, side, choice);
	const r = st.game.choose(side, choice);
	countAttempt(st, r);
	const e = {s: side, rq, choice, outcome: r.ok ? 'accepted' : r.kind, forced, q: myQ};
	if (ENCODER && a !== null) e.a = a;
	st.trace.push(e);
	return r;
}

function advanceMatch(st) {
	const g = st.game;
	try {
		for (;;) {
			if (g.ended) return matchFinished(st);
			if (st.decisions > MAX_DECISIONS_PER_GAME) return matchDiscard(st, 'hang');
			const waiting = g.waiting();
			if (!waiting.length) return matchDiscard(st, 'crash', 'no side owes a choice');
			let progressed = false;
			for (const side of waiting) {
				if (st.pending[side] !== null) continue;
				const believed = st.seats[side] ? believedLook(st, side) : null;
				if (st.seats[side] && !believed) return; // discarded
				// (the closed player lists the choices itself, by the same rule from the same request)
				const {request, legal} = believed ? {request: null, legal: {kind: believed.kind, actions: believed.legal.map(choice => ({choice}))}} :
					g.requestAndLegal(side);
				const n = legal.actions.length;
				if (n === 0) return matchDiscard(st, 'crash', `empty legal list for ${side}`);
				if (st.la) LA.asked(st, side, n);
				const rq = g.roundOf(side);
				if (n === 1) {
					matchChoose(st, side, legal.actions[0].choice, rq, true, null);
					C.forced++;
					forcedSinceFrame++;
					progressed = true;
					break; // the battle may have moved on: look again
				}
				if (st.players[side] !== 'py') {
					// Phase 1's decide(): a refused choice [C1] is removed and the bot asked again
					const before = g.choices.length;
					decideFn(g, side, st.bots[side]);
					for (const c of g.choices.slice(before)) {
						C.decisions++;
						st.decisions++;
						if (c.outcome === 'unavailable') C.refusedUnavailable++;
						else if (c.outcome === 'invalid') C.refusedInvalid++;
						st.trace.push({s: side, rq, choice: c.choice, outcome: c.outcome, forced: false, q: null});
					}
					progressed = true;
					break;
				}
				let facts;
				if (believed) {
					facts = believed.facts;
				} else if (FACTS) {
					try {
						facts = FACTS.decide(g, side).text;
					} catch (e) {
						C.factErrors++;
						process.stderr.write(`worker ${W}: game ${st.gameId}: facts failed: ${e.stack}\n`);
						return matchDiscard(st, 'crash', 'facts failed');
					}
					C.factDecisions++;
				}
				const myQ = ++q;
				st.pending[side] = myQ;
				pending.set(myQ, {g: st.gameId, s: side, n, sentAt: performance.now(), st, legal, rq});
				C.issued++;
				if (believed) {
					sendDecision(st, side, {q: myQ, kind: legal.kind, rq, n}, believed.block, believed.obs4, believed.opts4, facts);
					continue;
				}
				const view = g.viewLines(side, st.viewFrom[side]);
				st.viewFrom[side] += view.length;
				const ob = st.obs[side];
				ob.update(view);
				if (ENCODER) {
					const obsObj = ob.observe(request, {facts: null});
					const opts4 = options4(legal);
					let block;
					try {
						block = ENCODER.encodeTimed(JSON.stringify(obsObj), JSON.stringify(opts4), facts === undefined ? null : facts, st.hidden);
					} catch (e) {
						C.encodeErrors++;
						pending.delete(myQ);
						st.pending[side] = null;
						C.issued--;
						process.stderr.write(`worker ${W}: game ${st.gameId}: the encoder refused a position: ${e.message}\n`);
						return matchDiscard(st, 'crash', 'encode failed');
					}
					sendDecision(st, side, {q: myQ, kind: legal.kind, rq, n}, block, obsObj, opts4, facts);
					continue;
				}
				send({t: 'decide', w: W, g: st.gameId, s: side, q: myQ, kind: legal.kind, rq, view,
					obs: ob.observe(request), opts: structuredOptions(legal, request),
					actions: legal.actions.map(x => x.choice), request});
			}
			if (!progressed) return; // every waiting side is now waiting on Python
		}
	} catch (e) {
		process.stderr.write(`worker ${W}: game ${st.gameId} crashed: ${e.stack}\n`);
		return matchDiscard(st, 'crash');
	}
}

/** Sends an encoded decision (a 'VESB' frame); with echo also what the encoder was given. */
function sendDecision(st, side, {q: myQ, kind, rq, n}, block, obs4, opts4, facts) {
	const head = {t: 'decide', w: W, g: st.gameId, s: side, q: myQ, kind, rq, n, hidden: st.hidden, tk: tokenKeys(obs4)};
	if (!ENC4.echo) return sendBlock(head, block);
	sendBlock({...head, gs: st.seed, obs4, opts4}, block, facts === undefined ? null : facts);
}

/** The 12 token keys of an Observer4 observation, in the encoder's token order (vespasian/model5/opp.py token_keys). */
function tokenKeys(obs) {
	const out = [];
	for (const side of ['own', 'opp']) {
		const mons = obs[side] || [];
		if (mons.length > 6) throw new Error(`more than 6 Pokémon on the ${side} side`);
		for (let i = 0; i < 6; i++) out.push(i < mons.length ? `${side}:${mons[i].key}` : '');
	}
	return out;
}

function matchOnReply(m) {
	const p = takeReply(m);
	if (!p) return;
	const st = p.st;
	if (!games.has(st.gameId)) return;
	st.pending[p.s] = null;
	try {
		matchChoose(st, p.s, p.legal.actions[m.a].choice, p.rq, false, m.q, m.a);
		C.bridged++;
	} catch (e) {
		process.stderr.write(`worker ${W}: game ${st.gameId} crashed on a reply: ${e.stack}\n`);
		return matchDiscard(st, 'crash');
	}
	advanceMatch(st); // a refused choice [C1] is asked again from the updated list
}

function matchStart() {
	while (matchQueue.length) startMatchGame(matchQueue.shift());
}

// ------------------------------------------------------------------ timers
function sweep() {
	const now = performance.now();
	for (const [pq, p] of pending) {
		if (now - p.sentAt <= LOST_MS) continue;
		pending.delete(pq);
		C.lost++;
		if (MODE === 'echo') {
			echoIssue(p.slot);
		} else if (p.st && games.has(p.st.gameId)) {
			p.st.pending[p.s] = null;
			if (MODE === 'match') matchDiscard(p.st, 'lost');
			else discard(p.st, 'lost');
		}
	}
	if (MODE === 'play' && running) {
		for (const st of games.values()) if (now - st.startedAt > WATCHDOG_MS) discard(st, 'hang');
	}
	if (MODE === 'match' && running) {
		for (const st of games.values()) if (now - st.startedAt > WATCHDOG_MS) matchDiscard(st, 'hang');
	}
	if (MODE === 'echo' && running) echoMaybeDone();
}

// ------------------------------------------------------------------ main
function onMessage(m) {
	switch (m.t) {
	case 'act':
		if (MODE === 'echo') echoOnReply(m);
		else if (MODE === 'match') matchOnReply(m);
		else playOnReply(m);
		break;
	case 'go':
		if (running || stopping) break;
		running = true;
		if (MODE === 'echo') echoStart();
		else if (MODE === 'match') matchStart();
		else playStart();
		break;
	case 'game':
		if (MODE !== 'match' || stopping) break;
		if (running) startMatchGame(m);
		else matchQueue.push(m);
		break;
	case 'la':
	case 'la_val':
		if (LA) LA.on(m);
		break;
	case 'stop':
		finishAndExit(0);
		break;
	default:
		break;
	}
}

// The fact calculator handle (null when the config asks for no facts) and, in play mode, the fact session.
let CALC = null;
let FACTS = null;
let BelievedSeat = null;
let EVENTS = null; // the event shortcut's mode (engine/src/eventshortcut.js), play and match modes
// check 9.11's readback (engine/src/readback.js), only when the environment names its folder
const RB = process.env.VESPASIAN_READBACK_DIR
	? require('./readback').start({worker: W, gen: GEN, mode: MODE, purpose: ENC4 ? (ENC4.purpose || 'training') : null,
		dir: process.env.VESPASIAN_READBACK_DIR})
	: null;

/** Loads the Rust encoder if the config asks for it; on failure the worker stops before playing anything. */
function loadEncoder() {
	if (!ENC4) return;
	try {
		ENCODER = require('./encoder4').load();
		ENCODER.hidesNames(0, ENC4.purpose || 'training'); // refuses an unknown purpose now, not at the first game
	} catch (e) {
		process.stderr.write(`worker ${W}: the Rust encoder could not be loaded, so this worker plays nothing: ` +
			`${e.message}\n`);
		process.exit(4);
	}
}

/** Loads the profiles if the config names any; on failure the worker stops before playing anything. */
function loadProfiles() {
	if (!cfg.profiles) return;
	try {
		if (MODE !== 'match') throw new Error('profiles are for match mode');
		const profiles = require('./profiles');
		PROFILES = profiles.load(cfg, {calc: CALC, encoder: ENCODER});
		BelievedSeat = profiles.BelievedSeat;
		startSession(PROFILES.table);
	} catch (e) {
		process.stderr.write(`worker ${W}: the profiles could not be loaded, so this worker plays nothing: ${e.message}\n`);
		process.exit(4);
	}
}

function startSession(table) {
	const {FactSession} = require('./calc/session');
	FACTS = new FactSession({calc: CALC, table, costCounters: cfg.facts.costCounters !== false});
}

/** Loads the calculator if the config asks for facts; on failure the worker stops before playing anything. */
function loadFacts() {
	if (!cfg.facts) return;
	try {
		CALC = require('./calc/binding').load({mode: cfg.facts.mode || 'production', addonPath: cfg.facts.addon,
			manifestPath: cfg.facts.manifest});
		if (!cfg.profiles && (MODE === 'play' || (MODE === 'match' && ENC4))) startSession();
	} catch (e) {
		process.stderr.write(`worker ${W}: the fact calculator could not be loaded, so this worker plays nothing ` +
			`(it never plays without facts): ${e.message}\n`);
		process.exit(4);
	}
}

function main() {
	if (COUNT_STEPS && IN_FLIGHT !== 1) {
		process.stderr.write(`worker ${W}: countSteps counts the engine steps of one game at a time, so it needs games: 1 ` +
			`(got ${IN_FLIGHT}); this worker plays nothing\n`);
		process.exit(4);
	}
	loadFacts();
	loadEncoder();
	if (MODE !== 'echo') {
		try {
			EVENTS = require('./eventshortcut').install(cfg.eventShortcut ?? 'on'); // before any battle exists
		} catch (e) {
			process.stderr.write(`worker ${W}: ${e.message}; this worker plays nothing\n`);
			process.exit(4);
		}
	}
	loadProfiles();
	if (RB) {
		RB.setCalc(CALC);
		RB.watchFacts(FACTS);
	}
	let setup = {setupMs: 0, teamStats: null};
	sock = net.createConnection({host: cfg.host || '127.0.0.1', port: cfg.port}, () => {
		sock.setNoDelay(true);
		const hello = {t: 'hello', w: W, gen: GEN, pid: process.pid, mode: MODE};
		if (ENCODER) hello.encoder = ENCODER.info;
		send(hello);
		if (MODE === 'play') setup = setupPlay();
		else if (MODE === 'match') setup = setupMatch();
		const ready = {t: 'ready', w: W, gen: GEN, setupMs: setup.setupMs, teamStats: setup.teamStats};
		if (EVENTS) ready.eventShortcut = EVENTS;
		send(ready);
	});
	const dec = new FrameDecoder();
	sock.on('data', chunk => {
		let msgs;
		try {
			msgs = dec.push(chunk);
		} catch (e) {
			process.stderr.write(`worker ${W}: bad frame from the bridge: ${e.message}\n`);
			process.exit(3);
		}
		for (const m of msgs) onMessage(m);
	});
	sock.on('error', e => {
		process.stderr.write(`worker ${W}: socket error: ${e.message}\n`);
		process.exit(2);
	});
	sock.on('close', () => process.exit(stopping ? 0 : 2));
	setInterval(sweep, 250).unref();
	setInterval(() => { if (!stopping) sendStats('stats'); }, STATS_MS).unref();
}

main();
