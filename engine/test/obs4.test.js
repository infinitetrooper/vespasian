'use strict';
// Phase 4 observation (track E1): engine/src/obs4/index.js, the player's view for the full encoder. Written before
// the code. Contract (docs/verification/phase-4.md, "Code layout"):
//   const {Observer4, OBS4_VERSION} = require('../src/obs4');
//   const ob = new Observer4(side, {rules: 'open' | 'closed'}); ob.update(viewLines);
//   ob.observe(request, {facts}) -> obs4 (plain JSON):
//     {v, side, turn, preview, rules, own: [6], opp: [6], field, megaUsed: {own, opp}, megaAvailable: {own, opp},
//      revealed: [6 per opponent Pokémon: {species, item, ability, moves: {moveid: bool}}], history, counters, facts}
//   Built only from what the player is shown (its request, its own view lines, the open sheet; the facts are passed
//   in by the worker). Nothing about the opponent's spread (no nature, Stat Points, IVs, exact stats, max HP)
//   [B2, C11]. In closed mode an unrevealed opponent item, ability or move is not in obs4 at all (null / left out).

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');

/** A short random game; returns p1's observations (and requests) at its decisions. */
function play({n = 15, seed = 4801, rules = 'open'} = {}) {
	const {Game} = require('../src/game');
	const {TeamSource} = require('../src/teams');
	const {RandomBot} = require('../src/bots/random');
	const {decide} = require('../src/decide');
	const {Observer4} = require('../src/obs4');
	const src = new TeamSource({seed});
	const g = new Game({gameId: 'obs4', seed, teams: {p1: src.next(), p2: src.next()}});
	const bots = {p1: new RandomBot({seed: 1}), p2: new RandomBot({seed: 2})};
	const ob = new Observer4('p1', {rules});
	let from = 0;
	const out = [];
	let guard = 0;
	while (!g.ended && out.length < n && guard++ < 5000) {
		for (const side of g.waiting()) {
			if (side === 'p1') {
				const lines = g.viewLines('p1', from);
				from += lines.length;
				ob.update(lines);
				const request = g.request('p1');
				out.push({request, obs: ob.observe(request, {facts: null}), log: g.viewLines('p1', 0)});
			}
			decide(g, side, bots[side]);
		}
	}
	return out;
}

test('obs4 contract: version, rules flag, 6 + 6 Pokémon, revealed record, history and counters', () => {
	const {OBS4_VERSION} = require('../src/obs4');
	assert.ok(Number.isInteger(OBS4_VERSION) && OBS4_VERSION >= 1);
	const rows = play();
	assert.ok(rows.length >= 5);
	assert.ok(rows[0].obs.preview, 'the first decision is team preview');
	for (const {obs} of rows) {
		assert.equal(obs.v, OBS4_VERSION);
		assert.equal(obs.side, 'p1');
		assert.equal(obs.rules, 'open');
		assert.equal(obs.own.length, 6);
		assert.equal(obs.opp.length, 6);
		assert.equal(obs.revealed.length, 6);
		for (const k of ['field', 'megaUsed', 'megaAvailable', 'history', 'counters']) assert.ok(obs[k], k);
		for (const s of ['own', 'opp']) assert.equal(typeof obs.megaAvailable[s], 'boolean');
	}
});

test('rules must be open or closed', () => {
	const {Observer4} = require('../src/obs4');
	assert.throws(() => new Observer4('p1', {rules: 'half'}));
	assert.throws(() => new Observer4('p3', {rules: 'open'}));
});

test('nothing about the opponent\'s spread is in the observation [B2, C11]', () => {
	const bad = /"(nature|evs|ivs|stats|maxhp|statPoints)"\s*:/;
	for (const rules of ['open', 'closed']) {
		for (const {obs} of play({rules})) {
			for (const m of obs.opp) assert.doesNotMatch(JSON.stringify(m), bad);
			assert.doesNotMatch(JSON.stringify(obs.revealed), bad);
		}
	}
});

test('open sheets: the opponent\'s items, abilities and moves are all there', () => {
	for (const {obs} of play({rules: 'open'})) {
		for (const m of obs.opp) {
			assert.ok(m.item !== null && m.item !== undefined, `${m.species} item`);
			assert.ok(m.ability, `${m.species} ability`);
			assert.ok(m.moves.length >= 1);
		}
	}
});

