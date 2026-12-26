'use strict';
// Frozen engine constants (Phase 0 decisions; not tunables). Every game in every phase runs the Reg M-D
// rules [B1, C15] with open team sheets switched on by the custom-rule route [B2]; the battle still
// reports its format id as FORMAT_ID, and that is what check 1.1c reads back.

const RULES = require('../../data/showdown-rules.json');

const FORMAT_ID = 'gen9championsvgc2026regmd';
// Reg M-C's own bans, as Showdown's config/formats.ts listed them until it removed Reg M-C (last in 24c80ee, 2026-12-10).
// Everything else of the two formats is the same, so Reg M-C is Reg M-D with these bans as custom rules.
const REGMC_BANS = [
	'Cobalion', 'Cryogonal', 'Dondozo', 'Flamigo', 'Flygon', 'Grafaiai', 'Greninja-Bond', 'Grumpig',
	'Heatran', 'Kecleon', 'Latias', 'Latios', 'Porygon-Z', 'Regice', 'Regidrago', 'Regieleki',
	'Regigigas', 'Regirock', 'Registeel', 'Seviper', 'Tatsugiri', 'Terrakion', 'Virizion', 'Zangoose',
	'Adrenaline Orb', 'Assault Vest', 'Choice Band', 'Choice Specs', 'Flame Orb', 'Heatranite',
	'Latiasite', 'Latiosite', 'Mirror Herb', 'Tatsugirinite', 'Toxic Orb', 'Weakness Policy',
];
const REGMC_SPEC = `${FORMAT_ID}@@@${REGMC_BANS.map(x => `-${x}`).join(',')}`;
const FORMAT_SPEC = `${FORMAT_ID}@@@!Open Team Sheets,Force Open Team Sheets`;
const SHOWDOWN_COMMIT = '54ec6f0868122a11932f820f89494ad6acb0f733';
const TURN_CAP = 150; // [C2] a game still running after 150 completed turns is a draw
const DRAW_SCORE = 0.5; // [C2] a capped game or an engine tie is worth 0.5 to both sides

/** Whether a file made on this Showdown commit is good here: its Reg M-D has the pinned one's digest (engine/tools/showdown_rules.js). */
function sameRules(commit) {
	return commit === SHOWDOWN_COMMIT || (typeof commit === 'string' && Object.hasOwn(RULES, commit) && RULES[commit] === RULES[SHOWDOWN_COMMIT]);
}

/** Throws unless `id` is exactly the run's format id (the run configuration accepts no other value). */
function assertFormatId(id) {
	if (id !== FORMAT_ID) {
		throw new Error(`format id must be ${FORMAT_ID} (Reg M-D rules, C15); got ${JSON.stringify(id)}`);
	}
	return id;
}

module.exports = {FORMAT_ID, REGMC_SPEC, FORMAT_SPEC, SHOWDOWN_COMMIT, TURN_CAP, DRAW_SCORE, sameRules, assertFormatId};
