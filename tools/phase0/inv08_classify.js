#!/usr/bin/env node
// Phase 0, investigation 0.8 (throwaway): give every mismatch from inv08_facts.js a cause.
//
// For each compared attack that a candidate missed, every cause rule is tested.
// A rule HOLDS when its precondition is visible in the saved battle snapshot (the state at the
// start of the move action) or in the battle log of that action. A cause is VERIFIED when
//   - (counterfactual rules) re-running the SAME candidate with that one thing corrected gives a
//     set of values that contains the damage Showdown actually dealt; if no single holding rule
//     does it, all holding rules are applied together (then the cause is the combination);
//   - (direct rules) the log shows the number directly (e.g. Focus Sash: actual = HP - 1).
// A mismatch with no verified cause is "unexplained". Every mismatch is written out.
//
// usage: inv08_classify.js <results.jsonl> <out.json>
'use strict';

const fs = require('fs');
const {Battle} = require('pokemon-showdown/dist/sim/battle');
const {toID} = require('pokemon-showdown');
const calc = require('@smogon/calc');
const F = require('./inv08_facts.js');

const [inFile, outFile] = process.argv.slice(2);

// ------------------------------------------------------------------ helpers
function slot3(ident) { return (ident || '').slice(0, 3); }
/** Lines of this action from the attack's own |move| line up to (not including) the next |move| line. */
function moveSegment(r) {
	const L = (r.actionLines || []).map(l => l.split('|'));
	let start = r.lineIdx;
	while (start > 0 && L[start][1] !== 'move') start--;
	let end = r.lineIdx + 1;
	while (end < L.length && L[end][1] !== 'move') end++;
	return {L, start, end};
}
function segHas(r, pred) {
	const {L, start, end} = moveSegment(r);
	for (let i = start; i < end; i++) if (pred(L[i], i)) return L[i];
	return null;
}
function rng(v) { return v.length ? `${v[0]}-${v[v.length - 1]}` : '(none)'; }
function freshBattle(r) { const b = Battle.fromJSON(r.snap); b.send = () => {}; return b; }

/** Run candidate B with modifications. mods: {att:[fn], def:[fn], overrides:{}, finalFactor} */
function calcRun(b, r, mods = {}) {
	const att = F.slotMon(b, r.att), tgt = F.slotMon(b, r.tgt);
	const dm = b.dex.moves.get(r.move);
	const A = F.toCalcMon(b, att, att.hp);
	const D = F.toCalcMon(b, tgt, r.hpBefore);
	for (const f of mods.att || []) f(A, att);
	for (const f of mods.def || []) f(D, tgt);
	const field = F.buildField(b, att, tgt);
	const opts = {isCrit: r.crit, ability: A.ability, item: A.item, species: A.name};
	if (dm.multihit) opts.hits = Math.max(r.hit, 1);
	const foes = att.side.foe.active.filter(q => q && !q.fainted && q.hp).length;
	const allies = att.side.active.filter(q => q && q !== att && !q.fainted && q.hp).length;
	const count = dm.target === 'allAdjacentFoes' ? foes : dm.target === 'allAdjacent' ? foes + allies : 1;
	if (['allAdjacent', 'allAdjacentFoes'].includes(dm.target) && count < 2) opts.overrides = {target: 'normal'};
	if (mods.overrides) opts.overrides = {...(opts.overrides || {}), ...mods.overrides};
	const move = new calc.Move(F.GEN0, dm.name, opts);
	const res = F.calculateChampions(F.GEN0, A, D, move, field);
	const dmg = res.damage;
	let row = typeof dmg === 'number' ? [dmg] : Array.isArray(dmg[0]) ? dmg[Math.min(r.hit, dmg.length) - 1] : dmg;
	if (mods.finalFactor) row = row.map(d => Math.floor(d * mods.finalFactor)); // see glaive-rush note
	return {values: [...new Set(row.map(d => Math.min(r.hpBefore, d)))].sort((x, y) => x - y)};
}
function mergeMods(list) {
	const m = {att: [], def: [], overrides: {}, finalFactor: 1};
	for (const x of list) {
		if (x.att) m.att.push(x.att);
		if (x.def) m.def.push(x.def);
		if (x.overrides) Object.assign(m.overrides, x.overrides);
		if (x.finalFactor) m.finalFactor *= x.finalFactor;
	}
	if (m.finalFactor === 1) delete m.finalFactor;
	return m;
}
function setStats(mon, stored) {
	for (const s of ['atk', 'def', 'spa', 'spd', 'spe']) { mon.rawStats[s] = stored[s]; mon.stats[s] = stored[s]; }
}

