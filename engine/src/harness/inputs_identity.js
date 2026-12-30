'use strict';
// V3's inputs builder (engine/src/inputs) against today's BotPlayer (engine/src/bot/pipeline.js), the player that V2 trains
// closed sheets with and plays live. Both are given the same lines, requests, and choices of the engine's games, and must agree
//   after every line     on the calculator's input, with what is hidden in it
//   at every decision    on the legal choices, the buckets left of the opponent's spreads, and the model's input rows, byte for byte
// docs/inputs.md has the results.
//
//   await run({decisions | games, seed, modes = MODES, teams = TEAMS, control = null, states = true}) -> report
//   MODES: open sheets, and believed: closed sheets with V2's guesses
//     Both players of a game are compared. In a quarter of the games the names are hidden. Teams: the generator's, V2's
//     training teams, random legal ones, pairs with an Illusion user, and legal ones made of the moves and abilities that
//     write the rare lines (RARE). Half the choices are random, half mostly the strongest attack, or in the rare games the rare
//     moves. Now and then a choice is taken off both lists, as Showdown's refusals do.
//   control: one of CONTROLS, a fault put in the new path on purpose; the report must then hold differences
//   states: false leaves out the comparison after every line (for the times)
//   report: {games, decisions, forced, by: {mode: n}, hidden, previews, states: {same, different}, blocks: {same, different},
//            refusals: {both, old, new, screens}, legalDifferent, narrowingDifferent, errors: {old, new}, examples,
//            events: {name: games it was in}, us, seconds}
//     refusals.screens: decisions that only today's path refuses, for the turns left of a screen that Court Change brought over
//     us: {mode: {before, after, facts}}: medians of the microseconds a decision with a choice takes, with all the lines and
//       forced decisions since the last one: today's, the new one's, and the calculator's part of the new one. For figures worth
//       quoting run it alone:   taskset -c 1 node engine/src/harness/inputs_identity.js --decisions 6000 --seed 7 --states 0
// CLI: node engine/src/harness/inputs_identity.js --decisions 100000 --jobs 4 --seed 1 [--modes open,believed] [--control rules]
//   with --jobs, that many processes share the decisions; exit code 1 when anything differed

const fs = require('node:fs');
const path = require('node:path');
const {execFile} = require('node:child_process');
const {Game} = require('../game');
const {Rng} = require('../rng');
const {teamFromSeed} = require('../teamgen');
const inputs = require('../inputs');
const legalTeams = require('./legal_teams');
const {setup, Seat, breathe, packTeams} = require('./closed_play');
const {main} = require('./cli');

const ROOT = path.resolve(__dirname, '..', '..', '..');
const PACK = path.join(ROOT, 'data/packs/md-v2');
const MODES = ['open', 'believed'];
const TEAMS = ['generator', 'pack', 'legal', 'illusion', 'rare', 'rare'];
const SIDES = ['p1', 'p2'];
const MAX_STEPS = 5000;

/** What the public lines of a game must have held, often enough, for the comparison to mean much. */
const EVENTS = {
	mega: /^\|-mega\|/, 'illusion broken': /^\|replace\|/, transform: /^\|-transform\|/, 'form change': /^\|-formechange\|/,
	'type change': /^\|-start\|[^|]*\|typechange/, roost: /^\|-singleturn\|[^|]*\|move: Roost/, 'ally switch': /^\|swap\|/,
	'skill swap': /^\|-activate\|[^|]*\|(move: )?Skill Swap/, 'item swap': /^\|-activate\|[^|]*\|move: Trick/,
	'court change': /^\|-swapsideconditions/, 'baton pass': /\[from\] (Baton Pass|Shed Tail)/, encore: /^\|-start\|[^|]*\|Encore/,
	disable: /^\|-start\|[^|]*\|Disable/, taunt: /^\|-start\|[^|]*\|move: Taunt/, 'perish song': /^\|-start\|[^|]*\|perish/,
	'trick room': /^\|-fieldstart\|move: Trick Room/, tailwind: /^\|-sidestart\|[^|]*\|move: Tailwind/, spikes: /^\|-sidestart\|[^|]*\|(move: )?(Toxic )?Spikes/,
	'item gone': /^\|-enditem\|/, 'ability taken': /^\|-activate\|[^|]*\|ability: (Mummy|Lingering Aroma|Wandering Spirit)/,
	trace: /\[from\] ability: Trace/, symbiosis: /ability: Symbiosis/, 'cud chew': /ability: Cud Chew/, revival: /^\|-heal\|p\d: [^|]*\|.*Revival Blessing/,
	rampage: /\[from\] ?lockedmove/, 'future sight': /^\|-end\|[^|]*\|move: (Future Sight|Doom Desire)/, wish: /\[from\] move: (Healing )?Wish/, 'stolen item': /^\|-item\|.*\[from\] (move: (Thief|Covet)|ability: (Magician|Pickpocket))/,
};

