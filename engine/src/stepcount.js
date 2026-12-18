'use strict';
// Counts engine steps and battle copies in this Node process (check 5.12b/c; decisions.md "Phase 5 engine steps
// and battle copies"). Shared by the worker (config countSteps) and the replay counter (engine/tools/steps5.js), so
// both count exactly the same way.
//
//   install() -> counts      idempotent; wraps Showdown's Battle once per process:
//     counts.steps           Battle.prototype.commitChoices calls: the one place a battle moves forward on players'
//                            choices (Battle.prototype.choose calls it when every side has chosen; makeChoices,
//                            the test helper, calls it too), on any Battle object, so a copied battle stepped
//                            forward counts as well
//     counts.constructed     Battle objects constructed (detected at the constructor's first log line: Showdown's
//                            constructor starts with log = [] and then adds the '|t:|' line, the only time that line
//                            is added to an empty log)
//     counts.fromJSON        Battle.fromJSON calls (a deserialised copy; it also constructs, counted above too)
//     counts.toJSON          Battle.prototype.toJSON calls (a serialised copy)
//   snapshot() -> a plain copy of counts
//   since(before) -> {steps, copies, constructed}   copies = (constructed - 1) + fromJSON + toJSON, i.e. every Battle
//                            object other than the game's own and every (de)serialisation, between `before` and now
//                            (for one game started after `before`: its own battle is the 1 subtracted)

const {Battle} = require('pokemon-showdown/dist/sim/battle');

const counts = {steps: 0, constructed: 0, fromJSON: 0, toJSON: 0};
let installed = false;

function install() {
	if (installed) return counts;
	installed = true;
	const P = Battle.prototype;
	const commit = P.commitChoices;
	P.commitChoices = function (...args) {
		counts.steps++;
		return commit.apply(this, args);
	};
	const add = P.add;
	P.add = function (...args) {
		if (args[0] === 't:' && Array.isArray(this.log) && this.log.length === 0) counts.constructed++;
		return add.apply(this, args);
	};
	const toJSON = P.toJSON;
	P.toJSON = function (...args) {
		counts.toJSON++;
		return toJSON.apply(this, args);
	};
	const fromJSON = Battle.fromJSON;
	Battle.fromJSON = function (...args) {
		counts.fromJSON++;
		return fromJSON.apply(this, args);
	};
	return counts;
}

function snapshot() {
	return {...counts};
}

function since(before) {
	const constructed = counts.constructed - before.constructed;
	return {
		steps: counts.steps - before.steps,
		constructed,
		copies: Math.max(0, constructed - 1) + (counts.fromJSON - before.fromJSON) + (counts.toJSON - before.toJSON),
	};
}

module.exports = {install, snapshot, since, counts};
