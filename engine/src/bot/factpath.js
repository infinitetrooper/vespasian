'use strict';
// The bot's real decision path, put together (Phase 8, the join step; checks 8.1, 8.2, 8.4a).
//
//   factPath() -> {factsText, Narrowing, CalcSpeedSource, pack, odds}
//       the fact path's own modules, unchanged (engine/src/calc/): what BotPlayer and its ProtocolNarrowing take as
//       `factPath`. The harness (engine/src/harness/bot_inputs.js factPath) uses this same function, so the bot and
//       the 8.4 comparisons are handed the same object.
//   loadCalc(mode) -> the fact calculator add-on ('production': needs calc/manifest.json, written by Phase 3's
//       formal pass; 'verify': the mode every engine test and development run uses; same add-on, same answers;
//       development only: VESPASIAN_CALC_VERIFY=1 gives 'verify' whatever is asked, calc/mode.js)
//   loadEncoder() -> the Rust encoder add-on (as the game workers load it)
//   productionFactory({calcMode = 'production'}) -> ({team, rules}) -> a new BotPlayer for one game, with the
//       calculator, the encoder, the fact path and the odds table loaded once per process.
//
// This module requires engine/src/calc/index.js (which loads calc/state.js for its SCHEMA constant only); the bot
// never calls readState or InGameNarrowing (bot_pipeline.test checks pipeline.js's require graph; this file is the
// one place outside it that touches the fact path's modules).

const {asked} = require('../calc/mode');

function factPath() {
	return {
		factsText: require('../calc/index').factsText,
		Narrowing: require('../calc/narrow').Narrowing,
		CalcSpeedSource: require('../calc/speedsource').CalcSpeedSource,
		pack: require('../calc/pack'),
		odds: require('../calc/odds'),
	};
}

const calcs = new Map();
function loadCalc(want = 'production') {
	const mode = asked(want);
	if (!calcs.has(mode)) calcs.set(mode, require('../calc/binding').load({mode}));
	return calcs.get(mode);
}

let encoder = null;
function loadEncoder() {
	if (!encoder) encoder = require('../encoder4').load();
	return encoder;
}

function productionFactory({calcMode = 'production'} = {}) {
	const {BotPlayer} = require('./pipeline');
	const calc = loadCalc(calcMode);
	const enc = loadEncoder();
	const fp = factPath();
	const table = fp.odds.loadTable();
	return ({team, rules = 'open'}) => new BotPlayer({team, rules, calc, encoder: enc, factPath: fp, table});
}

module.exports = {factPath, loadCalc, loadEncoder, productionFactory};
