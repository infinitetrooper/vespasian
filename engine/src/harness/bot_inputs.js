'use strict';
// TEST MACHINERY (Phase 8, Part A; checks 8.4a, 8.4c, 8.9b): the bot's inputs from Showdown's messages compared with
// the training path's for the same position. Never on the bot's decision path (it builds Battles and reads them).
//
//   playerLines(game, side, from = 0) -> string[]
//       the lines Showdown sends that player's client for the battle so far: the player's channel of the battle log
//       (Showdown's own splitter: public lines plus that side's |split| lines), |t:| lines kept and natures NOT
//       removed (the server removes neither), from channel line `from` on
//   trainingDecision(game, side, state) -> {kind, legal, n, block, facts, obs4, opts4, tk}
//       what the match-mode worker computes at that decision (engine/src/worker.js advanceMatch): requestAndLegal,
//       FactSession.decide(game, side).text, Observer4 over the side's view lines since its last model decision,
//       options4, the Rust encoder with names shown. A forced decision (n === 1) computes nothing (block, facts,
//       obs4 and opts4 null), as the worker. state = {facts: FactSession | null, encoder | null, obs: {p1, p2}
//       Observer4s, viewFrom: {p1, p2}} (trainingState makes one)
//   compareEngineGames({games, seed, rules = 'open', noise = false, teams = 'generator' | 'illusion', plant = null,
//                       calc?, encoder?, maxPositions?, onPosition?})
//       -> {games, positions, identical, differences: [{game, side, q, field, training, bot}], decisions, forced,
//           forcedIdentical, sheetsSeen, natureFiltered, illusionPositions, inputDiffs: {path: count},
//           narrowingDiffs, ms}
//       Plays engine games (both players choose uniformly among their legal options, seeded) and at every decision
//       of both players compares the BotPlayer fed with playerLines (with noise: the server's non-view lines
//       interleaved) with trainingDecision. Every field (legal list, kind, n, obs4, opts4, facts text, block bytes)
//       must be identical. A non-identical position lists the fields that differ, the calculator inputs' first
//       differing paths first (the cause), then the model's inputs. `plant` changes a named field of the bot's
//       calculator input on purpose (negative control): 'hp' (own Pokémon's HP one lower), 'boosts', 'weather'.
//   compareServerGame({log, game, calc?, encoder?}) -> the same report for one saved server game (8.4a): the server's
//       input log (logchallenges: seed, teams, every choice) is replayed in the engine and each decision the bot
//       recorded (decisions.jsonl: hashes of its legal list, facts, obs4, opts4 and block) is compared with the
//       training path's at the same position.

const crypto = require('node:crypto');
const fs = require('node:fs');
const path = require('node:path');
const {extractChannelMessages} = require('pokemon-showdown/dist/sim/battle');
const {Game} = require('../game');
const {Rng} = require('../rng');
const {readState} = require('../calc/state');
const {Observer4, options4} = require('../obs4');
const {teamFromSeed, derive} = require('../teamgen');
const {BotPlayer, tokenKeys} = require('../bot/pipeline');

const CHANNEL = {p1: 1, p2: 2};
const SIDES = ['p1', 'p2'];
const ROOT = path.resolve(__dirname, '..', '..', '..');

/** Incremental channel lines of one game for one side (the battle log is cut on entry boundaries). */
class Channel {
	constructor(game, side) {
		this.game = game;
		this.side = side;
		this.pos = 0;
		this.lines = [];
	}

	sync() {
		const log = this.game.battle.log;
		if (this.pos < log.length) {
			const chunk = log.slice(this.pos);
			this.pos = log.length;
			for (const l of extractChannelMessages(chunk.join('\n'), [CHANNEL[this.side]])[CHANNEL[this.side]]) this.lines.push(l);
		}
		return this.lines;
	}
}

function playerLines(game, side, from = 0) {
	if (!CHANNEL[side]) throw new Error(`unknown side ${side}`);
	const lines = extractChannelMessages(game.battle.log.join('\n'), [CHANNEL[side]])[CHANNEL[side]];
	return lines.slice(from);
}

const sha = b => crypto.createHash('sha256').update(b).digest('hex');

