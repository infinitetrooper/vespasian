'use strict';
// TEST ONLY. Check 3.13b: every deliberately wrong variant of the calculator is caught by the suite.
//
// The plant points are compiled in only with the cargo feature `planted`, into a separate addon
// (calc/target/release/vespasian_calc_planted.node, built by `python -m vespasian.calc.build --planted`); the
// production addon has none (calc/core/src/planted.rs lists them; each unit adds the plants of what it ports).
//
// list() -> [{id, description}]
// run({only?, differentialN = 300, differentialSeed = 17}) -> {plants: [{id, description, caught, caughtBy}], caught, total}
//   Each plant is switched on alone. The suite is, in order: the scenario suite (calc/scenarios, every file
//   compared with the exact comparison); if no scenario catches the plant, a small plain differential run
//   (engine/src/calc/gen/differential.js) on the fixed development seed 17. A plant is caught when either
//   reports a mismatch (or an error). caughtBy names which one ('scenarios: <first scenario>' or
//   'differential'). The plant is switched off again afterwards.

const {compareDamage} = require('../calc/compare');

let CALC = null;
function plantedCalc() {
	if (!CALC) CALC = require('../calc/binding').load({mode: 'verify', planted: true});
	return CALC;
}

function list() {
	return plantedCalc().plants().map(([id, description]) => ({id, description}));
}

function scenarioCatch(calc, scenarios) {
	for (const s of scenarios) {
		let cmp;
		try {
			// with the values after Showdown's damage step too (U8: Endure and the HP cap show only there)
			cmp = compareDamage(s.expected, calc.damage(s.input, {attacker: s.attacker, target: s.target, move: s.move, hit: s.hit}),
				{dealt: true});
		} catch (e) {
			return `scenarios: ${s.name} (error: ${e.message})`;
		}
		if (cmp.notComputed || !cmp.counted || !cmp.equal) return `scenarios: ${s.name}`;
	}
	return null;
}

function run({only = null, differentialN = 300, differentialSeed = 17} = {}) {
	const calc = plantedCalc();
	const scenarios = require('../calc/scenarios').loadAll();
	const {run: diffRun} = require('../calc/gen/differential');
	const plants = [];
	try {
		// with no plant on, the planted build must pass the suite (otherwise "caught" means nothing)
		calc.setPlant(0);
		const clean = scenarioCatch(calc, scenarios);
		if (clean) throw new Error(`the planted build fails the suite with no plant switched on (${clean})`);
		for (const p of list()) {
			if (only && !only.includes(p.id)) continue;
			calc.setPlant(p.id);
			let caughtBy = scenarioCatch(calc, scenarios);
			if (!caughtBy) {
				const r = diffRun({n: differentialN, seed: differentialSeed, plain: true, calculator: calc});
				if (r.mismatches > 0 || r.errors > 0 || r.uncounted > 0) caughtBy = 'differential';
			}
			plants.push({...p, caught: !!caughtBy, caughtBy});
		}
	} finally {
		calc.setPlant(0);
	}
	const caught = plants.filter(p => p.caught).length;
	return {plants, caught, total: plants.length};
}

module.exports = {list, run};
