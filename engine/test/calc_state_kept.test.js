'use strict';
// What the state reader (engine/src/calc/state.js) keeps for a battle, written before the code: the ids and the Mega
// form a sheet entry's own species, item, ability and moves give, and the genders shown at team preview once the preview
// is over. A reader that lived through the whole game must read what a reader loaded that moment reads, at every action,
// for both players. Keeping the genders is right only while the pinned Showdown never edits a log line from before
// '|start'; keeping the sheet values is cheap only while it never changes those four fields. Both are scanned for in the
// code that runs (dist/), and looked at in every game played here. Fixed seeds.

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const {Teams, Dex} = require('pokemon-showdown');
const {Game} = require('../src/game');
const {Teams3} = require('../src/calc/teams3');
const {TeamGenerator} = require('../src/teamgen');
const {IllusionPairs} = require('../src/harness/illusion_teams');
const {Rng} = require('../src/rng');
const state = require('../src/calc/state');

const STATE = require.resolve('../src/calc/state');
/** The state reader as a new process has it: nothing kept from any earlier read. */
function reloaded() {
	const live = require.cache[STATE];
	delete require.cache[STATE];
	try {
		return require(STATE);
	} finally {
		require.cache[STATE] = live;
	}
}

const FIELDS = ['species', 'item', 'ability', 'moves'];
const sheetText = battle => JSON.stringify(['p1', 'p2'].map(s => battle[s].team.map(set => FIELDS.map(f => set[f]))));

function compare(seed, games, pairOf) {
	const rng = new Rng(seed);
	const count = {actions: 0, previewReads: 0, megas: 0, genders: 0, illusion: 0};
	for (let gi = 0; gi < games; gi++) {
		const pair = pairOf(gi);
		const g = new Game({gameId: `sk${seed}-${gi}`, seed: rng.u32(), teams: {p1: Teams.pack(pair.p1), p2: Teams.pack(pair.p2)}});
		const {battle} = g;
		const sheets = sheetText(battle);
		let before = null; // the log up to the end of team preview
		const check = () => {
			const fresh = reloaded();
			assert.notEqual(fresh.readState, state.readState);
			for (const viewer of ['p1', 'p2']) {
				for (const trueSpreads of [false, true]) {
					const got = state.readState(battle, viewer, {trueSpreads});
					assert.deepEqual(got, fresh.readState(battle, viewer, {trueSpreads}));
					// what a caller does to one answer does not reach the next
					for (const m of [...got.sides.p1.mons, ...got.sides.p2.mons]) m.moves.push('changed');
				}
			}
			assert.equal(sheetText(battle), sheets, 'Showdown changed a sheet entry');
			const end = battle.log.indexOf('|start');
			if (before === null && end >= 0) before = battle.log.slice(0, end + 1);
			if (before !== null) assert.deepEqual(battle.log.slice(0, before.length), before, 'Showdown changed a line of the preview');
		};
		const run = battle.runAction;
		battle.runAction = function (action) {
			const r = run.call(this, action);
			check();
			count.actions++;
			return r;
		};
		check();
		count.previewReads++;
		while (!g.ended) {
			const side = g.waiting()[0];
			const {legal} = g.requestAndLegal(side);
			g.choose(side, legal.actions[rng.int(legal.actions.length)].choice);
		}
		const genders = state.previewGenders(battle);
		count.genders += [...genders.p1, ...genders.p2].filter(Boolean).length;
		count.megas += battle.log.filter(l => l.startsWith('|-mega|')).length;
		count.illusion += battle.log.filter(l => l.startsWith('|replace|')).length;
	}
	return count;
}

test('a reader that lived through the game reads what a new one reads, at every action: generated teams', () => {
	const gen = new TeamGenerator({seed: 4401});
	const count = compare(4401, 20, () => ({p1: gen.next().team, p2: gen.next().team}));
	assert.ok(count.actions > 1000 && count.previewReads === 20 && count.megas > 5 && count.genders > 100, JSON.stringify(count));
});

test('a reader that lived through the game reads what a new one reads, at every action: Illusion users', () => {
	const pairs = new IllusionPairs({seed: 4402, normal: new Teams3({seed: 4403})});
	const count = compare(4402, 10, gi => pairs.pair(gi));
	assert.ok(count.actions > 500 && count.illusion > 0 && count.genders > 50, JSON.stringify(count));
});

