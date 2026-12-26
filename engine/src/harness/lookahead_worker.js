'use strict';
// TEST MACHINERY: the look-ahead inside a real game worker (engine/src/worker.js), the Python side played over a TCP socket
// with a fake model whose answers are a hash of each block. docs/think-ahead-plan.md 4.5, docs/verification/look-ahead/LA7.md.
//
//   run(games, {look, val, onDone, advice, config, env}) -> {frames, err}      look(decide) -> how many candidates (0: act at once)
//   PROFILES, withProfiles     the inputs of version 1 and of the tiny pack, and the worker's configuration for them
//   packGame(g, seed, {rules, inputs, la, ...})   a game frame with two of the fixed teams (test/fixtures/lookahead-teams.json)
//   results(frames, record's game id) -> [{s, rq, n, result, rows}]     what a game's look-aheads asked and answered, without
//                               running numbers and times
//   alone(record, wanted, {rules, views, inputs, cfg}) -> the same list, made without a worker: the game is replayed, each player
//                               is a BotPlayer that gets its lines and requests only, and la.run answers
//   twins({pairs, seed, rules, plant}) -> report       pairs of games in one worker that differ in what p1 is not shown of p2; as long
//                               as p1's lines and requests are the same (harness/lookahead_spy.js), so must be every row its
//                               look-aheads ask and every table they report. plant: a leak on purpose; it must be reported
//                               (one that the rows or the tables show: 'prng' stands in the text only)

const crypto = require('node:crypto');
const net = require('node:net');
const path = require('node:path');
const {spawn} = require('node:child_process');
const {Teams} = require('pokemon-showdown');
const {encode, FrameDecoder} = require('../protocol');
const {Rng} = require('../rng');

const FACTS = {mode: 'verify'};
const CFG = {depth: 1, opp_width: 2, worlds: 1, opp_model: 'seat', max_leaves: 150, budget_ms: 0};
const TINY = 'tests/v2/fixtures/tiny-pack';
const PROFILES = {'md-v1': {buckets: 'data/bucket-table.json.gz', sets: null, closed: 'neutral'},
	tiny: {buckets: `${TINY}/buckets.json.gz`, sets: `${TINY}/sets.json.gz`, closed: 'believed'}};
const withProfiles = {profiles: PROFILES, defaultProfile: 'tiny'};
const SPY = {NODE_OPTIONS: `--require ${path.resolve(__dirname, 'lookahead_spy.js')}`};
const WORKER = path.resolve(__dirname, '../worker.js');

const sha = (...x) => x.reduce((h, y) => h.update(y), crypto.createHash('sha256'));
const unit = (b, k) => sha(b, String(k)).digest().readUInt32BE(0) / 2 ** 32;
const answer = (block, want, n, m) => ({v: want === 'policy' || want === 'predict' ? null : unit(block, 0),
	top: want === 'value' ? null : Array.from({length: Math.min(m, n)}, (_, i) => [i, Math.log(0.4 / (i + 1))])});
const model = m => ({t: 'la_val', w: m.w, q: m.q, id: m.id, ...answer(m.enc, m.want, m.want === 'predict' ? m.on : m.n, m.m)});
/** A decision's answer without a look-ahead: by the game's name up to a '#', the player and the round. */
const raw = m => Math.floor(unit(Buffer.from(`${String(m.g).split('#')[0]}|${m.s}|${m.rq}`), 1) * m.n);
const seedOf = m => `${String(m.g).split('#')[0]}|${m.s}|${m.rq}`;