/** Showdown's base power for the history-dependent moves, computed by Showdown's own code on the copy. */
function showdownBasePower(b, r) {
	const att = F.slotMon(b, r.att), tgt = F.slotMon(b, r.tgt);
	const move = b.dex.getActiveMove(r.move);
	move.hit = r.hit;
	let bp = move.basePowerCallback ? move.basePowerCallback.call(b, att, tgt, move) : move.basePower;
	if (r.move === 'lashout' && att.statsLoweredThisTurn) bp *= 2; // Lash Out doubles in its onBasePower
	if (r.move === 'ficklebeam' && segHas(r, p => p[1] === '-activate' && p[3] === 'move: Fickle Beam')) bp *= 2;
	return bp;
}

// ------------------------------------------------------------------ cause rules
// kind: 'not-modelled'     - the code path computes a different number from the same state because it
//                            does not implement (or mis-implements) this mechanic;
//       'no-input'         - the code path has no input for a piece of battle state that sets the number;
//       'prediction-point' - the state changed between the prediction point (start of the move action)
//                            and the hit; not an error of the code path.
// test(r, b) -> null (does not hold) | {evidence, mods} (counterfactual) | {evidence, verified} (direct)
const RULES = [];
function rule(x) { RULES.push(x); }

rule({
	id: 'damage-event', who: 'calc', kind: 'not-modelled',
	text: "Focus Sash / Sturdy / Endure / Disguise changed the damage after the formula (Showdown's 'Damage' event). The calc returns the formula's damage only.",
	test(r) {
		const ev = segHas(r, p => slot3(p[2]) === r.tgt && (
			(p[1] === '-enditem' && p[3] === 'Focus Sash') ||
			(p[1] === '-ability' && p[3] === 'Sturdy') ||
			(p[1] === '-activate' && /^(ability: Sturdy|move: Endure|ability: Disguise)$/.test(p[3] || ''))));
		if (!ev) return null;
		const what = ev[1] === '-enditem' ? 'Focus Sash' : ev[1] === '-ability' ? 'Sturdy' : ev[3].replace(/^(ability|move): /, '');
		const verified = what === 'Disguise' ? r.actual === 0 :
			r.actual === r.hpBefore - 1 && Math.max(...r.calc.values, ...(r.calc.other || [])) >= r.hpBefore;
		return {verified, evidence: `${what} (log: ${ev.slice(1).join('|')}); actual ${r.actual} = ${what === 'Disguise' ? 'hit absorbed' : 'HP - 1'}`};
	},
});

