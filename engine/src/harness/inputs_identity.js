'use strict';
// V3's inputs builder (engine/src/inputs) against today's path, decision by decision, in games of the engine: the legal
// choices must be the same texts and the model's input rows the same bytes. docs/inputs.md has the results.
//
//   await run({decisions | games, seed, modes = MODES, teams = TEAMS, control = null, start}) -> report
//   MODES: how the player's view is made, as V2's workers do it
//     open       open sheets (FactSession, Observer4, the encoder)
//     neutral    the same with closed sheets: the encoder leaves out what was not shown
//     believed   closed sheets with V2's guesses (BotPlayer with beliefs)
//   Both players of a game are compared. In a quarter of the games the names are hidden. Teams: the generator's, V2's
//   training teams, random legal ones, pairs with an Illusion user, and legal ones made of the moves and abilities that
//   write the rare lines (RARE). Half the choices are random, half mostly the
//   strongest attack, or in the rare games the rare moves. Now and then a choice is taken off both lists, as Showdown's refusals do.
//   control: one of CONTROLS, a fault put in the new path on purpose; the report must then hold differences
//   report: {games, decisions, forced, by: {mode: n}, hidden, previews, blocks: {same, different}, refusals: {both, old, new},
//            legalDifferent, examples, events: {name: games it was in}, us, seconds}
//     us: {mode: microseconds a decision with a choice takes}, medians. before: legal list, observer, options, encoder;
//       after: the same work in the new path; factsBefore, factsAfter: the calculator's part, in neither (before writes JSON).
//       narrowingBefore, narrowingAfter: means, for lines -> observation -> buckets left, without reading the battle's state.
//       For figures worth quoting run it alone:
//       taskset -c 1 node engine/src/harness/inputs_identity.js --decisions 6000 --seed 7
// CLI: node engine/src/harness/inputs_identity.js --decisions 100000 --jobs 4 --seed 1 [--modes open,believed] [--control rules]
//   with --jobs, that many processes share the decisions; exit code 1 when anything differed

const fs = require('node:fs');
const path = require('node:path');
const {execFile} = require('node:child_process');
const {Game} = require('../game');
const {Rng} = require('../rng');
const {legalActions} = require('../actions');
const {FactSession} = require('../calc/session');
const factdata = require('../calc/factdata');
const {Observer4, options4} = require('../obs4');
const {tokenKeys} = require('../bot/pipeline');
const {teamFromSeed} = require('../teamgen');
const inputs = require('../inputs');
const legalTeams = require('./legal_teams');
const {setup, Seat, breathe, packTeams} = require('./closed_play');
const {main} = require('./cli');

const ROOT = path.resolve(__dirname, '..', '..', '..');
const PACK = path.join(ROOT, 'data/packs/md-v2');
const MODES = ['open', 'neutral', 'believed'];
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
	rampage: /\[from\] ?lockedmove/, 'stolen item': /^\|-item\|.*\[from\] (move: (Thief|Covet)|ability: (Magician|Pickpocket))/,
};

const RARE = {
	moves: new Set(['transform', 'skillswap', 'courtchange', 'batonpass', 'shedtail', 'allyswitch', 'revivalblessing', 'perishsong', 'thief',
		'covet', 'trick', 'switcheroo', 'roost', 'soak', 'reflecttype', 'encore', 'disable', 'taunt', 'instruct', 'bugbite', 'pluck', 'fling',
		'spikes', 'toxicspikes', 'tailwind', 'trickroom', 'magicroom', 'substitute', 'psychup', 'haze', 'outrage', 'round', 'feint', 'wideguard',
		'reflect', 'lightscreen', 'auroraveil', 'sleeptalk', 'copycat', 'healblock', 'torment', 'yawn', 'leechseed', 'endeavor', 'roleplay']),
	abilities: new Set(['symbiosis', 'cudchew', 'trace', 'mummy', 'lingeringaroma', 'wanderingspirit', 'receiver', 'powerofalchemy', 'imposter',
		'pickpocket', 'magician', 'stancechange', 'hungerswitch', 'dancer', 'klutz', 'illusion', 'shadowtag', 'arenatrap', 'protean', 'libero',
		'costar', 'mimicry', 'colorchange', 'gluttony', 'hospitality', 'magicbounce', 'disguise', 'zerotohero', 'commander', 'forecast', 'moody']),
};