const RARE = {
	moves: new Set(['transform', 'skillswap', 'courtchange', 'batonpass', 'shedtail', 'allyswitch', 'revivalblessing', 'perishsong', 'thief',
		'covet', 'trick', 'switcheroo', 'roost', 'soak', 'reflecttype', 'encore', 'disable', 'taunt', 'instruct', 'bugbite', 'pluck', 'fling',
		'spikes', 'toxicspikes', 'tailwind', 'trickroom', 'magicroom', 'substitute', 'psychup', 'haze', 'outrage', 'round', 'feint', 'wideguard',
		'reflect', 'lightscreen', 'auroraveil', 'sleeptalk', 'copycat', 'healblock', 'torment', 'yawn', 'leechseed', 'endeavor', 'roleplay', 'futuresight',
		'doomdesire', 'wish', 'healingwish', 'destinybond', 'partingshot']),
	abilities: new Set(['symbiosis', 'cudchew', 'trace', 'mummy', 'lingeringaroma', 'wanderingspirit', 'receiver', 'powerofalchemy', 'imposter',
		'pickpocket', 'magician', 'stancechange', 'hungerswitch', 'dancer', 'klutz', 'illusion', 'shadowtag', 'arenatrap', 'protean', 'libero',
		'costar', 'mimicry', 'colorchange', 'gluttony', 'hospitality', 'magicbounce', 'disguise', 'zerotohero', 'commander', 'forecast', 'moody']),
};

const SCREEN = /own_(reflect|lightscreen|auroraveil)_turns_left has no known\/unknown marker/;
const ENTRIES = 24;
// what shows least even then has more entries
const MORE = {courtchange: 12, revivalblessing: 12, cudchew: 16, symbiosis: 16, transform: 4, mummy: 4, wanderingspirit: 4, roost: 4, perishsong: 2, tailwind: 3, futuresight: 3};

/** The legal list cut down to what is rare: each species' rare moves (with some others when they are few) and abilities. */
function rareUniverse(u) {
	const id = s => String(s).toLowerCase().replace(/[^a-z0-9]+/g, '');
	const species = u.species.flatMap(s => {
		const moves = s.moves.filter(m => RARE.moves.has(id(m))), abilities = s.abilities.filter(a => RARE.abilities.has(id(a)));
		if (!abilities.length && moves.length < 3) return [];
		return [{...s, moves: moves.length < 4 ? [...new Set([...moves, ...s.moves.slice(0, 6)])] : moves, abilities: abilities.length ? abilities : s.abilities}];
	});
	// each rare move and ability has its share of entries, whether one species has it or a hundred, and an entry always holds it
	const entries = Object.entries(RARE).flatMap(([key, names]) => [...names].flatMap(name => {
		const own = species.filter(s => s[key].some(x => id(x) === name));
		return Array.from({length: own.length ? ENTRIES * (MORE[name] || 1) : 0}, (_, i) => {
			const s = own[i % own.length], x = s[key].find(y => id(y) === name);
			// (Cud Chew needs a Berry: half of its sets take their item from `stones`)
			if (name === 'cudchew') return {...s, abilities: [x], stones: u.items.filter(y => /berry$/i.test(y))};
			if (key === 'abilities') return {...s, abilities: [x]};
			return {...s, moves: [...new Set([x, ...s.moves.slice(i % 3), ...s.moves])].slice(0, 4)};
		});
	}));
	return {...u, species: [...species, ...entries]};
}