const RULE_OF = {
	endeavor: (r, att) => r.hpBefore - att.hp,
	superfang: r => Math.max(1, Math.floor(r.hpBefore / 2)),
	fissure: r => r.hpBefore, sheercold: r => r.hpBefore, guillotine: r => r.hpBefore, horndrill: r => r.hpBefore,
	counter: (r, att) => { const d = att.getLastDamagedBy(true); return d ? (d.damage * 2 || 1) : null; },
	mirrorcoat: (r, att) => { const d = att.getLastDamagedBy(true); return d ? (d.damage * 2 || 1) : null; },
	metalburst: (r, att) => { const d = att.getLastDamagedBy(true); return d ? (Math.floor(d.damage * 1.5) || 1) : null; },
	comeuppance: (r, att) => { const d = att.getLastDamagedBy(true); return d ? (Math.floor(d.damage * 1.5) || 1) : null; },
	beatup: null, // per-hit power from each ally's base Attack: checked against Showdown's own code (candidate A, corrected)
};
rule({
	id: 'calc-unimplemented-move', who: 'calc', kind: 'not-modelled',
	text: "The calc does not implement this move's damage (fixed / HP-based / counter / OHKO / Beat Up) and returns 0.",
	test(r, b) {
		if (!(r.move in RULE_OF) || !r.calc.values.every(x => x === 0) || r.actual === 0) return null;
		const f = RULE_OF[r.move];
		if (f) {
			const expect = f(r, F.slotMon(b, r.att));
			return {verified: expect !== null && Math.min(r.hpBefore, expect) === r.actual,
				evidence: `calc returns 0; Showdown's rule for ${r.move} gives ${expect} (actual ${r.actual})`};
		}
		const ok = r.sim.match || (r.simFixed && r.simFixed.verified);
		return {verified: !!ok, evidence: `calc returns 0; Showdown's own code (candidate A${r.sim.match ? '' : ', with the between-hit stage changes'}) gives the actual value`};
	},
});

const HISTORY_BP = new Set(['ragefist', 'lastrespects', 'stompingtantrum', 'temperflare', 'assurance', 'lashout', 'avalanche', 'revenge', 'retaliate', 'boltbeak', 'fishiousrend', 'ficklebeam']);
rule({
	id: 'stored-stats', who: 'calc', kind: 'no-input',
	text: "The Pokemon's stats were replaced in battle (Transform / Imposter copy the target's stats; Power Split / Guard Split average them). The calc rebuilds stats from species and spread and has no input for this.",
	test(r, b) {
		const att = F.slotMon(b, r.att), tgt = F.slotMon(b, r.tgt);
		const A = F.toCalcMon(b, att, att.hp), D = F.toCalcMon(b, tgt, r.hpBefore);
		const differs = (C, p) => ['atk', 'def', 'spa', 'spd', 'spe'].filter(s => C.rawStats[s] !== p.storedStats[s]);
		const da = differs(A, att), dd = differs(D, tgt);
		if (!da.length && !dd.length) return null;
		// Precondition: Transform, or a stat-swapping move already used by a Pokemon in this battle.
		const SWAP = ['powersplit', 'guardsplit', 'speedswap', 'powertrick'];
		const used = [];
		for (const side of b.sides) for (const q of side.pokemon) for (const ms of q.moveSlots) if (SWAP.includes(ms.id) && ms.pp < ms.maxpp) used.push(`${q.species.name} ${ms.id}`);
		if ((da.length && !att.transformed && !used.length) || (dd.length && !tgt.transformed && !used.length)) return null;
		const why = p => p.transformed ? 'transformed' : `stats changed (${used.join(', ')} used)`;
		return {mods: {att: (C, p) => { if (da.length) setStats(C, p.storedStats); }, def: (C, p) => { if (dd.length) setStats(C, p.storedStats); }},
			evidence: [da.length ? `attacker ${why(att)} (${da.join(',')})` : '', dd.length ? `target ${why(tgt)} (${dd.join(',')})` : ''].filter(Boolean).join('; ')};
	},
});

rule({
	id: 'bp-from-history', who: 'calc', kind: 'no-input',
	text: "The move's power depends on battle history (times hit, allies fainted, last move failed, target hurt / already moved this turn, own stats lowered this turn, Fickle Beam's random doubling). The calc's champions mechanics do not compute these (Lash Out's doubling test there can never be true); the adapter would pass Showdown's power as an override.",
	test(r, b) {
		if (!HISTORY_BP.has(r.move)) return null;
		const bp = showdownBasePower(b, r);
		const mods = {overrides: {basePower: bp}};
		// (Lash Out: the calc's own doubling test, countBoosts(...) < 0, can never be true: countBoosts sums positive stages only.)
		return {mods, evidence: `Showdown's power ${bp}`};
	},
});

