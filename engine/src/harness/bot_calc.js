'use strict';
// TEST ONLY. The calculator the max-damage bot plays with inside Phase 3's and 4's harnesses (calc_narrow.js, calc_games.js,
// calc_state.js, calc_purity.js; decisions.md 2026-12-22, "Test harnesses give the max-damage bot the calculator they
// test"). On its own the bot loads the production calculator once calc/manifest.json exists, and that refuses every build
// the manifest does not name: a new build could then not be checked before it is approved. Production loading itself
// (bots/maxdamage.js botCalculator, calc/binding.js) is unchanged.
//
//   forBots(given, calc) -> the verify-mode calculator for `new MaxDamageBot({calc})`
//     given: whether the harness's caller supplied the calculator (a stub, a planted or a wrapped one): the bot then gets
//     a verify-mode handle of its own, so the games stay the ones a real calculator plays; otherwise `calc`, the handle
//     the harness loaded itself. forBots(true) for a harness that holds none.

let own = null;

function forBots(given, calc = null) {
	if (!given) return calc;
	if (!own) own = require('../calc/binding').load({mode: 'verify'});
	return own;
}

module.exports = {forBots};
