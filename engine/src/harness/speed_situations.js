'use strict';
// TEST ONLY. Situations for the speed re-check's oldnew-legal and its control: built on the pinned Showdown's battle
// (engine/src/calc/gen/situation.js), then every entry point of the calculator is asked. The answers are compared by
// speed_shadow.js, which must be installed first; nothing here judges a value.
//
//   TOPICS   sweepSpecies, sweepAbilities, sweepItems, sweepMoves: each legal one in turn, as attacker and as target;
//            hpreads, damagestep, modifiers, mirror, speed: where the speed work changed the calculator (reads of a hidden HP, the damage
//            step per HP, the multiplier tables, spreads that share their stats, the order calls)
//   run({topic, seed, n}) -> counts {situations, buildFail, calls, jsErrors, exercised, obs}
//       jsErrors: calls that ended in an error, by message (the same error on both add-ons, or speed_shadow counts it)

const {Dex} = require('pokemon-showdown');
const {buildSituation, slotMon} = require('../calc/gen/situation');
const odds = require('../calc/odds');
const pack = require('../calc/pack');
const index = require('../calc/index');
const factdata = require('../calc/factdata');
const binding = require('../calc/binding');
const legal = require('./speed_legal').legalSet();

const TOPICS = ['sweepSpecies', 'sweepAbilities', 'sweepItems', 'sweepMoves', 'hpreads', 'damagestep', 'modifiers', 'mirror', 'speed'];