/** Faults of the new path: each changes what it is given or gives. */
const CONTROLS = {
	line: {lines: ls => ls.filter(l => !l.startsWith('|-damage|'))},
	action: {lines: ls => ls.map(l => l.replace(/^\|move\|/, '|-anim|'))},
	order: {lines: ls => ls.map(l => l.replace(/^(\|move\|[^|]*\|)[^|]*/, '$1Tackle'))},
	rules: {player: o => ({...o, closed: !o.closed})},
	names: {player: o => ({...o, hideNames: !o.hideNames})},
	team: {player: o => ({...o, team: o.team.split(']').reverse().join(']')})},
	choice: {chose: () => {}},
	request: {request: q => (q.side ? {...q, side: {...q.side, pokemon: q.side.pokemon.map(p => ({...p, item: ''}))}} : q)},
	refused: {refused: () => []},
	byte: {rows: b => { const c = Buffer.from(b); c[c.length - 40] ^= 1; return c; }},
};

const median = xs => {
	const s = Float64Array.from(xs).sort();
	return s.length ? Math.round(10 * s[s.length >> 1]) / 10 : null;
};
const since = t => Number(process.hrtime.bigint() - t) / 1e3;

/** Where a byte of a block is: its tensor, row and column (for the examples). */
let layout = null;
function place(block, at) {
	if (at < 40) return `header byte ${at}`;
	if (!layout) layout = JSON.parse(fs.readFileSync(path.join(ROOT, 'vespasian/encoder/schema.json'), 'utf8'));
	const rows = {fact_cat: block.readUInt16LE(20), fact_num: block.readUInt16LE(20), joint: block.readUInt16LE(22), preview_opt: block[19],
		sopt_cat: block[17] + block[18], sopt_num: block[17] + block[18]};
	let pos = 40;
	for (const name of Object.keys(layout.tensors).sort()) {
		const t = layout.tensors[name];
		if (t.mask) continue;
		const width = t.shape.length > 1 ? t.shape[t.shape.length - 1] : 1, size = t.dtype === 'int64' ? 2 : 4;
		const n = rows[name] === undefined ? t.shape.reduce((x, y) => x * y, 1) / width : rows[name];
		if (at < pos + n * width * size) {
			const i = Math.floor((at - pos) / size), col = i % width;
			const f = layout.fields.find(x => x.tensor === name && x.column === (t.shape.length > 1 ? col : i));
			return `${name}[${Math.floor(i / width)}].${f ? f.name : col}`;
		}
		pos += n * width * size;
	}
	return `past the end (byte ${at})`;
}

/** Where two values first differ ('' for nowhere). Not there is null; a yes or no may be 1 or 0. */
function difference(a, b, at = '') {
	const plain = x => (x === undefined ? null : typeof x === 'boolean' ? Number(x) : x);
	[a, b] = [plain(a), plain(b)];
	if (a === null || b === null || typeof a !== 'object' || typeof b !== 'object') return a === b ? '' : `${at}: old ${JSON.stringify(a)}, new ${JSON.stringify(b)}`;
	for (const k of new Set([...Object.keys(a), ...Object.keys(b)])) {
		const d = difference(a[k], b[k], `${at}.${k}`);
		if (d) return d;
	}
	return '';
}

/** One player of a game on both paths. */
class Both {
	constructor(kit, game, side, {closed, hidden, fault, states}) {
		Object.assign(this, {game, side, fault, states, us: {before: 0, after: 0}, read: 0});
		const encoder = {encodeText: (...a) => kit.encoder.encodeText(...a.slice(0, 3), hidden)};
		const factPath = {...kit.factPath, factsText: (...a) => {
			const r = kit.factPath.factsText(...a);
			this.facts = r.text;
			return r;
		}};
		this.bot = new Seat({...kit, encoder, factPath}, game, side, {rules: closed ? 'closed' : 'open'}).bot;
		const given = {side, team: game.packedTeams[side], closed, hideNames: hidden};
		this.next = kit.next.player(fault.player ? fault.player(given) : given);
	}

