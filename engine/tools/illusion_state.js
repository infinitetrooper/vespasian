'use strict';
// Test tool: what each player's readers say of a game with an Illusion user, against the simulator's own state.
//
//   node engine/tools/illusion_state.js [--games N] [--seed S] [--root DIR]
//       prints one JSON object (run() below); exit 1 when anything differs. --root: another checkout whose engine/src
//       is judged (to compare before and after a change); the games and the truth are this one's.
//
//   node engine/tools/illusion_state.js --against DIR [--games N] [--seed S]
//       compare(): the same games read by DIR's engine/src (an older checkout) and by this one, both held against the
//       battle itself (no allowance for what the player can't know): of the decisions, how many this one reads better,
//       worse or the same (the number of wrong values over the opponent's Pokémon: slot, fainted, HP, status, boosts).
//       An ordinary disguise is wrong the same way in both.
//
// Random-bot games in which one side always brings its Illusion user (harness/illusion_teams.js), sheets open and closed
// in turn. At every decision, for the player who decides:
//   observer   Observer4's lists, for both sides: who stands in which slot, fainted, HP, status, boosts;
//   history    history.js: who is on the field (the same as the truth's);
//   reader     the calculator's input (calc/state.js, open sheets): who stands where, fainted, HP, status, boosts, item.
// The truth is the battle object, turned into what that player was shown: the own side as it is; an opponent's
// disguised Pokémon under the name it is shown as; the Illusion user itself as never seen until a line names it. This tool
// may read the battle object for that; the readers never do. Not compared (counted in `skipped`), because the player is
// shown something the battle object no longer holds, or never could be told:
//   twoNames   two opposing Pokémon shown under one name now, or the first of them after the newcomer left again (the
//              observer keeps its guess: decisions.md, "Phase 4 Illusion beside its disguise");
//   left       a Pokémon whose name an Illusion user carried off the field unrevealed, and that user, until shown again;
//   again      an Illusion user shown as itself before and disguised again (its own last shown state is not in the battle);
//   fallen     the pair after a faint under a shared or borrowed name, on the bench, until one is shown again;
//   bench      HP and status of a benched Pokémon with Regenerator or Natural Cure (healed out of sight).

const path = require('node:path');

const toID = s => String(s || '').toLowerCase().replace(/[^a-z0-9]+/g, '');
const BOOSTS = ['atk', 'def', 'spa', 'spd', 'spe', 'accuracy', 'evasion'];
const boostsOf = b => BOOSTS.map(k => b[k] || 0).join();
const pctOf = p => parseInt(p.getHealth().shared, 10); // Showdown's own shown percentage ('54/100y', '0 fnt')
const statusOf = p => (p.fainted || p.status === 'fnt' ? '' : p.status || '');

/** Follows one side's Illusion users through a battle's log and state: which names can't be judged. */
class Shown {
	constructor(battle, sid) {
		this.b = battle;
		this.side = battle[sid];
		this.at = 0;
		this.slots = {}; // slot letter -> the name shown there
		this.named = new Set(); // names a switch, drag or replace line gave
		this.fell = new Map(); // name -> 'alone' | 'beside': shown fainting, not shown since coming back
		this.left = new Set(); // names an Illusion user left the field under, unrevealed, not shown since
		this.empty = new Set();
		this.under = null; // the name the Illusion user last stood under
		this.known = null; // the slot where the lines have shown the Illusion user to stand though still disguised
		this.struck = new Set(); // slots whose Pokémon took an attack's hit in this stay (an untagged damage line, not the mover's)
		this.mover = null;
		this.unrevealedHits = 0; // such hits on a disguised Pokémon with no |replace| after them: must stay 0
	}

	user() {
		return this.side.pokemon.find(p => toID(p.set.ability) === 'illusion') || null;
	}

