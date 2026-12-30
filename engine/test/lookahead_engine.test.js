'use strict';
// Look-ahead LA3 (docs/think-ahead-plan.md 4.3 and LA3 in 7): the engine. The formal counts of the leak checks are run by
// engine/tools/lookahead_leak.js; small ones here. A fake model answers from a seeded hash of each block.

const test = require('node:test');
const assert = require('node:assert/strict');
const {State} = require('pokemon-showdown/dist/sim/state');
const {Game} = require('../src/game');
const {Rng} = require('../src/rng');
const {legalActions} = require('../src/actions');
const {loadCalc, loadEncoder} = require('../src/harness/bot_inputs');
const leak = require('../src/harness/lookahead_leak');
const {truthHidden} = require('../src/harness/lookahead_fidelity');
const expand = require('../src/lookahead/expand');
const {buildWorld} = require('../src/lookahead/build');
const {sampleHidden, hpValues} = require('../src/lookahead/world');
const {publicHealth} = require('../src/lookahead/shadow');
const lookahead = require('../src/lookahead');

const calc = loadCalc(), encoder = loadEncoder();
const {fakeModel, reference, runCfg} = leak;
const open = (evaluate, more = {}) => lookahead.open({calc, encoder, evaluate, ...more});
const plain = r => JSON.stringify({...r, ms: 0});
const json = b => JSON.stringify(State.serializeBattle(b));

/** Root texts of real games (bots that mostly fight), every `every`-th turn decision. */
function positions(n, {seed = 1, every = 3, fromTurn = 1, keep = null} = {}) {
	const out = [];
	let i = 0;
	leak.producers({decisions: n * every * 40, seed, scramble: false, untouched: 0, calc, stop: () => out.length >= n, onText: ({text, game, side}) => {
		if (out.length >= n || game.battle.turn < fromTurn || i++ % every || (keep && !keep(game, side))) return;
		out.push({text, turn: game.battle.turn, side});
	}});
	assert.equal(out.length, n);
	return out;
}
const some = positions(12, {seed: 31});
const cfgOf = (text, over = {}) => ({...runCfg(text, {depth: 1}), ...over});

test('the doors: a text only, a full configuration, nothing that holds a battle', () => {
	const la = open(fakeModel(1).evaluate);
	const cfg = cfgOf(some[0].text);
	assert.throws(() => la.run(JSON.parse(some[0].text), cfg), /text/);
	assert.throws(() => la.run({battle: {}}, cfg), /text/);
	assert.throws(() => open(null), /evaluate/);
	assert.throws(() => lookahead.open({calc, encoder, evaluate() {}, table: {battle: {}}}), /must not hold a battle/);
	assert.throws(() => la.run(some[0].text, {...cfg, sides: []}), /must not hold a battle/);
	for (const bad of [{depth: 0}, {depth: 4}, {cand: [-1]}, {cand: [1, 1]}, {opp_width: 0}, {worlds: 5}, {opp_model: 'x'}, {max_leaves: 0},
		{budget_ms: -1}, {seed: null}, {value: 2}, {value: undefined}]) {
		assert.throws(() => la.run(some[0].text, {...cfg, ...bad}), /look-ahead/, JSON.stringify(bad));
	}
});

test('a candidate that is not in the legal list is an error, not a guess', async () => {
	const la = open(fakeModel(1).evaluate);
	await assert.rejects(la.run(some[0].text, cfgOf(some[0].text, {cand: [9999]})), /legal list/);
});

test('same text, seed and settings: the same bytes, whatever the order and time of the answers, alone or many at once', async () => {
	const jobs = some.map((p, i) => [p.text, cfgOf(p.text, {depth: 1 + i % 3, worlds: 1 + i % 2, max_leaves: 400})]);
	const alone = [];
	for (const j of jobs) alone.push(plain(await open(fakeModel(5).evaluate).run(...j)));
	const la = open(fakeModel(5, {jitter: 7}).evaluate);
	const together = await Promise.all(jobs.map(j => la.run(...j)));
	assert.deepEqual(together.map(plain), alone);
	const other = await la.run(jobs[0][0], {...jobs[0][1], seed: 'another'});
	assert.notEqual(plain(other), alone[0]);
});

