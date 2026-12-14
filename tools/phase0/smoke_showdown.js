#!/usr/bin/env node
// Phase 0 setup smoke test (throwaway).
// 1. Lists every format in the pinned Showdown whose id or name contains "champions",
//    read from Showdown's own format data (Dex.formats), with game type, team sizes and rules.
// 2. Plays random-vs-random games in Champions doubles formats and checks they finish.
// Usage: node tools/phase0/smoke_showdown.js <outDir>
'use strict';

const fs = require('fs');
const path = require('path');
const {Dex, Teams, TeamValidator, BattleStreams, PRNG} = loadShowdown();
const {RandomPlayerAI} = require('pokemon-showdown/dist/sim/tools/random-player-ai');

function loadShowdown() {
	const ps = require('pokemon-showdown');
	const streams = require('pokemon-showdown/dist/sim/battle-stream');
	return {...ps, BattleStreams: streams};
}

const outDir = process.argv[2] || 'runs/phase-0/results';
fs.mkdirSync(outDir, {recursive: true});

// ---------- 1. format list ----------
const formats = Dex.formats.all()
	.filter(f => /champions/i.test(f.id) || /champions/i.test(f.name))
	.map(f => {
		let rt = null;
		let rtError = null;
		try {
			rt = Dex.formats.getRuleTable(f);
		} catch (e) {
			rtError = String(e && e.message || e);
		}
		return {
			id: f.id,
			name: f.name,
			gameType: f.gameType,
			mod: f.mod,
			section: f.section,
			teamGenerator: f.team || null,
			searchShow: f.searchShow,
			bestOfDefault: !!f.bestOfDefault,
			minTeamSize: rt ? rt.minTeamSize : null,
			maxTeamSize: rt ? rt.maxTeamSize : null,
			pickedTeamSize: rt ? rt.pickedTeamSize : null,
			ruleset: f.ruleset,
			banlist: f.banlist,
			restricted: f.restricted,
			unbanlist: f.unbanlist,
			ruleTableError: rtError,
		};
	});
fs.writeFileSync(path.join(outDir, 'champions-formats.json'), JSON.stringify(formats, null, 1));
console.log(`champions formats: ${formats.length} (of ${Dex.formats.all().length} total)`);
for (const f of formats) {
	console.log(`  ${f.id} | ${f.gameType} | team ${f.minTeamSize || '-'}..${f.maxTeamSize} pick ${f.pickedTeamSize ?? '-'} | ${f.section}`);
}

// ---------- 2. smoke games ----------
class CountingRandomAI extends RandomPlayerAI {
	constructor(stream, opts) {
		super(stream, opts);
		this.rejected = [];
	}
	receiveError(error) {
		// Count every rejected choice; [Unavailable choice] gets a follow-up request so it is not fatal.
		this.rejected.push(error.message);
		if (error.message.startsWith('[Unavailable choice]')) return;
		throw error;
	}
}

async function playGame(formatid, seed, teams) {
	const battleStream = new BattleStreams.BattleStream();
	const streams = BattleStreams.getPlayerStreams(battleStream);
	const prng = new PRNG(seed);
	const p1 = new CountingRandomAI(streams.p1, {seed: prng.getSeed()});
	prng.random();
	const p2 = new CountingRandomAI(streams.p2, {seed: prng.getSeed()});
	const errors = [];
	const p1done = p1.start().catch(e => errors.push('p1: ' + e.message));
	const p2done = p2.start().catch(e => errors.push('p2: ' + e.message));

	const spec = {formatid, seed};
	const p1spec = {name: 'Bot 1', team: teams ? Teams.pack(teams[0]) : undefined};
	const p2spec = {name: 'Bot 2', team: teams ? Teams.pack(teams[1]) : undefined};
	const t0 = process.hrtime.bigint();
	void streams.omniscient.write(`>start ${JSON.stringify(spec)}\n>player p1 ${JSON.stringify(p1spec)}\n>player p2 ${JSON.stringify(p2spec)}`);

	let winner = null;
	let tie = false;
	let turns = 0;
	let teamPreview = false;
	const mechanicEvents = {};
	const logLines = [];
	for await (const chunk of streams.omniscient) {
		for (const line of chunk.split('\n')) {
			logLines.push(line);
			if (line.startsWith('|turn|')) turns = Number(line.split('|')[2]);
			if (line.startsWith('|win|')) winner = line.split('|')[2];
			if (line === '|tie') tie = true;
			if (line.startsWith('|teampreview')) teamPreview = true;
			const m = /^\|-(mega|terastallize|dynamax|zpower|burst)\|/.exec(line);
			if (m) mechanicEvents[m[1]] = (mechanicEvents[m[1]] || 0) + 1;
		}
	}
	await Promise.all([p1done, p2done]);
	const ms = Number(process.hrtime.bigint() - t0) / 1e6;
	return {
		formatid, seed, winner, tie, turns, teamPreview, mechanicEvents,
		finished: !!winner || tie,
		rejectedChoices: [...p1.rejected, ...p2.rejected],
		crashErrors: errors,
		wallMs: Math.round(ms),
		logLines,
	};
}

function validate(formatid, team) {
	const v = new TeamValidator(formatid);
	return v.validateTeam(team) || [];
}

(async () => {
	const results = [];
	const seed = [1, 2, 3, 4];

	// (a) Champions random doubles: teams come from the format's own generator.
	results.push(await playGame('gen9championsrandomdoublesbattle', seed, null));

	// (b) Champions VGC doubles formats (bring 6, pick 4): no team generator exists yet (Phase 4),
	// so use two teams from the Champions random-doubles generator. The battle stream does not
	// validate teams, so validation problems are recorded, not fatal.
	const genPrng = new PRNG([5, 6, 7, 8]);
	const gen = Teams.getGenerator('gen9championsrandomdoublesbattle', genPrng);
	const teams = [gen.getTeam(), gen.getTeam()];
	for (const fmt of ['gen9championsvgc2026regmd', 'gen9championsvgc2026regmc']) {
		const r = await playGame(fmt, seed, teams);
		r.teamValidationProblems = teams.map(t => validate(fmt, t));
		results.push(r);
	}

	for (const r of results) {
		fs.writeFileSync(path.join(outDir, `smoke-${r.formatid}.log`), r.logLines.join('\n'));
		delete r.logLines;
		console.log(`game ${r.formatid}: finished=${r.finished} winner=${r.winner} tie=${r.tie} turns=${r.turns} ` +
			`teamPreview=${r.teamPreview} rejected=${r.rejectedChoices.length} crashes=${r.crashErrors.length} ` +
			`mechanic=${JSON.stringify(r.mechanicEvents)} ${r.wallMs}ms`);
		if (r.teamValidationProblems) {
			console.log(`  team validation problems vs ${r.formatid}: p1=${r.teamValidationProblems[0].length} p2=${r.teamValidationProblems[1].length}`);
		}
	}
	fs.writeFileSync(path.join(outDir, 'smoke-games.json'), JSON.stringify(results, null, 1));
	const ok = results.every(r => r.finished && r.crashErrors.length === 0);
	console.log(ok ? 'SMOKE OK' : 'SMOKE FAILED');
	process.exit(ok ? 0 : 1);
})().catch(e => {
	console.error(e);
	process.exit(1);
});