const ENTRIES = 24;
// what shows least even then has more entries
const MORE = {courtchange: 12, revivalblessing: 12, cudchew: 16, symbiosis: 16, transform: 4, mummy: 4, wanderingspirit: 4, roost: 4, perishsong: 2, tailwind: 3};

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
	line: {lines: ls => { const i = ls.findIndex(l => l.startsWith('|-damage|')); return i < 0 ? ls : ls.filter((_, k) => k !== i); }},
	rules: {seat: o => ({...o, closed: !o.closed})},
	names: {seat: o => ({...o, hideNames: !o.hideNames})},
	narrowing: {watch: () => {}},
	reset: {forget: () => {}},
	belief: {beliefs: b => ({...b, opp: b.opp.map(o => ({...o, guessedMoves: o.guessedMoves.map((g, i) => (i ? g : {...g, p: g.p * 0.999}))}))})},
	refused: {refused: () => []},
	byte: {block: b => { const c = Buffer.from(b); c[c.length - 40] ^= 1; return c; }},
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

/** Tells `seat` what this player's Narrowing sees and forgets, and keeps the time of both. */
function follow(kit, narrowing, seat, us, wrong) {
	let mine = 0;
	const send = to => {
		const t = process.hrtime.bigint();
		try {
			to(seat);
		} catch (e) {
			wrong(e.message);
		}
		mine += since(t);
	};
	for (const name of ['observeHit', 'observeOrder']) {
		const old = narrowing[name].bind(narrowing);
		narrowing[name] = seen => {
			mine = 0;
			let packing = 0; // of the battle's state: in neither
			const {packed} = seen;
			const timed = packed && {packed: () => {
				const t = process.hrtime.bigint();
				const p = packed();
				packing += since(t);
				return p;
			}};
			kit.watcher = send;
			const t = process.hrtime.bigint();
			try {
				return old({...seen, ...timed});
			} finally {
				us.before += since(t) - mine - packing;
				us.after += mine;
				kit.watcher = null;
			}
		};
	}
}

/** Today's path for both players of an open or neutral game, as engine/src/worker.js runs it. */
class Today {
	constructor(kit, game, {rules, hidden}) {
		Object.assign(this, {kit, game, hidden, read: {p1: 0, p2: 0}});
		this.obs = Object.fromEntries(SIDES.map(s => [s, new Observer4(s, {rules})]));
		const n = kit.session.startGame(game);
		this.narrowing = side => n.narrowing(side);
	}

	decide(side, out) {
		const {kit, game} = this;
		let t = process.hrtime.bigint();
		const legal = legalActions(out.request, {exclude: game._refused[side]});
		let us = since(t);
		out.legal = legal;
		out.lines = [];
		if (legal.actions.length <= 1) return;
		const facts = kit.session.decide(game, side).text;
		out.factsText = facts;
		out.lines = game.viewLines(side, this.read[side]);
		this.read[side] += out.lines.length;
		t = process.hrtime.bigint();
		const ob = this.obs[side];
		ob.update(out.lines);
		const obs = ob.observe(out.request, {facts: null});
		const texts = [JSON.stringify(obs), JSON.stringify(options4(legal))];
		out.old = kit.encode(...texts, facts, this.hidden);
		us += since(t);
		out.before = us;
		out.tokens = tokenKeys(obs);
	}

	chose() {}

	end() {
		this.kit.session.endGame(this.game);
	}
}

