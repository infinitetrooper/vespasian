'use strict';
// HP sharing (calc/core/src/hidden.rs, damage.rs DealtPlan), written before the code. For an opponent's Pokémon shown at
// a percentage, the calculator works out the 16 + 16 values once and only runs Showdown's damage step again for every
// other HP the percentage allows. That is right only when nothing before the damage step read the exact HP. This file
// checks every band entry and every narrowing against one full computation per HP (calc.damage with that spread and that
// HP in the input, which shares nothing), and scans the sources so that a read of the exact HP added later in an
// unlisted place fails a test (track.rs HP_READ_SITES).
//   - Found by the prototype: Electro Shot into a Volt Absorb Pawmot. Volt Absorb's onTryHit heals 1/4 of the max HP
//     before the damage, so the damage step sees the healed HP, which only a computation with the exact HP does.

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const {buildSituation, slotMon} = require('../src/calc/gen/situation');
const diff = require('../src/calc/gen/differential');
const odds = require('../src/calc/odds');

const ROOT = path.resolve(__dirname, '..', '..');
const table = odds.loadTable();
const calc = odds.attach(require('../src/calc/binding').load({mode: 'verify'}), table);
const STATS = ['hp', 'atk', 'def', 'spa', 'spd', 'spe'];

/** The input with the hidden Pokémon given a spread ("Nature:hp/atk/def/spa/spd/spe"), its stats and an exact HP. */
function withGuess(input, hidden, text, hp) {
	const m = input.sides[hidden.side].mons[hidden.index];
	const [nature, rest] = text.split(':');
	const sp = rest.split('/').map(Number);
	// a cosmetic forme and a species outside the pinned data have no row, so the species is always known here
	const st = calc.spreadStats(m.speciesId, nature, sp);
	const out = structuredClone(input);
	const evs = Object.fromEntries(STATS.map((s, i) => [s, sp[i]])), ivs = Object.fromEntries(STATS.map(s => [s, 31]));
	Object.assign(out.sides[hidden.side].mons[hidden.index], {spread: {nature, evs, ivs}, hp, maxhp: st[0],
		stats: {atk: st[1], def: st[2], spa: st[3], spd: st[4], spe: st[5]}});
	return out;
}

/** Every band entry of every bucket against its own full computation: {entries, differing: [first ones]}. */
function checkBand(input, request) {
	const bad = [];
	const probe = calc.hiddenPair(input, request, {row: null, range: false});
	if (!probe.hidden || probe.hidden.role !== 'target') return {entries: 0, bad};
	const row = odds.rowOf(input.sides[probe.hidden.side].mons[probe.hidden.index].sheetSpecies, table);
	if (!row) return {entries: 0, bad};
	const pair = calc.hiddenPair(input, request, {row, range: false, band: true});
	if (!Array.isArray(pair.buckets)) return {entries: 0, bad};
	let entries = 0;
	pair.buckets.forEach((b, i) => {
		for (const e of b.band || []) {
			const full = calc.damage(withGuess(input, pair.hidden, table.rows[row][i].rep, e.hp), request);
			entries++;
			const mine = [e.dealt, e.critDealt], want = [full.dealt, full.critDealt];
			if (JSON.stringify(mine) !== JSON.stringify(want) && bad.length < 3) bad.push({bucket: i, hp: e.hp, mine, want, cause: full.notComputed});
		}
	});
	return {entries, bad};
}

const set = (species, moves, o = {}) => ({name: '', species, item: o.item || '', ability: o.ability || 'Run Away', moves,
	nature: 'Serious', gender: '', evs: {hp: 0, atk: 0, def: 0, spa: 0, spd: 0, spe: 0, ...(o.evs || {})},
	ivs: {hp: 31, atk: 31, def: 31, spa: 31, spd: 31, spe: 31}, level: 50});
const FILL = [set('Pikachu', ['Protect']), set('Raichu', ['Protect'])];

/** p1a (a strong attacker) uses `move` on p2a (`species` with `o`), left at `share` of its HP. */
function named({move, species, share = 1, steps = [], user = 'Archaludon', ally = set('Blissey', ['Protect']), ...o}) {
	const {game, battle} = buildSituation({seed: 3, p1: [set(user, [move, 'Protect'], {evs: {atk: 32, spa: 32}, ability: o.userAbility}),
		set('Snorlax', ['Protect']), ...FILL], p2: [set(species, ['Protect'], o), ally, ...FILL], steps});
	const p = slotMon(battle, 'p2a');
	if (share < 1) p.sethp(Math.max(1, Math.floor(p.maxhp * share)));
	return {input: game.factInput('p1'), request: {attacker: 'p1a', target: 'p2a', move: move.toLowerCase().replace(/[^a-z0-9]/g, ''), hit: 1}};
}

