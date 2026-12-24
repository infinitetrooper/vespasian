'use strict';
// The production fact path [C10, C11, C12] (U10; U12: the fact assembly moved into the calculator). It reads the
// battle once through the state reader (a read only: no copy, no event, no random draw; 3.6a), packs it once, and
// computes every fact of the viewer's view in one call into the Rust calculator (calc/core/src/facts.rs and
// whatif.rs: the groups, the what-ifs, the guaranteed ranges, the bucket odds, the speed odds, the KO flags and the
// 'not computed' markers), which writes them straight into the decide frame's form (engine/src/calc/wire.js). It
// loads no reference, no Smogon calculator and none of Showdown's battle code (3.0e): Showdown's Dex (data only) is
// all it uses of Showdown, to hand the calculator its data once (engine/src/calc/factdata.js).
//
// The U10/U11 JavaScript form of the same assembly is kept, test only, as engine/src/reference/factsjs.js: the
// tests and the dev comparison check that both give the same facts, value for value and cause for cause
// (engine/test/calc_rustfacts.test.js, engine/src/harness/calc_rustfacts.js). Its header documents the groups, the
// fact fields and the rules; this file keeps the same API:
//
//   openCalculator({mode = 'production' | 'verify', ...}) -> calc        binding.load with its manifest checks
//   computeFacts(calc, battle, side, opts) -> facts                      readState, then factsFromInput
//   factsFromInput(calc, input, opts) -> facts      the facts as objects (decodeFacts of factsText's frame form)
//   factsText(calc, input, opts) -> {text, rows, notComputed, illusion}  the frame form as JSON text (production:
//       engine/src/calc/session.js puts it into the decide frame as it is), the number of facts, of 'not computed'
//       facts and of those marked for a possible Illusion
//     opts: narrowing (the viewer's Narrowing: the remaining buckets of each opponent entry), table (the bucket
//     table), teamSize (read from the format when not given), packed (pack.packState(input), when the caller has
//     it), trueSpreads (TEST ONLY; the input then holds every spread: the facts are exact), koOnly (harnesses: no
//     faster / slower)
//   pairFact(calc, input, pair = {attacker, target, move, identity}, side, opts) -> fact   one fact (3.5a/b)
//   applyWhatIf(calc, input, whatIf) -> {input} | {notComputed: {cause}}   a what-if's input (3.9a/b's input check)
//   koFlags(calc, {kind, multi, dealt, critDealt, target: {hp}}) -> {certainKO, possibleKO}   the KO rule on exact values
//   moveInfo(id) -> {id, exists, damaging, multi, ignoreAbility}
// Nothing is kept from one call to the next (3.7 is measured uncached): each call decodes its input once and drops
// everything when it returns.

const {Dex} = require('pokemon-showdown/dist/sim/dex');
const binding = require('./binding');
const pack = require('./pack');
const {readState} = require('./state');
const odds = require('./odds');
const factdata = require('./factdata');
const {decodeFacts} = require('./wire');
const {FORMAT_ID} = require('../config');

const DEX = Dex.mod('champions');
const LETTERS = 'abcdef';
const opposite = s => (s === 'p1' ? 'p2' : 'p1');

let pickedSize = null;
function formatTeamSize() {
	if (pickedSize === null) {
		const rt = Dex.formats.getRuleTable(Dex.formats.get(FORMAT_ID, true));
		pickedSize = rt.pickedTeamSize || 6;
	}
	return pickedSize;
}

function openCalculator(opts = {}) {
	return binding.load(opts);
}

function computeFacts(calc, battle, side, opts = {}) {
	const input = readState(battle, side, {trueSpreads: !!opts.trueSpreads});
	return factsFromInput(calc, input, opts);
}

const moveCache = new Map();
function moveInfo(id) {
	let m = moveCache.get(id);
	if (!m) {
		const d = DEX.moves.get(id);
		m = {id: d.id, exists: d.exists, damaging: d.exists && d.category !== 'Status', multi: !!d.multihit || d.id === 'beatup' ||
			!!d.smartTarget, ignoreAbility: !!d.ignoreAbility};
		moveCache.set(id, m);
	}
	return m;
}

/** The call's options for the calculator: each opponent entry's usage row and remaining buckets. */
function callOpts(calc, input, opts) {
	const table = opts.table || odds.loadTable();
	factdata.attach(calc, table.shared || table);
	const opp = opposite(input.side);
	const rows = [], remLens = [], remFlat = [];
	input.sides[opp].mons.forEach((m, k) => {
		rows.push(odds.rowOf(m.sheetSpecies, table) || '');
		const rem = opts.narrowing ? opts.narrowing.remaining(k) : null;
		if (rem === null || rem === undefined) {
			remLens.push(-1);
		} else {
			remLens.push(rem.length);
			for (const b of rem) remFlat.push(b);
		}
	});
	return {teamSize: opts.teamSize || formatTeamSize(), rows, remLens, remFlat, koOnly: !!opts.koOnly};
}

function factsText(calc, input, opts = {}) {
	const packed = opts.packed || pack.packState(input);
	return calc.factsPacked(packed, callOpts(calc, input, opts));
}

function factsFromInput(calc, input, opts = {}) {
	return decodeFacts(JSON.parse(factsText(calc, input, opts).text));
}

function pairFact(calc, input, pair, side, opts = {}) {
	if (side !== input.side) throw new Error(`pairFact: the viewer ${side} is not the input's ${input.side}`);
	const packed = opts.packed || pack.packState(input);
	const req = pack.packRequest({attacker: pair.attacker, target: pair.target, move: pair.move, hit: 1}, packed);
	return {...pair.identity, ...calc.factPairPacked(packed, req, callOpts(calc, input, opts))};
}

function applyWhatIf(calc, input, whatIf) {
	factdata.attach(calc);
	const sideNo = s => (s === 'p1' ? 0 : s === 'p2' ? 1 : -1);
	const o = whatIf.other;
	const w = [sideNo(whatIf.side), whatIf.index, whatIf.pos, whatIf.mega ? 1 : 0, o ? sideNo(o.side) : -1, o ? o.index : 0,
		o ? o.pos : 0];
	return calc.whatIfInputPacked(pack.packState(input), w);
}

function koFlags(calc, {kind, multi, dealt, critDealt, target}) {
	if (kind !== 'damage' && kind !== 'mixed') return {certainKO: false, possibleKO: false};
	// a damage answer without values after the damage step and without a range: possible, never certain (as the
	// U10 form)
	if (!dealt) return {certainKO: false, possibleKO: true};
	if (!target || !Number.isInteger(target.hp)) {
		throw new Error('koFlags: the exact form needs the target\'s exact HP; the range forms run inside the ' +
			'calculator (facts.rs)');
	}
	const [certainKO, possibleKO] = calc.koExact(true, !!multi, dealt, critDealt || [], target.hp);
	return {certainKO, possibleKO};
}

module.exports = {openCalculator, computeFacts, factsFromInput, factsText, pairFact, applyWhatIf, koFlags, moveInfo,
	LETTERS};