	time(which, f) {
		const t = process.hrtime.bigint();
		try {
			return f();
		} finally {
			this.us[which] += since(t);
		}
	}

	/** Reads the new lines; -> where the calculator's input first differed after one of them, and how many were compared. */
	lines() {
		const lines = this.game.viewLines(this.side, this.read), {bot, next, fault} = this;
		this.read += lines.length;
		const given = fault.lines ? fault.lines(lines) : lines;
		if (!this.states || given.length !== lines.length) {
			this.time('before', () => bot.feed(lines));
			this.time('after', () => next.lines(given));
			return {n: 0, wrong: []};
		}
		let n = 0;
		const wrong = [];
		lines.forEach((line, i) => {
			this.time('before', () => bot.feed([line]));
			this.time('after', () => next.lines([given[i]]));
			const view = next.view();
			if (!view.sides[this.side === 'p1' ? 'p2' : 'p1'].mons.length) return; // (no sheet yet)
			n++;
			const d = difference(bot.state.input(), view);
			if (d) wrong.push(`${line} ${d}`);
		});
		return {n, wrong};
	}

	/** One decision of today's: {kind, legal, n, block | refused, tk}. */
	old(request, refused) {
		return this.time('before', () => {
			try {
				return this.bot.decide(request, {refused});
			} catch (e) {
				return {refused: e.message};
			}
		});
	}

	ask(request, refused) {
		const {fault, next} = this;
		return this.time('after', () => next.ask(fault.request ? fault.request(request) : request, fault.refused ? fault.refused(refused) : refused));
	}

	rows() {
		return this.time('after', () => {
			try {
				const block = this.next.rows();
				return {block: this.fault.rows ? this.fault.rows(block) : block};
			} catch (e) {
				return {refused: e.message};
			}
		});
	}

	chose(i, choice, request) {
		this.bot.chose(choice, request);
		(this.fault.chose || (k => this.next.chose(k)))(i);
	}
}

/** The joint choice with the most rare moves. */
function rarest(out, rng) {
	const score = a => a.split(', ').reduce((n, text, x) => {
		const m = /^move (\d)/.exec(text);
		return n + (m && RARE.moves.has(((out.request.active || [])[x] || {moves: []}).moves[m[1] - 1].id) ? 1 : 0);
	}, rng.float());
	return out.legal.map(score).reduce((best, v, i, all) => (v > all[best] ? i : best), 0);
}

/** The joint choice whose attacks take the most HP at their best, by the decision's facts. */
function strongest(out, rng) {
	const w = out.facts && JSON.parse(out.facts);
	const slots = out.legal.map(a => a.split(', '));
	const moves = [0, 1].map(x => ((out.request.active || [])[x] || {moves: []}).moves);
	if (!w || out.kind !== 'move') return rng.int(slots.length);
	const at = Object.fromEntries(w.fields.map((f, i) => [f, i]));
	const foe = w.side === 'p1' ? 'p2' : 'p1';
	const score = (text, x) => {
		const m = /^move (\d)(?: (-?\d))?/.exec(text);
		if (!m || Number(m[2]) < 0) return 0;
		const id = moves[x][m[1] - 1].id;
		return (w.groups.active || []).filter(r => r[at.attacker] === `${w.side}${'ab'[x]}` && r[at.move] === id && r[at.range] &&
			(!m[2] || r[at.target] === `${foe}${'ab'[m[2] - 1]}`)).reduce((s, r) => s + r[at.range].hi, 0) + (/mega/.test(text) ? 1 : 0);
	};
	let best = -1, pick = 0;
	slots.forEach((s, i) => {
		const v = score(s[0], 0) + score(s[1], 1) + rng.float();
		if (v > best) [best, pick] = [v, i];
	});
	return pick;
}

function kitOf() {
	const files = {buckets: path.join(PACK, 'buckets.json.gz'), sets: path.join(PACK, 'sets.json.gz')};
	const universe = path.join(PACK, 'universe.json');
	return {...setup({table: files.buckets, sets: files.sets}), next: inputs.load(files), universe: legalTeams.load(),
		rare: rareUniverse(legalTeams.load(universe)), pack: packTeams(path.join(PACK, 'pack.json.gz'))};
}