const at = (...shares) => shares;
// [what reads or changes the HP, the case, the HP shares, why it has no band (none: it must have one)]
const CASES = [
	['Volt Absorb heals before the damage step (the prototype\'s mistake)', {move: 'Electro Shot', species: 'Pawmot', ability: 'Volt Absorb'}, at(1, 0.9, 0.5, 0.3, 0.1)],
	['Water Absorb', {move: 'Surf', species: 'Politoed', ability: 'Water Absorb'}, at(0.4, 0.1)],
	['Earth Eater', {move: 'Earthquake', species: 'Garchomp', ability: 'Earth Eater'}, at(0.4, 0.1)],
	['Focus Sash', {move: 'Draco Meteor', species: 'Garchomp', item: 'Focus Sash'}, at(1, 0.99, 0.5)],
	['Sturdy', {move: 'Aura Sphere', species: 'Archaludon', ability: 'Sturdy'}, at(1, 0.99, 0.5)],
	['Multiscale', {move: 'Draco Meteor', species: 'Dragonite', ability: 'Multiscale'}, at(1, 0.99, 0.2)],
	['Endure', {move: 'Draco Meteor', species: 'Garchomp', steps: [{op: 'volatile', slot: 'p2a', id: 'endure'}]}, at(1, 0.5, 0.01)],
	['a resist berry', {move: 'Draco Meteor', species: 'Garchomp', item: 'Haban Berry'}, at(1, 0.5, 0.1)],
	['Cheek Pouch after a resist berry', {move: 'Draco Meteor', species: 'Garchomp', item: 'Haban Berry', ability: 'Cheek Pouch'}, at(1, 0.5, 0.1)],
	['Symbiosis hands over a Focus Sash', {move: 'Draco Meteor', species: 'Garchomp', item: 'Haban Berry',
		ally: set('Florges', ['Protect'], {ability: 'Symbiosis', item: 'Focus Sash'})}, at(1, 0.5)],
	['Symbiosis hands over a Focus Band', {move: 'Draco Meteor', species: 'Garchomp', item: 'Haban Berry',
		ally: set('Florges', ['Protect'], {ability: 'Symbiosis', item: 'Focus Band'})}, at(1, 0.5), 'not computed'],
	['Disguise', {move: 'Flash Cannon', species: 'Mimikyu', ability: 'Disguise'}, at(1, 0.5), 'Mimikyu has no usage row'],
	['Crush Grip-style power from the target\'s HP', {move: 'Hard Press', species: 'Garchomp'}, at(1, 0.5, 0.1), 'not computed'],
	['Super Fang', {move: 'Super Fang', species: 'Garchomp'}, at(1, 0.5, 0.1), 'not computed'],
	['a one-hit KO move', {move: 'Guillotine', species: 'Garchomp'}, at(1, 0.5), 'not computed'],
	['a level-damage move', {move: 'Night Shade', species: 'Garchomp'}, at(1, 0.2)],
	['plain', {move: 'Flash Cannon', species: 'Garchomp'}, at(1, 0.5, 0.2, 0.01)],
];

for (const [name, c, shares, noBand = ''] of CASES) {
	test(`band against one full computation per HP: ${name}`, () => {
		let entries = 0;
		for (const share of shares) {
			const {input, request} = named({...c, share});
			const r = checkBand(input, request);
			entries += r.entries;
			assert.deepEqual(r.bad, [], `${name} at ${share}`);
		}
		assert.equal(entries > 0, !noBand, `${name}: ${entries} band entries`);
	});
}

test('band: the Volt Absorb case has band entries whose cap is the healed HP', () => {
	const {input, request} = named({...CASES[0][1], share: 0.1});
	const row = odds.rowOf('Pawmot', table);
	const pair = calc.hiddenPair(input, request, {row, range: false, band: true});
	const e = pair.buckets.flatMap(b => b.band || []);
	assert.ok(e.length > 0, 'the case gives a band');
	assert.ok(e.some(x => Math.max(...x.critDealt, ...x.dealt) > x.hp), 'the heal shows in the values after the damage step');
});

test('band against one full computation per HP: generated situations', () => {
	let entries = 0, situations = 0;
	const bad = [];
	for (let index = 0; index < 260; index++) {
		const sit = diff.makeSituation({seed: 61, index});
		const request = {attacker: sit.attacker, target: sit.target, move: sit.move, hit: sit.hit};
		const r = checkBand(sit.game.factInput(sit.viewer), request);
		entries += r.entries;
		if (r.entries) situations++;
		for (const b of r.bad) if (bad.length < 5) bad.push({index, ...request, ...b});
	}
	assert.deepEqual(bad, []);
	assert.ok(situations >= 30 && entries >= 500, `${situations} situations, ${entries} band entries`);
});

