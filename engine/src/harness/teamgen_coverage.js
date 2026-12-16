'use strict';
// TEST ONLY. Check 4.18 (B7 amended): facts cover what the archetype teams carry. Every move, item and ability in the
// archetype team file (data/archetype-teams.json; for a Mega Stone holder also the ability of the Mega form the stone
// gives) that has a damage- or speed-affecting handler (a row of Phase 3's handler table, calc/data/handler-table.json)
// must be covered by a Phase 3 scenario (Phase 3's own coverage rule, engine/src/harness/calc_coverage.js coverage())
// or be on the 'not computed' list (row status not_computed). Rows marked not_affecting have no damage- or
// speed-affecting effect (3.1c reviews each). Nothing here changes the calculator; a missing entry is reported.
//
//   run() -> {entries, withRow, ported, covered, notComputed, notAffecting, missing: [{key, status, why, teams}],
//             passed, byKind}
//   node engine/src/harness/teamgen_coverage.js   prints the result as one JSON line (exit 1 if not passed)

const {Dex} = require('pokemon-showdown');
const archetypes = require('../archetypes');
const {coverage} = require('./calc_coverage');

const DEX = Dex.mod('champions');
const toID = t => String(t || '').toLowerCase().replace(/[^a-z0-9]+/g, '');

/** 'kind:id' -> [archetype indices] for every move, item and ability the file's teams carry. */
function carried(file = archetypes.load()) {
	const out = new Map();
	const add = (key, i) => {
		if (!out.has(key)) out.set(key, new Set());
		out.get(key).add(i);
	};
	for (const t of file.teams) {
		for (const s of t.sets) {
			add(`ability:${toID(s.ability)}`, t.index);
			if (s.item) add(`item:${toID(s.item)}`, t.index);
			for (const m of s.moves) add(`move:${toID(m)}`, t.index);
			const item = DEX.items.get(s.item);
			if (item.exists && item.megaStone) {
				const forms = typeof item.megaStone === 'string' ? [item.megaStone] : Object.values(item.megaStone);
				for (const f of forms) {
					const sp = DEX.species.get(f);
					if (sp.exists && toID(sp.baseSpecies) === toID(DEX.species.get(s.species).baseSpecies)) {
						for (const ab of Object.values(sp.abilities)) add(`ability:${toID(ab)}`, t.index);
					}
				}
			}
		}
	}
	return out;
}

function run() {
	const file = archetypes.load(); // checksum checked
	const cov = coverage();
	const fs = require('node:fs');
	const path = require('node:path');
	const rows = JSON.parse(fs.readFileSync(path.join(__dirname, '../../../calc/data/handler-table.json'), 'utf8')).rows;
	const byKey = new Map(rows.map(r => [`${r.kind}:${r.id}`, r]));
	const items = carried(file);
	const r = {entries: items.size, withRow: 0, ported: 0, covered: 0, notComputed: 0, notAffecting: 0, missing: [],
		byKind: {}, notComputedList: []};
	for (const [key, teams] of [...items].sort((a, b) => (a[0] < b[0] ? -1 : 1))) {
		const kind = key.split(':')[0];
		const k = r.byKind[kind] || (r.byKind[kind] = {entries: 0, withRow: 0, covered: 0, notComputed: 0, notAffecting: 0});
		k.entries++;
		const row = byKey.get(key);
		if (!row) continue; // no damage- or speed-affecting handler
		r.withRow++;
		k.withRow++;
		if (row.status === 'not_computed') {
			r.notComputed++;
			k.notComputed++;
			r.notComputedList.push({key, cause: row.cause});
		} else if (row.status === 'not_affecting') {
			r.notAffecting++;
			k.notAffecting++;
		} else if (row.status === 'ported') {
			r.ported++;
			if (cov.covered[key]) {
				r.covered++;
				k.covered++;
			} else {
				r.missing.push({key, status: row.status, why: 'in no scenario', teams: [...teams].sort((a, b) => a - b)});
			}
		} else {
			r.missing.push({key, status: row.status || null, why: 'no status', teams: [...teams].sort((a, b) => a - b)});
		}
	}
	r.passed = r.entries > 0 && r.missing.length === 0;
	return r;
}

module.exports = {run, carried};

if (require.main === module) {
	const r = run();
	process.stdout.write(JSON.stringify(r) + '\n');
	process.exit(r.passed ? 0 : 1);
}
