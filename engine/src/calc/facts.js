'use strict';
// The fact schema [C10, C12] (check 3.9a, 3.12a). Skeleton from U3: the group list, the fields of one fact and the
// 'not computed' marker rule; the fact unit (U10) computes the groups from calculator output (engine/src/calc/
// index.js) and may refine NEUTRAL (the values a 'not computed' fact carries), never drop the marker.
//
//   FACT_GROUPS       the C10 groups, in order
//   IDENTITY_FIELDS   the fields that say which fact it is (kept as they are when the fact is 'not computed');
//                     U10 added whatIf: null on the field as it stands, else {side, index, pos, mega}: the sheet
//                     entry `index` of `side` placed in active position `pos` (and Mega Evolved when `mega`)
//   VALUE_FIELDS      the fact's values (U10 added kind, dealt, critDealt and multiHit; see index.js)
//   NEUTRAL           {field: value} every value field takes when the fact is 'not computed' [C12]
//   markerProblems(facts) -> string[]   (3.12a) one problem per fact without the 'not computed' marker
//       (`notComputed`, false or {cause}), or marked without a cause, or marked but carrying a non-neutral value
//       (3.12b); facts: an array of facts, or {groups: {group: fact[] | null}}

const FACT_GROUPS = ['active', 'theirToMyBench', 'myToTheirNonActive', 'preview', 'ownMega', 'theirMega'];
const IDENTITY_FIELDS = ['attacker', 'target', 'move', 'group', 'targetStatus', 'whatIf'];
const VALUE_FIELDS = ['kind', 'range', 'rolls', 'critRolls', 'dealt', 'critDealt', 'certainKO', 'possibleKO', 'prob',
	'accuracy', 'typeMod', 'faster', 'multiHit'];
const NEUTRAL = Object.freeze({kind: null, range: null, rolls: null, critRolls: null, dealt: null, critDealt: null,
	certainKO: false, possibleKO: false, prob: null, accuracy: null, typeMod: null, faster: null, multiHit: null});

function listFacts(facts) {
	if (Array.isArray(facts)) return facts;
	if (facts && facts.groups) return Object.values(facts.groups).filter(Boolean).flat();
	return [];
}

function markerProblems(facts) {
	const out = [];
	listFacts(facts).forEach((f, i) => {
		const name = f && (f.attacker || f.target || f.move) ? `${f.group || ''} ${f.attacker}->${f.target} ${f.move}`.trim() : `fact ${i}`;
		if (!f || !Object.hasOwn(f, 'notComputed')) {
			out.push(`${name}: no 'not computed' marker`);
			return;
		}
		if (f.notComputed === false) return;
		if (!f.notComputed || typeof f.notComputed !== 'object' || !f.notComputed.cause) {
			out.push(`${name}: marked 'not computed' without a cause`);
			return;
		}
		for (const k of VALUE_FIELDS) {
			if (Object.hasOwn(f, k) && JSON.stringify(f[k]) !== JSON.stringify(NEUTRAL[k])) {
				out.push(`${name}: 'not computed' but ${k} is not neutral`);
			}
		}
		for (const k of Object.keys(f)) {
			if (k !== 'notComputed' && !IDENTITY_FIELDS.includes(k) && !VALUE_FIELDS.includes(k)) {
				out.push(`${name}: 'not computed' but carries ${k}, which is not a fact field`);
			}
		}
	});
	return out;
}

module.exports = {FACT_GROUPS, IDENTITY_FIELDS, VALUE_FIELDS, NEUTRAL, markerProblems};
