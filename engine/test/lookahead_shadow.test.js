'use strict';
// Look-ahead LA2 (docs/think-ahead-plan.md 4.4, LA2): the opponent-seat observer and the observers' snapshot / restore.
// The formal counts (10,000 decisions, 200 games) are run by engine/tools/lookahead_leak.js; small ones here.

const test = require('node:test');
const assert = require('node:assert/strict');
const {Pokemon} = require('pokemon-showdown/dist/sim/pokemon');
const {Game} = require('../src/game');
const {Rng} = require('../src/rng');
const {Observer4} = require('../src/obs4');
const {gameTeams} = require('../src/harness/bot_inputs');
const {Shadow, publicLine, publicHealth} = require('../src/lookahead/shadow');
const leak = require('../src/harness/lookahead_leak');

const game = (i, kind = 'generator') => new Game({gameId: `sh${i}`, seed: 900 + i, teams: gameTeams(77, i, kind)});

test('publicHealth is Showdown\'s own public form for every HP of every max HP from 60 to 260', () => {
	const g = game(0);
	const p = g.battle.p1.pokemon[0];
	assert.ok(p instanceof Pokemon);
	for (let max = 60; max <= 260; max++) {
		p.maxhp = max;
		for (let hp = 0; hp <= max; hp++) {
			p.hp = hp;
			const h = p.getHealth();
			assert.equal(publicHealth(h.secret), h.shared);
		}
	}
	assert.equal(publicHealth('77/154 par'), '50/100y par');
	assert.equal(publicHealth('0 fnt'), '0 fnt');
});

test('publicLine: my lines become exactly what the opponent is shown, its own exact HP stays as I am shown it', () => {
	let lines = 0, hp = 0;
	for (let i = 0; i < 12; i++) {
		const g = game(i, i % 4 === 3 ? 'illusion' : 'generator');
		const rng = new Rng(i);
		while (!g.ended) g.choose(g.waiting()[0], leak.pick(g.legal(g.waiting()[0]), rng));
		for (const [me, opp] of [['p1', 'p2'], ['p2', 'p1']]) {
			const drop = l => l && !l.startsWith('|-hint|') && !l.startsWith('|showteam|');
			const mine = g.viewLines(me).map(l => publicLine(l, me)).filter(l => l && drop(l));
			// the truth: the opponent's own view, its own exact HP turned public the same way
			const theirs = g.viewLines(opp).filter(drop).map(l => publicLine(l, opp));
			assert.deepEqual(mine, theirs);
			lines += mine.length;
			hp += g.viewLines(me).filter(l => /\|\d+\/1[0-9][1-9]/.test(l) && l !== publicLine(l, me)).length;
			for (const l of mine) assert.doesNotMatch(l, /\|\d+\/(?!100)\d+/, 'no exact HP of anybody');
		}
	}
	assert.ok(lines > 1000 && hp > 100);
});

test('publicLine: no nature in either sheet; a hint shown to one side only is dropped', () => {
	const g = game(1);
	const fed = g.viewLines('p1').map(l => publicLine(l, 'p1'));
	const sheets = fed.filter(l => l && l.startsWith('|showteam|'));
	assert.equal(sheets.length, 2);
	for (const l of sheets) for (const set of l.split('|').slice(3).join('|').split(']')) assert.equal(set.split('|')[5], '');
	assert.equal(publicLine('|-hint|x', 'p1'), null);
});

test('restore(snapshot) goes on as the observer does, open and closed, Illusion games too; the text is plain JSON', () => {
	const r = leak.restores({games: 9, seed: 31, illusion: 0.4});
	assert.ok(r.restored > 40 && r.illusionGames > 0);
	assert.deepEqual([r.different, r.snapshotChanged], [0, 0], JSON.stringify(r.examples));
});

