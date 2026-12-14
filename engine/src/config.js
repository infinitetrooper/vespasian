'use strict';
// Frozen engine constants (Phase 0 decisions; not tunables). Every game in every phase runs the Reg M-D
// rules [B1, C15] with open team sheets switched on by the custom-rule route [B2]; the battle still
// reports its format id as FORMAT_ID, and that is what check 1.1c reads back.

const FORMAT_ID = 'gen9championsvgc2026regmd';
const REGMC_FORMAT_ID = 'gen9championsvgc2026regmc';
const FORMAT_SPEC = `${FORMAT_ID}@@@!Open Team Sheets,Force Open Team Sheets`;
const SHOWDOWN_COMMIT = '24c80eefdadc02bbcac1d3a3e69c9f89dad244f7';
const TURN_CAP = 150; // [C2] a game still running after 150 completed turns is a draw
const DRAW_SCORE = 0.5; // [C2] a capped game or an engine tie is worth 0.5 to both sides

/** Throws unless `id` is exactly the run's format id (the run configuration accepts no other value). */
function assertFormatId(id) {
	if (id !== FORMAT_ID) {
		throw new Error(`format id must be ${FORMAT_ID} (Reg M-D rules, C15); got ${JSON.stringify(id)}`);
	}
	return id;
}

module.exports = {FORMAT_ID, REGMC_FORMAT_ID, FORMAT_SPEC, SHOWDOWN_COMMIT, TURN_CAP, DRAW_SCORE, assertFormatId};