rule({
	id: 'payback-order', who: 'calc', kind: 'not-modelled',
	text: 'Payback: Showdown doubles power when the target has already moved this turn (actual turn order); the calc guesses the order from the two Speed stats.',
	test(r, b) {
		if (r.move !== 'payback') return null;
		const tgt = F.slotMon(b, r.tgt);
		const boosted = !(tgt.newlySwitched || b.queue.willMove(tgt));
		return {mods: {att: A => { A.rawStats.spe = boosted ? 0 : 100000; }}, evidence: `Showdown: ${boosted ? 'doubled (target already moved)' : 'not doubled (target yet to move)'}`};
	},
});

rule({
	id: 'analytic', who: 'calc', kind: 'not-modelled',
	text: "Analytic: Showdown boosts when every other active Pokemon has already moved this turn; the calc guesses move order from the two Pokemon's Speed stats.",
	test(r, b) {
		const att = F.slotMon(b, r.att);
		if (toID(att.getAbility().name) !== 'analytic' || att.ignoringAbility()) return null;
		const boosted = !b.getAllActive().some(t => t !== att && b.queue.willMove(t));
		return {mods: {att: A => { A.rawStats.spe = boosted ? 0 : 100000; }}, evidence: `Showdown ${boosted ? 'boosts' : 'does not boost'} (actual queue)`};
	},
});

rule({
	id: 'meteor-beam-boost', who: 'calc', kind: 'not-modelled',
	text: "Meteor Beam / Electro Shot: the calc adds the charge turn's +1 Sp. Atk itself, but the battle state already contains it.",
	test(r) {
		if (!['meteorbeam', 'electroshot'].includes(r.move)) return null;
		return {mods: {att: A => { A.boosts.spa = Math.max(-6, A.boosts.spa - 1); }}, evidence: 'Sp. Atk stage already raised by the charge turn'};
	},
});

rule({
	id: 'stance-change', who: 'calc', kind: 'not-modelled',
	text: 'Stance Change: Aegislash is in Shield Forme at the start of the action and switches to Blade Forme as it attacks. The calc does not apply Stance Change.',
	test(r, b) {
		const att = F.slotMon(b, r.att);
		if (att.species.name !== 'Aegislash' || toID(att.getAbility().name) !== 'stancechange') return null;
		return {mods: {att: A => {
			const blade = new calc.Pokemon(F.GEN0, 'Aegislash-Blade', {nature: A.nature, evs: A.evs, ability: A.ability,
				item: A.item, boosts: A.boosts, status: A.status, gender: A.gender});
			A.species = blade.species; A.name = blade.name; A.rawStats = blade.rawStats; A.stats = {...blade.stats};
		}}, evidence: 'attacker is Aegislash (Shield) with Stance Change'};
	},
});

rule({
	id: 'protean-stab', who: 'calc', kind: 'not-modelled',
	text: 'Protean / Libero: the calc gives STAB to every move (the old rule); here it changes type once per switch-in, so a later move of another type gets no STAB.',
	test(r, b) {
		const att = F.slotMon(b, r.att);
		const ab = toID(att.getAbility().name);
		if ((ab !== 'protean' && ab !== 'libero') || att.ignoringAbility()) return null;
		return {mods: {att: A => { A.ability = ''; }}, evidence: `${ab}; Showdown types now ${F.readTypes(att).join('/')}`};
	},
});

rule({
	id: 'grounded-volatile', who: 'calc', kind: 'no-input',
	text: 'The target is grounded by Smack Down / Thousand Arrows / Ingrain although it has Levitate, Air Balloon or the Flying type. The calc has no input for that state and treats it as immune to Ground.',
	test(r, b) {
		const tgt = F.slotMon(b, r.tgt);
		const v = ['smackdown', 'ingrain'].find(k => tgt.volatiles[k]);
		if (!v || b.dex.moves.get(r.move).type !== 'Ground') return null;
		return {mods: {def: D => {
			if (['Levitate', 'Eelevate'].includes(D.ability)) D.ability = '';
			if (D.item === 'Air Balloon') D.item = undefined;
			D.types = D.types.filter(t => t !== 'Flying'); if (!D.types.length) D.types = ['Normal'];
			D.species = {...D.species, types: D.types};
		}}, evidence: `target volatile ${v}`};
	},
});