function run({topic, seed, n, planted = false}) {
if (!TOPICS.includes(topic)) throw new Error(`unknown topic ${topic}`);
const D = Dex.mod('champions');
const table = odds.loadTable();
const calc = odds.attach(binding.load({mode: 'verify', planted}), table);
factdata.attach(calc, table);
const raw = require(calc.addonPath);
let s = (Number(seed) || 1) >>> 0;
const rnd = k => { s = (Math.imul(s, 1664525) + 1013904223) >>> 0; return Math.floor(s / 4294967296 * k); };
const pick = a => a[rnd(a.length)];
const chance = p => rnd(1000) < p * 1000;
const ST = ['hp', 'atk', 'def', 'spa', 'spd', 'spe'];
const name = (t, id) => D[t].get(id).name;
const natures = D.natures.all().map(n => n.name);
const rowsKeys = Object.keys(table.rows);
const species = legal.species.filter(id => !legal.forms[id].mega && !legal.forms[id].battleOnly);
const plainItems = legal.items.filter(id => !D.items.get(id).megaStone);
const dmgMoves = legal.moves.filter(m => D.moves.get(m).category !== 'Status');
const BERRIES = plainItems.filter(i => D.items.get(i).isBerry);
function spread() {
	const evs = Object.fromEntries(ST.map(k => [k, 0]));
	if (chance(0.3)) { evs[pick(ST)] = 32; evs[pick(ST)] = 32; } else for (let left = 66; left > 0; left--) { const open = ST.filter(k => evs[k] < 32); evs[pick(open)]++; }
	return {nature: pick(natures), evs};
}
function mon(o = {}) {
	const sp = o.species || pick(species);
	const ab = o.ability !== undefined ? o.ability : pick(legal.forms[sp] ? legal.forms[sp].abilities : Object.values(D.species.get(sp).abilities));
	const moves = o.moves ? o.moves.slice() : [];
	while (moves.length < (o.nmoves || 4)) moves.push(pick(chance(0.85) ? dmgMoves : legal.moves));
	const sprd = o.spread || spread();
	const item = o.item !== undefined ? o.item : chance(0.7) ? pick(plainItems) : '';
	return {name: '', species: D.species.get(sp).name, item: item ? name('items', item) : '', ability: name('abilities', ab), moves: moves.map(m => name('moves', m)),
		nature: sprd.nature, gender: '', evs: sprd.evs, ivs: {hp: 31, atk: 31, def: 31, spa: 31, spd: 31, spe: 31}, level: 50};
}
const SLOTS = ['p1a', 'p1b', 'p2a', 'p2b'];
const WEATHER = ['sunnyday', 'raindance', 'sandstorm', 'snowscape', 'primordialsea', 'desolateland', 'deltastream'];
const TERR = ['electricterrain', 'grassyterrain', 'mistyterrain', 'psychicterrain'];
const tally = {stepActed: 0, computed: 0, ncCauses: {}, evals: 0, partialNarrow: 0, bands: 0, bandStep: 0, illusion: 0};
const counts = {obs: tally, situations: 0, buildFail: 0, calls: 0, jsErrors: {}, exercised: {}};
const bump = k => { counts.exercised[k] = (counts.exercised[k] || 0) + 1; };
function tryc(label, fn) {
	try { counts.calls++; const r = fn(); bump(label); look(label, r); return r; } catch (e) { const k = `${label}: ${e.message}`.replace(/\d+/g, '#').slice(0, 160); counts.jsErrors[k] = (counts.jsErrors[k] || 0) + 1; return null; }
}
function look(label, r) {
	if (!r) return;
	if (label === 'damage' || label === 'damageTrue' || label === 'damageExact') {
		if (r.notComputed) tally.ncCauses[r.notComputed.cause] = (tally.ncCauses[r.notComputed.cause] || 0) + 1; else tally.computed++;
	} else if (label === 'narrowHit') { const j = JSON.parse(r); if (j.evaluations) tally.evals += j.evaluations; if (j.kept && j.kept.some(Boolean) && j.kept.some(x => !x)) tally.partialNarrow++; }
	else if (label === 'hiddenPair' && Array.isArray(r.buckets)) { for (const b of r.buckets) if (b.band) tally.bands += b.band.length; }
	else if (label === 'facts' && r.illusion) tally.illusion++;
}
function noise(steps, o = {}) {
	for (const x of SLOTS) {
		if (chance(o.status ?? 0.12)) steps.push({op: 'status', slot: x, status: pick(['brn', 'par', 'psn', 'tox', 'slp', 'frz'])});
		if (chance(o.boosts ?? 0.15)) steps.push({op: 'boosts', slot: x, boosts: {[pick(['atk', 'def', 'spa', 'spd', 'spe', 'accuracy', 'evasion'])]: rnd(13) - 6}});
		if (chance(o.vol ?? 0.1)) steps.push({op: 'volatile', slot: x, id: pick(['helpinghand', 'charge', 'focusenergy', 'gastroacid', 'roost', 'smackdown', 'magnetrise', 'substitute', 'endure', 'protect', 'glaiverush', 'electrify', 'minimize', 'healblock', 'stockpile', 'dig', 'fly', 'spikyshield', 'kingsshield', 'banefulbunker', 'lockon', 'gem', 'commanding', 'unburden', 'ingrain', 'curse', 'leechseed'])});
	}
	if (chance(o.weather ?? 0.3)) steps.push({op: 'weather', id: pick(WEATHER)});
	if (chance(o.terrain ?? 0.25)) steps.push({op: 'terrain', id: pick(TERR)});
	if (chance(o.pseudo ?? 0.12)) steps.push({op: 'pseudo', id: pick(['trickroom', 'gravity', 'magicroom', 'wonderroom'])});
	for (const side of ['p1', 'p2']) if (chance(o.side ?? 0.2)) steps.push({op: 'side', side, id: pick(['reflect', 'lightscreen', 'auroraveil', 'tailwind', 'wideguard', 'quickguard'])});
}
/** Steps that do not take effect are dropped one by one (the setup refuses them). */
function build(p1, p2, steps) {
	const hp = steps.filter(x => x.op === 'hpX');
	let rest = steps.filter(x => x.op !== 'hpX');
	for (let tries = 0; tries < 12; tries++) {
		try {
			const g = buildSituation({seed: 1 + rnd(1e9), p1, p2, steps: rest});
			for (const h of hp) { const p = slotMon(g.battle, h.slot); if (p && !p.fainted) p.sethp(Math.max(1, Math.min(p.maxhp, h.f(p.maxhp)))); }
			counts.situations++;
			return g;
		} catch (e) {
			const i = rest.findIndex((st, k) => { try { buildSituation({seed: 1, p1, p2, steps: rest.slice(0, k + 1)}); return false; } catch (e2) { return true; } });
			if (i < 0) { counts.buildFail++; counts.lastBuild = e.message; return null; }
			rest = rest.filter((_, k) => k !== i);
		}
	}
	counts.buildFail++; return null;
}
const moveIds = m => m.moveSlots.map(x => x.id);
/** Every entry point of the calculator on one built situation. */
function all(g, o = {}) {
	const viewer = o.viewer || pick(['p1', 'p2']);
	const input = tryc('read', () => g.game.factInput(viewer, {trueSpreads: chance(o.trueSpreads ?? 0.15)}));
	if (!input) return;
	const packed = pack.packState(input);
	if (o.facts !== false) {
		tryc('facts', () => calc.factsPacked(packed, {teamSize: 4, rows: input.sides[viewer === 'p1' ? 'p2' : 'p1'].mons.map(m => odds.rowOf(m.sheetSpecies, table) || (o.anyRow ? pick(rowsKeys) : '')), remLens: [-1, -1, -1, -1], remFlat: [], koOnly: chance(0.1)}));
	}
	tryc('speeds', () => calc.speeds(input));
	const pairs = o.pairs || (() => { const out = []; for (let i = 0; i < (o.npairs || 4); i++) { const a = pick(SLOTS); const t = chance(0.06) ? a : pick(SLOTS.filter(x => x !== a)); const p = slotMon(g.battle, a); if (p) out.push([a, t, pick(moveIds(p))]); } return out; })();
	for (const [a, t, mv] of pairs) {
		if (!slotMon(g.battle, a) || !slotMon(g.battle, t)) continue;
		const move = D.moves.get(mv).id;
		const hit = chance(0.1) ? 1 + rnd(3) : 1;
		const rq = {attacker: a, target: t, move, hit};
		tryc('damage', () => calc.damage(input, rq));
		if (chance(0.3)) tryc('damageExact', () => calc.damage(g.game.factInput(viewer, {trueSpreads: true}), rq));
		const P = pack.packState(input);
		let req;
		try { req = pack.packRequest(rq, P); } catch (e) { continue; }
		tryc('factPair', () => calc.factPairPacked(P, req, {teamSize: 4, rows: input.sides[viewer === 'p1' ? 'p2' : 'p1'].mons.map(m => odds.rowOf(m.sheetSpecies, table) || ''), remLens: [-1, -1, -1, -1], remFlat: [], koOnly: false}));
		const probe = tryc('probe', () => calc.hiddenPairPacked(P, req, {row: null, range: true}));
		if (!probe || !probe.hidden) continue;
		const sheet = input.sides[probe.hidden.side === 0 || probe.hidden.side === 'p1' ? 'p1' : 'p2'].mons[probe.hidden.index];
		let row = odds.rowOf(sheet.sheetSpecies, table);
		if (!row) row = pick(rowsKeys);
		const nb = table.rows[row].length;
		let which = [];
		if (chance(0.3)) { which = [...Array(nb).keys()].filter(() => chance(0.4)); }
		tryc('hiddenPair', () => calc.hiddenPairPacked(P, req, {row, which, range: chance(0.5), band: true}));
		if (o.narrow !== false) {
			const m = sheet, hm = {y: 1, r: 2, g: 3}[m.hpMark] || 0;
			const exact = tryc('damageTrue', () => calc.damage(g.game.factInput(viewer, {trueSpreads: true}), rq));
			const remaining = [...Array(nb).keys()];
			for (let k = 0; k < (o.nobs || 2); k++) {
				let obs;
				const vals = exact && exact.dealt && exact.dealt.length ? exact.dealt : null;
				const tg = slotMon(g.battle, t);
				if (k === 0 && vals && exact.rolls && exact.dealt.some((d, i) => d !== (exact.rolls[i] ? Math.min(Math.max(exact.rolls[i], 1), tg.hp) : 0))) tally.stepActed++;
				const crit = chance(0.2) ? 1 : 0;
				if (probe.hidden.role === 'attacker') {
					obs = [0, vals && chance(0.8) ? pick(vals) : rnd(200), crit];
				} else {
					let after = rnd(m.hpPercent + 1);
					if (vals && chance(0.8)) { const hp = Math.max(0, tg.hp - pick(vals)); after = hp === 0 ? 0 : Math.max(1, Math.floor(hp * 100 / tg.maxhp)); }
					let am = 0;
					if (after === 20) am = 1 + rnd(2); else if (after === 50) am = chance(0.5) ? 3 : 1;
					obs = [1, m.hpPercent, hm, after, am, crit];
				}
				tryc('narrowHit', () => raw.narrowHit(P.ints, P.strings, req, row, chance(0.7) ? remaining : remaining.filter(() => chance(0.5)), obs));
			}
		}
	}
	// speeds under guesses
	for (const side of [0, 1]) {
		if (!chance(o.guesses ?? 0.4)) continue;
		const sd = input.sides[side ? 'p2' : 'p1'];
		const idx = chance(0.85) ? pick(sd.active.filter(x => x !== null && x >= 0)) ?? 0 : rnd(sd.mons.length);
		const own = input.sides.p1.mons.concat(input.sides.p2.mons).map(m => m.stats).filter(Boolean).map(x => ST.map(k => x[k] || 100));
		const list = [];
		for (let i = 0; i < 25; i++) list.push(own.length && chance(0.3) ? pick(own) : [150 + rnd(3), 80 + rnd(3), 80 + rnd(3), 80 + rnd(3), 80 + rnd(3), 40 + rnd(160)]);
		tryc('speedsGuesses', () => calc.speedsGuessesPacked(packed, side ? 'p2' : 'p1', idx, list));
	}
	if (chance(o.whatif ?? 0.15)) {
		const sd = input.sides[viewer];
		tryc('whatIf', () => index.applyWhatIf(calc, input, {side: viewer, index: rnd(sd.mons.length), pos: rnd(2), mega: chance(0.4), other: chance(0.4) ? {side: viewer === 'p1' ? 'p2' : 'p1', index: rnd(4), pos: rnd(2)} : null}));
	}
}
// ---- the topics
	const holdersOf = ab => species.filter(s => legal.forms[s].abilities.includes(ab));
	const spOr = ids => { const x = ids.filter(i => legal.species.includes(i)); return x.length ? pick(x) : pick(species); };
	const hpMarks = () => pick([m => m, m => m - 1, m => Math.floor(m / 2), m => Math.floor(m / 2) + 1, m => Math.floor(m / 2) - 1, m => Math.floor(m / 5), m => Math.floor(m / 5) + 1, m => Math.floor(m / 5) - 1, m => Math.ceil(m * 0.99), m => Math.ceil(m * 0.99) - 1, m => Math.floor(m / 3), m => Math.ceil(m / 3), m => 1, m => 2, m => 1 + rnd(m)]);
	const hpSteps = (steps, p = 0.8) => { for (const x of SLOTS) if (chance(p)) steps.push({op: 'hpX', slot: x, f: hpMarks()}); };
	const pairsOf = moves => { const out = []; for (const a of SLOTS) { const side = a.slice(0, 2) === 'p1' ? 'p2' : 'p1'; out.push([a, side + pick(['a', 'b']), moves[a]]); } return out; };
	const run4 = (mk, steps, o = {}) => {
		const ms = SLOTS.map(mk);
		const g = build([ms[0], ms[1], mon(), mon()], [ms[2], ms[3], mon(), mon()], steps);
		if (!g) return;
		const moves = Object.fromEntries(SLOTS.map((x, i) => [x, ms[i].moves[0]]));
		all(g, {pairs: chance(0.6) ? pairsOf(moves) : undefined, ...o});
	};
	for (let i = 0; i < n; i++) {
		if (topic === 'hpreads') {
			const AB = ['voltabsorb', 'waterabsorb', 'eartheater', 'dryskin', 'multiscale', 'shadowshield', 'regenerator', 'blaze', 'torrent', 'overgrow', 'swarm', 'defeatist', 'anger shell', 'emergencyexit', 'berserk', 'terashell', 'flashfire', 'lightningrod', 'stormdrain', 'sapsipper', 'motordrive', 'wellbakedbody', 'wonderguard', 'marvelscale', 'gluttony', 'unburden', 'cheekpouch'].filter(a => legal.abilities.includes(a));
			const MV = ['eruption', 'waterspout', 'dragonenergy', 'flail', 'reversal', 'crushgrip', 'wringout', 'hardpress', 'superfang', 'ruination', 'naturesmadness', 'endeavor', 'painsplit', 'finalgambit', 'brine', 'thunderbolt', 'discharge', 'voltswitch', 'surf', 'waterfall', 'scald', 'earthquake', 'earthpower', 'highhorsepower', 'aquajet', 'closecombat', 'tackle', 'bite', 'facade', 'hex', 'infernalparade', 'nuzzle', 'hydropump', 'muddywater', 'bulldoze', 'paraboliccharge', 'electroweb', 'lastrespects'].filter(m => legal.moves.includes(m));
			const steps = [];
			noise(steps, {vol: 0.02, status: 0.08});
			if (chance(0.3)) steps.push({op: 'volatile', slot: pick(SLOTS), id: 'spikyshield'});
			hpSteps(steps);
			run4(() => mon({ability: chance(0.6) ? pick(AB) : undefined, moves: [pick(MV), pick(MV), pick(MV)], item: chance(0.3) ? pick(['sitrusberry', 'focussash', 'leftovers', 'oranberry'].filter(x => legal.items.includes(x))) : chance(0.5) ? '' : undefined}), steps);
		} else if (topic === 'damagestep') {
			const steps = [];
			noise(steps, {vol: 0.02, status: 0.04, side: 0.1});
			for (const x of SLOTS) {
				if (chance(0.2)) steps.push({op: 'volatile', slot: x, id: 'endure'});
				if (chance(0.1)) steps.push({op: 'volatile', slot: x, id: 'healblock'});
				if (chance(0.6)) steps.push({op: 'hpX', slot: x, f: hpMarks()});
			}
			const style = pick(['sash', 'sturdy', 'disguise', 'cheek', 'symbiosis', 'mix']);
			const hit = () => pick(dmgMoves);
			const superEff = sp => { const types = D.species.get(sp).types; const c = dmgMoves.filter(m => { const t = D.moves.get(m).type; return D.getImmunity(t, types) && D.getEffectiveness(t, types) > 0; }); return c.length ? pick(c) : pick(dmgMoves); };
			const sps = SLOTS.map(() => (style === 'disguise' && chance(0.6) ? spOr(['mimikyu']) : style === 'sturdy' && chance(0.6) ? pick(holdersOf('sturdy')) : pick(species)));
			const berryFor = sp => { const types = D.species.get(sp).types; const c = BERRIES.filter(b => { const t = D.items.get(b).naturalGift && D.items.get(b).onSourceModifyDamage; return !!t; }); return pick(c.length ? c : BERRIES); };
			run4((x, k) => {
				const foe = sps[(k + 2) % 4];
				const o = {species: sps[k], moves: [chance(0.7) ? superEff(foe) : hit(), hit(), pick(['closecombat', 'earthquake', 'heatwave', 'rockslide', 'bulletseed', 'iceshard'].filter(m => legal.moves.includes(m)))]};
				if (style === 'sash' || style === 'mix') o.item = pick(['focussash', 'focusband'].filter(z => legal.items.includes(z)).concat(chance(0.3) ? [''] : []));
				if (style === 'sturdy' && chance(0.7)) o.ability = 'sturdy';
				if (style === 'disguise' && sps[k] === 'mimikyu') o.ability = 'disguise';
				if (style === 'cheek' || (style === 'mix' && chance(0.5))) { o.item = berryFor(sps[k]); o.ability = chance(0.7) ? 'cheekpouch' : pick(['unnerve', 'ripen', 'gluttony', 'cudchew'].filter(a => legal.abilities.includes(a))); }
				if (style === 'symbiosis') { if (k % 2) { o.ability = 'symbiosis'; o.item = pick(['focussash', 'focusband', 'leftovers', 'sitrusberry'].filter(z => legal.items.includes(z))); } else { o.item = berryFor(sps[k]); if (chance(0.3)) o.ability = 'cheekpouch'; } }
				return mon(o);
			}, steps, {viewer: pick(['p1', 'p2'])});
		} else if (topic === 'modifiers') {
			const AB = ['tintedlens', 'filter', 'solidrock', 'prismarmor', 'multiscale', 'shadowshield', 'friendguard', 'sniper', 'neuroforce', 'fluffy', 'punkrock', 'icescales', 'heatproof', 'thickfat', 'dryskin', 'waterbubble', 'purifyingsalt', 'auraBreak', 'darkaura', 'fairyaura', 'tabletsofruin', 'swordofruin', 'vesselofruin', 'beadsofruin', 'steelyspirit', 'battery', 'powerspot', 'technician', 'ironfist', 'sheerforce', 'analytic', 'sandforce', 'toughclaws', 'sharpness', 'strongjaw', 'megalauncher', 'reckless', 'infiltrator', 'unseenfist', 'piercingdrill'].map(a => a.toLowerCase()).filter(a => legal.abilities.includes(a));
			const IT = plainItems.filter(z => ['expertbelt', 'lifeorb', 'metronome', 'muscleband', 'wiseglasses', 'choiceband', 'choicespecs', 'punchingglove', 'eviolite', 'assaultvest', 'lightclay', 'widelens'].includes(z) || D.items.get(z).onModifyDamage || D.items.get(z).onSourceModifyDamage || D.items.get(z).onBasePower);
			const steps = [];
			for (const side of ['p1', 'p2']) if (chance(0.8)) steps.push({op: 'side', side, id: pick(['reflect', 'lightscreen', 'auroraveil'])});
			for (const x of SLOTS) { if (chance(0.3)) steps.push({op: 'volatile', slot: x, id: 'helpinghand'}); if (chance(0.15)) steps.push({op: 'volatile', slot: x, id: pick(['glaiverush', 'minimize', 'dig', 'fly', 'dive', 'charge', 'gem'])}); if (chance(0.15)) steps.push({op: 'status', slot: x, status: 'brn'}); if (chance(0.3)) steps.push({op: 'hpX', slot: x, f: hpMarks()}); }
			noise(steps, {vol: 0, side: 0, boosts: 0.1, status: 0, weather: 0.4, terrain: 0.4, pseudo: 0.05});
			const sps = SLOTS.map(() => pick(species));
			run4((x, k) => {
				const types = D.species.get(sps[(k + 2) % 4]).types;
				const c = dmgMoves.filter(m => { const t = D.moves.get(m).type; return D.getImmunity(t, types) && D.getEffectiveness(t, types) > 0; });
				const mv = c.length && chance(0.7) ? pick(c) : pick(dmgMoves);
				const t = D.moves.get(mv).type;
				const fb = BERRIES.filter(b => D.items.get(b).onSourceModifyDamage);
				return mon({species: sps[k], ability: pick(AB), moves: [mv], item: chance(0.55) ? pick(IT) : pick(fb)});
			}, steps);
		} else if (topic === 'mirror') {
			// identical five stats across Pokemon; Aegislash
			const rows = rowsKeys.filter(r => D.species.get(r).exists && !D.species.get(r).isMega && legal.species.includes(D.species.get(r).id));
			const row = chance(0.45) ? (rows.find(r => D.species.get(r).id === 'aegislash') || pick(rows)) : pick(rows);
			const rep = () => { const b = pick(table.rows[row]); const [nature, rest] = (chance(0.6) ? b.rep : pick(b.members)).toString().split(':'); const v = String(rest).split('/').map(Number); return {nature, evs: {hp: v[0], atk: v[1], def: v[2], spa: v[3], spd: v[4], spe: v[5]}}; };
			const shared = rep();
			const sp = D.species.get(row).id;
			const moves = ['shadowsneak', 'kingsshield', 'closecombat', 'shadowball', 'ironhead', 'foulplay', 'bodypress', 'gyroball', 'electroball', 'psyshock', 'photongeyser', 'shellsidearm', 'flashcannon', 'sacredsword', 'beatup', 'heavyslam', 'grassknot'].filter(m => legal.moves.includes(m));
			const steps = []; noise(steps, {vol: 0.04}); hpSteps(steps, 0.4);
			run4(() => (chance(0.75) ? mon({species: sp, spread: chance(0.7) ? shared : rep(), moves: [pick(moves), pick(moves), pick(dmgMoves)], ability: sp === 'aegislash' && chance(0.85) ? 'stancechange' : undefined}) : mon({spread: chance(0.5) ? shared : undefined, moves: [pick(moves)]})), steps, {trueSpreads: 0.1, nobs: 3});
		} else if (topic === 'speed') {
			const AB = ['illusion', 'quickdraw', 'stall', 'myceliummight', 'prankster', 'galewings', 'triage', 'unburden', 'quickfeet', 'slowstart', 'chlorophyll', 'swiftswim', 'sandrush', 'slushrush', 'surgesurfer', 'protosynthesis', 'quarkdrive'].filter(a => legal.abilities.includes(a));
			const IT = ['quickclaw', 'choicescarf', 'ironball', 'laggingtail', 'fullincense', 'custapberry', 'machobrace'].filter(a => legal.items.includes(a));
			const zor = legal.species.filter(s => legal.forms[s].abilities.includes('illusion') && !legal.forms[s].battleOnly);
			const steps = []; noise(steps, {status: 0.3, boosts: 0.4, pseudo: 0.4, side: 0.4, vol: 0.08}); hpSteps(steps, 0.3);
			const mk = () => {
				const a = chance(0.6) ? pick(AB) : undefined;
				const mv = () => pick(chance(0.5) ? legal.moves.filter(m => D.moves.get(m).priority !== 0 || D.moves.get(m).category === 'Status' || m === 'grassyglide') : legal.moves);
				const m1 = mv();
				const moves = chance(0.35) ? [m1, m1, mv(), m1] : [m1, mv(), mv(), mv()];
				return mon({species: a === 'illusion' && zor.length ? pick(zor) : undefined, ability: a, moves, item: chance(0.45) ? pick(IT) : undefined});
			};
			const ms = [mk(), mk(), mk(), mk(), mk(), mk(), mk(), mk()];
			if (zor.length && chance(0.5)) { const k = pick([0, 1, 4, 5]); ms[k] = mon({species: pick(zor), ability: 'illusion', moves: [pick(dmgMoves), pick(legal.moves)]}); }
			const g = build(ms.slice(0, 4), ms.slice(4), steps);
			if (g) all(g, {guesses: 1, npairs: 2, anyRow: true});
		} else if (topic === 'sweepMoves') {
			const list = legal.moves;
			const mv = list[i % list.length];
			for (let rep = 0; rep < 6; rep++) {
				const lr = legal.learners[mv];
				const steps = []; noise(steps); hpSteps(steps, 0.35);
				const k = rep % 4;
				run4((x, j) => mon(j === k ? {species: rep < 3 && lr && species.includes(lr) ? lr : undefined, moves: [mv], item: D.moves.get(mv).id === 'fling' || chance(0.6) ? pick(plainItems) : undefined} : {moves: [pick(dmgMoves)]}), steps,
					{pairs: [[SLOTS[k], SLOTS[(k + 2) % 4], mv], [SLOTS[k], SLOTS[(k + 3) % 4], mv], [SLOTS[k], SLOTS[k ^ 1], mv]]});
			}
		} else if (topic === 'sweepAbilities') {
			const ab = legal.abilities[i % legal.abilities.length];
			const hs = species.filter(s => legal.forms[s].abilities.includes(ab));
			const megas = legal.species.filter(s => legal.forms[s].mega && legal.forms[s].abilities[0] === ab);
			for (let rep = 0; rep < 10; rep++) {
				const steps = []; noise(steps, {weather: 0.45, terrain: 0.35}); hpSteps(steps, 0.4);
				const k = rep % 4;
				let megaMon = null;
				if (megas.length && rep < 5) { const f = legal.forms[pick(megas)]; const it = D.items.get(f.item); if (it.exists) { const from = typeof it.megaStone === 'object' ? Object.keys(it.megaStone)[0] : it.megaEvolves; megaMon = {species: D.species.get(from).id, item: it.id}; steps.unshift({op: 'mega', slot: SLOTS[k]}); } }
				const contact = chance(0.5) ? pick(dmgMoves.filter(m => D.moves.get(m).flags.contact)) : pick(dmgMoves);
				run4((x, j) => mon(j === k ? megaMon ? {...megaMon, moves: [contact, pick(legal.moves)]} : {species: hs.length && rep % 5 !== 4 ? pick(hs) : undefined, ability: ab, moves: [contact, pick(dmgMoves), pick(legal.moves)]} : {moves: [chance(0.5) ? contact : pick(dmgMoves)]}), steps,
					{pairs: [[SLOTS[k], SLOTS[(k + 2) % 4], null], [SLOTS[(k + 3) % 4], SLOTS[k], null], [SLOTS[(k + 2) % 4], SLOTS[k ^ 1], null]].map(([a, t]) => [a, t, pick(dmgMoves)])});
			}
		} else if (topic === 'sweepItems') {
			const it = legal.items[i % legal.items.length];
			const item = D.items.get(it);
			const users = item.itemUser ? item.itemUser.map(x => D.species.get(x).id).filter(x => species.includes(x)) : [];
			if (item.megaStone) { const from = typeof item.megaStone === 'object' ? Object.keys(item.megaStone)[0] : item.megaEvolves; const id = D.species.get(from).id; if (species.includes(id)) users.push(id); }
			for (let rep = 0; rep < 10; rep++) {
				const steps = []; noise(steps); hpSteps(steps, 0.4);
				const k = rep % 4;
				if (item.megaStone && users.length && chance(0.6)) steps.unshift({op: 'mega', slot: SLOTS[k]});
				const sp = users.length && rep < 8 ? pick(users) : pick(species);
				const types = D.species.get(sp).types;
				const bt = {occaberry: 'Fire', passhoberry: 'Water', wacanberry: 'Electric', rindoberry: 'Grass', yacheberry: 'Ice', chopleberry: 'Fighting', kebiaberry: 'Poison', shucaberry: 'Ground', cobaberry: 'Flying', payapaberry: 'Psychic', tangaberry: 'Bug', chartiberry: 'Rock', kasibberry: 'Ghost', habanberry: 'Dragon', colburberry: 'Dark', babiriberry: 'Steel', roseliberry: 'Fairy', chilanberry: 'Normal'}[it];
				const at = bt ? pick(dmgMoves.filter(m => D.moves.get(m).type === bt)) : pick(dmgMoves);
				run4((x, j) => mon(j === k ? {species: sp, item: it, moves: [pick(dmgMoves), pick(legal.moves)]} : {moves: [chance(0.5) ? at : pick(dmgMoves), 'fling']}), steps,
					{pairs: [[SLOTS[k], SLOTS[(k + 2) % 4], pick(dmgMoves)], [SLOTS[(k + 3) % 4], SLOTS[k], at], [SLOTS[(k + 2) % 4], SLOTS[k], pick(dmgMoves)]]});
			}
		} else if (topic === 'sweepSpecies') {
			const sp = legal.species[i % legal.species.length];
			const f = legal.forms[sp];
			for (let rep = 0; rep < 4; rep++) {
				const steps = []; noise(steps); hpSteps(steps, 0.4);
				const k = rep % 4;
				let o = {species: sp};
				if (f.mega) { const it = D.items.get(f.item); const from = D.species.get(sp).changesFrom || D.species.get(sp).baseSpecies; o = {species: D.species.get(from).id, item: it.id, ability: pick(legal.forms[D.species.get(from).id] ? legal.forms[D.species.get(from).id].abilities : Object.values(D.species.get(from).abilities))}; steps.unshift({op: 'mega', slot: SLOTS[k]}); }
				else if (f.item) o.item = D.items.get(f.item).id;
				const own = Object.keys(D.species.get(sp).abilities).length ? pick(Object.values(D.species.get(sp).abilities)) : undefined;
				if (!f.mega) o.ability = D.abilities.get(own).id;
				run4((x, j) => mon(j === k ? {...o, moves: [pick(dmgMoves), pick(dmgMoves), pick(legal.moves)]} : {moves: [pick(dmgMoves)]}), steps,
					{anyRow: true, pairs: [[SLOTS[k], SLOTS[(k + 2) % 4], pick(dmgMoves)], [SLOTS[(k + 3) % 4], SLOTS[k], pick(dmgMoves)]]});
			}
		}
	}
return counts;
}

module.exports = {run, TOPICS};