test('closed sheets: an unrevealed opponent detail is left out; a used move appears with its reveal', () => {
	const rows = play({rules: 'closed', n: 25});
	const first = rows[0].obs;
	for (let i = 0; i < 6; i++) {
		assert.equal(first.revealed[i].item, false);
		assert.equal(first.revealed[i].ability, false);
		assert.equal(first.opp[i].item, null, 'unrevealed item is not in the closed-sheet observation');
		assert.equal(first.opp[i].ability, null);
		assert.equal(first.opp[i].moves.length, 0);
	}
	// every move the opponent is shown using appears in the record, and only those
	const last = rows[rows.length - 1];
	const used = new Set();
	for (const line of last.log) {
		const m = /^\|move\|p2[ab]: ([^|]+)\|([^|]+)/.exec(line);
		if (m && !/\[from\]/.test(line)) used.add(`${m[1]}|${m[2].toLowerCase().replace(/[^a-z0-9]/g, '')}`);
	}
	for (let i = 0; i < 6; i++) {
		const mon = last.obs.opp[i];
		for (const id of mon.moves.map(x => x.id)) {
			assert.equal(last.obs.revealed[i].moves[id], true, `${mon.species} ${id} shown but not revealed`);
		}
		for (const [id, rev] of Object.entries(last.obs.revealed[i].moves)) {
			if (rev) assert.ok(mon.moves.some(x => x.id === id), `${mon.species} ${id} revealed but not shown`);
		}
	}
	assert.ok(used.size > 0, 'the opponent used some move in the sample');
});

test('facts are passed through as given', () => {
	const {Observer4} = require('../src/obs4');
	const rows = play({n: 2});
	const ob = new Observer4('p1', {rules: 'open'});
	ob.update(rows[0].log);
	const facts = {v: 1, side: 'p1', groups: {}};
	assert.deepEqual(ob.observe(rows[0].request, {facts}).facts, facts);
});

test('the observer reads no battle object and no simulator internals', () => {
	const dir = path.join(__dirname, '../src/obs4');
	for (const f of fs.readdirSync(dir).filter(x => x.endsWith('.js'))) {
		const src = fs.readFileSync(path.join(dir, f), 'utf8');
		assert.doesNotMatch(src, /\.battle\b|sim\/battle|factInput|readState/, `${f} reaches into the battle`);
	}
});

test('own Pokémon left behind at team preview keep the stats and max HP the preview request showed', () => {
	const rows = play({n: 6});
	const first = rows[0].obs;
	const later = rows.find(r => !r.obs.preview);
	assert.ok(later, 'a turn decision');
	const left = later.obs.own.filter(m => !m.brought);
	assert.equal(left.length, 2);
	for (const m of left) {
		const atPreview = first.own.find(x => x.key === m.key);
		assert.ok(m.stats && m.maxhp, `${m.name} keeps its stats`);
		assert.deepEqual(m.stats, atPreview.stats);
		assert.equal(m.maxhp, atPreview.maxhp);
	}
});

test('a cosmetic form is given as its base species (the dictionary has no entry for the form itself)', () => {
	const {Observer4} = require('../src/obs4');
	const {Teams} = require('pokemon-showdown');
	const ob = new Observer4('p1', {rules: 'open'});
	const team = Teams.pack(Teams.import('Furfrou-Dandy @ Leftovers\nAbility: Fur Coat\nLevel: 50\n- Protect\n'));
	ob.update(['|player|p1|P1||', '|player|p2|P2||', `|showteam|p2|${team}`, '|poke|p2|Furfrou-Dandy, L50, M|']);
	const obs = ob.observe({teamPreview: true, side: {pokemon: []}}, {facts: null});
	assert.equal(obs.opp[0].species, 'furfrou');
	assert.equal(obs.opp[0].name, 'Furfrou-Dandy');
});

