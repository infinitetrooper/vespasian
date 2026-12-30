'use strict';
// The battle engine in sim/ is written by hand from Showdown's rules: a rule whose code changed must be named here
// (sim/tools/handlers.mjs; docs/setup.md, "Updating Showdown").
const test = require('node:test');
const assert = require('node:assert/strict');
const tool = import('../../sim/tools/handlers.mjs');

test('every rule of the installed Showdown is the one the engine was written from', async () => {
	const {installed, written, differences} = await tool;
	assert.deepEqual(differences(written(), installed()), [], 'port these to sim/engine, then run node sim/tools/handlers.mjs --write');
});

test('a changed ability, a changed order of a condition, a new rule, and a dropped one are each named', async () => {
	const {installed, written, differences} = await tool;
	const {Dex} = require('pokemon-showdown');
	const {Abilities, Conditions, Items, Moves} = Dex.mod('champions').data;
	const kept = [Abilities.intimidate.onStart, Conditions.brn.onResidualOrder, Moves.protect.condition.onTryHit];
	try {
		Abilities.intimidate.onStart = function () { return 1; };
		Conditions.brn.onResidualOrder = 99;
		Items.leftovers.onNewEvent = () => {};
		delete Moves.protect.condition.onTryHit;
		// Each in both dexes: the Champions data shares these with Gen 9's.
		const both = (what, path) => ['champions', 'gen9'].map(dex => `${what}\t${dex}\t${path}`);
		assert.deepEqual(differences(written(), installed()), [
			...both('added', 'item:leftovers.onNewEvent'),
			...both('changed', 'ability:intimidate.onStart'), ...both('changed', 'condition:brn.fields'),
			...both('dropped', 'move:protect.condition.onTryHit'),
		].sort());
	} finally {
		[Abilities.intimidate.onStart, Conditions.brn.onResidualOrder, Moves.protect.condition.onTryHit] = kept;
		delete Items.leftovers.onNewEvent;
	}
});
