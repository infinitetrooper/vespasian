'use strict';
// Test machinery for engine/src/eventshortcut.js (decisions.md "Showdown event lookup speed work"); never part of the
// decision path. Plays seeded games as the worker plays a 'py' side (Phase 4 generator's teams, shuffled per game;
// facts, Phase 4 observation, Rust encoder; every other game with closed sheets) with uniformly random choices.
//
//   new EventGames({seed, full = true})         full: with facts and encoder; else the battle alone
//   .play(i, mode, {keep}) -> {decisions, turns, digest, kept?}   game i, the shortcut in `mode`. digest: sha256 of
//        every decision's request, view lines, facts and wire block, every choice's outcome, the full protocol log, the
//        result and the battle's RNG state. keep: also returns the parts, to name the first difference
//   .compare(i) -> {decisions, turns, diff}     game i with the shortcut on and off; diff names the first difference
//
// The two sides of compare() never share a fact session, and swap which goes first from game to game.

const crypto = require('node:crypto');
const fs = require('node:fs');
const path = require('node:path');
const {Teams} = require('pokemon-showdown');
const {Game} = require('../game');
const {Rng} = require('../rng');
const {gameShuffle} = require('../shuffle');
const shortcut = require('../eventshortcut');

const MANIFEST = path.resolve(__dirname, '../../../calc/manifest.json');
const TEAMS = 200;
const SIDES = ['p1', 'p2'];

class EventGames {
	constructor({seed, full = true, teams = TEAMS}) {
		const {TeamGenerator} = require('../teamgen');
		this.seed = seed;
		this.full = full;
		const gen = new TeamGenerator({seed});
		this.teams = Array.from({length: teams}, () => Teams.pack(gen.next().team));
		this.facts = {};
		if (full) {
			({Observer4: this.Observer4, options4: this.options4} = require('../obs4'));
			this.calc = require('../calc/binding').load({mode: fs.existsSync(MANIFEST) ? 'production' : 'verify'});
			this.encoder = require('../encoder4').load();
		}
	}

	session(mode) {
		const {FactSession} = require('../calc/session');
		return (this.facts[mode] ||= new FactSession({calc: this.calc}));
	}

	play(i, mode, {keep = false} = {}) {
		shortcut.install(mode);
		const rng = new Rng((this.seed * 1000003 + i) >>> 0);
		const a = rng.int(this.teams.length);
		const b = (a + 1 + rng.int(this.teams.length - 1)) % this.teams.length;
		const seed = rng.u32();
		const rules = i % 2 ? 'closed' : 'open';
		const hash = crypto.createHash('sha256');
		const kept = keep ? [] : null;
		const note = (what, data) => {
			hash.update(what).update(data);
			if (kept) kept.push([what, Buffer.isBuffer(data) ? data.toString('hex') : data]);
		};
		const g = new Game({gameId: `ev${this.seed}-${i}`, seed, teams: gameShuffle({p1: this.teams[a], p2: this.teams[b]}, seed)});
		let facts = null, ob = null, hidden = false;
		if (this.full) {
			facts = this.session(mode);
			facts.startGame(g);
			ob = Object.fromEntries(SIDES.map(s => [s, new this.Observer4(s, {rules})]));
			hidden = this.encoder.hidesNames(seed, 'training');
		}
		const from = {p1: 0, p2: 0};
		let decisions = 0;
		while (!g.ended) {
			for (const s of g.waiting()) {
				const {request, legal} = g.requestAndLegal(s);
				const n = legal.actions.length;
				if (n > 1) {
					decisions++;
					const view = g.viewLines(s, from[s]);
					from[s] += view.length;
					note(`${s} request`, JSON.stringify(request));
					note(`${s} view`, view.join('\n'));
					note(`${s} options`, JSON.stringify(legal.actions));
					if (this.full) {
						const text = facts.decide(g, s).text;
						ob[s].update(view);
						const obs = JSON.stringify(ob[s].observe(request, {facts: null}));
						const opts = JSON.stringify(this.options4(legal));
						note(`${s} facts`, text);
						note(`${s} wire block`, Buffer.from(this.encoder.encodeText(obs, opts, text, hidden)));
					}
				}
				const r = g.choose(s, legal.actions[rng.int(n)].choice);
				note(`${s} outcome`, JSON.stringify(r));
				if (n === 1) break;
			}
		}
		if (facts) facts.endGame(g);
		note('protocol log', g.protocolLog().toString());
		note('result', JSON.stringify(g.result));
		note('battle RNG', JSON.stringify(g.battle.prng.getSeed()));
		const out = {decisions, turns: g.result.turns, digest: hash.digest('hex')};
		if (kept) out.kept = kept;
		return out;
	}

	compare(i) {
		const res = {};
		for (const mode of i % 4 < 2 ? ['off', 'on'] : ['on', 'off']) res[mode] = this.play(i, mode);
		let diff = null;
		if (res.on.digest !== res.off.digest) {
			const on = this.play(i, 'on', {keep: true}).kept, off = this.play(i, 'off', {keep: true}).kept;
			const k = off.findIndex((p, j) => !on[j] || on[j][0] !== p[0] || on[j][1] !== p[1]);
			diff = k < 0 ? 'the digests differ, but not when played again' : `game ${i}: part ${k} (${off[k][0]}) differs`;
		}
		return {decisions: res.off.decisions, turns: res.off.turns, diff};
	}
}

module.exports = {EventGames};