test('Illusion beside its disguise: the opponent slot keeps its disguised Pokémon (the sheet\'s Illusion user), the newcomer is the real one', () => {
	// Found by the 4.16 bench (merge step): Zoroark-Hisui disguised as a teammate, then that teammate switches in beside
	// it. The view shows the same name in both slots; the one already there is the Illusion user (Illusion copies a
	// Pokémon in the back, so the newcomer is the real one). The facts name both slots, so both must be on the board.
	const {Teams} = require('pokemon-showdown');
	const {Game} = require('../src/game');
	const {Observer4} = require('../src/obs4');
	const sc = JSON.parse(fs.readFileSync(path.join(__dirname, '../../tests/phase4/positions/history/illusion-opp-revealed.json'), 'utf8'));
	// p2 brings Zoroark-Hisui (disguised as Sinistcha, its 4th) and Garchomp; Garchomp switches out to Sinistcha
	const g = new Game({gameId: 'illusion-beside', seed: sc.seed, teams: {p1: Teams.import(sc.teams.p2), p2: Teams.import(sc.teams.p1)}});
	for (const [side, choice] of [['p1', 'team 1234'], ['p2', 'team 1234'], ['p1', 'move protect, move protect'],
		['p2', 'move protect, switch 4']]) {
		const r = g.choose(side, choice);
		assert.ok(r.ok, `${side} ${choice}: ${r.message || r.kind}`);
	}
	const lines = g.viewLines('p1', 0);
	assert.ok(lines.some(l => l.startsWith('|switch|p2a: Sinistcha')), 'Zoroark-Hisui leads disguised as Sinistcha');
	assert.ok(lines.some(l => l.startsWith('|switch|p2b: Sinistcha')), 'the real Sinistcha comes in beside it');
	const ob = new Observer4('p1', {rules: 'open'});
	ob.update(lines);
	const o = ob.observe(g.requestAndLegal('p1').request, {facts: null});
	const at = pos => o.opp.filter(m => m.position === pos).map(m => m.name);
	assert.deepEqual(at(0), ['Zoroark-Hisui']);
	assert.deepEqual(at(1), ['Sinistcha']);
	const closed = new Observer4('p1', {rules: 'closed'});
	closed.update(lines);
	const c = closed.observe(g.requestAndLegal('p1').request, {facts: null});
	assert.deepEqual(c.opp.filter(m => m.position === 0).map(m => m.name), ['Zoroark-Hisui']);
	assert.equal(c.opp.find(m => m.name === 'Zoroark-Hisui').ability, null, 'closed: the ability stays unrevealed');
});

// Illusion disguise that leaves or faints beside the Pokémon it copied (decisions.md, "Observer4: ... faints unrevealed").
// Real battles: p2 leads Zoroark-Hisui, disguised as the last Pokémon it brings, and both players observe at every decision.
function illusionObs({choices, order = '1234', edits = [], rules = 'open'}) {
	const {Teams} = require('pokemon-showdown');
	const {Game} = require('../src/game');
	const {Observer4} = require('../src/obs4');
	const sc = JSON.parse(fs.readFileSync(path.join(__dirname, '../../tests/phase4/positions/history/illusion-opp-revealed.json'), 'utf8'));
	let team = sc.teams.p1;
	for (const [from, to] of [['- Hyper Voice', '- Memento'], ...edits]) {
		assert.ok(team.includes(from), from);
		team = team.replace(from, to);
	}
	const g = new Game({gameId: 'illusion-obs', seed: sc.seed, teams: {p1: Teams.import(sc.teams.p2), p2: Teams.import(team)}});
	const ob = {p1: new Observer4('p1', {rules}), p2: new Observer4('p2', {rules})};
	const read = {p1: 0, p2: 0};
	const obs = {};
	const look = side => {
		const lines = g.viewLines(side, read[side]);
		read[side] += lines.length;
		ob[side].update(lines);
		obs[side] = ob[side].observe(g.requestAndLegal(side).request, {facts: null});
	};
	for (const [side, choice] of [['p1', 'team 1234'], ['p2', `team ${order}`], ...choices]) {
		for (const s of g.waiting()) look(s);
		const r = g.choose(side, choice);
		assert.ok(r.ok, `${side} ${choice}: ${r.message || r.kind}`);
	}
	for (const s of ['p1', 'p2']) look(s);
	return {obs, lines: g.viewLines('p1', 0)};
}
const oppList = o => o.opp.map(m => [m.name, m.position, m.fainted, m.hpFrac, m.seen]);
/** Every Pokémon of a list is on the field in the list exactly when it is in the history. */
function agrees(o, rel) {
	for (const m of o[rel]) {
		const h = o.history.mons[`${rel}:${m.key}`];
		assert.equal(!!h && h.active, m.position !== null && !m.fainted, `${rel}:${m.key}`);
	}
}