test('model rows and round trips: at most the formula, exactly the unfinished cells, depth + 1 trips', async () => {
	for (const [i, p] of some.entries()) {
		for (const depth of [1, 2, 3]) {
			const m = fakeModel(3);
			const cfg = cfgOf(p.text, {depth, opp_width: 3});
			const r = await open(m.evaluate).run(p.text, cfg);
			assert.equal(r.skipped, null);
			const [w] = r.worlds;
			const cells = r.cand.length * w.opp.length;
			assert.equal(r.rows, m.rows.length);
			assert.ok(r.rows <= 1 + cells * (1 + 2 * (depth - 1)), `${i} depth ${depth}: ${r.rows}`);
			if (depth === 1) {
				assert.equal(r.rows, (w.opp.length > 1 ? 1 : 0) + cells - r.finished - r.refused);
				assert.equal(r.steps, cells);
				assert.ok(m.rows.every((x, k) => x.want === (k ? 'value' : 'policy')));
			}
			assert.ok(r.steps <= cells * depth);
			assert.ok(w.table.length === r.cand.length && w.table.every(row => row.length === w.opp.length && row.every(v => v >= 0 && v <= 1)));
			assert.ok(Math.abs(w.sigma.reduce((a, b) => a + b, 0) - 1) < 1e-9 && w.sigma.every((s, k) => !k || s <= w.sigma[k - 1]));
		}
	}
});

test('leaves are asked together: the longest chain of answers is depth + 1', async () => {
	for (const depth of [1, 2, 3]) {
		let trips = 0, waiting = [];
		const m = fakeModel(3);
		const evaluate = rows => new Promise(ok => waiting.push(() => ok(m.evaluate(rows))));
		let done = false;
		const p = open(evaluate).run(some[1].text, cfgOf(some[1].text, {depth})).then(r => { done = true; return r; });
		for (let last = -1; !done;) { // answer only when no more is being asked
			await new Promise(r => setTimeout(r, 60));
			if (waiting.length && waiting.length === last) {
				trips++;
				waiting.splice(0).forEach(f => f());
				last = -1;
			} else last = waiting.length;
		}
		await p;
		assert.equal(trips, depth + 1);
	}
});

test('one seed for all cells: a row does not depend on which other candidates are looked at', async () => {
	const la = open(fakeModel(4).evaluate);
	for (const p of some.slice(0, 5)) {
		const cfg = cfgOf(p.text, {depth: 2});
		const all = await la.run(p.text, cfg);
		const last = cfg.cand.length - 1;
		const one = await la.run(p.text, {...cfg, cand: [cfg.cand[last]]});
		assert.deepEqual(one.worlds[0].table[0], all.worlds[0].table[last]);
		assert.deepEqual([one.worlds[0].opp, one.worlds[0].sigma], [all.worlds[0].opp, all.worlds[0].sigma]);
	}
});

const mon = (species, item, ability, moves, nature = 'Hardy', evs = {}) => ({name: species, species, item, ability, moves, nature, gender: '',
	level: 50, evs: {hp: 0, atk: 0, def: 0, spa: 0, spd: 0, spe: 0, ...evs}, ivs: {hp: 31, atk: 31, def: 31, spa: 31, spd: 31, spe: 31}});