// ------------------------------------------------------------------------------------------------ the fact path
let calcCache = null, encoderCache = null;

/** The fact calculator add-on in 'verify' mode (as the engine tests load it: the same add-on; production mode also
 * needs Phase 3's manifest, written only after its formal run); one per process. */
function loadCalc() {
	if (!calcCache) calcCache = require('../calc/binding').load({mode: 'verify'});
	return calcCache;
}

/** The Rust encoder (as the workers load it); one per process. */
function loadEncoder() {
	if (!encoderCache) encoderCache = require('../encoder4').load();
	return encoderCache;
}

/**
 * The fact path's own modules for BotPlayer's `factPath` (the bot client builds the same object): factsText
 * (engine/src/calc/index.js) and the narrowing's pieces (narrow.js, speedsource.js, pack.js, odds.js), all unchanged.
 */
function factPath() {
	return {
		factsText: require('../calc/index').factsText,
		Narrowing: require('../calc/narrow').Narrowing,
		CalcSpeedSource: require('../calc/speedsource').CalcSpeedSource,
		pack: require('../calc/pack'),
		odds: require('../calc/odds'),
	};
}

// ------------------------------------------------------------------------------------------------ training path
/** What trainingDecision keeps between decisions of one game (the worker's per-game state, both sides). */
function trainingState(game, {calc = null, encoder = null, rules = 'open', facts = null} = {}) {
	let session = facts;
	if (!session && calc) {
		const {FactSession} = require('../calc/session');
		session = new FactSession({calc, costCounters: false});
	}
	if (session) session.startGame(game);
	return {facts: session, encoder, rules, obs: {p1: new Observer4('p1', {rules}), p2: new Observer4('p2', {rules})},
		viewFrom: {p1: 0, p2: 0}};
}

/**
 * The match-mode worker's computation at one decision of `side` (engine/src/worker.js advanceMatch, a 'py' side),
 * with names shown. n === 1: nothing is computed (the worker answers it without the model).
 */
function trainingDecision(game, side, state) {
	const {request, legal} = game.requestAndLegal(side);
	const n = legal.actions.length;
	const base = {kind: legal.kind, legal: legal.actions.map(a => a.choice), n};
	if (n <= 1) return {...base, block: null, facts: null, obs4: null, opts4: null, tk: null};
	const facts = state.facts ? state.facts.decide(game, side).text : null;
	const view = game.viewLines(side, state.viewFrom[side]);
	state.viewFrom[side] += view.length;
	const ob = state.obs[side];
	ob.update(view);
	const obsObj = ob.observe(request, {facts: null});
	const obs4 = JSON.stringify(obsObj);
	const opts4 = JSON.stringify(options4(legal));
	const block = state.encoder ? state.encoder.encodeText(obs4, opts4, facts, false) : null;
	return {...base, block, facts, obs4: obsObj, opts4: JSON.parse(opts4), tk: tokenKeys(obsObj)};
}

// ------------------------------------------------------------------------------------------------ comparing
/** The first differing paths of two JSON values (objects by key, arrays by index). */
function diffPaths(a, b, at = '', out = [], max = 8) {
	if (out.length >= max) return out;
	if (a === b) return out;
	const ta = Array.isArray(a) ? 'array' : typeof a, tb = Array.isArray(b) ? 'array' : typeof b;
	if (a && b && ta === tb && (ta === 'object' || ta === 'array')) {
		if (JSON.stringify(a) === JSON.stringify(b)) return out;
		const keys = ta === 'array' ? [...Array(Math.max(a.length, b.length)).keys()] :
			[...new Set([...Object.keys(a), ...Object.keys(b)])];
		for (const k of keys) {
			diffPaths(a[k], b[k], ta === 'array' ? `${at}[${k}]` : `${at}.${k}`, out, max);
			if (out.length >= max) break;
		}
		return out;
	}
	if (JSON.stringify(a) !== JSON.stringify(b)) out.push({path: at, training: a, bot: b});
	return out;
}

const short = v => {
	const s = v === undefined ? 'undefined' : Buffer.isBuffer(v) ? `<${v.length} bytes ${sha(v).slice(0, 12)}>` : JSON.stringify(v);
	return s && s.length > 300 ? s.slice(0, 300) + '...' : s;
};

