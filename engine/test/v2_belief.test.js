'use strict';
// V2, package W6: guesses of what closed team sheets hide (docs/v2-plan.md 2.5; engine/src/belief/).

const test = require('node:test');
const assert = require('node:assert/strict');
const crypto = require('node:crypto');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const zlib = require('node:zlib');
require('./helpers/tmp'); // os.tmpdir() is in the repo's tmp/
const {Dex} = require('pokemon-showdown');
const B = require('../src/belief');
const {ANNOUNCED} = require('../src/belief/announced');
const {ProtocolState} = require('../src/bot/protocol_state');
const {Game} = require('../src/game');
const {FILES} = require('../src/harness/closed_play');

const id = s => String(s || '').toLowerCase().replace(/[^a-z0-9]+/g, '');
const near = (a, b, what) => assert.ok(Math.abs(a - b) < 1e-9, `${what || ''} ${a} is not ${b}`);
const hidden = {item: null, ability: null, moves: []};

// Two abilities: Intimidate (announces itself) and Rock Head. Weights: 0.4 + 0.3 + 0.1 listed, 0.2 not. As in a real file, the p
// of an option is its share of the listed sets and of the ones that are not listed: in those, 0.5 hold a Life Orb, 0.75 have
// Intimidate, 0.9 have Flare Blitz... (OUT)
const OUT = {
	arcaninehisui: {items: {lifeorb: 0.5, focussash: 0.3, leftovers: 0.2}, abilities: {intimidate: 0.75, rockhead: 0.25},
		moves: {flareblitz: 0.9, protect: 0.8, rockslide: 0.7, extremespeed: 0.5, headsmash: 0.4, willowisp: 0.2}},
	snorlax: {items: {lifeorb: 0.6, focussash: 0.2}, abilities: {thickfat: 0.9}, moves: {bodyslam: 0.9}},
};
const ODDS = {format: B.FORMAT, aliases: {arcaninehisuistar: 'arcaninehisui'}, species: {
	arcaninehisui: {
		sets: [
			{item: 'lifeorb', ability: 'intimidate', moves: ['extremespeed', 'flareblitz', 'protect', 'rockslide'], w: 0.4},
			{item: 'focussash', ability: 'rockhead', moves: ['flareblitz', 'headsmash', 'protect', 'rockslide'], w: 0.3},
			{item: 'lifeorb', ability: 'rockhead', moves: ['flareblitz', 'headsmash', 'protect', 'willowisp'], w: 0.1}],
		outside: 0.2},
	snorlax: {
		sets: [{item: 'lifeorb', ability: 'thickfat', moves: ['bodyslam'], w: 0.6}, {item: 'focussash', ability: 'thickfat', moves: ['bodyslam'], w: 0.2}],
		outside: 0.2},
}};
for (const [name, s] of Object.entries(ODDS.species)) {
	const has = {items: (x, k) => x.item === k, abilities: (x, k) => x.ability === k, moves: (x, k) => x.moves.includes(k)};
	for (const kind of Object.keys(has)) {
		s[kind] = Object.entries(OUT[name][kind]).map(([k, p]) => [k, s.sets.reduce((a, x) => a + (has[kind](x, k) ? x.w : 0), 0) + s.outside * p])
			.sort((a, b) => b[1] - a[1]);
	}
}
const believe = (shown, more, species = 'arcaninehisui') => B.believe(ODDS, species, {...hidden, ...shown}, more);
const ps = b => Object.fromEntries(b.moves.map(m => [m.id, m.p]));

// ------------------------------------------------------------------------------------------------ the rules of believe