test('Illusion: Zoroark-Hisui uses Memento disguised beside the real Sinistcha: the whole observation, from both sides', () => {
	for (const rules of ['open', 'closed']) {
		const {obs, lines} = illusionObs({rules, choices: [['p1', 'move protect, move protect'], ['p2', 'move protect, switch 4'],
			['p1', 'move tailwind, move trickroom'], ['p2', 'move memento 2, move nightshade 1'], ['p2', 'switch 3']]});
		assert.ok(lines.includes('|faint|p2a: Sinistcha') && !lines.some(l => l.startsWith('|replace|')));
		// p1: as shown. One Sinistcha fainted, the one standing is the live one; nothing tells Zoroark-Hisui was there
		const a = obs.p1;
		assert.deepEqual(oppList(a), [['Zoroark-Hisui', null, false, 1, 'unseen'], ['Garchomp', null, false, 1, 'field'],
			['Incineroar', 0, false, 1, 'field'], ['Sinistcha', 1, false, 1, 'field'], ['Farigiraf', null, false, 1, 'unseen'],
			['Pelipper', null, false, 1, 'unseen']], rules);
		agrees(a, 'opp');
		agrees(a, 'own');
		assert.equal(a.history.mons['opp:sinistcha'].lastMove, 'nightshade');
		assert.deepEqual(a.counters.mons, a.history.mons);
		assert.deepEqual(['a', 'b'].map(x => [a.history.last[0].actions.opp[x].actor, a.history.last[0].actions.opp[x].move]),
			[['opp:sinistcha', 'memento'], ['opp:sinistcha', 'nightshade']]);
		assert.ok(!JSON.stringify(a.history.last).includes('zoroark'));
		// p2: its own request tells the truth
		const b = obs.p2;
		const own = Object.fromEntries(b.own.map(m => [m.name, [m.position, m.fainted, m.hpFrac]]));
		assert.equal(own['Zoroark-Hisui'][1], true);
		assert.deepEqual(own.Sinistcha, [1, false, 1]);
		assert.deepEqual(own.Incineroar, [0, false, 1]);
		agrees(b, 'own');
		agrees(b, 'opp');
		assert.equal(b.history.mons['own:sinistcha'].lastMove, 'nightshade');
		assert.deepEqual(['a', 'b'].map(x => [b.history.last[0].actions.own[x].actor, b.history.last[0].actions.own[x].move]),
			[['own:zoroark', 'memento'], ['own:sinistcha', 'nightshade']]);
	}
});

test('Illusion: Ally Switch, then the disguise switches out unrevealed: the real one keeps its name (observation and history)', () => {
	const {obs, lines} = illusionObs({order: '1235', edits: [['- Reflect', '- Ally Switch']], choices: [
		['p1', 'move protect, move protect'], ['p2', 'move protect, switch 4'],
		['p1', 'move tailwind, move trickroom'], ['p2', 'move protect, move allyswitch'],
		['p1', 'move protect, move protect'], ['p2', 'move nightshade 1, switch 3']]});
	assert.ok(lines.some(l => l.startsWith('|swap|p2b: Farigiraf|0')), 'the two trade places');
	assert.ok(!lines.some(l => l.startsWith('|replace|')));
	const a = obs.p1;
	assert.deepEqual(oppList(a).filter(m => m[1] !== null).map(m => m.slice(0, 2)), [['Incineroar', 1], ['Farigiraf', 0]]);
	agrees(a, 'opp');
	assert.equal(a.history.mons['opp:farigiraf'].lastMove, 'nightshade');
	agrees(obs.p2, 'own');
});