/** Today's path with V2's guesses: a BotPlayer for each player, and what it knows and guesses at each decision. */
class TodayBelieved {
	constructor(kit, game, {hidden}) {
		this.sheets = {};
		let factsDone = null;
		const factPath = {...kit.factPath, factsText: (...a) => {
			const r = kit.factPath.factsText(...a);
			this.text = r.text;
			factsDone = process.hrtime.bigint();
			return r;
		}};
		const encoder = {encodeText: (o, p, f) => {
			const block = kit.encode(o, p, f, hidden);
			this.before = since(factsDone);
			return block;
		}};
		this.seats = Object.fromEntries(SIDES.map(s => [s, new Seat({...kit, factPath, encoder}, game, s)]));
		for (const s of SIDES) {
			const bot = this.seats[s].bot, show = bot._shownSheets.bind(bot);
			bot._shownSheets = read => {
				if (!read) this.lines = bot.viewNew.slice();
				show(read);
				if (!read && !this.sheets[s]) this.sheets[s] = bot.viewNew.filter(l => l.startsWith('|showteam|'));
			};
		}
	}

	decide(side, out) {
		const seat = this.seats[side], bot = seat.bot;
		let d;
		try {
			d = seat.look();
		} catch (e) {
			throw new Error(`today's closed path: ${e.message}`);
		}
		out.legal = {kind: d.kind, actions: d.legal.map(choice => ({choice}))};
		out.lines = [];
		if (d.n <= 1) return;
		const guess = (id, p) => (id === null || id === undefined ? undefined : {id, p});
		out.beliefs = {sheets: this.sheets[side], opp: bot.state.sides[side === 'p1' ? 'p2' : 'p1'].sheet.map((set, k) => {
			const shown = bot.state.shown(k), now = bot.state.now(k), b = bot.beliefs.forObserver(k);
			const text = x => (x === null ? undefined : x);
			return {species: set.species, item: text(shown.item), ability: text(shown.ability), moves: shown.moves, nowItem: text(now.item),
				nowAbility: text(now.ability), guessedItem: guess(b.item, b.itemP), guessedAbility: guess(b.ability, b.abilityP), guessedMoves: b.moves};
		})};
		Object.assign(out, {lines: this.lines, factsText: this.text, old: d.block, before: this.before, tokens: d.tk});
	}

	narrowing(side) {
		return this.seats[side].bot.narrowing.narrowing;
	}

	/** Calls back when what was worked out of an entry is dropped, because a guess changed. */
	onReset(side, forget) {
		const pn = this.seats[side].bot.narrowing, reset = pn.reset.bind(pn);
		pn.reset = k => {
			reset(k);
			forget(k);
		};
	}

	chose(side, choice) {
		this.seats[side].bot.chose(choice, this.seats[side].request);
	}

	end() {}
}

/** The joint choice with the most rare moves. */
function rarest(out, rng) {
	const score = a => a.choice.split(', ').reduce((n, text, x) => {
		const m = /^move (\d)/.exec(text);
		return n + (m && RARE.moves.has(((out.request.active || [])[x] || {moves: []}).moves[m[1] - 1].id) ? 1 : 0);
	}, rng.float());
	return out.legal.actions.map(score).reduce((best, v, i, all) => (v > all[best] ? i : best), 0);
}