test('rule 1: the heaviest listed set that agrees; the chance of a guess counts every agreeing set and the sets not listed', () => {
	const b = believe({});
	assert.equal(b.set, 0);
	assert.equal(b.item, 'lifeorb');
	near(b.itemP, 0.4 + 0.1 + 0.2 * 0.5);
	assert.equal(b.ability, 'intimidate');
	near(b.abilityP, 0.4 + 0.2 * 0.75);
	assert.deepEqual(b.moves.map(m => m.id), ['flareblitz', 'protect', 'rockslide', 'extremespeed'], 'surest first');
	near(ps(b).extremespeed, 0.4 + 0.2 * 0.5);

	const c = believe({moves: ['headsmash']});
	assert.equal(c.set, 1);
	const other = 0.2 * 0.4, all = 0.3 + 0.1 + other; // a set that is not listed has Head Smash in 0.4 of the cases
	assert.deepEqual([c.item, c.ability, c.moves[0]], ['focussash', 'rockhead', {id: 'headsmash', p: 1}]);
	near(c.itemP, (0.3 + other * 0.3) / all);
	near(c.abilityP, (0.3 + 0.1 + other * 0.25) / all);
	near(ps(c).rockslide, (0.3 + other * 0.7) / all);
});

test('rule 2: with no listed set left, the shown details and then the likeliest options of the lists, with their chance in such a set', () => {
	const b = believe({ability: 'intimidate', moves: ['headsmash', 'willowisp']});
	assert.equal(b.set, -1);
	assert.deepEqual([b.item, b.ability, b.abilityP], ['lifeorb', 'intimidate', 1]);
	near(b.itemP, 0.5);
	assert.deepEqual(b.moves.map(m => m.id), ['headsmash', 'willowisp', 'flareblitz', 'protect']);
	[1, 1, 0.9, 0.8].forEach((p, i) => near(b.moves[i].p, p));
});

test('rule 3: an item shown on a teammate is not believed, and two teammates never share a believed item', () => {
	const b = believe({}, {teamShown: ['lifeorb']});
	assert.equal(b.item, 'focussash');
	near(b.itemP, (0.3 + 0.2 * 0.5 * 0.3 / 0.5) / (0.3 + 0.2 * 0.5), 'the sets with a Life Orb are out');
	const both = B.believeTeam(ODDS, [{species: 'snorlax', ...hidden}, {species: 'arcaninehisui', ...hidden}]);
	assert.deepEqual(both.map(x => x.item), ['lifeorb', 'focussash'], 'the later one takes its next option');
	const shown = B.believeTeam(ODDS, [{species: 'snorlax', ...hidden}, {species: 'arcaninehisui', ...hidden, item: 'lifeorb'}]);
	assert.deepEqual(shown.map(x => x.item), ['focussash', 'lifeorb']);
	const bare = believe({}, {teamShown: ['lifeorb', 'focussash', 'leftovers']});
	assert.deepEqual([bare.item, bare.itemP], ['', 0], 'nothing listed is left');
});

test('rule 4: an ability that would have announced itself is dropped', () => {
	const b = believe({}, {ruledOut: ['intimidate']});
	assert.equal(b.ability, 'rockhead');
	near(b.abilityP, 0.99, 'clamped: only Rock Head is left');
	assert.equal(b.item, 'focussash', 'the Intimidate set is out');
	const odds = {...ODDS, species: {aerodactyl: {...ODDS.species.arcaninehisui, abilities: [['pressure', 0.7], ['rockhead', 0.3]],
		sets: ODDS.species.arcaninehisui.sets.map(s => ({...s, ability: s.ability === 'intimidate' ? 'pressure' : s.ability}))}}};
	const on = more => B.believe(odds, 'aerodactyl', hidden, more).ability;
	assert.equal(on({}), 'pressure');
	assert.equal(on({wasActive: true}), 'rockhead');
	assert.equal(on({wasActive: true, gasSeen: true}), 'pressure', 'Neutralizing Gas may have hidden it');
	assert.equal(on({ruledOut: ['pressure', 'rockhead']}), 'pressure', 'never without an ability');
	assert.equal(believe({ability: 'intimidate'}, {ruledOut: ['intimidate']}).ability, 'intimidate', 'a shown ability stays');
});