	read() {
		const rx = new RegExp(`^\\|(switch|drag|replace|faint|swap)\\|${this.side.id}([ab]): ([^|]*)(?:\\|([^|]*))?`);
		const z = this.user();
		for (; this.at < this.b.log.length; this.at++) {
			const l = this.b.log[this.at].split('|');
			const w = /^p[12][ab]: /.test(l[2] || '') ? l[2].slice(0, 3) : null;
			if (!l[1] || l[1] === 'upkeep' || l[1] === 'turn') this.mover = null;
			else if (l[1] === 'move') this.mover = w;
			else if (l[1] === '-damage' && w && w !== this.mover && l.length === 4 && w.startsWith(this.side.id)) this.struck.add(w[2]);
			const m = rx.exec(this.b.log[this.at]);
			if (!m) continue;
			const [, cmd, s, name, arg] = m;
			const o = s === 'a' ? 'b' : 'a';
			const two = this.slots.a && this.slots.a === this.slots.b;
			if (cmd === 'swap') {
				if (Number(arg) !== 'ab'.indexOf(s)) {
					[this.slots.a, this.slots.b] = [this.slots.b, this.slots.a];
					this.struck = new Set([...this.struck].map(x => (x === 'a' ? 'b' : 'a')));
					for (const f of ['first', 'stays', 'known']) if (this[f]) this[f] = this[f] === 'a' ? 'b' : 'a';
				}
			} else if (cmd === 'faint') {
				if (this.known === s) this.fell.set(z.name, 'alone');
				else if (this.slots[o] === name && this.struck.has(s) && z) {
					this.known = o;
					this.named.add(z.name);
				}
				if (this.known !== s) this.fell.set(name, this.slots[o] === name && !this.known ? 'beside' : 'alone');
				if (this.known === s) this.known = null;
				this.slots[s] = null;
				if (this.stays === s) this.stays = null;
			} else {
				if (cmd !== 'replace') {
					if (this.fell.has(name)) this.returned = true;
					this.fell.delete(name);
					this.left.delete(name);
				}
				this.struck.delete(s);
				if (this.known === s) this.known = null;
				if (this.stays === s || cmd === 'replace') this.stays = null;
				if (two && cmd !== 'replace' && this.first === o) this.stays = o; // the newcomer left, the first of the two stays
				if (cmd !== 'replace' && this.slots[o] === name) this.first = o;
				this.slots[s] = name;
				this.named.add(name);
			}
		}
		if (!z) return this;
		if (z.isActive && !z.fainted && z.illusion && this.struck.has('ab'[z.position])) this.unrevealedHits++;
		if (z.isActive && z.illusion && !this.known) this.under = z.illusion.name;
		else if (z.isActive || this.named.has(z.name) && !z.illusion && !this.under) this.under = null;
		if (!z.isActive && !z.fainted && this.under) {
			this.left.add(this.under);
			this.under = null;
		}
		return this;
	}

	/** Pokémon -> why it is not compared (null: compared), and what it was shown as. */
	expect() {
		const z = this.user();
		const out = new Map();
		const two = this.slots.a && this.slots.a === this.slots.b;
		for (const p of this.side.pokemon) {
			const e = {p, as: p, skip: null, seen: p.isActive || p.previouslySwitchedIn > 0};
			const onField = p.isActive && !p.fainted;
			if ((two || this.stays) && [this.slots[two ? 'a' : this.stays], z && z.name].includes(p.name)) e.skip = 'twoNames';
			else if (z && z.isActive && !z.fainted && z.illusion && !this.known) {
				if (p === z.illusion) e.as = z;
				else if (p === z) {
					if (this.named.has(z.name)) e.skip = 'again';
					else e.hidden = true;
				}
			}
			if (!e.skip && z && p !== z && !onField && e.as === p && this.left.has(p.name)) e.skip = 'left';
			if (!e.skip && z && p !== z && !onField && e.as === p && this.fell.has(p.name)) e.skip = p.fainted ? null : 'fallen';
			if (!e.skip && z && p === z && !e.hidden && !this.returned) {
				if (!this.named.has(z.name)) e.hidden = true;
				else if (z.fainted && !this.fell.has(z.name)) e.skip = 'again';
			}
			if (!e.skip && z && p === z && !z.isActive && !z.fainted && this.named.has(z.name) && this.left.size) e.skip = 'left';
			out.set(p, e);
		}
		return out;
	}
}