/** p1's two leads both blow themselves up: a scripted turn with forced switches. */
function boomGame() {
	const boom = ['Explosion', 'Protect', 'Stealth Rock', 'Sandstorm'];
	const p1 = [mon('Garchomp', 'Soft Sand', 'Rough Skin', ['Earthquake', 'Protect', 'Dragon Claw', 'Stealth Rock']), mon('Forretress', 'Leftovers', 'Sturdy', boom),
		mon('Golem', 'Hard Stone', 'Sturdy', boom), mon('Incineroar', 'Sitrus Berry', 'Intimidate', ['Fake Out', 'Protect', 'Flare Blitz', 'Darkest Lariat']),
		mon('Milotic', 'Mystic Water', 'Competitive', ['Scald', 'Protect', 'Recover', 'Ice Beam']), mon('Sylveon', 'Pixie Plate', 'Pixilate', ['Hyper Voice', 'Protect', 'Quick Attack', 'Wish'])];
	const p2 = [mon('Gengar', 'Spell Tag', 'Cursed Body', ['Shadow Ball', 'Protect', 'Sludge Bomb', 'Taunt']), mon('Sableye', 'Lum Berry', 'Prankster', ['Fake Out', 'Protect', 'Will-O-Wisp', 'Recover']),
		...p1.slice(3).map(m => ({...m}))];
	return {p1, p2};
}

test('forced switches inside a turn are answered until both owe a move, and then the loop stops at once', () => {
	const g = new Game({gameId: 'boom', seed: 4, teams: boomGame()});
	assert.ok(g.choose('p1', 'team 2314').ok);
	assert.ok(g.choose('p2', 'team 1234').ok);
	const from = json(g.battle);
	for (let k = 0; k < 20; k++) {
		const b = expand.clone(g.battle);
		const out = expand.playTurn(b, {p1: 'move 1, move 2', p2: 'move 2, move 2'}, new Rng(k));
		assert.equal(out, 'move');
		assert.equal(b.turn, 2);
		assert.equal(b.p1.pokemon.filter(p => p.fainted).length, 1);
		assert.ok(b.sides.every(s => s.requestState === 'move' && !s.choice.actions.length && !s.isChoiceDone()), 'no move was entered for anyone');
	}
	assert.ok(json(g.battle) === from, 'the battle that was copied has not moved');
	assert.equal(expand.playTurn(expand.clone(g.battle), {p1: 'move 9, move 1', p2: 'move 2, move 2'}, new Rng(1)), 'refused');
});

test('every simulated turn of ordinary games ends at a fresh decision of both or at the end of the game', () => {
	let forced = 0, ended = 0;
	for (const p of positions(60, {seed: 8, every: 2, fromTurn: 3})) {
		const root = JSON.parse(p.text);
		const {battle} = buildWorld(root, sampleHidden(root, new Rng(1)), 5);
		const rng = new Rng(p.turn);
		for (let k = 0; k < 4; k++) {
			const b = expand.clone(battle);
			const pick = s => rng.pick(legalActions(b[s].activeRequest).actions).choice;
			const from = b.log.length;
			const out = expand.playTurn(b, {p1: pick('p1'), p2: pick('p2')}, rng);
			if (out === 'refused') continue;
			const lines = b.log.slice(from);
			const up = lines.indexOf('|upkeep');
			if (up >= 0 && lines.slice(up).some(l => l.startsWith('|switch|'))) forced++;
			if (out === 'ended') ended++;
			else {
				assert.deepEqual([out, b.turn], ['move', battle.turn + 1]);
				for (const s of b.sides) assert.ok(s.choice.actions.every(a => a.choice === 'pass'), s.id); // (Showdown's own, for an empty slot)
			}
		}
	}
	assert.ok(forced > 10, `${forced} turns with a replacement`);
	assert.ok(ended >= 0);
});

