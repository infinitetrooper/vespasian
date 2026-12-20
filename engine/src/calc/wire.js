'use strict';
// The facts of one decision as they travel in the worker's 'decide' frame (U12, check 3.7: "every fact computed in
// the worker and sent in the decide frame"). Lossless: decodeFacts(encodeFacts(facts)) deep-equals facts
// (engine/test/calc_bench.test.js). Each fact becomes one row, its fields in FIELDS order, so the field names are
// sent once per frame instead of once per fact; nested values (range, prob, faster, whatIf, the 16-value lists)
// are sent as they are.
//
//   FIELDS                                  the identity fields, the 'not computed' marker, then the values
//   encodeFacts(facts) -> {v, side, turn, preview, fields, groups: {group: [row, ...] | null}, rows}
//   decodeFacts(wire) -> facts               (engine/src/calc/index.js computeFacts' shape)

const {FACT_GROUPS, IDENTITY_FIELDS, VALUE_FIELDS} = require('./facts');

const VERSION = 1;
const FIELDS = [...IDENTITY_FIELDS, 'notComputed', ...VALUE_FIELDS];
const N = FIELDS.length;

function encodeFacts(facts) {
	const groups = {};
	let rows = 0;
	for (const g of FACT_GROUPS) {
		const list = facts.groups[g];
		if (list === null || list === undefined) {
			groups[g] = null;
			continue;
		}
		const out = new Array(list.length);
		for (let i = 0; i < list.length; i++) {
			const f = list[i];
			const row = new Array(N);
			for (let j = 0; j < N; j++) {
				const v = f[FIELDS[j]];
				row[j] = v === undefined ? null : v;
			}
			out[i] = row;
		}
		groups[g] = out;
		rows += list.length;
	}
	for (const g of Object.keys(facts.groups)) {
		if (!FACT_GROUPS.includes(g)) throw new Error(`encodeFacts: unknown group ${g}`);
	}
	return {v: VERSION, side: facts.side, turn: facts.turn, preview: facts.preview, fields: FIELDS, groups, rows};
}

function decodeFacts(wire) {
	if (wire.v !== VERSION) throw new Error(`decodeFacts: version ${wire.v}`);
	const groups = {};
	for (const g of FACT_GROUPS) {
		const rows = wire.groups[g];
		if (rows === null || rows === undefined) {
			groups[g] = null;
			continue;
		}
		groups[g] = rows.map(row => {
			const f = {};
			wire.fields.forEach((k, j) => { f[k] = row[j]; });
			return f;
		});
	}
	return {side: wire.side, turn: wire.turn, preview: wire.preview, groups};
}

module.exports = {FIELDS, VERSION, encodeFacts, decodeFacts};