// The roles the other way round: the newcomer faints, the first one stands, and a later |replace| shows it was the disguise.
test('Illusion: the newcomer of two same-named Pokémon faints: the other is live with its own state until |replace| corrects it', () => {
	const {Observer4} = require('../src/obs4');
	const ob = new Observer4('p1', {rules: 'open'});
	ob.update(['|showteam|p2|Torkoal||heatrock|drought|protect||||||50|]Zoroark-Hisui||choicescarf|illusion|shadowball||||||50|]' +
		'Pyroar||leftovers|unnerve|protect||||||50|', '|switch|p1a: Mamoswine|Mamoswine, L50, F|217/217',
	'|switch|p1b: Baxcalibur|Baxcalibur, L50, F|192/192', '|switch|p2a: Torkoal|Torkoal, L50, M|100/100',
	'|switch|p2b: Pyroar|Pyroar, L50, F|100/100', '|turn|1', '|', '|switch|p2b: Torkoal|Torkoal, L50, M|80/100',
	'|-damage|p2a: Torkoal|90/100|[from] Sandstorm', '|-boost|p2a: Torkoal|spa|2', '|-unboost|p2b: Torkoal|atk|1',
	'|-enditem|p2b: Torkoal|Heat Rock|[from] move: Knock Off', '|-damage|p2b: Torkoal|0 fnt|[from] psn', '|faint|p2b: Torkoal', '|', '|upkeep',
	'|switch|p2b: Pyroar|Pyroar, L50, F|100/100', '|turn|2']);
	const look = () => ob.observe({side: {pokemon: []}}, {facts: null});
	let o = look();
	let k = o.opp[0];
	assert.deepEqual([k.position, k.fainted, k.hpFrac, k.boosts.spa, k.boosts.atk, k.item], [0, false, 0.9, 2, 0, 'heatrock']);
	assert.deepEqual([o.opp[1].position, o.opp[1].fainted, o.opp[1].seen], [null, false, 'unseen']);
	agrees(o, 'opp');
	ob.update(['|', '|move|p1a: Mamoswine|Earthquake|p2a: Torkoal', '|-damage|p2a: Torkoal|40/100',
		'|replace|p2a: Zoroark|Zoroark-Hisui, L50, M', '|-end|p2a: Zoroark|Illusion', '|', '|upkeep', '|turn|3']);
	o = look();
	k = o.opp[0];
	assert.deepEqual([k.position, k.fainted, k.hpFrac], [null, true, 0], 'the Torkoal that fainted was the real one');
	assert.deepEqual([o.opp[1].position, o.opp[1].fainted, o.opp[1].seen], [0, false, 'field']);
	agrees(o, 'opp');
});

test('Illusion: the disguise faints, then the Pokémon it copied comes into the other slot and stays on the board', () => {
	const {Observer4} = require('../src/obs4');
	const ob = new Observer4('p1', {rules: 'open'});
	ob.update(['|showteam|p2|Torkoal||heatrock|drought|protect||||||50|]Zoroark-Hisui||choicescarf|illusion|memento||||||50|]' +
		'Pyroar||leftovers|unnerve|protect||||||50|', '|switch|p2a: Torkoal|Torkoal, L50, M|100/100',
	'|switch|p2b: Pyroar|Pyroar, L50, F|100/100', '|turn|1', '|', '|faint|p2a: Torkoal', '|switch|p2b: Torkoal|Torkoal, L50, M|100/100',
	'|', '|upkeep', '|switch|p2a: Pyroar|Pyroar, L50, F|100/100', '|turn|2']);
	const o = ob.observe({side: {pokemon: []}}, {facts: null});
	assert.deepEqual(oppList(o).map(m => m.slice(0, 3)), [['Torkoal', 1, false], ['Zoroark-Hisui', null, true], ['Pyroar', 0, false]],
		'it came in alive, so the one that fainted was the Illusion user');
	agrees(o, 'opp');
});