test('a copied world is the same battle, shares nothing that changes, and plays on as one that went through JSON', () => {
	for (const p of positions(80, {seed: 15, every: 2})) {
		const root = JSON.parse(p.text);
		const {battle} = buildWorld(root, sampleHidden(root, new Rng(2)), 6);
		const before = json(battle);
		const a = expand.clone(battle), c = leak.jsonCopy(battle);
		assert.ok(json(a) === before);
		assert.ok(json(c) === before);
		assert.deepEqual(a.sides.map(s => s.team.length), battle.sides.map(s => s.team.length));
		const rng = new Rng(3);
		const choices = Object.fromEntries(['p1', 'p2'].map(s => [s, rng.pick(legalActions(battle[s].activeRequest).actions).choice]));
		const quick = expand.quicken(expand.clone(battle));
		const noTime = b => json(b).replace(/\|t:\|\d+/g, '|t:|');
		assert.equal(expand.playTurn(a, choices, new Rng(9)), expand.playTurn(c, choices, new Rng(9)));
		assert.ok(noTime(a) === noTime(c));
		expand.playTurn(quick, choices, new Rng(9));
		assert.ok(noTime(quick) === noTime(c), 'the shorter event search changes nothing');
		assert.ok(json(battle) === before);
	}
	// the functions that belong to one object only: the two the copy makes anew, and a `send` that does nothing
	const root = JSON.parse(some[0].text);
	const {battle} = buildWorld(root, sampleHidden(root, new Rng(2)), 6);
	const own = new Set();
	const seen = new Set();
	const walk = x => {
		if (x === null || typeof x !== 'object' || seen.has(x) || x === battle.dex || x === battle.format || x === battle.ruleTable) return;
		seen.add(x);
		for (const [k, v] of Object.entries(x)) {
			if (typeof v === 'function') { if (/^(\([^)]*\)|\w+) =>/.test(String(v))) own.add(k); } else if (!('exists' in x)) walk(v);
		}
	};
	walk(battle);
	assert.deepEqual([...own].sort(), ['getFullDetails', 'getHealth', 'send']);
	const p = battle.p1.pokemon[0], q = expand.clone(battle).p1.pokemon[0];
	q.hp = 1;
	assert.deepEqual([q.getHealth().secret, q.getFullDetails().secret.includes('|1/')], [`1/${p.maxhp}`, true]);
	assert.equal(p.getHealth().secret, `${p.maxhp}/${p.maxhp}`);
	assert.throws(() => expand.clone({x: new (class Odd {})()}), /Odd/);
});

test('a choice the world refuses takes the root\'s win chance and is counted', async () => {
	const root = JSON.parse(some[0].text);
	const act = root.request.active.find(a => a && a.moves.length === 4);
	act.moves.push({move: 'Nothing', id: 'nothing', pp: 1, maxpp: 1, target: 'self', disabled: false});
	const text = JSON.stringify(root);
	const legal = legalActions(root.request, {exclude: root.refused}).actions;
	const bad = legal.findIndex(a => a.choice.includes('move 5'));
	const good = legal.findIndex(a => !a.choice.includes('move 5'));
	assert.ok(bad >= 0);
	const r = await open(fakeModel(2).evaluate).run(text, cfgOf(some[0].text, {cand: [good, bad], value: 0.123, depth: 2}));
	assert.ok(r.worlds[0].table[1].every(v => v === 0.123));
	assert.equal(r.refused, r.worlds[0].opp.length);
	assert.ok(r.worlds[0].table[0].every(v => v !== 0.123));
});

test('max_leaves: never more rows, the cells that were opened are those of the full run, in order', async () => {
	const la = open(fakeModel(6).evaluate);
	const {text} = some[2];
	for (const depth of [1, 3]) {
		const cfg = cfgOf(text, {depth, max_leaves: 400});
		const full = await la.run(text, cfg);
		const flat = full.worlds[0].table.flat();
		assert.equal(full.cut, null);
		for (const max of [1, 2, 5, 9, 14]) {
			const r = await la.run(text, {...cfg, max_leaves: max});
			assert.ok(r.rows <= max, `${r.rows} rows of ${max}`);
			assert.equal(r.cut, 'max_leaves');
			const got = r.worlds.length ? r.worlds[0].table.flat() : [];
			const n = got.filter(v => v !== null).length;
			assert.deepEqual(got.slice(0, n), flat.slice(0, n));
			assert.ok(got.slice(n).every(v => v === null));
			assert.equal(r.skipped, n >= full.worlds[0].opp.length ? null : 'budget');
		}
	}
});