let shared = null;

function teamsOf(kit, kind, rng) {
	if (kind === 'rare') return () => legalTeams.randomTeam(kit.rare, rng);
	if (kind === 'legal') return () => legalTeams.randomTeam(kit.universe, rng);
	if (kind === 'pack') return () => kit.pack[rng.int(kit.pack.length)];
	return () => teamFromSeed(rng.u32()).team;
}

function drawTeams(kit, kind, rng) {
	const next = teamsOf(kit, kind, rng), out = {p1: next(), p2: next()};
	if (kind === 'illusion') {
		const has = t => t.some(s => String(s.ability).toLowerCase() === 'illusion');
		const side = SIDES[rng.int(2)];
		while (!has(out[side])) out[side] = next();
	}
	return out;
}

/** One game with both paths beside each other. */
function play(kit, {mode, kind, control, states}, rng, r) {
	const game = new Game({gameId: 'inputs', seed: rng.u32(), teams: drawTeams(kit, kind, rng)});
	const hidden = rng.int(4) === 0, closed = mode !== 'open', fault = CONTROLS[control] || {};
	const players = Object.fromEntries(SIDES.map(s => [s, new Both(kit, game, s, {closed, hidden, fault, states})]));
	const greedy = SIDES.map(() => rng.int(2) === 1);
	for (let step = 0; !game.ended && step < MAX_STEPS; step++) {
		const side = game.waiting()[0], p = players[side], request = game.request(side), refused = game._refused[side];
		const note = (what, text) => {
			if (r.examples.length < 40) r.examples.push({what, game: r.games, mode, kind, hidden, side, turn: game.battle.turn, text});
		};
		if (rng.int(20) === 0) {
			const {actions} = game.legal(side);
			if (actions.length > 2) refused.push(actions[rng.int(actions.length)].choice);
		}
		const {n: read, wrong} = p.lines();
		r.states.different += wrong.length;
		r.states.same += read - wrong.length;
		wrong.slice(0, 2).forEach(text => note('state', text));
		const old = p.old(request, refused), n = p.ask(request, refused);
		const legal = old.legal || game.legal(side).actions.map(a => a.choice);
		if (n !== legal.length || legal.some((a, i) => p.next.choice(i) !== a)) {
			r.legalDifferent++;
			note('legal', `${n} choices, not ${legal.length}`);
		}
		if (legal.length > 1) {
			const {block, refused: why} = p.rows();
			r.decisions++;
			r.by[mode]++;
			if (hidden) r.hidden++;
			if (request.teamPreview) r.previews++;
			if (old.refused && why) {
				r.refusals.both++;
				note('refused by both', `${old.refused} / ${why}`);
			} else if (!why && SCREEN.test(old.refused)) r.refusals.screens++;
			else if (old.refused || why) {
				r.refusals[old.refused ? 'old' : 'new']++;
				note('refusal', old.refused ? `only the old path: ${old.refused}` : `only the new path: ${why}`);
			} else if (old.block.equals(block) && p.next.places().join() === old.tk.join()) r.blocks.same++;
			else {
				r.blocks.different++;
				const at = [...old.block.keys()].find(i => old.block[i] !== block[i]);
				note('block', at === undefined ? 'a longer block, or other places' : `${place(old.block, at)}: old ${old.block[at]}, new ${block[at]}`);
			}
			const kept = Object.values(p.bot.narrowing.narrowing.snapshot()); // (none before the first move)
			const left = kept.length && difference(kept, p.next.left());
			if (left) {
				r.narrowingDifferent++;
				note('narrowing', left);
			}
			const {factsNs} = p.next.take(), u = r.times[mode];
			u.before.push(p.us.before);
			u.after.push(p.us.after);
			u.facts.push(factsNs / 1e3);
			p.us = {before: 0, after: 0};
		} else r.forced++;
		const best = kind === 'rare' ? rarest : strongest;
		const out = {legal, request, kind: old.kind, facts: p.facts};
		const i = greedy[SIDES.indexOf(side)] && rng.int(10) ? best(out, rng) : rng.int(legal.length);
		p.chose(i, legal[i], request);
		game.choose(side, legal[i]);
	}
	for (const p of Object.values(players)) {
		r.errors.old += p.bot.narrowing.errors;
		r.errors.new += p.next.errors();
	}
	const log = game.battle.log;
	for (const [name, rx] of Object.entries(EVENTS)) if (log.some(l => rx.test(l))) r.events[name]++;
}

