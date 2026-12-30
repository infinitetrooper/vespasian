'use strict';
// Input profiles of a game worker (docs/v2-plan.md 1.10 and 2.7): what a model's inputs are made with besides the game. In
// one game each player can have its own, so two models with different spread odds can meet. engine/src/worker.js uses this
// in match mode when its configuration names profiles.
//
//   load({profiles, defaultProfile}, {calc, encoder}) -> Profiles
//     profiles = {name: {buckets, sets, closed}}, file names from the root of the repository
//       buckets   the spread odds (data/bucket-table.json.gz's format)
//       sets      the set odds (engine/src/belief), or null
//       closed    what the player's inputs are in a closed game: 'neutral' (version 1: the encoder hides what is not shown) or
//                 'believed' (engine/src/bot/pipeline.js with the likeliest sets filled in; needs sets)
//       buckets_sha256, sets_sha256 (optional): the file must have this sha256
//     defaultProfile: for the players a game names none for; the only profile when there is one
//   .forGame({players, inputs, rules}) -> {of: {p1, p2}, tables: {p1, p2}, viewers, believed: {p1, p2}}
//     of        each player's profile {name, closed, table, odds, and the files buckets and sets}, or null
//     tables    each player's view of the spread odds
//     viewers   the 'py' players who take training's path (FactSession.startGame's options are these two)
//     believed  the profile of each 'py' player who takes the bot's path, or null
//   new BelievedSeat({profile, calc, encoder, game, side, hidden})   one player on the bot's path. It reads the player's view
//       lines and requests, never the game's state; the opponent's sheet is taken out of the lines first
//     .look() -> BotPlayer.decide's answer    at every decision, those with one option too. An error of the encoder
//                       has .encoder = true
//     .chose(choice)    before every choice is made, the refused ones too
//     .narrowingErrors

const crypto = require('node:crypto');
const fs = require('node:fs');
const path = require('node:path');
const odds = require('./calc/odds');

const ROOT = path.resolve(__dirname, '..', '..');
const SIDES = ['p1', 'p2'];

function checkFile(name, what, file, sha256) {
	if (typeof file !== 'string' || !file) throw new Error(`profile ${name}: no ${what} file`);
	const at = path.resolve(ROOT, file);
	const got = crypto.createHash('sha256').update(fs.readFileSync(at)).digest('hex');
	if (sha256 && got !== sha256) throw new Error(`profile ${name}: ${at} has sha256 ${got}, not ${sha256}`);
	return at;
}

function load({profiles, defaultProfile = null}, {calc, encoder}) {
	const names = Object.keys(profiles || {});
	if (!names.length) throw new Error('profiles: none given');
	if (!calc || !encoder) throw new Error('profiles need the calculator and the encoder (facts and encoder)');
	if (defaultProfile !== null && !names.includes(defaultProfile)) throw new Error(`profiles: the default ${defaultProfile} is not one of them`);
	const out = {};
	for (const name of names) {
		const p = profiles[name];
		if (!['neutral', 'believed'].includes(p.closed)) throw new Error(`profile ${name}: closed must be 'neutral' or 'believed', not ${p.closed}`);
		out[name] = {name, closed: p.closed, buckets: checkFile(name, 'buckets', p.buckets, p.buckets_sha256), odds: null, sets: null};
		if (p.closed === 'believed') {
			out[name].sets = checkFile(name, 'sets', p.sets, p.sets_sha256);
			out[name].odds = require('./belief').loadSetOdds(out[name].sets);
		}
	}
	const views = odds.loadTables(names.map(name => ({name, file: out[name].buckets})));
	for (const name of names) out[name].table = views[name];
	odds.attach(calc, views[names[0]]);
	return new Profiles(out, defaultProfile || (names.length === 1 ? names[0] : null));
}

class Profiles {
	constructor(byName, defaultName) {
		this.byName = byName;
		this.defaultName = defaultName;
	}

	/** Any table the calculator holds, for a session that is told each game's own. */
	get table() {
		return Object.values(this.byName)[0].table;
	}

	forGame({players, inputs = null, rules}) {
		const of = {}, believed = {p1: null, p2: null};
		for (const s of SIDES) {
			const name = (inputs && inputs[s]) || this.defaultName;
			if (name && !Object.hasOwn(this.byName, name)) throw new Error(`no profile ${name} for ${s}`);
			if (!name && players[s] === 'py') throw new Error(`the game names no profile for ${s}, and there is no default`);
			of[s] = name ? this.byName[name] : null;
			if (players[s] === 'py' && rules === 'closed' && of[s].closed === 'believed') believed[s] = of[s];
		}
		return {of, tables: {p1: (of.p1 || of.p2 || this).table, p2: (of.p2 || of.p1 || this).table}, believed,
			viewers: SIDES.filter(s => players[s] === 'py' && !believed[s])};
	}
}

class BelievedSeat {
	constructor({profile, calc, encoder, game, side, hidden}) {
		const {BotPlayer} = require('./bot/pipeline');
		const encode = {encodeText(obs4, opts4, facts) {
			try {
				return encoder.encodeTimed(obs4, opts4, facts, hidden);
			} catch (e) {
				e.encoder = true;
				throw e;
			}
		}};
		this.game = game;
		this.side = side;
		this.sheet = `|showteam|${side === 'p1' ? 'p2' : 'p1'}|`;
		this.read = 0;
		this.request = null;
		this.bot = new BotPlayer({side, team: game.packedTeams[side], rules: 'closed', calc, encoder: encode,
			factPath: require('./bot/factpath').factPath(), table: profile.table, beliefs: {odds: profile.odds}});
	}

	look() {
		const lines = this.game.viewLines(this.side, this.read);
		this.read += lines.length;
		this.bot.feed(lines.filter(l => !l.startsWith(this.sheet)));
		this.request = this.game.request(this.side);
		return this.bot.decide(this.request, {refused: this.game._refused[this.side]});
	}

	chose(choice) {
		this.bot.chose(choice, this.request);
	}

	get narrowingErrors() {
		return this.bot.stats.narrowingErrors;
	}
}

module.exports = {load, BelievedSeat};
