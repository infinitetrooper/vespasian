#!/usr/bin/env node
// Phase 0, investigation 0.8 (throwaway measurement script, not product code).
//
// Takes legal teams built by tools/phase0/inv05_teams.js (Showdown's own Champions set generators;
// every set there has a neutral nature and an almost flat Stat Point spread) and gives every set a
// random nature and a random legal Stat Point spread, so that the damage comparison also exercises
// natures and uneven spreads. Every changed team is re-validated with Showdown's TeamValidator for
// the format; a set whose new spread does not validate keeps its original spread.
//
// usage: inv08_teams.js <inFile (inv05_teams.js output)> <seed> <outFile>
'use strict';

const fs = require('fs');
const {Dex, Teams, TeamValidator, PRNG} = require('pokemon-showdown');

const [inFile, seed, outFile] = process.argv.slice(2);
if (!outFile) { console.error('usage: inv08_teams.js <inFile> <seed> <outFile>'); process.exit(2); }
const src = JSON.parse(fs.readFileSync(inFile, 'utf8'));
const formatid = src.formatid;
const validator = new TeamValidator(formatid);
const dex = Dex.forFormat(Dex.formats.get(formatid));
const natures = dex.natures.all().map(n => n.name);
const prng = new PRNG(seed);
const STATS = ['hp', 'atk', 'def', 'spa', 'spd', 'spe'];
const TOTAL = 66, CAP = 32;

function randomSpread() {
	// 66 points dealt one at a time to random stats below the cap; a few stats are favoured per set
	// so spreads look like real ones (two big stats) as often as flat ones.
	const weight = STATS.map(() => 1 + prng.random(8));
	const favoured = [prng.random(6), prng.random(6)];
	for (const f of favoured) weight[f] += 20;
	const evs = {hp: 0, atk: 0, def: 0, spa: 0, spd: 0, spe: 0};
	let left = TOTAL - prng.random(4); // occasionally a few points unspent
	while (left > 0) {
		const open = STATS.filter(s => evs[s] < CAP);
		const w = open.map(s => weight[STATS.indexOf(s)]);
		let r = prng.random(w.reduce((a, b) => a + b, 0));
		let k = 0;
		while (r >= w[k]) { r -= w[k]; k++; }
		evs[open[k]]++;
		left--;
	}
	return evs;
}

const stats = {sets: 0, changed: 0, keptOriginal: 0, teamsRevalidated: 0};
const out = [];
for (const packed of src.teams) {
	const team = Teams.unpack(packed);
	for (const set of team) {
		stats.sets++;
		const trial = JSON.parse(JSON.stringify(set));
		trial.nature = natures[prng.random(natures.length)];
		trial.evs = randomSpread();
		const problems = validator.validateSet(JSON.parse(JSON.stringify(trial)), {});
		if (!problems || !problems.length) {
			set.nature = trial.nature;
			set.evs = trial.evs;
			stats.changed++;
		} else {
			stats.keptOriginal++;
		}
	}
	const v = JSON.parse(JSON.stringify(team));
	const problems = validator.validateTeam(v);
	if (problems && problems.length) throw new Error(`team fails validation after the change: ${problems.join('; ')}`);
	stats.teamsRevalidated++;
	out.push(Teams.pack(v));
}
fs.writeFileSync(outFile, JSON.stringify({formatid, source: inFile, seed, n: out.length, stats, teams: out}));
console.log(`${out.length} teams -> ${outFile} ${JSON.stringify(stats)}`);