test('budget_ms: when the time is up the run reports what is there, also when the model never answers', async () => {
	const {text} = some[3];
	const never = open(() => new Promise(() => {}));
	const t0 = Date.now();
	const r = await never.run(text, cfgOf(text, {budget_ms: 40}));
	assert.deepEqual([r.skipped, r.cut], ['budget', 'budget']);
	assert.ok(Date.now() - t0 < 2000);
	// the opponent's seat and the first 5 leaves are answered, the rest never
	const m = fakeModel(6);
	let calls = 0;
	const slow = open(rows => (calls++ < 6 ? m.evaluate(rows) : new Promise(() => {})));
	const cfg = cfgOf(text, {});
	const full = await open(fakeModel(6).evaluate).run(text, cfg);
	const s = await slow.run(text, {...cfg, budget_ms: 1500});
	assert.equal(s.cut, 'budget');
	assert.equal(s.skipped, null);
	assert.deepEqual(s.worlds[0].table[0], full.worlds[0].table[0]);
	assert.equal(s.worlds[0].table.at(-1).at(-1), null);
	const one = await open(fakeModel(6).evaluate).run(text, {...cfg, budget_ms: 1});
	assert.equal(one.skipped, 'budget');
	assert.equal(plain(await open(fakeModel(6).evaluate).run(text, {...cfg, budget_ms: 60000})), plain(full), 'an unused limit changes nothing');
});

test('abort: the run ends at once, asks nothing more and reports it was dropped', async () => {
	const {text} = some[4];
	let asked = 0;
	const la = open(rows => { asked += rows.length; return new Promise(() => {}); });
	const run = la.run(text, cfgOf(text));
	run.abort();
	const r = await run;
	assert.equal(r.skipped, 'aborted');
	assert.equal(asked, 0);
	const later = la.run(text, cfgOf(text));
	setTimeout(() => later.abort(), 100);
	assert.equal((await later).skipped, 'aborted');
	const n = asked;
	await new Promise(ok => setTimeout(ok, 100));
	assert.equal(asked, n);
	later.abort(); // after the end: nothing
});

test('a model that fails or answers nonsense fails the run', async () => {
	const {text} = some[4];
	const cfg = cfgOf(text);
	await assert.rejects(open(async () => { throw new Error('gone'); }).run(text, cfg), /gone/);
	await assert.rejects(open(() => { throw new Error('at once'); }).run(text, cfg), /at once/);
	await assert.rejects(open(async () => []).run(text, cfg), /answer/);
	const m = fakeModel(1);
	await assert.rejects(open(async rows => (await m.evaluate(rows)).map(a => ({...a, v: NaN}))).run(text, cfg), /answer/);
	await assert.rejects(open(async rows => (await m.evaluate(rows)).map((a, i) => ({...a, top: [[rows[i].n, -1]]}))).run(text, cfg), /answer/);
});

test('skipped: no candidates, and a state no world can be built for', async () => {
	const m = fakeModel(1);
	const la = open(m.evaluate);
	const {text} = some[0];
	assert.equal((await la.run(text, cfgOf(text, {cand: []}))).skipped, 'no-candidates');
	const root = JSON.parse(text);
	root.timers.slots = ['wish'];
	const r = await la.run(JSON.stringify(root), cfgOf(text));
	assert.deepEqual([r.skipped, r.worlds, r.rows, r.steps], ['unsupported:slot:wish', [], 0, 0]);
	root.timers.slots = [];
	root.rules = 'closed';
	assert.equal((await la.run(JSON.stringify(root), cfgOf(text))).skipped, 'unsupported:closed-sheets:no-beliefs');
	assert.equal(m.rows.length, 0);
});

