#!/usr/bin/env node
// Phase 0 investigation 0.3 (throwaway): count battle-mechanic events in random-vs-random games.
//
// Plays N games per format with random legal teams (champions_teams.js) and a random player that is
// MECHANIC-AGNOSTIC: whenever a move request offers ANY mechanic flag for an active slot
// (canMegaEvo, canMegaEvoX, canMegaEvoY, canUltraBurst, canZMove, canDynamax, canTerastallize),
// it uses that mechanic with probability 0.5 (at most one use of each per side per turn).
// So any mechanic the engine offers would show up in the logs.
//
// Drives Showdown's Battle object directly (synchronous); the bot reads the exact JSON request a
// player receives (|request| sideupdate), not the internal battle state.
//
// Usage: node tools/phase0/mechanic_games.js <outDir> <games> <format> [<format> ...]
'use strict';

const fs = require('fs');
const path = require('path');
const crypto = require('crypto');
const {Battle, Teams} = require('pokemon-showdown');
const {buildPools, randomTeam, STATS, PRNG, Dex} = require('./champions_teams');

const outDir = process.argv[2] || 'runs/phase-0/mechanic';
const N = Number(process.argv[3] || 1000);
const formats = process.argv.slice(4).length ? process.argv.slice(4) :
	['gen9championsvgc2026regmd', 'gen9championsvgc2026regmc'];
const TURN_CAP = 1000; // safety net only; a capped game counts as NOT finished
const MECH_KEYS = ['canMegaEvo', 'canMegaEvoX', 'canMegaEvoY', 'canUltraBurst', 'canZMove', 'canDynamax', 'canTerastallize'];
const MECH_CHOICE = {canMegaEvo: 'mega', canMegaEvoX: 'megax', canMegaEvoY: 'megay', canUltraBurst: 'ultra',
	canZMove: 'zmove', canDynamax: 'dynamax', canTerastallize: 'terastallize'};
// every log line that marks a mechanic being USED, across all generations (SIM-PROTOCOL.md):
// -mega, -terastallize, -zpower (Z-Move), -burst (Ultra Burst), -primal (Primal Reversion), and
// Dynamax, which is logged as |-start|POKEMON|Dynamax.
// |-zbroken| ("protection broken") is NOT a use event: it is also emitted by abilities that bypass
// Protect; it is counted separately and each occurrence is attributed to its cause.
const EVENT_RE = /^\|-(mega|terastallize|zpower|burst|primal)\|/;
const DYNAMAX_RE = /^\|-start\|[^|]*\|Dynamax/;
const STAT_SWAP_MOVES = ['Power Split', 'Guard Split', 'Power Trick', 'Speed Swap', 'Transform'];
fs.mkdirSync(outDir, {recursive: true});

function range(a, b) { const r = []; for (let i = a; i <= b; i++) r.push(i); return r; }

