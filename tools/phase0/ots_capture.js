#!/usr/bin/env node
// Phase 0, investigation 0.4 (throwaway): what do open team sheets reveal?
//
// Builds random but *validated* teams with known contents (species, nickname, item incl. Mega
// stones, ability, moves, nature, stat points, IVs, gender, level, shiny, happiness, optional
// tera type), plays full random-vs-random games in a Champions VGC format with the open-team-sheet
// rule switched on, and records EXACTLY what each player's own stream (p1, p2) and the spectator
// stream receive. Comparison against the true teams is done separately in Python
// (tools/phase0/ots_compare.py), so this script only captures.
//
// Modes:
//   cmd     format as-is ("Open Team Sheets", the opt-in rule) + `>show-openteamsheets` written to
//           the battle stream right after both players join (what Showdown's server does once both
//           players click "Accept Open Team Sheets").
//   force   format with custom rules "!Open Team Sheets, Force Open Team Sheets" (the rule the Bo3
//           variants use: sheets are always shown at team preview, no accept step).
//   cmdraw  like cmd, but the battle gets the raw sets instead of the validator-processed ones
//           (supplementary: shows what the sheet carries if teams skip validation).
//   none    format as-is, nothing written (control: the opt-in rule alone reveals nothing in the
//           bare simulator).
//
// Usage: node tools/phase0/ots_capture.js <outFile.jsonl> <gamesPerCell> <format,...> <mode,...>
'use strict';

const fs = require('fs');
const path = require('path');
const ps = require('pokemon-showdown');
const {Dex, Teams, TeamValidator, PRNG, toID} = ps;
const BattleStreams = require('pokemon-showdown/dist/sim/battle-stream');
const {RandomPlayerAI} = require('pokemon-showdown/dist/sim/tools/random-player-ai');

const outFile = process.argv[2] || 'runs/phase-0/logs/ots/ots-games.jsonl';
const gamesPerCell = Number(process.argv[3] || 20);
const formats = (process.argv[4] || 'gen9championsvgc2026regmd,gen9championsvgc2026regmc').split(',');
const modes = (process.argv[5] || 'cmd,force,none').split(',');
fs.mkdirSync(path.dirname(outFile), {recursive: true});

const STATS = ['hp', 'atk', 'def', 'spa', 'spd', 'spe'];
const NICKS = ['Alpha', 'Bravo', 'Charlie', 'Delta', 'Echo', 'Foxtrot', 'Golf', 'Hotel', 'India', 'Juliet', 'Kilo', 'Lima'];

