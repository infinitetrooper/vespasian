'use strict';
// V3's inputs builder (inputs/, built by python -m vespasian.rsinputs.build): from what a player sees of a battle to the
// model's input rows, in one Rust call. The rows are the block engine/src/encoder4 writes, byte for byte.
//
//   load({addonPath = ADDON}) -> inputs     refuses an add-on that was not built from this source tree
//   inputs.addonPath, .loadBuckets, .loadFactData   what odds.attach and factdata.attach ask of a calculator: the add-on has
//                                           one of its own and needs its data (attach(inputs, table))
//   inputs.seat({side: 'p1' | 'p2', closed, hideNames}) -> seat     one player of one game
//   seat.lines(lines)                       new lines, as that player is shown them
//   seat.legal(request, refused = []) -> n  the number of legal choices; seat.choice(i) -> its text
//   seat.encode(facts, beliefs) -> Buffer   the block of the decision `legal` was last asked about
//     facts: null | {packed: pack.packState(input), teamSize, rows}   (calc.factsPacked's options; the rest is the seat's own)
//     beliefs: null | {sheets: [p1's |showteam| line, p2's], opp: [{species, item, ability, moves, nowItem, nowAbility,
//              guessedItem: {id, p} | undefined, guessedAbility, guessedMoves: [{id, p}]}]}   (closed sheets, V2's guesses)
//   seat.places() -> [12 names]             which Pokémon has which place in that block: 'own:<species>', 'opp:<species>', ''
//   seat.hit(packed, request, seen)         a hit the player saw: calc.narrowHitPacked's packed state, request, and observation
//   seat.order(packed, order)               two moves seen in order: calc.narrowOrderPacked's packed state and order
//   seat.reset(k)                           what was worked out of the opponent's entry k no longer holds
//   seat.take() -> {ns, factsNs}            time in legal and encode since the last take, and the calculator's part of it

const fs = require('node:fs');
const path = require('node:path');
const {buildHash} = require('./buildhash');

const ROOT = path.resolve(__dirname, '..', '..', '..');
const ADDON = path.join(ROOT, 'inputs/target/release/vespasian_inputs.node');

class Seat {
	constructor(seat) {
		this.rust = seat;
	}

	lines(lines) {
		if (lines.length) this.rust.lines(lines.join('\n'));
	}

	legal(request, refused = []) {
		return this.rust.legal(JSON.stringify(request), refused);
	}

	choice(i) {
		return this.rust.choice(i);
	}

	encode(facts, beliefs) {
		return this.rust.encode(facts && {...facts.packed, teamSize: facts.teamSize, rows: facts.rows}, beliefs);
	}

	places() {
		return this.rust.places();
	}

	hit(packed, request, seen) {
		this.rust.hit(packed.ints, packed.strings, request, seen);
	}

	order(packed, {hiddenSlot, mySlot, hiddenIndex, hiddenMove, myMove, hiddenFirst}) {
		const slots = [hiddenSlot, mySlot].flatMap(s => [s.charCodeAt(1) - 49, s.charCodeAt(2) - 97]); // 'p2a' -> 1, 0
		this.rust.order(packed.ints, packed.strings, {slots, hiddenIndex, hiddenMove, myMove, hiddenFirst});
	}

	reset(k) {
		this.rust.reset(k);
	}

	take() {
		const [ns, factsNs] = this.rust.take();
		return {ns, factsNs};
	}
}

function load({addonPath = ADDON} = {}) {
	if (!fs.existsSync(addonPath)) throw new Error(`the inputs builder ${addonPath} does not exist: python -m vespasian.rsinputs.build`);
	// eslint-disable-next-line import/no-dynamic-require
	const addon = require(addonPath);
	if (addon.buildHash() !== buildHash()) {
		throw new Error(`the inputs builder ${addonPath} was built from other sources: python -m vespasian.rsinputs.build`);
	}
	const inputs = new addon.Inputs(ROOT);
	return {
		addonPath,
		loadBuckets: addon.loadBuckets,
		loadFactData: addon.loadFactData,
		seat: ({side, closed, hideNames}) => new Seat(inputs.seat(side === 'p1' ? 0 : 1, closed, hideNames)),
	};
}

module.exports = {load, ADDON};