test('a finished game needs no model row and counts 1, 0 or a half', async () => {
	const late = positions(12, {seed: 77, every: 1, fromTurn: 3, keep: g => g.battle.sides.every(s => s.pokemonLeft <= 1)});
	let won = 0, finished = 0;
	for (const p of late) {
		const m = fakeModel(3);
		const r = await open(m.evaluate).run(p.text, cfgOf(p.text));
		const w = r.worlds[0];
		assert.equal(r.rows, (w.opp.length > 1 ? 1 : 0) + r.cand.length * w.opp.length - r.finished - r.refused);
		finished += r.finished;
		won += w.table.flat().filter(v => v === 1).length;
	}
	assert.ok(finished > 0 && won > 0, `${finished} finished, ${won} won`);
});

test('the turn cap: a game that goes past turn 150 is a draw, as in the real game', async () => {
	const root = JSON.parse(some[0].text);
	const n = root.input.turn;
	const {battle} = buildWorld(root, sampleHidden(root, new Rng(1)), 5);
	battle.turn = 150;
	const pick = s => legalActions(battle[s].activeRequest).actions[0].choice;
	const out = expand.playTurn(battle, {p1: pick('p1'), p2: pick('p2')}, new Rng(1));
	assert.ok(n < 150 && out === 'ended');
	if (!battle.ended) assert.equal(expand.outcome(battle, 'p1'), 0.5);
});

test('the opponent\'s seat: the team-preview request is Showdown\'s own, and exact HP fits what was shown', () => {
	let lines = 0, exact = 0;
	const previews = new Map();
	leak.producers({decisions: 120, seed: 55, scramble: false, untouched: 0, calc, onText: ({text, game, side}) => {
		const opp = side === 'p1' ? 'p2' : 'p1';
		const root = JSON.parse(text);
		// the preview, with the true spreads of all six
		const truth = truthHidden(game.battle, side);
		const {battle} = buildWorld(root, truth, 3);
		const all = Object.fromEntries(game.battle[opp].team.map((s, k) => [k, {nature: s.nature, evs: s.evs}]));
		if (!previews.has(game.gameId)) {
			previews.set(game.gameId, new Game({gameId: 'again', seed: game.record().seed, teams: game.packedTeams}));
		}
		const want = previews.get(game.gameId).request(opp);
		const got = expand.previewRequest(root, battle, all);
		assert.deepEqual(got.side.pokemon.map(p => Object.keys(p).map(f => [f, p[f]])),
			want.side.pokemon.map((p, k) => Object.keys(got.side.pokemon[k]).map(f => [f, p[f]])));
		assert.deepEqual([got.teamPreview, got.maxChosenTeamSize, got.side.id], [want.teamPreview, want.maxChosenTeamSize, want.side.id]);
		// sampled HP behind the HP lines
		const hidden = sampleHidden(root, new Rng(4));
		const world = buildWorld(root, hidden, 3).battle;
		const at = expand.exactHp(root, world, hidden, new Rng(5));
		assert.deepEqual(at.values, expand.exactHp(root, world, hidden, new Rng(5)).values);
		for (const [i, shown] of Object.entries(root.shadow.hp)) {
			lines++;
			const v = at.hpAt(Number(i), shown);
			if (!v) continue;
			exact++;
			assert.equal(publicHealth(`${v.now}/${v.max}`).split(' ')[0], shown.split(' ')[0]);
			assert.ok(hpValues(Math.floor(100 * v.now / v.max) || 1, (shown.match(/\d([yrg])/) || [])[1] || '', v.max).includes(v.now));
		}
		for (const p of world[opp].active) { // the last line of a Pokémon on the field is its HP in the world
			if (!p || p.fainted) continue;
			const key = Object.keys(root.shadow.hpNow).find(k => k === expand.historyKey(root, opp, world[opp].team.indexOf(p.set)));
			const v = at.hpAt(root.shadow.hpNow[key], root.shadow.hp[root.shadow.hpNow[key]]);
			assert.deepEqual(v, {now: p.hp, max: p.maxhp});
		}
	}});
	assert.ok(exact / lines > 0.8, `${exact} of ${lines} lines`);
});

