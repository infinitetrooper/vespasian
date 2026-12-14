#!/usr/bin/env node
'use strict';
/**
 * Phase 0, investigation 0.4 supplement (throwaway): decode packed teams with Showdown's own
 * Teams.unpack, so the Python filter-feasibility check does not rely only on its own parser.
 *
 * stdin: one JSON string (a packed team) per line. stdout: one JSON array (unpacked sets) per line.
 * Usage: node tools/phase0/ots_unpack.js < packed.jsonl > unpacked.jsonl
 */
const readline = require('readline');
const {Teams} = require('pokemon-showdown');

const rl = readline.createInterface({input: process.stdin, crlfDelay: Infinity});
const out = [];
rl.on('line', line => {
	if (!line.trim()) return;
	out.push(JSON.stringify(Teams.unpack(JSON.parse(line))));
});
rl.on('close', () => process.stdout.write(out.join('\n') + '\n'));