// ---------- legal pools for a format (read from Showdown's own data + validator) ----------
function buildPools(formatid) {
	const format = Dex.formats.get(formatid);
	const dex = Dex.forFormat(format);
	const validator = new TeamValidator(format);
	const ruleTable = Dex.formats.getRuleTable(format);
	const species = [];
	for (const s of dex.species.all()) {
		if (!s.exists || s.battleOnly || s.isMega || s.isPrimal) continue;
		if (s.isNonstandard && s.isNonstandard !== 'Unobtainable') continue;
		const moves = [...dex.species.getMovePool(s.id)].filter(m => {
			const mv = dex.moves.get(m);
			return mv.exists && !mv.isNonstandard && !mv.isZ && !mv.isMax;
		});
		if (moves.length < 4) continue;
		const abilities = Object.values(s.abilities).filter(Boolean);
		const probe = {
			name: s.name, species: s.name, item: '', ability: abilities[0], moves: moves.slice(0, 1),
			nature: 'Hardy', gender: '', evs: {hp: 0, atk: 0, def: 0, spa: 0, spd: 0, spe: 0},
			ivs: {hp: 31, atk: 31, def: 31, spa: 31, spd: 31, spe: 31}, level: 50,
		};
		const probs = validator.validateSet(probe, {});
		if (probs && probs.some(p => /banned|not obtainable|does not exist|is not available|unreleased|can't be|is only obtainable/i.test(p))) continue;
		species.push({name: s.name, id: s.id, abilities, moves, gender: s.gender});
	}
	const items = dex.items.all().filter(i => i.exists && !i.isNonstandard && !ruleTable.isBanned(`item:${i.id}`) &&
		!i.zMove && !i.isGem && i.id !== 'tm');
	const megaStones = items.filter(i => i.megaStone);
	const natures = dex.natures.all().map(n => n.name);
	return {format, dex, validator, species, items, megaStones, natures};
}

function randomStatPoints(prng) {
	// Champions: Stat Points, max 32 per stat, max 66 total (ruleTable.evLimit = 66 for champions mods).
	const evs = {hp: 0, atk: 0, def: 0, spa: 0, spd: 0, spe: 0};
	const total = prng.random(0, 67);
	let left = total;
	let guard = 0;
	while (left > 0 && guard++ < 1000) {
		const s = STATS[prng.random(6)];
		if (evs[s] >= 32) continue;
		const add = Math.min(left, prng.random(1, 9), 32 - evs[s]);
		evs[s] += add;
		left -= add;
	}
	return evs;
}

function randomSet(pools, prng, usedSpecies, usedItems, usedNicks) {
	for (let attempt = 0; attempt < 200; attempt++) {
		const sp = pools.species[prng.random(pools.species.length)];
		if (usedSpecies.has(sp.id)) continue;
		// Item: prefer this species' Mega stone half the time, else any legal item (unique per team).
		let item = '';
		const myStones = pools.megaStones.filter(i => Object.keys(i.megaStone).includes(sp.name));
		if (myStones.length && prng.random() < 0.6) {
			item = myStones[prng.random(myStones.length)].name;
		} else if (prng.random() < 0.9) {
			const cand = pools.items[prng.random(pools.items.length)];
			if (!cand.megaStone) item = cand.name;
		}
		if (item && usedItems.has(toID(item))) continue;
		const moves = [];
		const pool = [...sp.moves];
		while (moves.length < 4 && pool.length) moves.push(pool.splice(prng.random(pool.length), 1)[0]);
		let gender = '';
		if (!sp.gender) gender = prng.random() < 0.5 ? 'M' : 'F'; // gendered species: always explicit
		let name = sp.name;
		if (prng.random() < 0.5) {
			const n = NICKS[prng.random(NICKS.length)];
			if (!usedNicks.has(n)) name = n;
		}
		const set = {
			name,
			species: sp.name,
			item,
			ability: sp.abilities[prng.random(sp.abilities.length)],
			moves: moves.map(m => pools.dex.moves.get(m).name),
			nature: pools.natures[prng.random(pools.natures.length)],
			gender,
			evs: randomStatPoints(prng),
			ivs: {hp: 31, atk: 31, def: 31, spa: 31, spd: 31, spe: 31}, // champions requires all 31
			level: [50, 50, 100, 77][prng.random(4)], // Adjust Level = 50 should force 50 in battle
			shiny: prng.random() < 0.3,
			happiness: prng.random() < 0.3 ? prng.random(0, 255) : undefined,
		};
		if (prng.random() < 0.3) set.teraType = ['Fire', 'Water', 'Grass', 'Stellar', 'Fairy'][prng.random(5)];
		if (set.happiness === undefined) delete set.happiness;
		const copy = JSON.parse(JSON.stringify(set));
		const probs = pools.validator.validateSet(copy, {});
		if (probs && probs.length) continue;
		return set;
	}
	throw new Error('could not build a legal set in 200 attempts');
}

function randomTeam(pools, prng) {
	for (let attempt = 0; attempt < 50; attempt++) {
		const usedSpecies = new Set();
		const usedItems = new Set();
		const usedNicks = new Set();
		const team = [];
		for (let i = 0; i < 6; i++) {
			const set = randomSet(pools, prng, usedSpecies, usedItems, usedNicks);
			usedSpecies.add(toID(set.species));
			if (set.item) usedItems.add(toID(set.item));
			if (set.name !== set.species) usedNicks.add(set.name);
			team.push(set);
		}
		const copy = JSON.parse(JSON.stringify(team));
		const probs = pools.validator.validateTeam(copy);
		if (!probs || !probs.length) return {team, validatedCopy: copy};
	}
	throw new Error('could not build a legal team');
}

// ---------- one game ----------
async function playGame(formatid, mode, seed, teams) {
	const battleStream = new BattleStreams.BattleStream();
	const streams = BattleStreams.getPlayerStreams(battleStream);
	const prng = new PRNG(seed);
	const p1 = new RandomPlayerAI(streams.p1, {seed: prng.getSeed()});
	prng.random();
	const p2 = new RandomPlayerAI(streams.p2, {seed: prng.getSeed()});
	const errors = [];
	const rejected = [];
	for (const p of [p1, p2]) {
		p.receiveError = function (error) {
			rejected.push(error.message);
			if (error.message.startsWith('[Unavailable choice]')) return;
			throw error;
		};
	}

	// Tap the raw player/spectator streams: RandomPlayerAI consumes streams.p1/p2, so we record
	// by wrapping the AI's receive().
	const recv = {p1: [], p2: [], spectator: []};
	// In-battle (post-construction) view of each Pokemon, for fields the engine resolves itself
	// (level after Adjust Level, gender). Read from the live battle object (ground truth) on the
	// first chunk, because BattleStream destroys the battle when the game ends.
	let engineView = null;
	for (const [sid, p] of [['p1', p1], ['p2', p2]]) {
		const orig = p.receive.bind(p);
		p.receive = function (chunk) {
			if (!engineView && battleStream.battle) {
				engineView = battleStream.battle.sides.map(side => side.pokemon.map(pk => ({
					species: pk.set.species, level: pk.level, gender: pk.gender, setLevel: pk.set.level,
				})));
			}
			recv[sid].push(chunk);
			return orig(chunk);
		};
	}
	const p1done = p1.start().catch(e => errors.push('p1: ' + e.message));
	const p2done = p2.start().catch(e => errors.push('p2: ' + e.message));
	const specDone = (async () => {
		for await (const chunk of streams.spectator) recv.spectator.push(chunk);
	})();
	const omni = [];
	const omniDone = (async () => {
		for await (const chunk of streams.omniscient) omni.push(chunk);
	})();

	let fmt = formatid;
	if (mode === 'force') fmt = `${formatid}@@@!Open Team Sheets,Force Open Team Sheets`;
	const spec = {formatid: fmt, seed};
	const p1spec = {name: 'Alice', team: Teams.pack(teams[0])};
	const p2spec = {name: 'Bob', team: Teams.pack(teams[1])};
	let cmd = `>start ${JSON.stringify(spec)}\n>player p1 ${JSON.stringify(p1spec)}\n>player p2 ${JSON.stringify(p2spec)}`;
	if (mode === 'cmd') cmd += `\n>show-openteamsheets`;
	void streams.omniscient.write(cmd);

	await Promise.all([p1done, p2done, specDone, omniDone]);
	const omniLines = omni.join('\n').split('\n');
	const winLine = omniLines.find(l => l.startsWith('|win|'));
	const tie = omniLines.includes('|tie');
	const turnLines = omniLines.filter(l => l.startsWith('|turn|'));
	return {
		formatid, mode, formatUsed: fmt, seed,
		finished: !!winLine || tie, winner: winLine ? winLine.split('|')[2] : null, tie,
		turns: turnLines.length ? Number(turnLines[turnLines.length - 1].split('|')[2]) : 0, crashErrors: errors, rejectedChoices: rejected,
		engineView,
		received: {p1: recv.p1.join('\n'), p2: recv.p2.join('\n'), spectator: recv.spectator.join('\n')},
		// Showdown's own unpacking of every showteam line seen by p1 (cross-check for the Python parser)
		showdownUnpack: recv.p1.join('\n').split('\n').filter(l => l.startsWith('|showteam|')).map(l => {
			const parts = l.split('|');
			return {side: parts[2], sets: Teams.unpack(parts.slice(3).join('|'))};
		}),
	};
}

(async () => {
	const out = fs.createWriteStream(outFile);
	const summary = [];
	for (const formatid of formats) {
		const pools = buildPools(formatid);
		console.log(`${formatid}: ${pools.species.length} legal species sampled from, ${pools.items.length} items (${pools.megaStones.length} Mega stones), ${pools.natures.length} natures`);
		for (const mode of modes) {
			// Same team seeds across modes so modes are comparable game for game.
			const teamPrng = new PRNG([11, 22, 33, formats.indexOf(formatid) + 1]);
			let ok = 0;
			for (let g = 0; g < gamesPerCell; g++) {
				const a = randomTeam(pools, teamPrng);
				const b = randomTeam(pools, teamPrng);
				const seed = [g + 1, 1000 + g, 77, formats.indexOf(formatid) + 1];
				// The battle gets the validator-processed copy (as Showdown's server does: the validator
				// applies Adjust Level = 50, fills fixed genders, drops tera type in Champions). Mode
				// `cmdraw` instead passes the raw, unvalidated sets, to show what changes without it.
				const battleTeams = mode === 'cmdraw' ? [a.team, b.team] : [a.validatedCopy, b.validatedCopy];
				const r = await playGame(formatid, mode === 'cmdraw' ? 'cmd' : mode, seed, battleTeams);
				r.mode = mode;
				r.battleTeams = battleTeams;
				r.teams = [a.team, b.team];
				r.validatedTeams = [a.validatedCopy, b.validatedCopy];
				r.megaStoneIds = battleTeams.flat().map(t => toID(t.item)).filter(id => id && pools.dex.items.get(id).megaStone);
				r.game = g;
				out.write(JSON.stringify(r) + '\n');
				if (r.finished && !r.crashErrors.length) ok++;
			}
			summary.push({formatid, mode, games: gamesPerCell, finishedNoCrash: ok});
			console.log(`  mode=${mode}: ${ok}/${gamesPerCell} finished without crash`);
		}
	}
	await new Promise(res => out.end(res));
	console.log(JSON.stringify(summary));
})().catch(e => {
	console.error(e);
	process.exit(1);
});
