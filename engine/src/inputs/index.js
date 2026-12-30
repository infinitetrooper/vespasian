'use strict';
// V3's inputs builder (inputs/, built by python -m vespasian.rsinputs.build): one player of one game, from what it is shown of
// the battle to the model's input rows, in Rust. The rows are the block engine/src/encoder4 writes, byte for byte. Node needs it
// for the comparisons with today's code only: V3's games run in Rust.
//
//   load({buckets, sets, addonPath = ADDON}) -> inputs     buckets, sets: files of a team pack; refuses an add-on that was not
//                                           built from this source tree
//   inputs.player({side: 'p1' | 'p2', team (packed), closed, hideNames}) -> player
//   player.lines(lines)                     new lines, as that player is shown them
//   player.ask(request, refused = []) -> n  the number of legal choices; player.choice(i) -> its text
//   player.rows() -> Buffer                 the block of the decision `ask` was last given
//   player.places() -> [12 names]           which Pokémon has which place in that block: 'own:<species>', 'opp:<species>', ''
//   player.chose(i)                         the i-th choice has been made
//   player.left() -> [[bucket] | null]      what is left of the spreads of each of the opponent's entries
//   player.errors() -> n                    the observations of hits and orders that could not be made
//   player.view()                           the calculator's input as it is now, as ProtocolState.input() gives it
//   player.take() -> {ns, factsNs}          time spent since the last take, and the calculator's part of it

const fs = require('node:fs');
const path = require('node:path');
const zlib = require('node:zlib');
const {buildHash} = require('./buildhash');

const ROOT = path.resolve(__dirname, '..', '..', '..');
const ADDON = path.join(ROOT, 'inputs/target/release/vespasian_inputs.node');

class Player {
	constructor(player) {
		this.rust = player;
	}

	lines(lines) {
		this.rust.lines(lines);
	}

	ask(request, refused = []) {
		return this.rust.ask(JSON.stringify(request), refused);
	}

	choice(i) {
		return this.rust.choice(i);
	}

	rows() {
		return this.rust.rows();
	}

	places() {
		return this.rust.places();
	}

	chose(i) {
		this.rust.chose(i);
	}

	left() {
		return JSON.parse(this.rust.left());
	}

	errors() {
		return this.rust.errors();
	}

	view() {
		return JSON.parse(this.rust.view());
	}

	take() {
		const [ns, factsNs] = this.rust.take();
		return {ns, factsNs};
	}
}

const text = file => zlib.gunzipSync(fs.readFileSync(file)).toString('utf8');

function load({buckets, sets, addonPath = ADDON}) {
	if (!fs.existsSync(addonPath)) throw new Error(`the inputs builder ${addonPath} does not exist: python -m vespasian.rsinputs.build`);
	// eslint-disable-next-line import/no-dynamic-require
	const addon = require(addonPath);
	if (addon.buildHash() !== buildHash()) {
		throw new Error(`the inputs builder ${addonPath} was built from other sources: python -m vespasian.rsinputs.build`);
	}
	const inputs = new addon.Inputs(ROOT, text(buckets), text(sets));
	return {player: ({side, team, closed, hideNames}) => new Player(inputs.player(side === 'p1' ? 0 : 1, team, closed, hideNames))};
}

module.exports = {load, ADDON};
