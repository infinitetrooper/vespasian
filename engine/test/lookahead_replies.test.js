'use strict';
// The opponent's answers by kind (replies.js) and a forced switch chosen by the model.
const test = require('node:test');
const assert = require('node:assert/strict');
const {loadCalc, loadEncoder} = require('../src/harness/bot_inputs');
const leak = require('../src/harness/lookahead_leak');
const lookahead = require('../src/lookahead');
const {cover, widen} = require('../src/lookahead/replies');
const {legalActions} = require('../src/actions');

const calc = loadCalc(), encoder = loadEncoder();
const act = (id, target = null, mega = false) => ({type: 'move', move: 1, id, target, mega});
const sw = to => ({type: 'switch', to});
const stalls = id => id === 'protect';
const joint = (a, b) => ({choice: '', slots: [a, b]});
const logs = p => p.map((x, i) => [i, Math.log(x)]).sort((a, b) => b[1] - a[1]);

test('cover: the likeliest, a Protect and a switch for each slot, and the whole mix is handed out', () => {
	const actions = [joint(act('x', 1), act('y', 1)), joint(act('x', 2), act('y', 1)), joint(act('protect'), act('y', 1)), joint(act('x', 1), act('protect')),
		joint(sw(3), act('y', 1)), joint(sw(4), act('y', 1)), joint(act('x', 1), sw(3))];
	const {picked, sigma} = cover(actions, logs([0.5, 0.2, 0.1, 0.05, 0.08, 0.03, 0.04]), 1, stalls);
	assert.deepEqual(picked, [0, 2, 3, 4, 6]);
	assert.ok(Math.abs(sigma.reduce((a, b) => a + b, 0) - 1) < 1e-9);
	assert.ok(Math.abs(sigma[0] - 0.7) < 1e-9, 'the same moves on the other target go to the favourite');
	assert.ok(Math.abs(sigma[3] - 0.11) < 1e-9, 'the other switch goes to the likelier one');
	assert.deepEqual(widen(actions, [1], logs([0.5, 0.2, 0.1, 0.05, 0.08, 0.03, 0.04]), stalls), [1, 2, 3, 4, 6]);
});

function positions(n, {seed, keep}) {
	const out = [];
	leak.producers({decisions: 60000, seed, scramble: false, untouched: 0, calc, stop: () => out.length >= n, onText: ({text, game, side}) => {
		if (out.length < n && keep(game)) out.push(text);
	}});
	return out;
}
const left = g => g.battle.sides.reduce((s, x) => s + x.pokemon.filter(p => !p.fainted).length, 0);
const cfgOf = (text, over) => {
	const root = JSON.parse(text), n = legalActions(root.request, {exclude: root.refused}).actions.length;
	return {...leak.runCfg(text, {depth: 1}), value: 0.5, prior: Array.from({length: n}, (_, i) => [i, -Math.log(n)]), max_leaves: 400, ...over};
};
const plain = r => JSON.stringify({...r, ms: 0});

test('switches: a forced switch in a simulated turn is the model\'s, and nothing else changes', async () => {
	const texts = positions(12, {seed: 8, keep: g => left(g) === 6 && g.battle.turn > 1});
	let asked = 0;
	for (const text of texts) {
		const model = leak.fakeModel(4);
		const la = lookahead.open({calc, encoder, evaluate: model.evaluate});
		const base = await la.run(text, cfgOf(text, {}));
		const r = await la.run(text, cfgOf(text, {switches: 'model'}));
		assert.equal(r.refused, base.refused);
		assert.equal(r.steps, base.steps);
		assert.ok(r.worlds[0].table.flat().every(v => v !== null));
		asked += r.rows - base.rows;
	}
	assert.ok(asked > 0, 'some forced switch was asked');
});