test('rule 5: a species without a row has no item, its first legal ability and no moves', () => {
	const b = believe({}, {}, 'garchomp');
	assert.deepEqual(b, {item: '', itemP: 0, ability: 'sandveil', abilityP: 1 / Object.keys(Dex.mod('champions').species.get('Garchomp').abilities).length,
		moves: [], set: -1});
	assert.deepEqual(believe({item: 'leftovers', moves: ['earthquake']}, {}, 'garchomp').moves, [{id: 'earthquake', p: 1}]);
	assert.equal(believe({item: 'leftovers'}, {}, 'garchomp').itemP, 1);
	assert.deepEqual(believe({}, {}, 'arcaninehisuistar'), believe({}), 'a form of `aliases` has the row of its listed form');
});

test('rule 6: guesses stay within 0.01 and 0.99, and nothing but the arguments is read or changed', () => {
	const odds = JSON.parse(JSON.stringify(ODDS));
	odds.species.snorlax = {items: [['lifeorb', 0.9999]], abilities: [['thickfat', 0.9999]], moves: [['bodyslam', 0.9999], ['curse', 0.0001]],
		sets: [{item: 'lifeorb', ability: 'thickfat', moves: ['bodyslam', 'curse'], w: 0.0001}], outside: 0.9999};
	const before = JSON.stringify(odds);
	const shown = {...hidden, moves: ['rest']};
	const b = B.believe(odds, 'snorlax', shown);
	assert.deepEqual([b.itemP, b.abilityP, ps(b).bodyslam, ps(b).curse, ps(b).rest], [0.99, 0.99, 0.99, 0.01, 1]);
	assert.deepEqual(B.believe(odds, 'snorlax', shown), b);
	assert.equal(JSON.stringify(odds), before);
	assert.deepEqual(shown, {...hidden, moves: ['rest']});
});

test('with the real odds: shown details never change, chances are chances, the Item Clause holds (2,000 random teams)', () => {
	const odds = B.loadSetOdds(FILES.sets);
	const {Rng} = require('../src/rng');
	const rng = new Rng(3), universe = require('../src/harness/legal_teams').load();
	const draw = xs => xs[rng.int(xs.length)];
	for (let i = 0; i < 2000; i++) {
		const forms = new Set();
		while (forms.size < 6) forms.add(draw(universe.species));
		const held = new Set();
		const entries = [...forms].map(s => {
			const free = [...universe.items, ...s.stones].filter(x => !held.has(x));
			const item = rng.int(3) ? null : rng.int(4) ? id(draw(free)) : '';
			if (item) held.add(item);
			const moves = new Set();
			for (let n = rng.int(5); n > 0; n--) moves.add(id(draw(s.moves)));
			return {species: s.id, item, ability: rng.int(3) ? null : id(draw(s.abilities)), moves: [...moves], ruledOut: []};
		});
		const team = B.believeTeam(odds, entries);
		assert.deepEqual(B.believeTeam(odds, entries), team);
		const items = team.map(b => b.item).filter(Boolean);
		assert.equal(new Set(items).size, items.length, 'Item Clause');
		team.forEach((b, k) => {
			const e = entries[k];
			if (e.item !== null) assert.deepEqual([b.item, b.itemP], [e.item, 1]);
			if (e.ability !== null) assert.deepEqual([b.ability, b.abilityP], [e.ability, 1]);
			assert.deepEqual(b.moves.filter(m => m.p === 1).map(m => m.id).slice(0, e.moves.length).sort(), e.moves.slice().sort());
			assert.equal(new Set(b.moves.map(m => m.id)).size, b.moves.length);
			assert.ok(b.moves.length <= 4 && b.moves.every(m => m.p >= 0.01 && m.p <= 1));
			if (e.item === null) assert.ok(b.item ? b.itemP <= 0.99 && b.itemP >= 0.01 : b.itemP === 0, `${e.species} ${b.itemP}`);
			const legal = universe.species.find(s => s.id === e.species);
			assert.ok(legal.abilities.map(id).includes(b.ability));
			if (e.ability === null) assert.equal(b.abilityP === 1, legal.abilities.length === 1);
		});
	}
});