class Bot {
	constructor(seed) { this.prng = new PRNG(seed); }
	teamPreview(req) {
		const n = req.side.pokemon.length;
		const order = range(1, n);
		this.prng.shuffle(order);
		return `team ${order.slice(0, req.maxChosenTeamSize || 4).join('')}`;
	}
	forceSwitch(req) {
		const pokemon = req.side.pokemon;
		const chosen = [];
		return req.forceSwitch.map((must, i) => {
			if (!must) return 'pass';
			const can = range(1, pokemon.length).filter(j => pokemon[j - 1] &&
				(j > req.forceSwitch.length || pokemon[i].reviving) && !chosen.includes(j) &&
				!pokemon[j - 1].condition.endsWith(' fnt') === !pokemon[i].reviving);
			if (!can.length) return 'pass';
			const t = this.prng.sample(can);
			chosen.push(t);
			return `switch ${t}`;
		}).join(', ');
	}
	move(req, stats) {
		const pokemon = req.side.pokemon;
		const chosen = [];
		const usedMech = new Set();
		return req.active.map((active, i) => {
			if (pokemon[i].condition.endsWith(' fnt') || pokemon[i].commanding) return 'pass';
			const offered = MECH_KEYS.filter(k => active[k]);
			let mech = null;
			for (const k of offered) {
				if (!usedMech.has(k) && this.prng.random() < 0.5) { mech = k; break; }
			}
			let moves;
			if (mech === 'canZMove') {
				moves = range(1, active.canZMove.length).filter(j => active.canZMove[j - 1])
					.map(j => ({slot: j, target: active.canZMove[j - 1].target}));
			} else if (mech === 'canDynamax' || (active.maxMoves && !active.canDynamax)) {
				moves = active.maxMoves.maxMoves.map((m, j) => ({slot: j + 1, target: m.target, disabled: m.disabled}))
					.filter(m => !m.disabled);
			} else {
				moves = active.moves.map((m, j) => ({slot: j + 1, target: m.target, disabled: m.disabled}))
					.filter(m => !m.disabled);
			}
			const hasAlly = pokemon.length > 1 && pokemon[i ^ 1] && !pokemon[i ^ 1].condition.endsWith(' fnt');
			const f = moves.filter(m => m.target !== 'adjacentAlly' || hasAlly);
			if (f.length) moves = f;
			const switches = active.trapped ? [] : range(1, pokemon.length).filter(j => pokemon[j - 1] &&
				!pokemon[j - 1].active && !chosen.includes(j) && !pokemon[j - 1].condition.endsWith(' fnt'));
			if (switches.length && (!moves.length || this.prng.random() < 0.15)) {
				const t = this.prng.sample(switches);
				chosen.push(t);
				return `switch ${t}`;
			}
			if (!moves.length) return 'move 1'; // let the engine reject it if truly impossible
			const m = this.prng.sample(moves);
			let c = `move ${m.slot}`;
			if (req.active.length > 1) {
				if (['normal', 'any', 'adjacentFoe'].includes(m.target)) c += ` ${1 + this.prng.random(2)}`;
				if (m.target === 'adjacentAlly') c += ` -${(i ^ 1) + 1}`;
				if (m.target === 'adjacentAllyOrSelf') c += hasAlly ? ` -${1 + this.prng.random(2)}` : ` -${i + 1}`;
			}
			if (mech) {
				usedMech.add(mech);
				c += ` ${MECH_CHOICE[mech]}`;
				stats.mechChoicesMade[mech] = (stats.mechChoicesMade[mech] || 0) + 1;
			}
			return c;
		}).join(', ');
	}
	choose(req, stats) {
		if (req.teamPreview) return this.teamPreview(req);
		if (req.forceSwitch) return this.forceSwitch(req);
		return this.move(req, stats);
	}
}

/** Expected Champions stats from base stats + Stat Points + nature (level 50, IVs 31). */
function expectedStats(dex, speciesName, set) {
	const sp = dex.species.get(speciesName);
	const nature = dex.natures.get(set.nature);
	const out = {};
	for (const s of STATS) {
		const b = sp.baseStats[s];
		const e = set.evs[s] || 0;
		if (s === 'hp') { out.hp = b + e + 75; continue; }
		let v = b + e + 20;
		if (nature.plus === s) v = Math.floor(Math.floor(v * 110) / 100);
		else if (nature.minus === s) v = Math.floor(Math.floor(v * 90) / 100);
		out[s] = v;
	}
	return out;
}

function battleDexSpecies(pokemon, speciesName) { return pokemon.battle.dex.species.get(speciesName); }

function statsMismatch(dex, pokemon, speciesName) {
	const exp = expectedStats(dex, speciesName, pokemon.set);
	const bad = [];
	const expHp = battleDexSpecies(pokemon, speciesName).maxHP || exp.hp; // Shedinja: fixed 1 HP
	if (pokemon.maxhp !== expHp) bad.push(`hp ${pokemon.maxhp}!=${expHp}`);
	for (const s of STATS.slice(1)) {
		if (pokemon.storedStats[s] !== exp[s]) bad.push(`${s} ${pokemon.storedStats[s]}!=${exp[s]}`);
	}
	return bad;
}