test('a snapshot shares nothing with the observer and refuses what JSON cannot hold', () => {
	const g = game(2);
	const ob = new Observer4('p1').update(g.viewLines('p1'));
	ob.observe(g.request('p1'));
	const s = ob.snapshot();
	const text = JSON.stringify(s);
	const copy = Observer4.restore(s);
	copy.t.sides.p2.sheet[0].item = 'changed';
	copy.t.turn = 99;
	assert.equal(JSON.stringify(s), text);
	assert.equal(JSON.stringify(ob.snapshot()), text);
	assert.equal(copy.rev.t, copy.t, 'what the parts share they share again');
	assert.equal(copy.disguised, copy.shadows.p2);
	for (const bad of [() => 1, NaN, Infinity, -0, g.battle]) {
		copy.extra = bad;
		assert.throws(() => copy.snapshot(), /cannot be written|call stack/);
	}
	assert.throws(() => Observer4.restore({v: 1}), /not an observer/);
	assert.throws(() => Observer4.restore({$c: 'constructor'}), /unknown class/);
});

test('snapshot carries an Encore, Disable or Taunt whose length is not settled yet', () => {
	const start = ['|turn|1', '|', '|switch|p1a: A|Garchomp, L50|100/100', '|switch|p2a: B|Milotic, L50|100/100'];
	const hit = ['|move|p1a: A|Encore|p2a: B', '|-start|p2a: B|Encore', '|-start|p2a: B|move: Taunt', '|-start|p2a: B|Disable|Scald'];
	const scald = '|move|p2a: B|Scald|p1a: A';
	// the target has already moved this turn (each lasts one more turn), or still tries to move after them
	for (const [lines, left] of [[[...start, '|turn|2', '|', scald, ...hit], [3, 3, 4]], [[...start, scald, '|turn|2', '|', ...hit], [2, 2, 3]]]) {
		const a = new Observer4('p1').update(lines);
		const b = Observer4.restore(JSON.parse(JSON.stringify(a.snapshot())));
		for (const more of [['|cant|p2a: B|flinch'], ['|', '|upkeep'], ['|turn|3']]) {
			const s = [a, b].map(o => JSON.stringify(o.update(more).history.snapshot()));
			assert.equal(s[0], s[1]);
		}
		const m = a.history.snapshot().mons['opp:milotic'].locks;
		assert.deepEqual([m.encore.turnsLeft, m.taunt.turnsLeft, m.disable.turnsLeft], left);
	}
});

test('the shadow in the true position sees what that player sees (small run of the formal check)', () => {
	const r = leak.shadow({decisions: 300, seed: 5});
	assert.ok(r.share >= leak.MARKS.shadowEqual, JSON.stringify(r.byCause));
	// with percentages alone the only thing that differs is how much its own Pokémon were hurt in the last two turns
	assert.deepEqual(Object.keys(r.byCausePlain).filter(k => !k.startsWith('obs.history.last[].actions.*.*.damage[].pct')), []);
});

test('seat() leaves the shadow as it was, keeps no HP-line numbers in the observer and refuses a wrong preview', () => {
	const g = game(4);
	const preview = {p1: g.request('p1'), p2: g.request('p2')};
	const sh = new Shadow('p1');
	const rng = new Rng(4);
	for (let i = 0; i < 14 && !g.ended; i++) g.choose(g.waiting()[0], leak.pick(g.legal(g.waiting()[0]), rng));
	sh.update(g.viewLines('p1'));
	const before = JSON.stringify(sh.snapshot());
	const ob = sh.seat({preview: preview.p2, hpAt: () => ({now: 1, max: 3})});
	assert.equal(ob.side, 'p2');
	assert.equal(JSON.stringify(sh.snapshot()), before);
	assert.doesNotMatch(JSON.stringify(ob.snapshot()), /"steps"/);
	assert.throws(() => sh.seat({preview: preview.p1}), /team-preview request/);
	assert.throws(() => sh.update([{battle: 1}]), /strings/);
	assert.throws(() => new Shadow('p3'), /unknown side/);
});
