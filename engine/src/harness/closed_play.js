'use strict';
// Engine games with both seats on the closed path (docs/v2-plan.md 2.5): each player's decisions come from a BotPlayer that
// is fed only that player's view lines and requests, with beliefs. Used by closed_soak.js, leak.js and the W6 tests.
//
//   setup({table, sets}) -> kit                  the calculator, encoder, fact path, bucket table and set odds (the tiny
//                                                pack's files by default)
//   player(kit, side, team, {rules = 'closed'}) -> BotPlayer       team: packed
//   new Seat(kit, game, side, options)           a player and how far it has read
//     .look() -> decision                        feeds the new view lines, asks for the decision
//     .choose(choice)                            tells the player, then the game; -> game.choose's answer
//   await breathe()                              lets Node free the encoder's old blocks, which it does only between two events:
//                                                a loop that never waits keeps them all (18 KB a decision)
//   packTeams(pack, sections) -> [team]          the pack's train teams, unpacked

const path = require('node:path');
const fs = require('node:fs');
const zlib = require('node:zlib');
const {Teams} = require('pokemon-showdown');
const {BotPlayer} = require('../bot/pipeline');
const {factPath, loadCalc, loadEncoder} = require('./bot_inputs');
const {loadSetOdds} = require('../belief');

const TINY = path.resolve(__dirname, '../../../tests/v2/fixtures/tiny-pack');
const FILES = {pack: path.join(TINY, 'pack.json.gz'), table: path.join(TINY, 'buckets.json.gz'), sets: path.join(TINY, 'sets.json.gz')};

function setup({table = FILES.table, sets = FILES.sets} = {}) {
	const fp = factPath();
	return {calc: loadCalc(), encoder: loadEncoder(), factPath: fp, table: fp.odds.loadTable(table), odds: loadSetOdds(sets)};
}

function player(kit, side, team, {rules = 'closed'} = {}) {
	return new BotPlayer({side, team, rules, calc: kit.calc, encoder: kit.encoder, factPath: kit.factPath, table: kit.table,
		beliefs: rules === 'closed' ? {odds: kit.odds} : null});
}

class Seat {
	constructor(kit, game, side, options) {
		this.game = game;
		this.side = side;
		this.bot = player(kit, side, game.packedTeams[side], options);
		this.read = 0;
	}

	lines() {
		const lines = this.game.viewLines(this.side, this.read);
		this.read += lines.length;
		return lines;
	}

	look() {
		this.bot.feed(this.lines());
		this.request = this.game.request(this.side);
		return this.bot.decide(this.request, {refused: this.game._refused[this.side]});
	}

	choose(choice) {
		this.bot.chose(choice, this.request);
		return this.game.choose(this.side, choice);
	}
}

const breathe = () => new Promise(done => setImmediate(done));

function packTeams(file = FILES.pack, sections = ['top', 'mutant']) {
	const pack = JSON.parse(zlib.gunzipSync(fs.readFileSync(file)).toString('utf8'));
	return pack.teams.filter(t => t.split === 'train' && sections.includes(t.section)).map(t => Teams.unpack(t.packed));
}

module.exports = {setup, player, Seat, breathe, packTeams, FILES};