function playGame(formatid, pools, gameIndex, stats, samples) {
	// deterministic per-game seeds: team seeds and battle seed derived from (format, game index)
	const fIdx = formats.indexOf(formatid) + 1;
	const battleSeed = [fIdx, gameIndex + 1, 0x0303, 7];
	const teamPrng = new PRNG([fIdx, gameIndex + 1, 0x7ea3, 11]);
	const teams = [randomTeam(pools, teamPrng).team, randomTeam(pools, teamPrng).team];
	const bots = {p1: new Bot([fIdx, gameIndex + 1, 1, 13]), p2: new Bot([fIdx, gameIndex + 1, 2, 17])};
	const pending = {p1: null, p2: null};
	const megaUsed = {p1: false, p2: false};
	const errors = [];
	const battle = new Battle({
		formatid, seed: battleSeed,
		send: (type, data) => {
			if (type !== 'sideupdate') return;
			const nl = data.indexOf('\n');
			const side = data.slice(0, nl);
			const body = data.slice(nl + 1);
			if (body.startsWith('|request|')) pending[side] = JSON.parse(body.slice(9));
			else if (body.startsWith('|error|')) errors.push(`${side}: ${body.slice(7)}`);
		},
	});
	battle.setPlayer('p1', {name: 'P1', team: Teams.pack(teams[0])});
	battle.setPlayer('p2', {name: 'P2', team: Teams.pack(teams[1])});
	battle.sendUpdates(); // as BattleStream does after each write: flushes log and emits requests
	const choices = []; // every choice string sent, in order, incl. rejected ones (replay source)
	// Check stats at the exact moment of Mega Evolution (before any later Power Split etc.)
	const origRunMega = battle.actions.runMegaEvo.bind(battle.actions);
	battle.actions.runMegaEvo = pokemon => {
		const r = origRunMega(pokemon);
		if (r) {
			stats.megaStatChecks++;
			const bad = statsMismatch(battle.dex, pokemon, pokemon.species.name);
			if (bad.length) stats.statMismatches.push({game: gameIndex, species: pokemon.species.name, bad, mega: true});
			const item = battle.dex.items.get(pokemon.set.item);
			if (item.megaStone?.[pokemon.set.species] !== pokemon.species.name) stats.megaItemMismatch++;
			if (!samples.megaStatExample) {
				samples.megaStatExample = {species: pokemon.set.species, mega: pokemon.species.name,
					nature: pokemon.set.nature, statPoints: pokemon.set.evs,
					baseStatsBefore: battle.dex.species.get(pokemon.set.species).baseStats,
					baseStatsMega: pokemon.species.baseStats, storedStatsAfter: {...pokemon.storedStats}, maxhp: pokemon.maxhp};
			}
		}
		return r;
	};
	let logPos = 0;
	const scanLog = () => {
		for (; logPos < battle.log.length; logPos++) {
			const m = /^\|-mega\|(p[12])/.exec(battle.log[logPos]);
			if (m) megaUsed[m[1]] = true;
		}
	};
	// stat representation check on all 12 Pokemon at battle start
	for (const side of battle.sides) {
		for (const p of side.pokemon) {
			stats.statChecks++;
			const bad = statsMismatch(battle.dex, p, p.set.species);
			if (bad.length) stats.statMismatches.push({game: gameIndex, species: p.set.species, bad});
		}
	}
	let rejected = 0;
	let crash = null;
	let decisions = 0;
	try {
		let guard = 0;
		while (!battle.ended) {
			if (battle.turn > TURN_CAP) break;
			const side = pending.p1 ? 'p1' : pending.p2 ? 'p2' : null;
			if (!side) throw new Error('no pending request but battle not ended');
			const req = pending[side];
			pending[side] = null;
			if (req.wait) continue;
			if (req.active) {
				stats.moveRequests++;
				let offeredHere = 0;
				req.active.forEach((a, i) => {
					const mon = req.side.pokemon[i];
					if (mon.condition.endsWith(' fnt') || mon.commanding) return;
					stats.activeSlotRequests++;
					const keys = Object.keys(a);
					for (const k of keys) stats.activeKeysSeen[k] = (stats.activeKeysSeen[k] || 0) + 1;
					for (const k of MECH_KEYS) {
						if (a[k]) {
							stats.mechOffered[k] = (stats.mechOffered[k] || 0) + 1;
							if (k === 'canMegaEvo') offeredHere++;
							if (k === 'canMegaEvo' && megaUsed[side]) stats.megaOfferedAfterUse++;
						}
					}
				});
				if (offeredHere === 2) stats.megaOfferedBothSlots++;
				if (offeredHere && !samples.megaRequest) samples.megaRequest = req;
				if (offeredHere === 2 && !samples.megaRequestBoth) samples.megaRequestBoth = req;
			}
			if (req.teamPreview && !samples.teamPreviewRequest) samples.teamPreviewRequest = req;
			let choice = bots[side].choose(req, stats);
			decisions++;
			const before = errors.length;
			choices.push(`${side} ${choice}`);
			let ok = battle.choose(side, choice);
			battle.sendUpdates();
			let tries = 0;
			while (!ok && tries < 5) {
				rejected++;
				const errText = errors.slice(before).join(' / ');
				const cat = errText.replace(/^p[12]: /, '').replace(/:.*?(trapped|disabled|target|mega|evolve)/i, ': ... $1')
					.replace(/Your .*? /, '').slice(0, 90);
				stats.rejectedByType[cat] = (stats.rejectedByType[cat] || 0) + 1;
				if (/mega|evolve|tera|dynamax|z-move|ultra/i.test(errText)) stats.rejectedMechanic++;
				stats.rejectedSamples.length < 40 && stats.rejectedSamples.push({game: gameIndex, side, choice, err: errors.slice(before),
					reqFlags: (req.active || []).map(a => Object.keys(a).filter(k => k !== 'moves'))});
				const r2 = pending[side] || req;
				pending[side] = null;
				choice = bots[side].choose(r2, stats);
				choices.push(`${side} ${choice}`);
				ok = battle.choose(side, choice);
				battle.sendUpdates();
				tries++;
			}
			if (!ok) throw new Error(`could not make a valid choice for ${side}: ${errors.slice(before).join(' / ')}`);
			scanLog();
			if (++guard > 100000) throw new Error('loop guard');
		}
	} catch (e) {
		crash = String(e && e.stack || e);
	}
	// count mechanic events in the omniscient log; skip the secret copy after |split|
	const events = {};
	const megaPerSide = {p1: 0, p2: 0};
	const lines = battle.log;
	for (let i = 0; i < lines.length; i++) {
		if (lines[i].startsWith('|split|')) { i++; continue; }
		const l = lines[i];
		if (DYNAMAX_RE.test(l)) events.dynamax = (events.dynamax || 0) + 1;
		if (/^\|detailschange\|.*tera:/.test(l)) stats.otherMechanicLines.push({game: gameIndex, line: l});
		if (l.startsWith('|-zbroken|')) {
			const prev = lines[i - 1] || '';
			const cause = prev.startsWith('|-ability|') ? `ability: ${prev.split('|')[3]}` : `other: ${prev}`;
			stats.zbrokenCauses[cause] = (stats.zbrokenCauses[cause] || 0) + 1;
			events.zbroken_protectBroken = (events.zbroken_protectBroken || 0) + 1;
			continue;
		}
		const m = EVENT_RE.exec(l);
		if (!m) continue;
		events[m[1]] = (events[m[1]] || 0) + 1;
		if (m[1] === 'mega') {
			megaPerSide[l.slice(7, 9)]++;
			if (!samples.megaLogLines) samples.megaLogLines = lines.slice(Math.max(0, i - 3), i + 6);
		} else {
			stats.otherMechanicLines.push({game: gameIndex, line: l});
		}
	}
	for (const mv of STAT_SWAP_MOVES) {
		if (lines.some(l => l.includes(`|${mv}|`))) stats.gamesWithStatSwapMoves[mv] = (stats.gamesWithStatSwapMoves[mv] || 0) + 1;
	}
	const winLine = lines.find(l => l.startsWith('|win|'));
	const tie = lines.includes('|tie');
	return {
		game: gameIndex, formatid, seed: battleSeed,
		finished: !!winLine || tie, winner: winLine ? winLine.split('|')[2] : null, tie,
		turns: battle.turn, decisions, rejected, crash, events, megaPerSide,
		megaHolders: teams.map(t => t.filter(s => battle.dex.items.get(s.item).megaStone).length),
		teams: teams.map(t => Teams.pack(t)), choices,
		// hash of the full omniscient log minus wall-clock |t:| lines, for exact replay comparison
		logHash: crypto.createHash('sha256').update(lines.filter(l => !l.startsWith('|t:|')).join('\n')).digest('hex'),
	};
}

