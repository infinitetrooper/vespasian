'use strict';
// The exact comparison every Phase 3 damage check uses [B7 amended], and the tally that decides a run
// (checks 3.13a, 3.13d). Product code with no Showdown dependency: it compares two plain results.
//
// "Exact" (docs/verification/phase-3.md): for one attacker, move, target, hit and battle state, the reference's
// two ordered lists of 16 values (getDamage per forced roll, crit off and on; index i = roll 85 + i %) and the
// calculator's must be equal number for number; the kind (damage / immune / no damage / cannot), the type
// multiplier and the accuracy are compared as values too. With {dealt: true} the values after Showdown's
// Damage event and HP cap are compared as well (3.2c).
//
// A comparison is COUNTED only when both sides gave a complete answer (3.13d): a known kind, and for a
// damage kind all 32 values (16 + 16, each an integer); typeMod (integer or null) and accuracy (integer,
// true or false) present; the calculator's 'not computed' marker present. An incomplete answer is never
// dropped: it is counted as `uncounted`, and any uncounted comparison fails the run. A calculator answer
// marked 'not computed' [C12] is not compared; it is counted under notComputed with its cause (bounded by
// 3.12d elsewhere).
//
// compareDamage(ref, calc, {dealt = false} = {}) -> {counted, equal, diffs: [{field, index, ref, calc}],
//                                                   reason?, notComputed?}
// new Tally(): add(cmp, context?), error(err, context?), notComputed(cause, context?), summary ->
//   {compared, mismatches, uncounted, errors, notComputed, passed, notComputedCauses, examples}
//   passed = compared > 0 && mismatches === 0 && uncounted === 0 && errors === 0

const KINDS = new Set(['damage', 'immune', 'nodamage', 'cannot', 'mixed']);
const LIST_KINDS = new Set(['damage', 'mixed']);
const VALUES = 16;
const MAX_EXAMPLES = 20;

function isInt(x) {
	return typeof x === 'number' && Number.isInteger(x);
}

/** Why an answer is incomplete, or null when it is complete. `withDealt` also requires the dealt lists. */
function incomplete(r, withDealt) {
	if (!r || typeof r !== 'object') return 'no answer';
	if (!KINDS.has(r.kind)) return `unknown kind ${JSON.stringify(r.kind)}`;
	if (!(r.typeMod === null || isInt(r.typeMod))) return `typeMod ${JSON.stringify(r.typeMod)} is not an integer or null`;
	if (!(r.accuracy === true || r.accuracy === false || isInt(r.accuracy))) {
		return `accuracy ${JSON.stringify(r.accuracy)} is not an integer, true or false`;
	}
	const fields = withDealt ? ['rolls', 'critRolls', 'dealt', 'critDealt'] : ['rolls', 'critRolls'];
	for (const f of fields) {
		const v = r[f];
		if (LIST_KINDS.has(r.kind)) {
			if (!Array.isArray(v)) return `${f} missing`;
			if (v.length !== VALUES) return `${f} has ${v.length} values, not ${VALUES}`;
			const ok = r.kind === 'damage' && (f === 'rolls' || f === 'critRolls') ?
				v.every(isInt) : v.every(x => isInt(x) || x === false || x === null);
			if (!ok) return `${f} has a value that is not ${r.kind === 'damage' ? 'an integer' : 'an integer, false or null'}`;
		} else if (v !== null && v !== undefined) {
			return `${f} given for kind ${r.kind}`;
		}
	}
	return null;
}

/**
 * Compare the reference's result with the calculator's, exactly.
 * @param {object} ref  the reference's result (engine/src/reference/damage.js) or a scenario's expected values
 * @param {object} calc the calculator's answer: {kind, rolls, critRolls, typeMod, accuracy, notComputed, ...}
 */
