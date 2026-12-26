'use strict';
// Another Showdown commit with the same Reg M-D rules (engine/tools/showdown_rules.js, config.js sameRules).
const test = require('node:test');
const assert = require('node:assert/strict');
const {Dex, TeamValidator} = require('pokemon-showdown');
const {SHOWDOWN_COMMIT, FORMAT_ID, REGMC_SPEC, sameRules} = require('../src/config');
const tool = require('../tools/showdown_rules');
const known = require('../../data/showdown-rules.json');

const V1_COMMIT = '24c80eefdadc02bbcac1d3a3e69c9f89dad244f7'; // the Showdown V1 was trained on; its files name it

test('the installed Showdown has the digest that is recorded for the pin', () => {
	const d = tool.digest();
	assert.equal(d.commit, SHOWDOWN_COMMIT);
	assert.equal(known[SHOWDOWN_COMMIT], d.digest, 'run node engine/tools/showdown_rules.js --record, after the checks in docs/setup.md');
	assert.deepEqual([d.parts.species.n > 400, d.parts.moves.n, d.parts.items.n > 100, d.parts.abilities.n], [true, 525, true, 229]);
});

test("V1's Showdown counts as the same rules, any other commit does not", () => {
	assert.equal(sameRules(V1_COMMIT), true);
	assert.equal(sameRules(SHOWDOWN_COMMIT), true);
	for (const bad of ['0'.repeat(40), V1_COMMIT.slice(0, 7), '', null, undefined, 'constructor', [V1_COMMIT]]) assert.equal(sameRules(bad), false, String(bad));
});

test('one changed number, one changed handler, one learnable move or one rule changes the digest', () => {
	const base = tool.digest().digest;
	const dex = Dex.forFormat(Dex.formats.get(FORMAT_ID, true));
	const changes = {
		'a base power': p => p.moves.set('earthquake', p.moves.get('earthquake').replace('"basePower":100', '"basePower":105')),
		'a handler': p => p.abilities.set('intimidate', p.abilities.get('intimidate').replace('code:', 'code: ')),
		'a learnset': p => p.learnsets.set('garchomp', p.learnsets.get('garchomp').replace('"earthquake"', '"bulldozer"')),
		'a rule': p => p['rule table'].delete([...p['rule table'].keys()][0]),
		'a new form': p => p.species.set('mysteria', '{}'),
	};
	assert.ok(dex.moves.get('earthquake').basePower === 100);
	for (const [what, change] of Object.entries(changes)) {
		const p = tool.parts();
		change(p);
		assert.notEqual(tool.digest(p).digest, base, what);
	}
});

test("the names left out of the calculator's dictionary are nothing Reg M-D has", () => {
	const {NOT_IN_REGMD, DICT} = require('../src/calc/pack');
	const dex = Dex.forFormat(Dex.formats.get(FORMAT_ID, true));
	for (const name of NOT_IN_REGMD) {
		assert.ok(!DICT.includes(name));
		const x = [dex.species.get(name), dex.items.get(name)].find(y => y.exists);
		assert.ok(x, `${name} is in Showdown, or it need not be named`);
		assert.ok(x.isNonstandard, `${name} is in the Champions data now: take it off the list and regenerate (engine/tools/calc_gen.js)`);
	}
});

test('Reg M-C, which Showdown removed, is Reg M-D with its own bans', () => {
	const table = Dex.formats.getRuleTable(Dex.formats.get(REGMC_SPEC, true));
	const md = Dex.formats.getRuleTable(Dex.formats.get(FORMAT_ID, true));
	const extra = [...table.keys()].filter(k => !md.has(k)).sort();
	assert.equal(extra.length, 36, extra.join());
	assert.ok(extra.every(k => k.startsWith('-')) && extra.includes('-item:choiceband') && extra.includes('-basepokemon:heatran'), extra.join());
	assert.equal([...md.keys()].filter(k => !table.has(k)).length, 0);
	assert.equal(TeamValidator.get(REGMC_SPEC).format.id, FORMAT_ID);
});