/** The fields of two decisions that differ (model inputs), in the order the report lists them. */
function decisionDiffs(t, b) {
	const out = [];
	for (const f of ['kind', 'n', 'legal', 'tk']) {
		if (JSON.stringify(t[f]) !== JSON.stringify(b[f])) out.push({field: f, training: t[f], bot: b[f]});
	}
	for (const f of ['obs4', 'opts4']) {
		for (const d of diffPaths(t[f], b[f], f, [], 3)) out.push({field: d.path, training: d.training, bot: d.bot});
	}
	if (t.facts !== b.facts) out.push({field: 'facts', training: t.facts, bot: b.facts});
	const blocksSame = (t.block === null && b.block === null) || (t.block && b.block && Buffer.compare(t.block, b.block) === 0);
	if (!blocksSame) out.push({field: 'block', training: t.block, bot: b.block});
	return out;
}

const NOISE = side => [
	'|c|~|hello', '|t:|1700000000', '|j| someone', '|inactive|Time left: 90 sec this turn | 240 sec total', '|raw|<b>hi</b>',
	'|uhtml|x|<b>y</b>', '|c:|1700000000|~|chat', '|J|guest', '|L|guest', '|n|guest|old',
	`|request|{"side":{"id":"${side}"}}`, '|html|<p>x</p>', '|uhtmlchange|x|<b>z</b>', '|inactiveoff|Timer off',
	'|notify|x', '|sentchoice|move 1', '|timestamp|1700000000', '|badge|x', '|error|[Invalid choice] x',
];

/** The teams of game `i` of a comparison: the generator's, or (illusion) a pair where a side brings Illusion. */
function gameTeams(seed, i, kind) {
	if (kind === 'generator') return {p1: teamFromSeed(derive(seed, 2 * i)).team, p2: teamFromSeed(derive(seed, 2 * i + 1)).team};
	if (kind !== 'illusion') throw new Error(`teams must be 'generator' or 'illusion', not ${kind}`);
	const hasIllusion = t => t.some(s => String(s.ability).toLowerCase() === 'illusion');
	for (let j = 0; j < 10000; j++) {
		const a = teamFromSeed(derive(seed, 1000 * i + 2 * j)).team;
		if (!hasIllusion(a)) continue;
		return j % 2 ? {p1: teamFromSeed(derive(seed, 1000 * i + 2 * j + 1)).team, p2: a} :
			{p1: a, p2: teamFromSeed(derive(seed, 1000 * i + 2 * j + 1)).team};
	}
	throw new Error('no team with an Illusion user found');
}

const PLANTS = {
	hp: (input, side) => {
		const sd = input.sides[side];
		const k = sd.active.find(x => x !== null && sd.mons[x] && sd.mons[x].hp > 1);
		if (k !== undefined) sd.mons[k].hp -= 1;
		return input;
	},
	boosts: (input, side) => {
		const sd = input.sides[side];
		const k = sd.active.find(x => x !== null);
		if (k !== undefined && sd.mons[k].boosts) sd.mons[k].boosts.atk = (sd.mons[k].boosts.atk || 0) + 1;
		return input;
	},
	weather: input => {
		input.field.weather = input.field.weather ? '' : 'raindance';
		return input;
	},
};

/** A view line the training observer reads that the bot's filter would drop (should never happen). */
function droppedViewLines(lines) {
	const {viewLine} = require('../bot/pipeline');
	return lines.filter(l => viewLine(l) === null).length;
}

const NATURES = new Set(require('pokemon-showdown/dist/sim/dex').Dex.natures.all().map(n => n.name));

/**
 * 8.9b at one decision: an opponent nature in the lines the bot's observer has read (the opponent's |showteam| line
 * with any nature field filled) or in its observation (an opponent entry carrying a nature, or the opponent's natures
 * that the own team does not share appearing anywhere in it).
 */