function truthOf(e, own) {
	const p = e.as;
	const pos = p.isActive && !p.fainted ? p.position : null;
	if (!own && (e.hidden || !(e.seen || e.as !== e.p))) return {pos: null, fainted: false, hp: 100, status: '', boosts: boostsOf({}), hidden: true};
	return {pos, fainted: !!p.fainted, hp: pctOf(p), status: statusOf(p), boosts: pos === null ? boostsOf({}) : boostsOf(p.boosts)};
}

function run({games, seed, root = path.resolve(__dirname, '../..'), maxExamples = 12} = {}) {
	const src = f => require(path.join(root, 'engine/src', f));
	const {IllusionPairs, bringIllusion} = require('../src/harness/illusion_teams');
	const {Teams3} = require('../src/calc/teams3');
	const {Game} = require('../src/game');
	const {RandomBot} = require('../src/bots/random');
	const {decide} = require('../src/decide');
	const {Observer4} = src('obs4');
	const {readState} = src('calc/state');
	const pairs = new IllusionPairs({seed, normal: new Teams3({seed})});
	const out = {games: 0, decisions: 0, compared: 0, reveals: 0, disguisedFaints: 0, besideFaints: 0, unrevealedHits: 0,
		skipped: {twoNames: 0, left: 0, again: 0, fallen: 0, bench: 0}, differ: 0, differences: {}, examples: []};
	const bad = (what, info) => {
		out.differ++;
		out.differences[what] = (out.differences[what] || 0) + 1;
		if (out.examples.length < maxExamples) out.examples.push({what, ...info});
	};
	for (let n = 0; n < games; n++) {
		const t = pairs.pair(n);
		const g = new Game({gameId: `illusion${n}`, seed: (seed + n) >>> 0, teams: {p1: t.p1, p2: t.p2}});
		const rules = n % 4 < 2 ? 'open' : 'closed';
		const bots = {}, ob = {}, read = {p1: 0, p2: 0}, shown = {};
		for (const s of ['p1', 'p2']) {
			bots[s] = new RandomBot({seed: (seed ^ (2 * n + (s === 'p1' ? 1 : 0))) >>> 0});
			if (t[s].some(m => toID(m.ability) === 'illusion')) bots[s] = bringIllusion(bots[s], t[s]);
			ob[s] = new Observer4(s, {rules});
			shown[s] = new Shown(g.battle, s);
		}
		for (let guard = 0; !g.ended && guard < 3000; guard++) {
			for (const s of ['p1', 'p2']) shown[s].read();
			for (const side of g.waiting()) {
				const lines = g.viewLines(side, read[side]);
				read[side] += lines.length;
				ob[side].update(lines);
				const {request} = g.requestAndLegal(side);
				const o = ob[side].observe(request, {facts: null});
				if (o.preview) continue;
				out.decisions++;
				const input = readState(g.battle, side);
				for (const s of ['p1', 'p2']) {
					const own = s === side, rel = own ? 'own' : 'opp';
					const exp = own ? new Map(g.battle[s].pokemon.map(p => [p, {p, as: p, skip: null, seen: true}])) : shown[s].expect();
					for (const [p, e] of exp) {
						if (e.skip) {
							out.skipped[e.skip]++;
							continue;
						}
						const k = g.battle[s].team.indexOf(p.set);
						const w = truthOf(e, own);
						const quiet = !own && w.pos === null && /^(regenerator|naturalcure)$/.test(p.ability);
						if (quiet) out.skipped.bench++;
						const m = o[rel].find(x => x.sheet === k);
						const r = input.sides[s].mons[k];
						const h = o.history.mons[`${rel}:${m.key}`];
						const slot = input.sides[s].active.findIndex((x, i) => x === k && !r.fainted && i < 2);
						const exact = own ? e.as.hp : null;
						const got = {
							observer: {pos: m.fainted ? null : m.position, fainted: m.fainted, hp: own ? m.hp : Math.round(100 * m.hpFrac),
								status: m.status, boosts: boostsOf(m.boosts)},
							reader: {pos: slot < 0 ? null : slot, fainted: r.fainted, hp: own ? r.hp : r.hpPercent, status: r.status === 'fnt' ? '' : r.status,
								boosts: w.pos === null ? w.boosts : boostsOf(r.boosts)},
							history: {pos: h && h.active ? w.pos === null ? 'field' : w.pos : null},
						};
						out.compared++;
						for (const [who, x] of Object.entries(got)) {
							for (const f of Object.keys(x)) {
								if (quiet && (f === 'hp' || f === 'status')) continue;
								if (w.fainted && (f === 'status' || f === 'boosts')) continue;
								const want = f === 'hp' && own ? exact : w[f];
								if (x[f] !== want) {
									bad(`${who} ${rel} ${f}`, {game: n, rules, side, turn: o.turn, mon: p.name, got: x[f], want});
								}
							}
						}
					}
				}
			}
			for (const side of g.waiting()) decide(g, side, bots[side]);
		}
		out.games++;
		for (const s of ['p1', 'p2']) {
			out.unrevealedHits += shown[s].unrevealedHits;
			const names = {a: null, b: null};
			for (const l of g.battle.log) {
				const m = /^\|(switch|drag|replace|faint)\|(p[12])([ab]): ([^|]*)/.exec(l);
				if (!m || m[2] !== s) continue;
				if (m[1] === 'replace') out.reveals++;
				if (m[1] === 'faint') {
					if (names.a && names.a === names.b) out.besideFaints++;
					names[m[3]] = null;
				} else names[m[3]] = m[4];
			}
			const z = shown[s].user();
			if (z && z.fainted && !g.battle.log.some(l => l.startsWith('|faint|') && l.endsWith(`: ${z.name}`))) out.disguisedFaints++;
		}
	}
	return out;
}

