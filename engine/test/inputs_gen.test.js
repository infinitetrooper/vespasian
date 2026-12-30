'use strict';
// inputs/data/dex.json and facts.json are what the installed Showdown and the calculator's fact data give (engine/tools/inputs_gen.js).

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const {build, facts, FILE, FACTS} = require('../tools/inputs_gen');

const again = 'run node engine/tools/inputs_gen.js, then python -m vespasian.rsinputs.build';

test('the inputs builder reads the data of the installed Showdown', () => {
	assert.ok(fs.readFileSync(FILE, 'utf8') === build(), again);
	assert.ok(fs.readFileSync(FACTS, 'utf8') === facts(), again);
});