function natureLeak(bot, g, side, dec) {
	const opp = side === 'p1' ? 'p2' : 'p1';
	for (const l of bot.allLines || []) {
		if (!l.startsWith(`|showteam|${opp}|`)) continue;
		for (const set of l.slice(`|showteam|${opp}|`.length).split(']')) {
			const f = set.split('|');
			if (f.length > 5 && f[5] !== '') return true;
		}
	}
	if (!dec.obs4) return false;
	if ((dec.obs4.opp || []).some(m => m && m.nature !== undefined && m.nature !== null && m.nature !== '')) return true;
	const {Teams} = require('pokemon-showdown');
	const mine = new Set(Teams.unpack(g.packedTeams[side]).map(x => x.nature));
	const theirs = Teams.unpack(g.packedTeams[opp]).map(x => x.nature).filter(n => NATURES.has(n) && !mine.has(n));
	const text = JSON.stringify(dec.obs4);
	return theirs.some(n => text.includes(`"${n}"`));
}

/**
 * Plays engine games and compares the bot's decision inputs with the training path's at every decision of both
 * players (see the header).
 */
function compareEngineGames({games, seed, rules = 'open', noise = false, teams = 'generator', plant = null, calc = undefined,
	encoder = undefined, maxPositions = Infinity, maxDifferences = 50, onPosition = null} = {}) {
	if (!Number.isInteger(games) || games < 1) throw new Error('compareEngineGames: games must be a positive integer');
	if (!['open', 'closed'].includes(rules)) throw new Error(`compareEngineGames: bad rules ${rules}`);
	if (plant && !PLANTS[plant]) throw new Error(`compareEngineGames: unknown plant ${plant}`);
	const C = calc === undefined ? loadCalc() : calc;
	const E = encoder === undefined ? loadEncoder() : encoder;
	const FP = C ? factPath() : null;
	const r = {games: 0, positions: 0, identical: 0, differences: [], decisions: 0, forced: 0, forcedIdentical: 0,
		sheetsSeen: 0, natureFiltered: 0, illusionPositions: 0, differentPositions: 0, inputDiffs: {}, narrowingDiffs: 0,
		fieldCounts: {}, droppedViewLines: 0, narrowingErrors: 0, ordersUnknown: 0, natureChecked: 0, natureLeaks: 0,
		ms: {training: 0, bot: 0}};
	const t0 = Date.now();
	for (let gi = 0; gi < games && r.positions < maxPositions; gi++) {
		const g = new Game({gameId: `bot-inputs-${seed}-${gi}`, seed: derive(seed, 100000 + gi), teams: gameTeams(seed, gi, teams)});
		const rng = new Rng(derive(seed, 200000 + gi));
		const tstate = trainingState(g, {calc: C, encoder: E, rules});
		const bots = {}, chans = {}, fed = {p1: 0, p2: 0};
		for (const s of SIDES) {
			bots[s] = new BotPlayer({team: g.packedTeams[s], rules: 'open', calc: C, encoder: E, factPath: FP});
			if (plant) bots[s].plant = input => PLANTS[plant](input, s);
			chans[s] = new Channel(g, s);
		}
		const feed = s => {
			const lines = chans[s].sync();
			const batch = [];
			for (; fed[s] < lines.length; fed[s]++) {
				const l = lines[fed[s]];
				if (rules === 'closed' && l.startsWith('|showteam|')) continue; // sheets denied: the server sends none
				if (l.startsWith('|t:|')) {
					batch.push(l);
					continue;
				}
				batch.push(l);
				if (noise) batch.push(NOISE(s)[(fed[s] * 7) % NOISE(s).length]);
			}
			bots[s].feed(batch);
		};
		let steps = 0;
		while (!g.ended && steps++ < 5000 && r.positions < maxPositions) {
			const waiting = g.waiting();
			if (!waiting.length) break;
			const side = waiting[0];
			if (rules === 'closed' && bots[side].rules !== 'closed') bots[side].setRules('closed');
			feed(side);
			const request = g.request(side);
			const ta = Date.now();
			const tdec = trainingDecision(g, side, tstate);
			const tb = Date.now();
			const refused = g._refused ? g._refused[side] : [];
			const bdec = bots[side].decide(request, {refused});
			r.ms.training += tb - ta;
			r.ms.bot += Date.now() - tb;
			r.decisions++;
			const forced = tdec.n <= 1;
			if (forced) r.forced++;
			else r.positions++;
			const illusionNow = g.battle.sides.some(sd => sd.active.some(p => p && !p.fainted && p.ability === 'illusion'));
			if (!forced && illusionNow) r.illusionPositions++;
			let diffs = decisionDiffs(tdec, bdec);
			if (forced && diffs.length === 0) r.forcedIdentical++;
			if (!forced) {
				// the cause first: the calculator inputs and the narrowing, when anything differs
				if (diffs.length && C) {
					const tin = readState(g.battle, side);
					const bin = bots[side].lastInput;
					const inp = diffPaths(tin, bin, 'input', [], 6);
					for (const d of inp) {
						const key = d.path.replace(/\[\d+\]/g, '[]');
						r.inputDiffs[key] = (r.inputDiffs[key] || 0) + 1;
					}
					const tn = tstate.facts.games.get(g).narrowing(side).snapshot();
					const bn = bots[side].narrowing.narrowing.snapshot();
					const nd = diffPaths(tn, bn, 'narrowing', [], 2);
					if (nd.length) r.narrowingDiffs++;
					diffs = [...inp.map(d => ({field: d.path, training: d.training, bot: d.bot})),
						...nd.map(d => ({field: d.path, training: d.training, bot: d.bot})), ...diffs];
				}
				if (diffs.length === 0) r.identical++;
				else r.differentPositions++;
			}
			for (const d of diffs) r.fieldCounts[d.field.replace(/\[\d+\]/g, '[]')] = (r.fieldCounts[d.field.replace(/\[\d+\]/g, '[]')] || 0) + 1;
			for (const d of diffs) {
				if (r.differences.length >= maxDifferences) break;
				r.differences.push({game: gi, side, q: r.decisions, turn: g.battle.turn, field: d.field, training: short(d.training),
					bot: short(d.bot)});
			}
			if (!forced && bots[side].sheetSeen) {
				// 8.9b: the opponent's nature never reaches what the observer reads (its lines and its observation)
				r.natureChecked++;
				if (natureLeak(bots[side], g, side, bdec)) r.natureLeaks++;
			}
			if (onPosition) onPosition({game: gi, side, training: tdec, bot: bdec, diffs, g, tstate, botPlayer: bots[side]});
			const choice = tdec.legal[rng.u32() % tdec.legal.length];
			if (bots[side].chose) bots[side].chose(choice, request);
			g.choose(side, choice);
		}
		for (const s of SIDES) {
			feed(s);
			const st = bots[s].stats;
			if (bots[s].sheetSeen) r.sheetsSeen++;
			r.natureFiltered += st.natureFiltered;
			r.narrowingErrors += st.narrowingErrors;
			if (bots[s].narrowing) r.ordersUnknown += bots[s].narrowing.ordersUnknown;
			r.droppedViewLines += droppedViewLines(g.viewLines(s));
		}
		if (tstate.facts) tstate.facts.endGame(g);
		r.games++;
	}
	r.ms.total = Date.now() - t0;
	return r;
}