test('loadSetOdds refuses a file that is not the one its .sha256 names, and another format', () => {
	const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'odds-'));
	const put = (name, data, sha) => {
		const file = path.join(dir, name), raw = zlib.gzipSync(JSON.stringify(data));
		fs.writeFileSync(file, raw);
		fs.writeFileSync(`${file}.sha256`, `${sha || crypto.createHash('sha256').update(raw).digest('hex')}  ${name}\n`);
		return file;
	};
	const good = put('a.json.gz', ODDS);
	assert.equal(B.loadSetOdds(good).species.snorlax.outside, 0.2);
	assert.equal(B.loadSetOdds(good), B.loadSetOdds(good), 'cached');
	assert.throws(() => B.loadSetOdds(put('b.json.gz', ODDS, '0'.repeat(64))), /sha256/);
	assert.throws(() => B.loadSetOdds(put('c.json.gz', {...ODDS, format: 'vespasian-set-odds/1'})), /set-odds\/1/);
	fs.rmSync(dir, {recursive: true});
});

test('believeInput fills in what is hidden and nothing else', () => {
	const mon = {sheetSpecies: 'arcaninehisui', sheetItem: null, item: null, sheetAbility: null, ability: null, baseAbility: null, moves: ['headsmash'],
		canMega: '', transformed: false, volatiles: [], hidden: {lostItem: false, metronome: null}};
	const input = {sides: {p1: {mons: [{own: 1}]}, p2: {megaUsed: false, mons: [mon, {...mon, item: '', sheetItem: 'leftovers', ability: 'intimidate'}]}}};
	const before = JSON.stringify(input);
	const b = believe({moves: ['headsmash']});
	const out = B.believeInput(input, 'p1', [b, b]);
	assert.equal(JSON.stringify(input), before);
	assert.equal(out.sides.p1, input.sides.p1);
	const [x, y] = out.sides.p2.mons;
	assert.deepEqual([x.sheetItem, x.item, x.sheetAbility, x.ability, x.baseAbility], ['focussash', 'focussash', 'rockhead', 'rockhead', 'rockhead']);
	assert.deepEqual(x.moves, ['headsmash', 'flareblitz', 'protect', 'rockslide']);
	assert.deepEqual([y.sheetItem, y.item, y.ability], ['leftovers', '', 'intimidate'], 'known details stay, a lost item too');
	assert.ok(!('hidden' in x));
	const mega = (item, used) => B.believeInput({sides: {p1: {mons: []}, p2: {megaUsed: used, mons: [{...mon, sheetSpecies: 'gengar', moves: []}]}}}, 'p1',
		[{item, ability: 'cursedbody', moves: []}]).sides.p2.mons[0].canMega;
	assert.deepEqual([mega('gengarite', false), mega('gengarite', true), mega('leftovers', false)], ['gengarmega', '', '']);
});

// ------------------------------------------------------------------------------------------------ ANNOUNCED

const mon = (species, ability, item = '') => ({name: species, species, ability, item, moves: ['Protect', 'Rest', 'Sleep Talk', 'Facade'], nature: 'Serious',
	gender: '', level: 50, evs: {hp: 32, atk: 0, def: 0, spa: 0, spd: 0, spe: 0}, ivs: {hp: 31, atk: 31, def: 31, spa: 31, spd: 31, spe: 31}});
const HOLDERS = {cloudnine: 'Altaria', moldbreaker: 'Excadrill', pressure: 'Aerodactyl', supersweetsyrup: 'Hydrapple', unnerve: 'Aerodactyl', intimidate: 'Arcanine',
	download: 'Porygon2', frisk: 'Noivern', drizzle: 'Politoed', drought: 'Torkoal', sandstream: 'Tyranitar', snowwarning: 'Abomasnow',
	electricsurge: 'Pincurchin', grassysurge: 'Rillaboom', psychicsurge: 'Indeedee'};