test('a sheet entry or a log changed all the same is read as it now is', () => {
	const gen = new TeamGenerator({seed: 4404});
	const g = new Game({gameId: 'sk-changed', seed: 4404, teams: {p1: Teams.pack(gen.next().team), p2: Teams.pack(gen.next().team)}});
	const {battle} = g;
	while (battle.turn === 0) g.choose(g.waiting()[0], g.requestAndLegal(g.waiting()[0]).legal.actions[0].choice);
	const same = () => assert.deepEqual(state.readState(battle, 'p1'), reloaded().readState(battle, 'p1'));
	same();
	const set = battle.p2.team[5];
	for (const [field, value] of [['species', 'Garchomp'], ['item', 'Garchompite'], ['ability', 'Rough Skin'], ['moves', ['Protect', 'Earthquake']],
		['name', 'Renamed'], ['level', 49]]) {
		set[field] = value;
		same();
	}
	set.moves[0] = 'Dragon Claw'; // in place, as Battle.showOpenTeamSheets would
	same();
	assert.equal(state.readState(battle, 'p1').sides.p2.mons[5].moves[0], 'dragonclaw');
	battle.log = battle.log.map(l => (l.startsWith('|poke|') ? l.replace(/, [MF]\|/, '|') : l));
	same();
});

// ---- the pinned source ---------------------------------------------------------------------------------------------

const DIST = path.join(path.dirname(require.resolve('pokemon-showdown/package.json')), 'dist');
const MOD = 'data/mods/champions';
/** The files whose code runs in a battle of the format (the rules and formats: only those it uses, below). */
const FILES = ['battle', 'battle-actions', 'battle-queue', 'pokemon', 'side', 'field', 'state'].map(f => `sim/${f}.js`)
	.concat(['abilities', 'conditions', 'items', 'moves', 'scripts'].flatMap(f => [`data/${f}.js`, `${MOD}/${f}.js`]));

const CHANGERS = 'push|pop|splice|shift|unshift|sort|reverse|fill|copyWithin';
const ASSIGN = String.raw`\s*(?:[-+*/%&|^?]{0,3}=(?![=>])|\+\+|--)`;
// a set by the names Showdown gives one: `set`, `newSet` (which shares its moves list), `x.set`, `team[i]`
const A_SET = String.raw`(?:\b\w*[sS]et|\bteam\[[^\]]*\])`;
const SET_WRITES = [
	new RegExp(String.raw`${A_SET}\.(?:species|item|ability|moves)(?:\[[^\]]*\])?(?:${ASSIGN}|\.(?:${CHANGERS})\()`),
	new RegExp(String.raw`(?:\bset|\.set|\bteam\[[^\]]*\])\[[^\]]*\]${ASSIGN}`),
	new RegExp(String.raw`\bdelete\s+[\w.]*${A_SET}[.[]`),
	new RegExp(String.raw`\bObject\.(?:assign|definePropert\w+)\(\s*[\w.]*${A_SET}\s*,`),
];
const LOG_WRITES = [
	new RegExp(String.raw`\.log(?:\[[^\]]*\])?${ASSIGN}`),
	new RegExp(String.raw`\.log\.(?:${CHANGERS})\(`),
	new RegExp(String.raw`\.log\.length${ASSIGN}`),
	/\blastMoveLine\s*=(?!=)/,
];

function hits(text, patterns) {
	return text.split('\n').map(l => l.trim()).filter(l => !l.startsWith('//') && !l.startsWith('*') && patterns.some(p => p.test(l)));
}

/** The source text of every function of the format's rules that runs in a battle (not the team validator's). */
function ruleCode() {
	const {FORMAT_SPEC} = require('../src/config');
	const format = Dex.formats.get(FORMAT_SPEC, true);
	const rules = [...Dex.formats.getRuleTable(format).keys()].filter(k => !/^[-+*!]/.test(k)).map(k => Dex.formats.get(k));
	assert.ok(rules.some(r => r.id === 'forceopenteamsheets') && rules.some(r => r.id === 'teampreview'));
	const out = [];
	for (const r of [format, ...rules]) {
		for (const [k, f] of Object.entries(r)) {
			if (typeof f === 'function' && !/^on(Validate|ChangeSet)/.test(k)) out.push(`${r.id}.${k}: ${f}`);
		}
	}
	assert.ok(out.length >= 4, out.join('\n'));
	return out.join('\n');
}