/** The HP Showdown shows for hp of maxhp: [percentage, colour mark code] (hidden.rs `shown`: 0 none, 1 y, 2 r, 3 g). */
function shown(hp, maxhp) {
	if (hp <= 0) return [0, 0];
	const pct = Math.floor(100 * hp / maxhp) || 1;
	return [pct, pct === 20 ? (hp * 5 > maxhp ? 1 : 2) : pct === 50 ? (hp * 2 > maxhp ? 3 : 1) : 0];
}

/** hidden.rs narrow_hit with one full computation per member and HP (nothing shared, nothing reused). */
function narrowInFull(input, request, hidden, row, obs) {
	const out = {kept: [], membersChecked: 0, notComputedMembers: 0};
	const same = (a, b) => a[0] === b[0] && a[1] === b[1];
	const m0 = input.sides[hidden.side].mons[hidden.index];
	const before = obs[0] === 1 ? [obs[1], obs[2]] : [m0.hpPercent, {y: 1, r: 2, g: 3}[m0.hpMark] || 0];
	for (const b of table.rows[row]) {
		let keep = false;
		for (const text of [b.rep, ...b.members.filter(x => x !== b.rep)]) {
			out.membersChecked++;
			const [nature, rest] = text.split(':');
			const maxhp = calc.spreadStats(m0.speciesId, nature, rest.split('/').map(Number))[0];
			let verdict = null;
			for (let hp = 1; hp <= maxhp && !verdict; hp++) {
				if (!same(shown(hp, maxhp), before)) continue;
				const r = calc.damage(withGuess(input, hidden, text, hp), request);
				if (r.notComputed || (r.kind === 'damage' && !r.dealt)) { verdict = 'not computed'; break; }
				const crit = obs[obs.length - 1] === 1;
				const v = (crit ? r.critDealt : r.dealt) || [];
				if (obs[0] === 0 ? v.includes(obs[1]) : v.some(x => x <= hp && same(shown(hp - x, maxhp), [obs[3], obs[4]]))) verdict = 'consistent';
			}
			if (verdict === 'not computed') out.notComputedMembers++;
			if (verdict) { keep = true; break; }
		}
		out.kept.push(keep);
	}
	return out;
}

/** Compares narrow_hit with narrowInFull for observations made from bucket `bucket`'s own values. */
function checkNarrow(input, request, bucket) {
	const probe = calc.hiddenPair(input, request, {row: null, range: false});
	if (!probe.hidden || probe.notComputed) return null;
	const h = probe.hidden;
	const m = input.sides[h.side].mons[h.index];
	const row = odds.rowOf(m.sheetSpecies, table);
	if (!row || !m.hpPercent) return null;
	const at = bucket % table.rows[row].length;
	const b = calc.hiddenPair(input, request, {row, which: [at], range: false, band: true}).buckets[0];
	const crit = bucket % 3 === 0 ? 1 : 0;
	let obs;
	if (h.role === 'attacker') {
		const list = crit ? b.values.critDealt : b.values.dealt;
		if (!list) return null;
		obs = [0, list[bucket % 16], crit];
	} else {
		if (!b.band || !b.band.length) return null;
		const e = b.band[bucket % b.band.length];
		const list = crit ? e.critDealt : e.dealt;
		obs = [1, ...shown(e.hp, b.stats[0]), ...shown(e.hp - list[bucket % 16], b.stats[0]), crit];
	}
	const {packState, packRequest} = require('../src/calc/pack');
	const packed = packState(input);
	const all = table.rows[row].map((x, i) => i);
	const {kept, membersChecked, notComputedMembers} = calc.narrowHitPacked(packed, packRequest(request, packed), row, all, obs);
	return {role: h.role, ruledOut: kept.filter(x => !x).length, obs, mine: {kept, membersChecked, notComputedMembers},
		want: narrowInFull(input, request, h, row, obs)};
}

