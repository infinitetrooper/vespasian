'use strict';
// The max-damage bot's production spread provider (U5): most common spread from the stats table,
// equal weights to the spread text that sorts first, null for a species with no row.
const test = require('node:test');
const assert = require('node:assert');
const fs = require('fs');
const os = require('os');
const path = require('path');
const zlib = require('zlib');
require('./helpers/tmp'); // os.tmpdir() is in the repo's tmp/

const {makeSpreads, parseSpread, loadTable} = require('../src/spreads');

const TABLE = {
	entries: {
		Alpha: {spreads: {'Adamant:2/32/0/0/0/32': 0.4, 'Jolly:2/32/0/0/0/32': 0.6}},
		Beta: {spreads: {'Modest:2/0/0/32/0/32': 0.5, 'Bold:32/0/32/0/2/0': 0.5}},
		'Alpha-Mega': {spreads: {'Adamant:2/32/0/0/0/32': 1}},
		Empty: {spreads: {}},
	},
};

test('parseSpread reads nature and Stat Points', () => {
	assert.deepStrictEqual(parseSpread('Adamant:2/32/0/0/0/32'),
		{nature: 'Adamant', evs: {hp: 2, atk: 32, def: 0, spa: 0, spd: 0, spe: 32}});
	assert.strictEqual(parseSpread('Other'), null);
});

test('most common spread, ties to the first spread text, null without a row', () => {
	const s = makeSpreads(TABLE);
	assert.strictEqual(s('Alpha').nature, 'Jolly');
	assert.strictEqual(s('Beta').nature, 'Bold');
	assert.strictEqual(s('Alpha-Mega').nature, 'Adamant');
	assert.strictEqual(s('Empty'), null);
	assert.strictEqual(s('Nobody'), null);
});

test('loads a gzip table and the bot accepts the provider', () => {
	const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'spreads-'));
	const p = path.join(dir, 't.json.gz');
	fs.writeFileSync(p, zlib.gzipSync(JSON.stringify(TABLE)));
	try {
		const s = makeSpreads(loadTable(p));
		assert.strictEqual(s('Alpha').evs.spe, 32);
		const {MaxDamageBot} = require('../src/bots/maxdamage');
		const bot = new MaxDamageBot({seed: 1, spreads: s});
		assert.strictEqual(typeof bot.spreads, 'function');
	} finally {
		fs.rmSync(dir, {recursive: true, force: true});
	}
});