/** The opponent's Pokémon as they are, and how many values a reading of them has wrong. */
function wrongs(side, o, input, foe) {
	const out = {observer: [], history: [], reader: []};
	for (const p of side.pokemon) {
		const k = side.team.indexOf(p.set);
		const pos = p.isActive && !p.fainted ? p.position : null;
		const boosts = pos === null ? boostsOf({}) : boostsOf(p.boosts);
		const m = o.opp.find(x => x.sheet === k), r = input.sides[foe].mons[k];
		const slots = input.sides[foe].active.map((x, i) => (x === k && !r.fainted ? i : null)).filter(i => i !== null);
		const h = o.history.mons[`opp:${m.key}`];
		const note = (who, f, got, want) => {
			if (got !== want) out[who].push(`${p.name} ${f}: ${got}, really ${want}`);
		};
		note('observer', 'slot', m.fainted ? null : m.position, pos);
		note('observer', 'fainted', m.fainted, !!p.fainted);
		note('reader', 'slot', slots.length ? slots.join('+') : 'null', String(pos));
		note('reader', 'fainted', r.fainted, !!p.fainted);
		note('history', 'on the field', !!h && h.active, pos !== null);
		if (p.fainted) continue;
		note('observer', 'HP', Math.round(100 * m.hpFrac), pctOf(p));
		note('observer', 'status', m.status, statusOf(p));
		note('observer', 'boosts', m.position === null ? boostsOf({}) : boostsOf(m.boosts), boosts);
		note('reader', 'HP', r.hpPercent, pctOf(p));
		note('reader', 'status', r.status, statusOf(p));
		note('reader', 'boosts', slots.length ? boostsOf(r.boosts) : boostsOf({}), boosts);
	}
	return out;
}