// ------------------------------------------------------------------------------------------------ server games (8.4a)
/** A server battle's input log (logchallenges' log.json: {inputLog: ['>start {...}', '>player p1 {...}', ...]}). */
function parseInputLog(inputLog) {
	const out = {seed: null, formatid: null, teams: {}, names: {}, choices: [], openSheets: false};
	for (const line of inputLog) {
		const m = /^>(\S+)\s?(.*)$/.exec(line);
		if (!m) continue;
		const [, cmd, rest] = m;
		if (cmd === 'start') {
			const o = JSON.parse(rest);
			out.seed = o.seed;
			out.formatid = o.formatid;
		} else if (cmd === 'player') {
			const sp = rest.indexOf(' ');
			const side = rest.slice(0, sp);
			const o = JSON.parse(rest.slice(sp + 1));
			out.teams[side] = o.team;
			out.names[side] = o.name;
		} else if (cmd === 'p1' || cmd === 'p2') {
			out.choices.push({side: cmd, choice: rest});
		} else if (cmd === 'show-openteamsheets') {
			out.openSheets = true;
		}
	}
	return out;
}

const seedOf = s => (Array.isArray(s) ? s.join(',') : s);

/**
 * 8.4a: one saved server game. `log`: the server's log.json (path or object); `record`: the bot's saved game
 * folder (its decisions.jsonl, one line per decision the bot made, in order: {side?, kind, n, legal, block_sha256 |
 * block_b64, facts_sha256, obs4_sha256, opts4_sha256}; meta.json may give {side, closed}) or the decisions as an
 * array. The battle is replayed in the engine from the logged seed, teams and choices; at each choice of the bot's
 * side the training path's decision is computed and compared with the bot's record.
 */