rule({
	id: 'glaive-rush', who: 'calc', kind: 'no-input',
	text: 'The target used Glaive Rush last turn and takes double damage. The calc has no input for this volatile state.',
	test(r, b) {
		if (!F.slotMon(b, r.tgt).volatiles.glaiverush) return null;
		// Showdown applies x2 inside the final-modifier chain; doubling the calc's output can differ by 1 point.
		return {mods: {finalFactor: 2}, approx: true, evidence: 'target volatile glaiverush (counterfactual: calc output x2, exact to about 1 point)'};
	},
});

rule({
	id: 'unnerve-berry', who: 'calc', kind: 'no-input',
	text: "The target's damage-halving berry could not be eaten because a Pokemon on the attacker's side other than the attacker has Unnerve / As One. The calc only checks the attacker's own ability.",
	test(r, b) {
		const att = F.slotMon(b, r.att), tgt = F.slotMon(b, r.tgt);
		const item = tgt.getItem();
		if (!item.isBerry || !item.onSourceModifyDamage) return null;
		const un = tgt.side.foe.active.find(q => q && q !== att && !q.fainted && /^(unnerve|asoneglastrier|asonespectrier)$/.test(toID(q.getAbility().name)) && !q.ignoringAbility());
		if (!un || b.runEvent('TryEatItem', tgt, null, null, item)) return null;
		return {mods: {def: D => { D.item = undefined; }}, evidence: `${un.species.name} has ${un.getAbility().name}; the berry is not eaten`};
	},
});

// --- rule for both candidates
rule({
	id: 'between-hit-change', who: 'both', kind: 'prediction-point',
	text: "Multi-hit move: stat stages changed between hits (Weak Armor, Stamina, ...). Every hit is predicted from the state at the start of the action, with only the target's HP updated.",
	test(r) {
		if (r.hit < 2) return null;
		const deltas = boostDeltasBefore(r);
		if (!Object.keys(deltas).length) return null;
		if (r._who === 'sim') {
			const res = simWithBoosts(r, deltas);
			return {verified: res.values.includes(r.actual), evidence: `stage changes before hit ${r.hit}: ${JSON.stringify(deltas)}; candidate A with them: ${rng(res.values)}`};
		}
		return {mods: {att: A => applyDelta(A.boosts, deltas[r.att]), def: D => applyDelta(D.boosts, deltas[r.tgt])},
			evidence: `stage changes before hit ${r.hit}: ${JSON.stringify(deltas)}`};
	},
});
function applyDelta(boosts, d) { if (!d) return; for (const k in d) boosts[k] = Math.max(-6, Math.min(6, (boosts[k] || 0) + d[k])); }
function boostDeltasBefore(r) {
	const {L, start} = moveSegment(r);
	const out = {};
	for (let i = start; i < r.lineIdx; i++) {
		const p = L[i];
		if (p[1] !== '-boost' && p[1] !== '-unboost') continue;
		const s = slot3(p[2]);
		const n = Number(p[4]) * (p[1] === '-boost' ? 1 : -1);
		out[s] = out[s] || {};
		out[s][p[3]] = (out[s][p[3]] || 0) + n;
	}
	return out;
}
/** Candidate A on copies that carry the logged stage changes (every copy it makes gets them). */
function simWithBoosts(r, deltas) {
	const sim = new F.SimCandidate(r.snap);
	const orig = sim.fresh.bind(sim);
	sim.fresh = () => {
		const c = orig();
		for (const s in deltas) { const p = F.slotMon(c, s); if (p) applyDelta(p.boosts, deltas[s]); }
		sim.pristine = null; // force get() to make a new (boosted) copy rather than trust a stale signature
		return c;
	};
	sim.get = () => sim.copy || sim.fresh();
	return sim.predict(r.att, r.move, r.tgt, r.hit, r.hpBefore, r.crit);
}