const NAMED = Object.fromEntries(Object.keys(ANNOUNCED).map(a => [a, Dex.mod('champions').abilities.get(a).name]));

/** p2 brings `lead` and two others; it switches the third in on turn 1. -> p1's view and its reader of the lines */
function entry(p2, {foes = [mon('Snorlax', 'Thick Fat', 'Leftovers'), mon('Milotic', 'Marvel Scale', 'Sitrus Berry')], turns = 1} = {}) {
	const fill = [mon('Snorlax', 'Thick Fat', 'Leftovers'), mon('Milotic', 'Marvel Scale', 'Sitrus Berry'), mon('Slowbro', 'Own Tempo'), mon('Vaporeon', 'Water Absorb')];
	const game = new Game({gameId: 'entry', seed: 7, teams: {p1: [...foes, ...fill.filter(f => !foes.some(x => x.species === f.species))].slice(0, 4), p2}});
	game.choose('p1', 'team 1234');
	game.choose('p2', 'team 1234');
	for (let t = 0; t < turns; t++) {
		game.choose('p1', 'move protect, move protect');
		game.choose('p2', t ? 'move protect, move protect' : 'switch 3, move protect');
	}
	const lines = game.viewLines('p1');
	const state = new ProtocolState('p1', {team: game.packedTeams.p1, rules: 'closed', hidden: true});
	for (const l of lines) if (!l.startsWith('|showteam|')) state.line(l);
	return {lines, state};
}
const P2 = [mon('Clefable', 'Magic Guard'), mon('Blissey', 'Natural Cure'), null, mon('Umbreon', 'Synchronize')];

for (const ability of Object.keys(ANNOUNCED)) {
	test(`${ability} shows itself when its Pokémon comes in, at the start and in the middle of a game`, () => {
		const holder = mon(HOLDERS[ability], NAMED[ability]);
		for (const lead of [true, false]) {
			const {lines, state} = entry(lead ? [holder, ...P2.filter(Boolean)] : P2.map(x => x || holder));
			const from = lines.findIndex(l => l.startsWith('|switch|p2') && l.includes(holder.species));
			assert.ok(from > 0);
			const until = lines.findIndex((l, i) => i > from && /^\|(move|upkeep|turn)\|?/.test(l));
			assert.ok(lines.slice(from, until).some(l => l.includes(NAMED[ability]) && l.includes(holder.species)), lines.slice(from, until).join('\n'));
			assert.equal(state.shown(lead ? 0 : 2).ability, ability);
		}
	});
}

test('a switch-in without the line rules the ability out, with its condition', () => {
	const silent = species => {
		const abilities = Object.values(Dex.mod('champions').species.get(species).abilities);
		return abilities.find(a => !(id(a) in ANNOUNCED));
	};
	for (const [ability, species] of Object.entries(HOLDERS)) {
		const other = silent(species);
		if (!other) continue; // the species has no quiet ability
		for (const lead of [true, false]) {
			const holder = mon(species, other);
			const {state} = entry(lead ? [holder, ...P2.filter(Boolean)] : P2.map(x => x || holder));
			const shown = state.shown(lead ? 0 : 2);
			assert.ok(shown.ruledOut.includes(ability) || shown.ability === id(other), `${species} (${other}) keeps ${ability} open`);
			assert.ok(!shown.ruledOut.includes(id(other)));
		}
	}
	// Frisk shows items: a side without any gives no line
	const quiet = mon('Noivern', 'Infiltrator');
	const bare = [mon('Snorlax', 'Thick Fat'), mon('Milotic', 'Marvel Scale')];
	assert.ok(!entry([quiet, ...P2.filter(Boolean)], {foes: bare}).state.shown(0).ruledOut.includes('frisk'));
	// a weather that is up already is not announced again
	const dry = entry([mon('Politoed', 'Water Absorb'), ...P2.filter(Boolean)], {foes: [mon('Pelipper', 'Drizzle'), mon('Milotic', 'Marvel Scale', 'Sitrus Berry')]});
	assert.ok(!dry.state.shown(0).ruledOut.includes('drizzle'));
});