test('narrowing against one full computation per member and HP: named cases', () => {
	let ruledOut = 0, compared = 0;
	for (const [name, c, shares] of CASES) {
		for (const share of [shares[0], shares[shares.length - 1]]) {
			const {input, request} = named({...c, share});
			const r = checkNarrow(input, request, compared + 1);
			if (!r) continue;
			assert.deepEqual(r.mine, r.want, `${name} at ${share}: ${r.obs}`);
			compared++;
			ruledOut += r.ruledOut;
		}
	}
	// the hidden Pokémon attacks: its power, or its ability, reads its own exact HP or does not
	for (const [user, move, ability] of [['Charizard', 'Heat Wave', 'Blaze'], ['Torkoal', 'Eruption', 'Drought'], ['Garchomp', 'Earthquake', 'Rough Skin'],
		['Annihilape', 'Final Gambit', 'Defiant'], ['Aegislash', 'Shadow Ball', 'Stance Change'], ['Lucario', 'Reversal', 'Justified']]) {
		for (const share of [1, 0.33]) {
			const {game, battle} = buildSituation({seed: 5, p1: [set('Snorlax', ['Protect']), set('Blissey', ['Protect']), ...FILL],
				p2: [set(user, [move], {ability}), set('Blissey', ['Protect']), ...FILL], steps: []});
			const p = slotMon(battle, 'p2a');
			p.sethp(Math.max(1, Math.floor(p.maxhp * share)));
			const request = {attacker: 'p2a', target: 'p1a', move: move.toLowerCase().replace(' ', ''), hit: 1};
			const r = checkNarrow(game.factInput('p1'), request, compared + 1);
			if (!r) continue;
			assert.deepEqual(r.mine, r.want, `${user} ${move} at ${share}: ${r.obs}`);
			compared++;
			ruledOut += r.ruledOut;
		}
	}
	assert.ok(compared >= 25 && ruledOut >= 50, `${compared} compared, ${ruledOut} buckets ruled out`);
});

test('narrowing against one full computation per member and HP: generated situations', () => {
	const seen = {attacker: 0, target: 0};
	let ruledOut = 0;
	for (let index = 0; index < 90; index++) {
		const sit = diff.makeSituation({seed: 67, index});
		const request = {attacker: sit.attacker, target: sit.target, move: sit.move, hit: sit.hit};
		const r = checkNarrow(sit.game.factInput(sit.viewer), request, index);
		if (!r) continue;
		assert.deepEqual(r.mine, r.want, `situation ${index} ${JSON.stringify(request)}: ${r.obs}`);
		seen[r.role]++;
		ruledOut += r.ruledOut;
	}
	assert.ok(seen.attacker >= 5 && seen.target >= 5 && ruledOut >= 20, `${JSON.stringify(seen)}, ${ruledOut} buckets ruled out`);
});

test('source scan: every read of a Pokémon\'s exact HP or max HP is in a listed place (track.rs HP_READ_SITES)', () => {
	const src = path.join(ROOT, 'calc/core/src');
	const track = fs.readFileSync(path.join(src, 'track.rs'), 'utf8');
	const block = /pub const HP_READ_SITES[^=]*=\s*&\[([\s\S]*?)\n\];/.exec(track);
	assert.ok(block, 'HP_READ_SITES in track.rs');
	const sites = [...block[1].matchAll(/\("([^"]+)",\s*"([^"]+)"\)/g)].map(m => `${m[1]} ${m[2]}`);
	const walk = d => fs.readdirSync(d, {withFileTypes: true}).flatMap(e =>
		e.isDirectory() ? walk(path.join(d, e.name)) : e.name.endsWith('.rs') ? [path.join(d, e.name)] : []);
	const outside = [], used = new Set();
	for (const file of walk(src)) {
		const rel = path.relative(src, file).split(path.sep).join('/');
		let fn = null;
		fs.readFileSync(file, 'utf8').split('\n').forEach((line, i) => {
			const m = /^\s*(?:pub(?:\([^)]*\))?\s+)?(?:const\s+)?(?:unsafe\s+)?fn\s+(\w+)/.exec(line);
			if (m) fn = m[1];
			const code = line.replace(/"(?:[^"\\]|\\.)*"/g, '""').replace(/\/\/.*$/, '').replace(/\b(evs|ivs)\.hp\b/g, '');
			// a field read (`.hp` / `.maxhp`, not an assignment to it) or a pattern binding the field
			const read = /\.(hp|maxhp)\b(?!\s*=[^=]|\()/.test(code) || /\b(hp|maxhp)\s*:\s*(Some\s*\(|ref\b)/.test(code) ||
				/\bMon\s*\{[^}]*\b(hp|maxhp)\b/.test(code);
			if (!read) return;
			const site = [`${rel} ${fn}`, `${rel} *`].find(s => sites.includes(s));
			if (site) used.add(site);
			else outside.push(`${rel}:${i + 1} (fn ${fn}): ${code.trim()}`);
		});
	}
	assert.deepEqual(outside, []);
	assert.deepEqual(sites.filter(s => !used.has(s)), [], 'a listed place that reads no HP any more');
});