// ------------------------------------------------------------------ run
function classify(r, who) {
	const rr = {...r, _who: who};
	if (who === 'calc' && !r.sim.match && r.hit >= 2) { // used by the Beat Up rule
		const d = boostDeltasBefore(r);
		if (Object.keys(d).length) rr.simFixed = {verified: simWithBoosts(r, d).values.includes(r.actual)};
	}
	const holding = [];
	for (const ru of RULES) {
		if (ru.who !== 'both' && ru.who !== who) continue;
		let res;
		try { res = ru.test(rr, freshBattle(r)); } catch (e) { holding.push({rule: ru.id, error: String(e && e.message || e)}); continue; }
		if (!res) continue;
		if (res.mods) {
			const cf = calcRun(freshBattle(r), rr, mergeMods([res.mods]));
			res.verified = cf.values.includes(r.actual);
			res.cfText = `calc with this corrected: ${rng(cf.values)}`;
		}
		holding.push({rule: ru.id, ...res});
	}
	const single = holding.find(h => h.verified);
	if (single) return {causes: [single.rule], evidence: single.evidence + (single.cfText ? '; ' + single.cfText : ''), holding};
	const modRules = holding.filter(h => h.mods);
	if (modRules.length > 1) {
		const cf = calcRun(freshBattle(r), rr, mergeMods(modRules.map(h => h.mods)));
		if (cf.values.includes(r.actual)) {
			return {causes: modRules.map(h => h.rule), evidence: modRules.map(h => h.evidence).join(' + ') + `; calc with all corrected: ${rng(cf.values)}`, holding};
		}
	}
	return {causes: [], evidence: null, holding};
}

const out = {sim: [], calc: []};
for (const line of fs.readFileSync(inFile, 'utf8').split('\n')) {
	if (!line) continue;
	const r = JSON.parse(line);
	for (const who of ['sim', 'calc']) {
		if (r[who].match) continue;
		const c = classify(r, who);
		const kinds = [...new Set(c.causes.map(id => RULES.find(x => x.id === id).kind))];
		out[who].push({
			game: r.game, turn: r.turn, att: r.att, tgt: r.tgt, move: r.move, hit: r.hit, crit: r.crit,
			actual: r.actual, hpBefore: r.hpBefore, predicted: rng(r[who].values),
			attacker: r.ctx.att && `${r.ctx.att.species} [${r.ctx.att.ability}] @${r.ctx.att.item || '-'}`,
			target: r.ctx.tgt && `${r.ctx.tgt.species} [${r.ctx.tgt.ability}] @${r.ctx.tgt.item || '-'}`,
			cause: c.causes.join('+') || null, kind: kinds.join('+') || null, explained: c.causes.length > 0,
			approx: c.holding.some(h => c.causes.includes(h.rule) && h.approx),
			evidence: c.evidence,
			holding: c.holding.map(h => ({rule: h.rule, verified: h.verified, evidence: h.evidence, cf: h.cfText, error: h.error})),
		});
	}
}
const summary = {};
for (const who of ['sim', 'calc']) {
	const by = {};
	for (const m of out[who]) { const k = m.cause || 'UNEXPLAINED'; by[k] = (by[k] || 0) + 1; }
	summary[who] = {mismatches: out[who].length, explained: out[who].filter(m => m.explained).length,
		unexplained: out[who].filter(m => !m.explained).length, approxVerified: out[who].filter(m => m.approx).length, byCause: by};
}
const rules = Object.fromEntries(RULES.map(x => [x.id, {who: x.who, kind: x.kind, text: x.text}]));
fs.writeFileSync(outFile, JSON.stringify({summary, rules, mismatches: out}, null, 1));
console.log(JSON.stringify(summary, null, 1));