function compare({games, seed, against, maxExamples = 40}) {
	const {IllusionPairs, bringIllusion} = require('../src/harness/illusion_teams');
	const {Teams3} = require('../src/calc/teams3');
	const {Game} = require('../src/game');
	const {RandomBot} = require('../src/bots/random');
	const {decide} = require('../src/decide');
	const roots = {old: path.resolve(against), new: path.resolve(__dirname, '../..')};
	const code = {};
	for (const [v, root] of Object.entries(roots)) {
		code[v] = {Observer4: require(path.join(root, 'engine/src/obs4')).Observer4, readState: require(path.join(root, 'engine/src/calc/state')).readState};
	}
	const pairs = new IllusionPairs({seed, normal: new Teams3({seed})});
	const tally = () => ({better: 0, worse: 0, same: 0, wrongOld: 0, wrongNew: 0});
	const out = {games: 0, decisions: 0, observer: tally(), history: tally(), reader: tally(), worse: []};
	for (let n = 0; n < games; n++) {
		const t = pairs.pair(n);
		const g = new Game({gameId: `illusion${n}`, seed: (seed + n) >>> 0, teams: {p1: t.p1, p2: t.p2}});
		const bots = {}, ob = {}, read = {p1: 0, p2: 0};
		for (const s of ['p1', 'p2']) {
			bots[s] = new RandomBot({seed: (seed ^ (2 * n + (s === 'p1' ? 1 : 0))) >>> 0});
			if (t[s].some(m => toID(m.ability) === 'illusion')) bots[s] = bringIllusion(bots[s], t[s]);
			ob[s] = Object.fromEntries(Object.keys(code).map(v => [v, new code[v].Observer4(s, {rules: n % 4 < 2 ? 'open' : 'closed'})]));
		}
		for (let guard = 0; !g.ended && guard < 3000; guard++) {
			for (const side of g.waiting()) {
				const lines = g.viewLines(side, read[side]);
				read[side] += lines.length;
				const {request} = g.requestAndLegal(side);
				const foe = side === 'p1' ? 'p2' : 'p1';
				const w = {};
				let turn = null;
				for (const v of Object.keys(code)) {
					ob[side][v].update(lines);
					const o = ob[side][v].observe(request, {facts: null});
					if (!o.preview) w[v] = wrongs(g.battle[foe], o, code[v].readState(g.battle, side), foe);
					turn = o.turn;
				}
				if (!w.new) continue;
				out.decisions++;
				for (const who of ['observer', 'history', 'reader']) {
					const [a, b] = [w.old[who].length, w.new[who].length];
					const what = b < a ? 'better' : b > a ? 'worse' : 'same';
					out[who][what]++;
					out[who].wrongOld += a;
					out[who].wrongNew += b;
					if (what === 'worse' && out.worse.length < maxExamples) {
						out.worse.push({who, game: n, side, turn, old: w.old[who], new: w.new[who],
							lines: g.battle.log.filter(l => new RegExp(`^\\|(switch|drag|replace|faint|swap)\\|${foe}`).test(l)).slice(-6)});
					}
				}
			}
			for (const side of g.waiting()) decide(g, side, bots[side]);
		}
		out.games++;
	}
	return out;
}

if (require.main === module) {
	const opt = (name, dflt) => {
		const i = process.argv.indexOf(`--${name}`);
		return i >= 0 ? process.argv[i + 1] : dflt;
	};
	const games = Number(opt('games', 400)), seed = Number(opt('seed', 20261222));
	const r = opt('against') ? compare({games, seed, against: opt('against')}) : run({games, seed, root: opt('root')});
	process.stdout.write(`${JSON.stringify(r, null, 1)}\n`);
	process.exitCode = r.differ ? 1 : 0;
}

module.exports = {run, compare};