test('Illusion: the newcomer of two same-named Pokémon leaves again, then its replacement or the one that stayed faints', () => {
	const {Observer4} = require('../src/obs4');
	const start = ['|showteam|p2|Torkoal||heatrock|drought|protect||||||50|]Zoroark-Hisui||choicescarf|illusion|memento||||||50|]' +
		'Pyroar||leftovers|unnerve|protect||||||50|', '|switch|p2a: Torkoal|Torkoal, L50, M|100/100',
	'|switch|p2b: Pyroar|Pyroar, L50, F|100/100', '|turn|1', '|', '|switch|p2b: Torkoal|Torkoal, L50, M|100/100', '|', '|upkeep',
	'|turn|2', '|', '|switch|p2b: Pyroar|Pyroar, L50, F|100/100'];
	const fainted = line => {
		const ob = new Observer4('p1', {rules: 'open'});
		ob.update([...start, line]);
		return ob.observe({side: {pokemon: []}}, {facts: null}).opp.filter(m => m.fainted).map(m => m.name);
	};
	assert.deepEqual(fainted('|faint|p2b: Pyroar'), ['Pyroar']);
	assert.deepEqual(fainted('|faint|p2a: Torkoal'), ['Torkoal'], 'as shown');
});

test('Revealed: whose item or ability a [from] line with [of] shows', () => {
	const {Observer4} = require('../src/obs4');
	const sheet = 'Torkoal||heatrock|drought|protect||||||50|]Vaporeon||leftovers|waterabsorb|protect||||||50|';
	const start = [`|showteam|p2|${sheet}`, '|showteam|p1|Mamoswine||shellbell|thickfat|earthquake||||||50|]Sneasler||lifeorb|poisontouch|protect||||||50|',
		'|switch|p1a: Mamoswine|Mamoswine, L50, M|100/200', '|switch|p1b: Sneasler|Sneasler, L50, M|150/150',
		'|switch|p2a: Torkoal|Torkoal, L50, M|100/100', '|switch|p2b: Vaporeon|Vaporeon, L50, M|50/100', '|turn|1'];
	const shown = line => {
		const ob = new Observer4('p1', {rules: 'closed'});
		ob.update([...start, line]);
		return ['p1', 'p2'].flatMap(s => ob.rev.forSheet(s).flatMap((e, k) => ['item', 'ability'].filter(f => e[f]).map(f => `${s}:${k} ${f}`)));
	};
	// the healed one holds it; [of] is the Pokémon it hit
	assert.deepEqual(shown('|-heal|p1a: Mamoswine|120/200|[from] item: Shell Bell|[of] p2a: Torkoal'), ['p1:0 item']);
	assert.deepEqual(shown('|-heal|p2b: Vaporeon|75/100|[from] ability: Water Absorb|[of] p1a: Mamoswine'), ['p2:1 ability']);
	// [of] is the holder
	assert.deepEqual(shown('|-damage|p1a: Mamoswine|80/200|[from] item: Rocky Helmet|[of] p2a: Torkoal').filter(x => x.startsWith('p1')), []);
	assert.deepEqual(shown('|-status|p2a: Torkoal|psn|[from] ability: Poison Touch|[of] p1b: Sneasler'), ['p1:1 ability']);
	assert.deepEqual(shown('|-heal|p1a: Mamoswine|120/200|[from] ability: Hospitality|[of] p1b: Sneasler'), ['p1:1 ability']);
	// stolen: [of] is the victim, the thief is the subject
	assert.deepEqual(shown('|-item|p1b: Sneasler|Heat Rock|[from] ability: Pickpocket|[of] p2a: Torkoal'), ['p1:1 item', 'p1:1 ability']);
});

test('closed sheets: an item seen on a disguised Pokémon is shown as seen until |replace| moves it to the Illusion user', () => {
	const {Observer4} = require('../src/obs4');
	const ob = new Observer4('p1', {rules: 'closed'});
	ob.update(['|showteam|p2|Torkoal||heatrock|drought|protect||||||50|]Zoroark-Hisui||lifeorb|illusion|shadowball||||||50|',
		'|switch|p2a: Torkoal|Torkoal, L50, M|100/100', '|turn|1', '|', '|move|p2a: Torkoal|Shadow Ball|p1a: X',
		'|-damage|p2a: Torkoal|91/100|[from] item: Life Orb']);
	const items = () => ob.observe({side: {pokemon: []}}, {facts: null}).opp.map(m => m.item);
	assert.deepEqual(items(), ['lifeorb', null]);
	ob.update(['|move|p1a: X|Surf|p2a: Torkoal', '|-damage|p2a: Torkoal|40/100', '|replace|p2a: Zoroark|Zoroark-Hisui, L50, M']);
	assert.deepEqual(items(), [null, 'lifeorb']);
});
