'use strict';
// Random bot, yardstick [C3]: picks uniformly from the legal list (minus options refused at this
// decision). Seeded, so a run is repeatable.

const {Rng} = require('../rng');

class RandomBot {
	/** @param {{seed: number}} o */
	constructor({seed}) {
		this.rng = new Rng(seed);
	}
	/** @param {{request, view, legal, exclude}} input -> {choice} */
	decide({legal, exclude}) {
		const ex = exclude && exclude.length ? new Set(exclude) : null;
		const options = ex ? legal.actions.filter(a => !ex.has(a.choice)) : legal.actions;
		if (!options.length) throw new Error('RandomBot: no legal option left');
		return {choice: options[this.rng.int(options.length)].choice};
	}
}

module.exports = {RandomBot};