async function run({decisions = Infinity, games = Infinity, seed, modes = MODES, teams = TEAMS, control = null, states = true} = {}) {
	if (!Number.isFinite(seed) || (decisions === Infinity && games === Infinity)) throw new Error('inputs_identity: a seed, and decisions or games, are needed');
	if (control && !CONTROLS[control]) throw new Error(`inputs_identity: no control ${control} (${Object.keys(CONTROLS).join(', ')})`);
	const start = Date.now();
	shared = shared || kitOf();
	const rng = new Rng(seed);
	const r = {seed, games: 0, decisions: 0, forced: 0, by: Object.fromEntries(modes.map(m => [m, 0])), hidden: 0, previews: 0,
		states: {same: 0, different: 0}, blocks: {same: 0, different: 0}, refusals: {both: 0, old: 0, new: 0, screens: 0}, legalDifferent: 0,
		narrowingDifferent: 0, errors: {old: 0, new: 0}, examples: [],
		events: Object.fromEntries(Object.keys(EVENTS).map(e => [e, 0])),
		times: Object.fromEntries(modes.map(m => [m, {before: [], after: [], facts: []}]))};
	while (r.decisions < decisions && r.games < games) {
		play(shared, {mode: modes[r.games % modes.length], kind: teams[Math.floor(r.games / modes.length) % teams.length], control, states}, rng, r);
		r.games++;
		await breathe();
	}
	const {times, ...rest} = r;
	const us = Object.fromEntries(modes.map(m => [m, Object.fromEntries(Object.entries(times[m]).map(([k, xs]) => [k, median(xs)]))]));
	return {...rest, us, seconds: Math.round((Date.now() - start) / 1000)};
}

const failed = r => r.states.different + r.blocks.different + r.refusals.old + r.refusals.new + r.legalDifferent + r.narrowingDifferent +
	Math.abs(r.errors.old - r.errors.new) > 0;

/** Adds up the reports of several processes. */
function sum(reports) {
	const add = (a, b) => {
		if (typeof a === 'number') return a + b;
		if (Array.isArray(a)) return a.concat(b);
		return Object.fromEntries(Object.keys(a).map(k => [k, add(a[k], b[k])]));
	};
	const seconds = Math.max(...reports.map(r => r.seconds)), seeds = reports.map(r => r.seed);
	return {...reports.map(({us, seed, ...r}) => r).reduce(add), seconds, seeds};
}

module.exports = {run, place, sum, failed, kitOf, drawTeams, rarest, strongest, MODES, TEAMS, CONTROLS, EVENTS, SCREEN};

if (require.main === module) {
	main(async a => {
		const list = x => (x ? String(x).split(',') : undefined);
		if (!a.jobs) {
			const r = await run({decisions: a.decisions, games: a.games, seed: a.seed, modes: list(a.modes), teams: list(a.teams), control: a.control,
				states: a.states !== 0});
			if (failed(r)) process.exitCode = 1;
			return r;
		}
		const rest = ['modes', 'teams', 'control', 'states'].flatMap(k => (a[k] !== undefined ? [`--${k}`, String(a[k])] : []));
		const reports = await Promise.all([...Array(a.jobs).keys()].map(j => new Promise((done, fail) => {
			execFile(process.execPath, [__filename, '--decisions', String(Math.ceil(a.decisions / a.jobs)), '--seed', String(a.seed * 1000 + j), ...rest],
				{maxBuffer: 1 << 26}, (e, stdout, stderr) => (stdout ? done(JSON.parse(stdout)) : fail(new Error(stderr || e.message))));
		})));
		const r = sum(reports);
		if (failed(r)) process.exitCode = 1;
		return r;
	});
}