test('nothing is ruled out while an Illusion user may be the one shown, or after Neutralizing Gas', () => {
	const zoroark = entry([mon('Aerodactyl', 'Rock Head'), mon('Blissey', 'Natural Cure'), mon('Clefable', 'Magic Guard'), mon('Zoroark', 'Illusion')]);
	assert.deepEqual(zoroark.state.shown(0).ruledOut, []);
	assert.equal(zoroark.state.shown(3).ability, 'illusion', 'the only ability of its species');
	const gas = entry([mon('Aerodactyl', 'Pressure'), ...P2.filter(Boolean)], {foes: [mon('Weezing', 'Neutralizing Gas'), mon('Milotic', 'Marvel Scale')]});
	assert.deepEqual([gas.state.shown(0).ability, gas.state.shown(0).ruledOut], [null, []]);
});

// ------------------------------------------------------------------------------------------------ names

test('the 14 cosmetic names that the calculator does not know become their listed form in its input', () => {
	const pinned = require('../../calc/data/dex.json').species, odds = B.loadSetOdds(FILES.sets);
	const D = Dex.mod('champions');
	const names = ['Alcremie-Salted-Cream', ...['Blue', 'Orange', 'White', 'Yellow'].map(c => `Florges-${c}`),
		...['Dandy', 'Debutante', 'Diamond', 'Heart', 'Kabuki', 'La Reine', 'Matron', 'Pharaoh', 'Star'].map(c => `Furfrou-${c}`)];
	assert.equal(names.length, 14);
	for (const name of names) {
		assert.ok(!pinned[id(name)] && odds.aliases[id(name)], name);
		const ability = Object.values(D.species.get(name).abilities)[0];
		const {state} = entry([mon(name, ability), ...P2.filter(Boolean)]);
		const m = state.input().sides.p2.mons[0];
		for (const key of ['sheetSpecies', 'species', 'baseSpecies']) if (key in m) assert.equal(id(m[key]), odds.aliases[id(name)], `${name} ${key}`);
	}
});

test('a guess with nothing shown has the chance that the lists give it', () => {
	const odds = B.loadSetOdds(FILES.sets);
	for (const [name, s] of Object.entries(odds.species)) {
		const b = B.believe(odds, name, hidden), p = (list, k) => Math.max(0.01, Math.min(0.99, list.find(x => x[0] === k)[1]));
		assert.ok(Math.abs(b.itemP - p(s.items, b.item)) < 1e-3, `${name}: ${b.item} ${b.itemP}`);
		for (const m of b.moves) if (s.moves.length > 4) assert.ok(Math.abs(m.p - p(s.moves, m.id)) < 1e-3, `${name}: ${m.id} ${m.p}`);
	}
});

test('calibration: on teams the odds never saw, a guess given chance p is right about p of the time', () => {
	const rows = require('../src/harness/closed_calibration').run({});
	assert.deepEqual(rows.map(r => [r.split, r.section]), [['train', 'all'], ['heldout', 'all'], ['heldout', 'top']]);
	for (const {split, section, reveals} of rows) {
		assert.equal(reveals.length, 3);
		for (const [n, r] of reveals.entries()) {
			const at = `${split} ${section}, ${n} shown: ${JSON.stringify(r)}`;
			assert.ok(r.bias < 0.02, `too sure: ${at}`);
			// The tiny pack has about 5 train teams for a form, and the odds add 10 made-up ones: of these few teams themselves the
			// guesses must be less sure than they are right. tests/v2/test_calibration.py measures the train teams of a pack
			// that has thousands, with the same limit
			if (split === 'heldout') assert.ok(r.ece < 0.06, at); // (0.14 before W13: the guesses counted the listed sets twice)
		}
	}
});