function run(games, {look = () => 0, val = model, onDone = null, advice = false, config = {}, env = {}, limitMs = 600000} = {}) {
	return new Promise((resolve, reject) => {
		const frames = [];
		const server = net.createServer(sock => {
			const dec = new FrameDecoder();
			let ended = 0;
			const send = (...objs) => sock.write(Buffer.concat(objs.map(encode)));
			const act = (m, a) => ({t: 'act', w: m.w, g: m.g, s: m.s, q: m.q, a});
			const asked = new Map();
			sock.on('data', chunk => {
				for (const m of dec.push(chunk)) {
					frames.push(m);
					if (m.t === 'ready') send({t: 'go'}, ...games.map(g => ({t: 'game', ...g})));
					else if (m.t === 'decide') {
						const k = look(m);
						if (!k) send(act(m, raw(m)));
						else {
							const cand = Array.from({length: Math.min(k, m.n)}, (_, i) => i);
							const la = {t: 'la', w: m.w, g: m.g, s: m.s, q: m.q, cand, value: 0.5, seed: seedOf(m), mode: advice ? 'advice' : 'play'};
							asked.set(m.q, m);
							if (advice) send(la, act(m, raw(m)));
							else send(la);
						}
					} else if (m.t === 'la_eval') {
						const a = val(m);
						if (a) send(a);
					} else if (m.t === 'la_done') {
						if (onDone) onDone(m);
						if (!advice) send(act(m, m.skipped ? raw(asked.get(m.q)) : 0));
					} else if (m.t === 'end' && ++ended === games.length) setTimeout(() => send({t: 'stop'}), 50);
				}
			});
			sock.on('error', () => {});
		});
		server.listen(0, '127.0.0.1', () => {
			const cfg = {mode: 'match', worker: 0, gen: 0, host: '127.0.0.1', port: server.address().port, seed: 1, facts: FACTS,
				encoder: {rules: 'open', purpose: 'evaluation'}, ...config};
			const child = spawn(process.execPath, [WORKER, JSON.stringify(cfg)], {stdio: ['ignore', 'ignore', 'pipe'], env: {...process.env, ...env}});
			let err = '';
			child.stderr.on('data', d => { err += d; });
			const timer = setTimeout(() => { child.kill('SIGKILL'); reject(new Error(`timeout; stderr: ${err}`)); }, limitMs);
			child.on('exit', () => { clearTimeout(timer); server.close(); resolve({frames, err}); });
		});
	});
}

// Teams of its own, not the tiny pack's: that one is rebuilt with V2, and then nobody knows what these checks still look at.
let fixed = null;
const teams = () => fixed || (fixed = require('../../test/fixtures/lookahead-teams.json').teams.map(t => Teams.unpack(t)));

function packGame(g, seed, more = {}) {
	const rng = new Rng(seed);
	const one = () => Teams.pack(rng.pick(teams()));
	return {g, seed, teams: {p1: one(), p2: one()}, players: {p1: 'py', p2: 'py'}, botSeeds: {p1: 0, p2: 0}, shuffle: true, record: true,
		purpose: 'evaluation', ...more};
}

const plain = ({cand, worlds, rows, steps, finished, refused, cut, skipped}) => JSON.stringify({cand, worlds, rows, steps, finished, refused, cut, skipped});
const rowText = (want, n, m, block) => `${want}|${n}|${m}|${sha(block).digest('hex')}`;

function results(frames, g) {
	const asked = new Map();
	for (const m of frames) {
		if (m.g !== g) continue;
		if (m.t === 'decide') asked.set(m.q, {s: m.s, rq: m.rq, n: m.n, rows: []});
		else if (m.t === 'la_eval') asked.get(m.q).rows.push([m.id, rowText(m.want, m.n, m.m, m.enc)]);
		else if (m.t === 'la_done') Object.assign(asked.get(m.q), {result: plain(m), skipped: m.skipped, spy: m.spy});
	}
	return [...asked.values()].filter(x => x.result).map(x => ({...x, rows: x.rows.sort((a, b) => a[0] - b[0]).map(r => r[1])}));
}

async function alone(record, wanted, {rules, inputs, cfg = CFG, name = record.gameId}) {
	const {Game} = require('../game');
	const {fromPlayer} = require('../lookahead/root');
	const {player} = require('./closed_play');
	const {loadCalc, loadEncoder} = require('./bot_inputs');
	const {factPath} = require('../bot/factpath');
	const {open} = require('../lookahead');
	const views = require('../calc/odds').loadTables(Object.entries(PROFILES).map(([k, p]) => ({name: k, file: p.buckets})));
	const odds = require('../belief').loadSetOdds(path.resolve(__dirname, '../../..', PROFILES.tiny.sets));
	const kit = {calc: loadCalc(), encoder: loadEncoder(), factPath: factPath(), odds};
	const game = new Game({gameId: record.gameId, seed: record.seed, teams: record.teams});
	const bots = {}, read = {p1: 0, p2: 0}, looked = {}, out = [];
	for (const s of ['p1', 'p2']) bots[s] = player({...kit, table: views[inputs[s]]}, s, record.teams[s], {rules});
	const want = new Set(wanted.map(x => `${x.s}|${x.rq}|${x.n}`));
	for (const c of record.choices) {
		for (const s of game.waiting()) {
			if (looked[s]) continue;
			const lines = game.viewLines(s, read[s]);
			read[s] += lines.length;
			bots[s].feed(rules === 'closed' ? lines.filter(l => !l.startsWith('|showteam|')) : lines);
			const request = looked[s] = game.request(s), rq = game.roundOf(s);
			const d = bots[s].decide(request, {refused: game._refused[s].slice()});
			if (d.kind !== 'move' || !want.has(`${s}|${rq}|${d.n}`)) continue;
			const rows = [];
			const la = open({...kit, table: views[inputs[s]], evaluate: async asked => asked.map(r => {
				rows.push(rowText(r.want, r.n, r.m, r.block));
				return answer(r.block, r.want, r.n, r.m);
			})});
			const cand = Array.from({length: Math.min(4, d.n)}, (_, i) => i);
			const r = await la.run(fromPlayer(bots[s], request, {refused: game._refused[s].slice(), profile: inputs[s]}),
				{...cfg, cand, value: 0.5, seed: seedOf({g: name, s, rq})});
			out.push({s, rq, n: d.n, result: plain(r), skipped: r.skipped, rows});
		}
		bots[c.side].chose(c.choice, looked[c.side]);
		game.choose(c.side, c.choice);
		looked[c.side] = null;
		if (game.waiting().length === 2) looked.p1 = looked.p2 = null;
	}
	return out;
}