function compareDamage(ref, calc, {dealt = false} = {}) {
	if (calc && typeof calc === 'object' && calc.notComputed) {
		const cause = typeof calc.notComputed === 'object' && calc.notComputed.cause ?
			String(calc.notComputed.cause) : 'no cause given';
		return {counted: false, equal: false, diffs: [], reason: 'not computed', notComputed: cause};
	}
	const refWhy = incomplete(ref, dealt);
	if (refWhy) return {counted: false, equal: false, diffs: [], reason: `reference incomplete: ${refWhy}`};
	let calcWhy = incomplete(calc, dealt);
	if (!calcWhy && calc.notComputed !== false) calcWhy = 'no \'not computed\' marker (must be false or {cause})';
	if (calcWhy) return {counted: false, equal: false, diffs: [], reason: `calculator incomplete: ${calcWhy}`};

	const diffs = [];
	// the reference's forced-order walk (engine/src/reference/damage.js): when Showdown's tie orders give different
	// outputs there is no single value Showdown gives, so a computed answer is a mismatch (only 'not computed' with
	// the tie cause is not; decisions.md row "Phase 3 3.13c: Showdown's tie shuffles in the reference")
	if (ref.tiesDisagree) diffs.push({field: 'tieOrders', index: null, ref: 'tie orders disagree', calc: 'computed'});
	// the same for every other random draw (Fickle Beam's chance...): when its outcomes give different outputs the
	// value is itself random, so a computed answer is a mismatch (decisions.md row "Phase 3 3.13c: random draws other
	// than the damage roll, critical hit and tie order", user decision)
	if (ref.randomDisagree) diffs.push({field: 'randomOutcomes', index: null, ref: 'outcomes of another random draw disagree', calc: 'computed'});
	for (const f of ['kind', 'typeMod', 'accuracy']) {
		if (ref[f] !== calc[f]) diffs.push({field: f, index: null, ref: ref[f], calc: calc[f]});
	}
	const lists = dealt ? ['rolls', 'critRolls', 'dealt', 'critDealt'] : ['rolls', 'critRolls'];
	for (const f of lists) {
		const a = ref[f], b = calc[f];
		if (Array.isArray(a) && Array.isArray(b)) {
			for (let i = 0; i < VALUES; i++) if (a[i] !== b[i]) diffs.push({field: f, index: i, ref: a[i], calc: b[i]});
		} else if (Array.isArray(a) !== Array.isArray(b)) {
			// kinds differ (already a diff): one side has values, the other none
			diffs.push({field: f, index: null, ref: a === undefined ? null : a, calc: b === undefined ? null : b});
		}
	}
	return {counted: true, equal: diffs.length === 0, diffs};
}

class Tally {
	constructor() {
		this.compared = 0;
		this.mismatches = 0;
		this.uncounted = 0;
		this.errors = 0;
		this.notComputedCount = 0;
		this.notComputedCauses = {};
		this.examples = [];
		this.notComputedExamples = [];
	}
	/** Failure examples and 'not computed' examples are kept in separate lists of up to MAX_EXAMPLES each, so
	 *  'not computed' examples can never crowd out a mismatch, an uncounted comparison or an error (U5). */
	_example(x) {
		const list = x && x.type === 'notComputed' ? this.notComputedExamples : this.examples;
		if (list.length < MAX_EXAMPLES) list.push(x);
	}
	/** Add one comparison from compareDamage. */
	add(cmp, context = null) {
		if (!cmp || typeof cmp !== 'object') {
			this.error(new Error('tally: not a comparison'), context);
			return;
		}
		if (cmp.notComputed) {
			this.notComputed(cmp.notComputed, context);
			return;
		}
		if (!cmp.counted) {
			this.uncounted++;
			this._example({type: 'uncounted', reason: cmp.reason || 'not counted', context});
			return;
		}
		this.compared++;
		if (!cmp.equal) {
			this.mismatches++;
			this._example({type: 'mismatch', diffs: cmp.diffs.slice(0, 8), context});
		}
	}
	/** A comparison that errored on either side: it fails the run and is never dropped. */
	error(err, context = null) {
		this.errors++;
		this._example({type: 'error', message: String((err && err.message) || err), context});
	}
	/** A fact the calculator marked 'not computed' [C12]: not compared, counted with its cause. */
	notComputed(cause, context = null) {
		this.notComputedCount++;
		const c = String(cause || 'no cause given');
		this.notComputedCauses[c] = (this.notComputedCauses[c] || 0) + 1;
		if (context) this._example({type: 'notComputed', cause: c, context});
	}
	get summary() {
		return {
			compared: this.compared,
			mismatches: this.mismatches,
			uncounted: this.uncounted,
			errors: this.errors,
			notComputed: this.notComputedCount,
			passed: this.compared > 0 && this.mismatches === 0 && this.uncounted === 0 && this.errors === 0,
			notComputedCauses: {...this.notComputedCauses},
			examples: this.examples.concat(this.notComputedExamples),
		};
	}
}

module.exports = {compareDamage, Tally, incomplete, VALUES};