function compareServerGame({log, record, side = null, calc = undefined, encoder = undefined, maxDifferences = 50} = {}) {
	const L = typeof log === 'string' ? JSON.parse(fs.readFileSync(log, 'utf8')) : log;
	let decisions = record, meta = {};
	if (typeof record === 'string') {
		decisions = fs.readFileSync(path.join(record, 'decisions.jsonl'), 'utf8').split('\n').filter(Boolean).map(l => JSON.parse(l));
		const metaPath = path.join(record, 'meta.json');
		if (fs.existsSync(metaPath)) meta = JSON.parse(fs.readFileSync(metaPath, 'utf8'));
	}
	const parsed = parseInputLog(L.inputLog || []);
	const bot = side || meta.side || (decisions[0] && decisions[0].side) || null;
	if (!bot) throw new Error('compareServerGame: the bot\'s side is not known (record side, meta.json side or the side option)');
	// sheets shown: the players accepted them (>show-openteamsheets), the format forces them, or the room log has them
	const shown = parsed.openSheets || /Force Open Team Sheets/i.test(parsed.formatid || '') ||
		(Array.isArray(L.log) && L.log.some(l => String(l).startsWith('|showteam|')));
	const rules = meta.closed === true || (meta.closed === undefined && !shown) ? 'closed' : 'open';
	const C = calc === undefined ? loadCalc() : calc;
	const E = encoder === undefined ? loadEncoder() : encoder;
	const g = new Game({gameId: 'server-replay', seed: seedOf(parsed.seed), teams: parsed.teams});
	const tstate = trainingState(g, {calc: C, encoder: E, rules});
	const r = {rules, side: bot, positions: 0, identical: 0, decisions: 0, forced: 0, forcedIdentical: 0, differences: [],
		recordsLeft: 0, replayErrors: 0};
	let i = 0;
	for (const c of parsed.choices) {
		if (g.ended) break;
		if (c.side === bot && i < decisions.length) {
			const t = trainingDecision(g, bot, tstate);
			const b = decisions[i++];
			const th = {kind: t.kind, n: t.n, legal: t.legal, block_sha256: t.block ? sha(t.block) : null,
				facts_sha256: t.facts === null ? null : sha(t.facts), obs4_sha256: t.obs4 ? sha(JSON.stringify(t.obs4)) : null,
				opts4_sha256: t.opts4 ? sha(JSON.stringify(t.opts4)) : null};
			const bh = {...b};
			if (bh.block_b64 !== undefined && bh.block_sha256 === undefined) bh.block_sha256 = bh.block_b64 ? sha(Buffer.from(bh.block_b64, 'base64')) : null;
			r.decisions++;
			const diffs = ['kind', 'n', 'legal', 'obs4_sha256', 'opts4_sha256', 'facts_sha256', 'block_sha256']
				.filter(f => JSON.stringify(th[f]) !== JSON.stringify(bh[f] === undefined ? null : bh[f]));
			if (t.n <= 1) {
				r.forced++;
				if (!diffs.length) r.forcedIdentical++;
			} else {
				r.positions++;
				if (!diffs.length) r.identical++;
			}
			for (const f of diffs) {
				if (r.differences.length < maxDifferences) r.differences.push({decision: i - 1, turn: g.battle.turn, field: f, training: th[f], bot: bh[f] === undefined ? null : bh[f]});
			}
		}
		const res = g.choose(c.side, c.choice);
		if (!res.ok && c.side !== bot) r.replayErrors++;
	}
	r.recordsLeft = decisions.length - i;
	if (tstate.facts) tstate.facts.endGame(g);
	return r;
}

module.exports = {playerLines, Channel, sha, factPath, loadCalc, loadEncoder, trainingState, trainingDecision,
	compareEngineGames, compareServerGame, parseInputLog, decisionDiffs, diffPaths, gameTeams, natureLeak};
