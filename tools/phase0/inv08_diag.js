#!/usr/bin/env node
// Phase 0, investigation 0.8 (throwaway): re-run one compared attack from its saved battle snapshot
// and print what each candidate used (calc description, sim internals). Diagnosis only.
// usage: inv08_diag.js <results.jsonl> <game> <turn> <move> [hit]
'use strict';
const fs = require('fs');
const {Battle} = require('pokemon-showdown/dist/sim/battle');
const F = require('./inv08_facts.js');
const calc = require('@smogon/calc');
const [file, game, turn, move, hit] = process.argv.slice(2);
for (const line of fs.readFileSync(file, 'utf8').split('\n')) {
	if (!line) continue;
	const r = JSON.parse(line);
	if (String(r.game) !== game || String(r.turn) !== turn || r.move !== move || (hit && String(r.hit) !== hit) || !r.snap) continue;
	const b = Battle.fromJSON(r.snap);
	const att = F.slotMon(b, r.att), tgt = F.slotMon(b, r.tgt);
	const A = F.toCalcMon(b, att, att.hp), D = F.toCalcMon(b, tgt, r.hpBefore);
	const field = F.buildField(b, att, tgt);
	const dm = b.dex.moves.get(r.move);
	const m = new calc.Move(F.GEN0, dm.name, {isCrit: r.crit, hits: dm.multihit ? r.hit : undefined});
	const res = F.calculateChampions(F.GEN0, A, D, m, field);
	console.log('actual', r.actual, 'crit', r.crit);
	console.log('calc desc:', (() => { try { return res.desc(); } catch (e) { return 'desc error ' + e.message; } })());
	console.log('calc A stats', A.stats, 'D stats', D.stats, 'A types', A.types, 'D types', D.types, 'A ability', A.ability, 'D ability', D.ability, 'A item', A.item, 'D item', D.item);
	console.log('sim  A stats', att.storedStats, 'D stats', tgt.storedStats, 'maxhp', tgt.maxhp, 'abilities', att.ability, tgt.ability, 'items', att.item, tgt.item);
	console.log('sim A set', JSON.stringify(att.set.evs), att.set.nature, 'D set', JSON.stringify(tgt.set.evs), tgt.set.nature);
	console.log('field', JSON.stringify(field));
	console.log('live', JSON.stringify(r.live));
	console.log((r.actionLines || []).join('\n'));
	break;
}