test('the leaf of the true world is the block the real game gives at its next decision', () => {
	const r = leak.leaves({decisions: 60, seed: 61, calc, encoder});
	assert.equal(r.different, 0, JSON.stringify(r.examples));
	assert.ok(r.checked >= 60);
});

test('50 positions with the real encoder and calculator: every table is the plain loop\'s', async () => {
	const list = positions(50, {seed: 91, every: 4});
	const la = open(fakeModel(12, {jitter: 3}).evaluate);
	const results = await Promise.all(list.map((p, i) => la.run(p.text, cfgOf(p.text, {depth: 1 + i % 3, worlds: i % 5 ? 1 : 2, max_leaves: 400}))));
	let cells = 0;
	for (const [i, p] of list.entries()) {
		const want = await reference(p.text, cfgOf(p.text, {depth: 1 + i % 3, worlds: i % 5 ? 1 : 2, max_leaves: 400}), {calc, encoder, evaluate: fakeModel(12).evaluate});
		assert.ok(results[i].worlds.every(w => !w.names || (w.names.length === w.opp.length && new Set(w.names).size === w.opp.length)));
		assert.deepEqual(results[i].worlds.map(({names, ...w}) => w), want.worlds); // (names: only with several worlds)
		assert.deepEqual([results[i].rows, results[i].steps], [want.rows, want.steps]);
		cells += want.worlds.reduce((n, w) => n + w.table.length * w.opp.length, 0);
	}
	assert.ok(cells > 600, `${cells} cells`);
});

test('opp_model predict: my own root block goes with the opponent\'s options, one row', async () => {
	const m = fakeModel(4);
	const {text} = some[5];
	const r = await open(m.evaluate).run(text, cfgOf(text, {opp_model: 'predict'}));
	assert.equal(r.skipped, null);
	const [q] = m.rows;
	assert.equal(q.want, 'predict');
	assert.ok(Buffer.isBuffer(q.block) && Buffer.isBuffer(q.opp.block) && q.opp.n > 1 && q.tk.length === 12 && q.opp.tk.length === 12);
	assert.equal(q.n, legalActions(JSON.parse(text).request).actions.length);
});

test('timing: an optional clock adds up the parts and changes no result', async () => {
	const {text} = some[6];
	const timing = {ms: {}};
	const a = await open(fakeModel(4).evaluate, {timing}).run(text, cfgOf(text));
	const b = await open(fakeModel(4).evaluate).run(text, cfgOf(text));
	assert.equal(plain(a), plain(b));
	for (const k of ['world', 'seat', 'copy', 'step', 'observe', 'facts', 'encode']) assert.ok(timing.ms[k] > 0, k);
	assert.ok(a.ms > 0);
});

test('LA2.3 and LA2.5 with la.run (small): twins agree, the battle changed in place changes nothing, planted leaks are seen', async () => {
	const run = leak.runCompare({calc, encoder});
	const t = await leak.twins({decisions: 24, seed: 21, compare: [run], calc});
	assert.equal(t.different, 0, JSON.stringify(t.examples));
	const p = await leak.inPlace({decisions: 12, seed: 22, compare: [run], calc});
	assert.deepEqual([p.different, p.touched], [0, 0], JSON.stringify(p.examples));
	for (const plant of ['trueBucket', 'prng']) {
		const leaky = leak.runCompare({calc, encoder, plantSeed: plant === 'prng'});
		const q = await leak.inPlace({decisions: 8, seed: 23, plant, compare: [leaky], calc});
		assert.ok(q.different > 0, `${plant}: changed in place`);
	}
});