async function twins({pairs = 12, seed = 1, rules = 'closed', plant = null, cfg = {}, advice = false} = {}) {
	const {forClosed, gendered, nudge, resheet} = require('./lookahead_leak');
	const {changed} = require('./leak');
	const {respread} = require('./botpairs');
	const kinds = rules === 'closed' ? ['item', 'ability', 'move', 'spread', 'sheet', 'nudge', 'seed'] : ['spread', 'nudge', 'seed'];
	const games = [], made = [];
	const la = {p1: {...CFG, ...cfg}, p2: null};
	for (let k = 0; made.length < pairs; k++) {
		const kind = kinds[k % kinds.length], rng = new Rng(seed * 1000 + k), id = `t${seed}.${k}`;
		const a = packGame(`${id}#a`, rng.u32(), {rules, la});
		if (kind === 'seed') { // (genders left open and the order of the sheets come from the seed and are shown: the pair would part at once)
			for (const s of ['p1', 'p2']) a.teams[s] = Teams.pack(gendered(a.teams[s], rng));
			a.shuffle = false;
		}
		const team = Teams.unpack(a.teams.p2);
		const other = kind === 'seed' ? team : kind === 'nudge' ? nudge(team, rng) : kind === 'sheet' ? resheet(team, rng) :
			rules === 'open' ? respread(team, rng) : changed(team, rng.int(6), kind, forClosed().universe, rng);
		if (!other || other.some(s => /illusion/i.test(s.ability))) continue;
		games.push(a, {...a, g: `${id}#b`, seed: kind === 'seed' ? (a.seed ^ 0x5bd1e995) >>> 0 : a.seed, teams: {...a.teams, p2: Teams.pack(other)}});
		made.push({id, kind});
	}
	const {frames, err} = await run(games, {look: m => (m.kind === 'move' && m.s === 'p1' ? 4 : 0), advice, config: withProfiles,
		env: {...SPY, ...(plant && {VESPASIAN_LA_PLANT: plant})}});
	const r = {rules, plant, pairs, decisions: 0, looked: 0, rows: 0, different: 0, diverged: 0, byKind: {}, differentKind: {}, skipped: {}, examples: [],
		crashed: frames.filter(m => m.t === 'end' && !['win', 'tie', 'turncap'].includes(m.reason)).length, err: err.slice(0, 1000)};
	for (const {id, kind} of made) {
		const [a, b] = ['a', 'b'].map(x => results(frames, `${id}#${x}`));
		for (let i = 0; i < Math.min(a.length, b.length); i++) {
			if (a[i].spy !== b[i].spy || a[i].rq !== b[i].rq || a[i].n !== b[i].n) {
				r.diverged++;
				break;
			}
			r.decisions++;
			r.byKind[kind] = (r.byKind[kind] || 0) + 1;
			if (a[i].skipped) r.skipped[a[i].skipped] = (r.skipped[a[i].skipped] || 0) + 1;
			else r.looked++;
			r.rows += a[i].rows.length;
			if (a[i].result === b[i].result && a[i].rows.join() === b[i].rows.join()) continue;
			r.different++;
			r.differentKind[kind] = (r.differentKind[kind] || 0) + 1;
			if (r.examples.length < 5) r.examples.push({id, kind, i, a: a[i].result.slice(0, 300), b: b[i].result.slice(0, 300)});
		}
	}
	return r;
}

module.exports = {teams, run, model, results, alone, twins, packGame, withProfiles, PROFILES, CFG, SPY};
