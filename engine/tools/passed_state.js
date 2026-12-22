'use strict';
// Test tool: what a Pokémon brought in by Baton Pass or Shed Tail is read to have, against the simulator's own state.
//
//   node engine/tools/passed_state.js [--games N] [--seed S] [--root DIR]
//       prints one JSON object; exit 1 when anything differs. --root: another checkout whose engine/src is judged.
//
// Random-bot games on generator teams, one side always holding a user of Baton Pass or Shed Tail (which takes that move
// whenever it can, two turns in three), no Illusion user on either side. At every decision, for the player who decides and
// for every Pokémon on the field on both sides: Observer4's boosts and volatiles and history.js's Protect streak and Taunt,
// each against the battle object. The volatiles compared are the ones the lines show from start to end (SHOWN).

const path = require('node:path');

const toID = s => String(s || '').toLowerCase().replace(/[^a-z0-9]+/g, '');
const BOOSTS = ['atk', 'def', 'spa', 'spd', 'spe', 'accuracy', 'evasion'];
const SHOWN = ['substitute', 'confusion', 'leechseed', 'curse', 'taunt', 'focusenergy', 'aquaring', 'ingrain', 'magnetrise',
	'encore', 'disable', 'yawn', 'saltcure'];
const PASSES = new Set(['batonpass', 'shedtail']);

/** A random bot that uses its passing move two times in three when an option has it. */
class PassBot {
	constructor(bot, rng) {
		this.bot = bot;
		this.rng = rng;
	}

	decide(input) {
		const {legal, request} = input;
		if (legal.kind === 'move' && request && request.active && this.rng.u32() % 3) {
			const nth = request.active.map(a => (a && a.moves ? a.moves.findIndex(m => PASSES.has(toID(m.id))) + 1 : 0));
			const can = legal.actions.filter(a => String(a.choice).split(',').some((c, i) => nth[i] && new RegExp(`^\\s*move (${nth[i]}|batonpass|shedtail)\\b`).test(c)));
			if (can.length) return {choice: can[this.rng.u32() % can.length].choice};
		}
		return this.bot.decide(input);
	}
}

function run({games, seed, root = path.resolve(__dirname, '../..'), maxExamples = 10} = {}) {
	const {Teams3} = require('../src/calc/teams3');
	const {Game} = require('../src/game');
	const {Rng} = require('../src/rng');
	const {RandomBot} = require('../src/bots/random');
	const {decide} = require('../src/decide');
	const {Observer4} = require(path.join(root, 'engine/src/obs4'));
	const teams = {pass: new Teams3({seed}), other: new Teams3({seed: seed + 1})};
	const draw = (src, ok) => {
		for (let i = 0; i < 100000; i++) {
			const t = src.next();
			if (!t.some(m => toID(m.ability) === 'illusion') && ok(t)) return t;
		}
		throw new Error('passed_state: no such team');
	};
	const out = {games: 0, decisions: 0, compared: 0, passes: {batonpass: 0, shedtail: 0}, differ: 0, differences: {}, examples: []};
	for (let n = 0; n < games; n++) {
		const want = n % 4 === 3 ? 'shedtail' : 'batonpass';
		const t = {p1: draw(teams.pass, x => x.some(m => m.moves.some(mv => toID(mv) === want))), p2: draw(teams.other, () => true)};
		if (n % 2) [t.p1, t.p2] = [t.p2, t.p1];
		const g = new Game({gameId: `passed${n}`, seed: (seed + n) >>> 0, teams: t});
		const bots = {}, ob = {}, read = {p1: 0, p2: 0};
		for (const [i, s] of ['p1', 'p2'].entries()) {
			bots[s] = new PassBot(new RandomBot({seed: (seed ^ (2 * n + i)) >>> 0}), new Rng((seed + 31 * n + i) >>> 0));
			ob[s] = new Observer4(s, {rules: 'open'});
		}
		for (let guard = 0; !g.ended && guard < 3000; guard++) {
			for (const side of g.waiting()) {
				const lines = g.viewLines(side, read[side]);
				read[side] += lines.length;
				ob[side].update(lines);
				const o = ob[side].observe(g.requestAndLegal(side).request, {facts: null});
				if (o.preview) continue;
				out.decisions++;
				for (const sd of g.battle.sides) {
					const rel = sd.id === side ? 'own' : 'opp';
					for (const p of sd.active) {
						if (!p || p.fainted) continue;
						const m = o[rel].find(x => x.sheet === sd.team.indexOf(p.set));
						const h = o.history.mons[`${rel}:${m.key}`];
						const v = p.volatiles;
						const perish = v.perishsong ? v.perishsong.duration : 0;
						const pairs = [
							['boosts', BOOSTS.map(b => m.boosts[b]).join(), BOOSTS.map(b => p.boosts[b]).join()],
							['volatiles', SHOWN.filter(x => m.volatiles[x]).join(), SHOWN.filter(x => v[x]).join()],
							['perish', m.volatiles.perish || 0, perish],
							['streak', h.protectStreak, v.stall ? Math.round(Math.log(v.stall.counter) / Math.log(3)) : 0],
							['taunt', h.locks.taunt ? h.locks.taunt.turnsLeft : 0, v.taunt ? v.taunt.duration : 0],
						];
						out.compared++;
						for (const [what, got, truth] of pairs) {
							if (got === truth) continue;
							out.differ++;
							out.differences[`${rel} ${what}`] = (out.differences[`${rel} ${what}`] || 0) + 1;
							if (out.examples.length < maxExamples) out.examples.push({game: n, side, turn: o.turn, mon: p.name, what, got, truth});
						}
					}
				}
			}
			for (const side of g.waiting()) decide(g, side, bots[side]);
		}
		out.games++;
		for (const l of g.battle.log) {
			const m = /^\|switch\|.*\|\[from\] (Baton Pass|Shed Tail)/.exec(l);
			if (m) out.passes[toID(m[1])] += 0.5; // (each such line is in the log twice: |split|)
		}
	}
	return out;
}

if (require.main === module) {
	const opt = (name, dflt) => {
		const i = process.argv.indexOf(`--${name}`);
		return i >= 0 ? process.argv[i + 1] : dflt;
	};
	const r = run({games: Number(opt('games', 300)), seed: Number(opt('seed', 20261223)), root: opt('root')});
	process.stdout.write(`${JSON.stringify(r, null, 1)}\n`);
	process.exitCode = r.differ ? 1 : 0;
}

module.exports = {run};