test('the scan finds the writes it is there to find', () => {
	for (const l of ['pokemon.set.item = "";', 'set.moves[i] = x;', 'newSet.moves[i] = x;', 'side.team[0].species = x', 'p.set.moves.push(m)', 'set[k] = v',
		'delete pokemon.set.item', 'Object.assign(pokemon.set, x)', 'set.ability ||= x']) assert.equal(hits(l, SET_WRITES).length, 1, l);
	for (const l of ['if (set.item === x)', 'const m = set.moves.map(toID)', 'set.level = 50', 'pokemon.item = set.item', 'x = set.moves[0] === y',
		'const f = set.moves.some((m) => m)']) assert.equal(hits(l, SET_WRITES).length, 0, l);
	for (const l of ['this.log = []', 'this.log[3] += x', 'battle.log.splice(1, 1)', 'this.log.length = 0', 'this.lastMoveLine = 3']) assert.equal(hits(l, LOG_WRITES).length, 1, l);
	for (const l of ['if (this.log.length - x > 3)', 'this.log.slice(3)', 'if (this.log[i] === x)', 'this.inputLog.push(x)']) assert.equal(hits(l, LOG_WRITES).length, 0, l);
});

test('the pinned Showdown changes no sheet entry\'s species, item, ability or moves during a battle', () => {
	const found = FILES.flatMap(f => hits(fs.readFileSync(path.join(DIST, f), 'utf8'), SET_WRITES).map(l => `${f}: ${l}`))
		.concat(hits(ruleCode(), SET_WRITES));
	// Battle.showOpenTeamSheets renames Iron Head in the list it shares with the battle's own set, for a Zacian or a
	// Zamazenta holding its Rusted item. It runs at team preview, before the first read, and neither is in the format
	assert.deepEqual(found, ['sim/battle.js: newSet.species = import_dex.Dex.species.get(set.species + "crowned").name;',
		'sim/battle.js: newSet.moves[ironHeadIndex] = crowned[newSet.species];']);
	const rules = Dex.formats.getRuleTable(Dex.formats.get(require('../src/config').FORMAT_SPEC, true));
	for (const s of ['Zacian', 'Zamazenta']) assert.ok(rules.isBannedSpecies(Dex.mod('champions').species.get(s)), s);
});

test("the pinned Showdown edits no line of its log but the last '|move|' line", () => {
	const found = FILES.flatMap(f => hits(fs.readFileSync(path.join(DIST, f), 'utf8'), LOG_WRITES).map(l => `${f}: ${l}`))
		.concat(hits(ruleCode(), LOG_WRITES));
	const count = {};
	for (const l of found) count[l] = (count[l] || 0) + 1;
	assert.deepEqual(count, {
		'sim/battle.js: this.log = [];': 2, // the constructor and destroy: a new list, so the reader reads it anew
		// addSplit, add, addMove: lines at the end
		'sim/battle.js: this.log.push(`|split|${side}`);': 1,
		'sim/battle.js: this.log.push("");': 1,
		'sim/battle.js: this.log.push(`|${parts.join("|")}`);': 1,
		'sim/battle.js: this.log.push(`|${args.join("|")}`);': 1,
		// attrLastMove, retargetLastMove: the line addMove wrote last, none (-1) before the first move
		'sim/battle.js: this.lastMoveLine = -1;': 2,
		'sim/battle.js: this.lastMoveLine = this.log.length;': 1,
		'sim/battle.js: this.log.splice(this.lastMoveLine, 1);': 1,
		'sim/battle.js: this.log[this.lastMoveLine] = parts.join("|");': 2,
		'sim/battle.js: this.log[this.lastMoveLine] += `|${args.join("|")}`;': 1,
		// a snapshot's own list, and the list a copy of the battle is given
		'sim/state.js: state.log = battle.log;': 1,
		'sim/state.js: state.log = this.normalizeLog(state.log);': 1,
		'sim/state.js: battle.log = state.log;': 1,
	});
});