/** The joint choice whose attacks take the most HP at their best, by the decision's facts. */
function strongest(out, rng) {
	const {actions} = out.legal;
	const w = out.factsText && JSON.parse(out.factsText);
	const slots = actions.map(a => a.choice.split(', '));
	const moves = [0, 1].map(x => ((out.request.active || [])[x] || {moves: []}).moves);
	if (!w || out.legal.kind !== 'move') return rng.int(actions.length);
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
	const kit = setup({table: path.join(PACK, 'buckets.json.gz'), sets: path.join(PACK, 'sets.json.gz')});
	// what the calculator was asked last: the new path is given the same
	const ask = kit.calc.factsPacked.bind(kit.calc);
	kit.calc.factsPacked = (packed, o) => {
		kit.asked = {packed, ...o};
		const t = process.hrtime.bigint();
		const out = ask(packed, o);
		kit.factsUs = since(t);
		return out;
	};
	// what narrowing saw: told to the seat of the player who saw it
	kit.watcher = null;
	const tell = (name, send) => {
		const old = kit.calc[name].bind(kit.calc);
		kit.calc[name] = (...a) => {
			const out = old(...a);
			if (kit.watcher) kit.watcher(seat => send(seat, a));
			return out;
		};
	};
	tell('narrowHitPacked', (seat, [packed, request, , , seen]) => seat.hit(packed, request, seen));
	tell('narrowOrderPacked', (seat, [packed, order]) => seat.order(packed, order));
	const {encoder} = kit;
	kit.encode = (...a) => {
		try {
			return encoder.encodeText(...a);
		} catch (e) {
			return {refused: e.message};
		}
	};
	kit.session = new FactSession({calc: kit.calc, table: kit.table, costCounters: false});
	kit.next = inputs.load();
	factdata.attach(kit.next, kit.table);
	kit.universe = legalTeams.load();
	kit.rare = rareUniverse(legalTeams.load(path.join(PACK, 'universe.json')));
	kit.pack = packTeams(path.join(PACK, 'pack.json.gz'));
	return kit;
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
function play(kit, {mode, kind, control}, rng, r) {
	const game = new Game({gameId: 'inputs', seed: rng.u32(), teams: drawTeams(kit, kind, rng)});
	const hidden = rng.int(4) === 0, closed = mode !== 'open', fault = CONTROLS[control] || {};
	const today = mode === 'believed' ? new TodayBelieved(kit, game, {hidden}) : new Today(kit, game, {rules: closed ? 'closed' : 'open', hidden});
	const same = x => x;
	const seats = Object.fromEntries(SIDES.map(side => [side, kit.next.seat((fault.seat || same)({side, closed, hideNames: hidden}))]));
	const note = (what, side, text) => {
		if (r.examples.length < 40) r.examples.push({what, game: r.games, mode, kind, hidden, side, turn: game.battle.turn, text});
	};
	const watch = fault.watch || follow;
	for (const side of SIDES) {
		watch(kit, today.narrowing(side), seats[side], r.times[mode].narrowing, text => {
			r.refusals.new++;
			note('narrowing', side, text);
		});
		if (today.onReset) today.onReset(side, fault.forget || (k => seats[side].reset(k)));
	}
	const greedy = SIDES.map(() => rng.int(2) === 1);
	for (let step = 0; !game.ended && step < MAX_STEPS; step++) {
		const side = game.waiting()[0];
		const out = {request: game.request(side)};
		if (rng.int(20) === 0) {
			const {actions} = game.legal(side);
			if (actions.length > 2) game._refused[side].push(actions[rng.int(actions.length)].choice);
		}
		today.decide(side, out);
		const list = out.legal.actions, seat = seats[side];
		let t = process.hrtime.bigint();
		const n = seat.legal(out.request, (fault.refused || same)(game._refused[side]));
		let us = since(t);
		if (n !== list.length || list.some((a, i) => seat.choice(i) !== a.choice)) {
			r.legalDifferent++;
			note('legal', side, `${n} choices, not ${list.length}`);
		}
		if (list.length > 1) {
			const lines = (fault.lines || same)(out.lines), facts = kit.asked;
			const beliefs = out.beliefs && (fault.beliefs || same)(out.beliefs);
			seat.take();
			t = process.hrtime.bigint();
			let block;
			try {
				seat.lines(lines);
				block = seat.encode(facts, beliefs);
			} catch (e) {
				block = {refused: e.message};
			}
			us += since(t);
			if (fault.block && !block.refused) block = fault.block(block);
			r.decisions++;
			r.by[mode]++;
			if (hidden) r.hidden++;
			if (out.legal.kind === 'preview') r.previews++;
			if (out.old.refused && block.refused) {
				r.refusals.both++;
				note('refused by both', side, `${out.old.refused} / ${block.refused}`);
			} else if (out.old.refused || block.refused) {
				r.refusals[out.old.refused ? 'old' : 'new']++;
				note('refusal', side, out.old.refused ? `only the old path: ${out.old.refused}` : `only the new path: ${block.refused}`);
			} else if (out.old.equals(block) && seat.places().join() === out.tokens.join()) r.blocks.same++;
			else {
				r.blocks.different++;
				const at = [...out.old.keys()].find(i => out.old[i] !== block[i]);
				note('block', side, at === undefined ? 'a longer block, or other places' : `${place(out.old, at)}: old ${out.old[at]}, new ${block[at]}`);
			}
			const factsUs = seat.take().factsNs / 1e3;
			const u = r.times[mode];
			u.before.push(out.before);
			u.after.push(us - factsUs);
			u.factsAfter.push(factsUs);
			u.factsBefore.push(kit.factsUs);
		} else r.forced++;
		const best = kind === 'rare' ? rarest : strongest;
		const i = greedy[SIDES.indexOf(side)] && rng.int(10) ? best(out, rng) : rng.int(list.length);
		today.chose(side, list[i].choice);
		game.choose(side, list[i].choice);
	}
	today.end();
	const log = game.battle.log;
	for (const [name, rx] of Object.entries(EVENTS)) if (log.some(l => rx.test(l))) r.events[name]++;
}

async function run({decisions = Infinity, games = Infinity, seed, modes = MODES, teams = TEAMS, control = null} = {}) {
	if (!Number.isFinite(seed) || (decisions === Infinity && games === Infinity)) throw new Error('inputs_identity: a seed, and decisions or games, are needed');
	if (control && !CONTROLS[control]) throw new Error(`inputs_identity: no control ${control} (${Object.keys(CONTROLS).join(', ')})`);
	const start = Date.now();
	shared = shared || kitOf();
	const rng = new Rng(seed);
	const r = {seed, games: 0, decisions: 0, forced: 0, by: Object.fromEntries(modes.map(m => [m, 0])), hidden: 0, previews: 0,
		blocks: {same: 0, different: 0}, refusals: {both: 0, old: 0, new: 0}, legalDifferent: 0, examples: [],
		events: Object.fromEntries(Object.keys(EVENTS).map(e => [e, 0])),
		times: Object.fromEntries(modes.map(m => [m, {before: [], after: [], factsBefore: [], factsAfter: [], narrowing: {before: 0, after: 0}}]))};
	while (r.decisions < decisions && r.games < games) {
		play(shared, {mode: modes[r.games % modes.length], kind: teams[Math.floor(r.games / modes.length) % teams.length], control}, rng, r);
		r.games++;
		await breathe();
	}
	const {times, ...rest} = r;
	const us = Object.fromEntries(modes.map(m => {
		const {narrowing, ...lists} = times[m], round = x => Math.round(10 * x / Math.max(1, r.by[m])) / 10;
		return [m, {...Object.fromEntries(Object.entries(lists).map(([k, xs]) => [k, median(xs)])),
			narrowingBefore: round(narrowing.before), narrowingAfter: round(narrowing.after)}];
	}));
	return {...rest, us, seconds: Math.round((Date.now() - start) / 1000)};
}

const failed = r => r.blocks.different + r.refusals.old + r.refusals.new + r.legalDifferent > 0;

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

module.exports = {run, sum, failed, MODES, TEAMS, CONTROLS};

if (require.main === module) {
	main(async a => {
		const list = x => (x ? String(x).split(',') : undefined);
		if (!a.jobs) {
			const r = await run({decisions: a.decisions, games: a.games, seed: a.seed, modes: list(a.modes), teams: list(a.teams), control: a.control});
			if (failed(r)) process.exitCode = 1;
			return r;
		}
		const rest = ['modes', 'teams', 'control'].flatMap(k => (a[k] ? [`--${k}`, String(a[k])] : []));
		const reports = await Promise.all([...Array(a.jobs).keys()].map(j => new Promise((done, fail) => {
			execFile(process.execPath, [__filename, '--decisions', String(Math.ceil(a.decisions / a.jobs)), '--seed', String(a.seed * 1000 + j), ...rest],
				{maxBuffer: 1 << 26}, (e, stdout, stderr) => (stdout ? done(JSON.parse(stdout)) : fail(new Error(stderr || e.message))));
		})));
		const r = sum(reports);
		if (failed(r)) process.exitCode = 1;
		return r;
	});
}