const summary = {
	// the pinned spec from the project's package.json (commit hash), and the engine's package version
	showdownSpec: require(path.join(__dirname, '..', '..', 'package.json')).dependencies['pokemon-showdown'],
	showdownVersion: require('pokemon-showdown/package.json').version,
	formats: {},
};
for (const formatid of formats) {
	const t0 = Date.now();
	const pools = buildPools(formatid);
	const stats = {
		moveRequests: 0, activeSlotRequests: 0, activeKeysSeen: {}, mechOffered: {}, mechChoicesMade: {},
		megaOfferedAfterUse: 0, megaOfferedBothSlots: 0, statChecks: 0, megaStatChecks: 0, statMismatches: [],
		megaItemMismatch: 0, otherMechanicLines: [], rejectedSamples: [], rejectedByType: {}, rejectedMechanic: 0,
		zbrokenCauses: {}, gamesWithStatSwapMoves: {},
	};
	const samples = {};
	const out = fs.createWriteStream(path.join(outDir, `${formatid}.games.jsonl`));
	const agg = {games: 0, finished: 0, wins: 0, ties: 0, crashes: 0, rejected: 0, turnCapped: 0, turns: [],
		decisions: 0, events: {}, gamesWithMega: 0, gamesWithMegaBothSides: 0, maxMegaPerSidePerGame: 0,
		megaHoldersPerTeam: {}};
	for (let g = 0; g < N; g++) {
		const r = playGame(formatid, pools, g, stats, samples);
		out.write(JSON.stringify(r) + '\n');
		agg.games++;
		if (r.finished) agg.finished++;
		if (r.winner) agg.wins++;
		if (r.tie) agg.ties++;
		if (r.crash) agg.crashes++;
		if (!r.finished && !r.crash) agg.turnCapped++;
		agg.rejected += r.rejected;
		agg.turns.push(r.turns);
		agg.decisions += r.decisions;
		for (const [k, v] of Object.entries(r.events)) agg.events[k] = (agg.events[k] || 0) + v;
		if (r.events.mega) agg.gamesWithMega++;
		if (r.megaPerSide.p1 && r.megaPerSide.p2) agg.gamesWithMegaBothSides++;
		agg.maxMegaPerSidePerGame = Math.max(agg.maxMegaPerSidePerGame, r.megaPerSide.p1, r.megaPerSide.p2);
		for (const h of r.megaHolders) agg.megaHoldersPerTeam[h] = (agg.megaHoldersPerTeam[h] || 0) + 1;
		if (r.crash && !agg.firstCrash) agg.firstCrash = r.crash;
	}
	out.end();
	const turns = agg.turns.sort((a, b) => a - b);
	agg.turnsMean = turns.reduce((a, b) => a + b, 0) / turns.length;
	agg.turnsMedian = turns[Math.floor(turns.length / 2)];
	agg.turnsMax = turns[turns.length - 1];
	delete agg.turns;
	summary.formats[formatid] = {
		pools: {species: pools.species.length, items: pools.items.length,
			megaCapableSpecies: Object.keys(pools.megaStones).length,
			megaStones: [...new Set(Object.values(pools.megaStones).flat())].length,
			megaStoneMap: pools.megaStones},
		agg, stats, wallSeconds: (Date.now() - t0) / 1000,
	};
	fs.writeFileSync(path.join(outDir, `${formatid}.samples.json`), JSON.stringify(samples, null, 1));
	console.log(`${formatid}: games=${agg.games} finished=${agg.finished} ties=${agg.ties} crashes=${agg.crashes} ` +
		`rejected=${agg.rejected} capped=${agg.turnCapped} events=${JSON.stringify(agg.events)} ` +
		`offered=${JSON.stringify(stats.mechOffered)} made=${JSON.stringify(stats.mechChoicesMade)} ` +
		`statMismatches=${stats.statMismatches.length}/${stats.statChecks}+${stats.megaStatChecks} ` +
		`megaAfterUse=${stats.megaOfferedAfterUse} ${(Date.now() - t0) / 1000}s`);
}
fs.writeFileSync(path.join(outDir, 'summary.json'), JSON.stringify(summary, null, 1));
