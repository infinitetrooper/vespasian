'use strict';
// inputs/data/dex.json is what the installed Showdown gives (engine/tools/inputs_gen.js).

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const {build, FILE} = require('../tools/inputs_gen');

test('the inputs builder reads the data of the installed Showdown', () => {
	assert.ok(fs.readFileSync(FILE, 'utf8') === build(), 'run node engine/tools/inputs_gen.js, then python -m vespasian.rsinputs.build');
});
