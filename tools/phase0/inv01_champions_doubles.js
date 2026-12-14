#!/usr/bin/env node
// Phase 0, investigation 0.1 (throwaway measurement script, not product code).
//
// Subcommands:
//   formats <outFile>
//       Lists every format in the pinned Showdown whose id or name contains "champions",
//       read only from Showdown's own format data (Dex.formats + Dex.formats.getRuleTable):
//       game type, team size, bring/pick counts, best-of, resolved rules, bans.
//   games <formatid> <nGames> <masterSeed> <outDir> [requestOnly|trueLegal]
//       Plays nGames random-vs-random games in one format and writes
//       <outDir>/<formatid>.summary.json and <outDir>/<formatid>.games.jsonl.gz
//       (one line per game: seeds, packed teams, every choice sent, full omniscient log).
//       requestOnly (attempt 1): the player sees only Showdown's request. trueLegal (attempt 2):
//       the player also reads the battle's true trapped/disabled state (see applyTrueLegality).
//   selftest
//       Negative control: one invalid choice must be counted as rejected and the game as unfinished.
//
// Random player: Showdown's own RandomPlayerAI (sim/tools/random-player-ai), subclassed only to
//   (a) count every rejected choice, (b) pick a uniformly random team-preview order (the stock AI
//   sends "default"), (c) record the choices it sends. Options: move=0.8 (so it switches ~20% of
//   the time when it can; the stock default 1.0 never switches voluntarily), mega=0.5 (so the
//   format's mechanic is exercised; the stock default 0 never uses it).
//
// Teams: formats with their own generator (random doubles, Roster Ranch Rumble) use it (the sim
//   generates the team, as on the server). Every other format gets teams assembled from Showdown's own Champions
//   set generators (Random Doubles sets + Roster Ranch Rumble rental sets), keeping only sets
//   that pass the format's TeamValidator.validateSet, enforcing Species Clause and Item Clause,
//   and then requiring TeamValidator.validateTeam on the team to return no problems; the
//   validator's in-place output (as the server uses it) is what the battle receives, and it must
//   re-validate with zero problems.
'use strict';

const fs = require('fs');
const path = require('path');
const zlib = require('zlib');
const {Dex, Teams, TeamValidator, PRNG} = require('pokemon-showdown');
const BattleStreams = require('pokemon-showdown/dist/sim/battle-stream');
const {RandomPlayerAI} = require('pokemon-showdown/dist/sim/tools/random-player-ai');

const WATCHDOG_MS = 60_000;

function championsFormats() {
	return Dex.formats.all().filter(f => /champions/i.test(f.id) || /champions/i.test(f.name));
}

function formatInfo(f) {
	let rt = null;
	let rtError = null;
	try {
		rt = Dex.formats.getRuleTable(f);
	} catch (e) {
		rtError = String(e && e.message || e);
	}
	const rules = [];
	const bans = [];
	const unbans = [];
	const restrictions = [];
	if (rt) {
		for (const [k, v] of rt) {
			const entry = v ? `${k} (via ${v})` : k;
			if (k.startsWith('-')) bans.push(entry);
			else if (k.startsWith('+')) unbans.push(entry);
			else if (k.startsWith('*')) restrictions.push(entry);
			else if (!k.startsWith('!')) rules.push(entry);
		}
	}
	const valueRules = rt ? Object.fromEntries(rt.valueRules) : null;
	return {
		id: f.id,
		name: f.name,
		gameType: f.gameType || 'singles',
		mod: f.mod,
		section: f.section,
		teamGenerator: f.team || null,
		searchShow: f.searchShow !== false,
		bestOfDefault: !!f.bestOfDefault,
		bestOf: valueRules ? (valueRules.bestof || null) : null,
		minTeamSize: rt ? rt.minTeamSize : null,
		maxTeamSize: rt ? rt.maxTeamSize : null,
		pickedTeamSize: rt ? (rt.pickedTeamSize ?? null) : null,
		adjustLevel: rt ? rt.adjustLevel : null,
		teamPreview: rt ? rt.has('teampreview') : null,
		openTeamSheets: rt ? (rt.has('openteamsheets') ? 'opt-in (Open Team Sheets)' :
			rt.has('forceopenteamsheets') ? 'forced (Force Open Team Sheets)' : 'no') : null,
		ruleset: f.ruleset,
		banlist: f.banlist,
		restricted: f.restricted,
		unbanlist: f.unbanlist,
		resolvedRules: rules,
		resolvedBans: bans,
		resolvedUnbans: unbans,
		resolvedRestrictions: restrictions,
		valueRules,
		ruleTableError: rtError,
	};
}

// ---------------------------------------------------------------- random player
class CountingRandomAI extends RandomPlayerAI {
	constructor(stream, opts) {
		super(stream, opts);
		this.rejected = [];
		this.sent = [];
		this.requests = 0;
		this.mechanicFlags = {canMegaEvo: 0, canTerastallize: 0, canDynamax: 0, canZMove: 0, canUltraBurst: 0};
		this.trueLegal = !!opts.trueLegal;
		this.getBattle = opts.getBattle;
		this.patched = {trapped: 0, disabled: 0};
	}
	receiveError(error) {
		this.rejected.push(error.message);
		// Same behaviour as the stock AI: an [Unavailable choice] gets a follow-up request.
		if (error.message.startsWith('[Unavailable choice]')) return;
		throw error;
	}
	receiveRequest(request) {
		if (!request.wait) this.requests++;
		if (request.active) {
			for (const a of request.active) {
				for (const k of Object.keys(this.mechanicFlags)) if (a[k]) this.mechanicFlags[k]++;
			}
			if (this.trueLegal) this.applyTrueLegality(request);
		}
		super.receiveRequest(request);
	}
	// "trueLegal" player mode (attempt 2). Showdown deliberately hides some facts from the request of
	// the last active Pokemon (sim/pokemon.ts getMoveRequestData/getMoves: trapped = 'hidden', a move
	// disabled = 'hidden', e.g. an unrevealed Shadow Tag / Arena Trap / Magnet Pull or Imprison), and
	// answers a choice that runs into them with "[Unavailable choice]" plus a corrected request.
	// In this mode the random player reads the true trapped/disabled state from the in-process battle
	// object, so it samples only from choices Showdown will accept. Every rejection is still counted.
	applyTrueLegality(request) {
		const battle = this.getBattle && this.getBattle();
		if (!battle) return;
		const side = battle.sides.find(sd => sd.id === request.side.id);
		if (!side) return;
		request.active.forEach((a, i) => {
			const pokemon = side.active[i];
			if (!pokemon) return;
			if (pokemon.trapped && !a.trapped) {
				a.trapped = true;
				delete a.maybeTrapped;
				this.patched.trapped++;
			}
			if (a.moves && !a.maxMoves) {
				const trulyDisabled = a.moves.map(m => {
					if (m.disabled) return true;
					const slot = pokemon.moveSlots.find(ms => ms.id === m.id);
					return !!(slot && slot.disabled);
				});
				const newlyDisabled = trulyDisabled.filter((d, j) => d && !a.moves[j].disabled).length;
				// If every move is truly disabled Showdown turns any move choice into Struggle, so leave it.
				if (newlyDisabled && trulyDisabled.some(d => !d)) {
					a.moves.forEach((m, j) => { if (trulyDisabled[j]) m.disabled = true; });
					this.patched.disabled += newlyDisabled;
				}
			}
		});
	}
	choose(choice) {
		this.sent.push(choice);
		super.choose(choice);
	}
	chooseTeamPreview(team) {
		const order = team.map((_, i) => i + 1);
		this.prng.shuffle(order);
		return `team ${order.join(',')}`;
	}
}

// ---------------------------------------------------------------- legal team builder
class LegalTeamBuilder {
	constructor(formatid, prng) {
		this.formatid = formatid;
		this.format = Dex.formats.get(formatid);
		this.dex = Dex.forFormat(this.format);
		this.validator = new TeamValidator(formatid);
		this.ruleTable = Dex.formats.getRuleTable(this.format);
		this.size = this.ruleTable.minTeamSize > 0 ? Math.max(this.ruleTable.minTeamSize, 6) : 6;
		if (this.size > this.ruleTable.maxTeamSize) this.size = this.ruleTable.maxTeamSize;
		this.prng = prng;
		this.sources = [
			Teams.getGenerator('gen9championsrandomdoublesbattle', seedFrom(prng)),
			Teams.getGenerator('gen9championsrosterranchrumble', seedFrom(prng)),
		];
		this.pool = [];
		this.validCache = new Map();
		this.stats = {candidateSets: 0, setsRejected: 0, teamsRejected: 0, teamsBuilt: 0};
		this.sourceTurn = 0;
	}
	refill() {
		const gen = this.sources[this.sourceTurn++ % this.sources.length];
		const sets = gen.getTeam();
		for (const s of sets) this.pool.push(s);
		this.prng.shuffle(this.pool);
	}
	setOk(set) {
		const key = JSON.stringify(set);
		if (this.validCache.has(key)) return this.validCache.get(key);
		const problems = this.validator.validateSet(JSON.parse(key), {});
		const ok = !problems || problems.length === 0;
		this.validCache.set(key, ok);
		return ok;
	}
	build() {
		for (let attempt = 0; attempt < 1000; attempt++) {
			const team = [];
			const nums = new Set();
			const items = new Set();
			let guard = 0;
			while (team.length < this.size) {
				if (!this.pool.length) this.refill();
				if (++guard > 10000) throw new Error(`cannot fill a legal team for ${this.formatid}`);
				const set = this.pool.pop();
				this.stats.candidateSets++;
				const species = this.dex.species.get(set.species);
				const itemId = this.dex.toID(set.item);
				if (!species.exists || nums.has(species.num) || (itemId && items.has(itemId)) || !this.setOk(set)) {
					this.stats.setsRejected++;
					continue;
				}
				nums.add(species.num);
				if (itemId) items.add(itemId);
				const copy = JSON.parse(JSON.stringify(set));
				delete copy.role;
				delete copy.speciesId;
				team.push(copy);
			}
			// As Showdown's server does (server/team-validator-async.ts): validate the parsed team in
			// place and hand the validator's output to the battle (e.g. Adjust Level = 50 is applied here).
			const validated = JSON.parse(JSON.stringify(team));
			const problems = this.validator.validateTeam(validated);
			if (problems && problems.length) {
				this.stats.teamsRejected++;
				continue;
			}
			// The team the battle receives must itself re-validate with zero problems.
			const again = this.validator.validateTeam(JSON.parse(JSON.stringify(validated)));
			if (again && again.length) throw new Error(`validated team fails re-validation: ${again.join('; ')}`);
			this.stats.teamsBuilt++;
			return validated;
		}
		throw new Error(`no legal team after 1000 attempts for ${this.formatid}`);
	}
}

// ---------------------------------------------------------------- one game
async function playGame(formatid, battleSeed, p1Seed, p2Seed, teams, teamSeeds, P1Class = CountingRandomAI,
	watchdogMs = WATCHDOG_MS, mode = 'requestOnly') {
	const battleStream = new BattleStreams.BattleStream();
	const streams = BattleStreams.getPlayerStreams(battleStream);
	const common = {move: 0.8, mega: 0.5, trueLegal: mode === 'trueLegal', getBattle: () => battleStream.battle};
	const p1 = new P1Class(streams.p1, {...common, seed: p1Seed});
	const p2 = new CountingRandomAI(streams.p2, {...common, seed: p2Seed});
	const crashErrors = [];
	const p1done = p1.start().catch(e => crashErrors.push('p1 player: ' + (e && e.message)));
	const p2done = p2.start().catch(e => crashErrors.push('p2 player: ' + (e && e.message)));

	const spec = {formatid, seed: battleSeed};
	// For formats with their own team generator the player spec carries a team seed, so the
	// generated team is reproducible (without one Showdown draws a fresh random seed).
	const p1spec = teams ? {name: 'Bot 1', team: Teams.pack(teams[0])} : {name: 'Bot 1', seed: teamSeeds[0]};
	const p2spec = teams ? {name: 'Bot 2', team: Teams.pack(teams[1])} : {name: 'Bot 2', seed: teamSeeds[1]};
	const t0 = process.hrtime.bigint();
	void streams.omniscient.write(
		`>start ${JSON.stringify(spec)}\n>player p1 ${JSON.stringify(p1spec)}\n>player p2 ${JSON.stringify(p2spec)}`
	);

	const out = {
		winner: null, tie: false, turns: 0, teamPreview: false, bigerrors: [], errorLines: [],
		mechanicEvents: {}, log: [],
	};
	const reader = (async () => {
		try {
			for await (const chunk of streams.omniscient) {
				for (const line of chunk.split('\n')) {
					out.log.push(line);
					if (line.startsWith('|turn|')) out.turns = Number(line.split('|')[2]);
					else if (line.startsWith('|win|')) out.winner = line.split('|')[2];
					else if (line === '|tie') out.tie = true;
					else if (line.startsWith('|teampreview')) out.teamPreview = true;
					else if (line.startsWith('|bigerror|')) out.bigerrors.push(line);
					else if (line.startsWith('|error|')) out.errorLines.push(line);
					const m = /^\|-(mega|terastallize|dynamax|zpower|burst|primal)\|/.exec(line);
					if (m) out.mechanicEvents[m[1]] = (out.mechanicEvents[m[1]] || 0) + 1;
				}
			}
		} catch (e) {
			crashErrors.push('battle stream: ' + (e && e.stack || e));
		}
		return 'done';
	})();
	let timer;
	const watchdog = new Promise(resolve => { timer = setTimeout(() => resolve('hang'), watchdogMs); });
	const status = await Promise.race([reader, watchdog]);
	clearTimeout(timer);
	if (status === 'hang') {
		try { void streams.omniscient.writeEnd(); } catch {}
	} else {
		await Promise.race([Promise.all([p1done, p2done]), new Promise(r => setTimeout(r, 2000))]);
	}
	const ms = Number(process.hrtime.bigint() - t0) / 1e6;
	let packedTeams = teams ? [Teams.pack(teams[0]), Teams.pack(teams[1])] : null;
	if (!teams && battleStream.battle?.sides?.every(sd => sd?.team)) {
		packedTeams = battleStream.battle.sides.map(sd => Teams.pack(sd.team));
	}
	return {
		formatid, battleSeed, p1Seed, p2Seed, teamSeeds: teams ? null : teamSeeds,
		packedTeams,
		winner: out.winner, tie: out.tie, turns: out.turns, teamPreview: out.teamPreview,
		hang: status === 'hang',
		finished: status !== 'hang' && (!!out.winner || out.tie),
		turnLimitTie: out.tie && out.turns >= 1000,
		rejectedChoices: [...p1.rejected.map(m => 'p1: ' + m), ...p2.rejected.map(m => 'p2: ' + m)],
		crashErrors,
		bigerrors: out.bigerrors,
		errorLines: out.errorLines,
		mechanicEvents: out.mechanicEvents,
		mechanicFlags: [p1.mechanicFlags, p2.mechanicFlags],
		requests: p1.requests + p2.requests,
		patchedHiddenTrapped: p1.patched.trapped + p2.patched.trapped,
		patchedHiddenDisabled: p1.patched.disabled + p2.patched.disabled,
		choices: {p1: p1.sent, p2: p2.sent},
		wallMs: Math.round(ms * 10) / 10,
		log: out.log,
	};
}

function seedFrom(prng) {
	// a fresh 128-bit seed for Showdown's default (sodium/ChaCha20) PRNG, drawn from the master PRNG
	let hex = '';
	for (let i = 0; i < 8; i++) hex += prng.random(65536).toString(16).padStart(4, '0');
	return `sodium,${hex}`;
}

async function runGames(formatid, n, masterSeed, outDir, mode) {
	const format = Dex.formats.get(formatid);
	if (!format.exists) throw new Error(`unknown format ${formatid}`);
	fs.mkdirSync(outDir, {recursive: true});
	const master = new PRNG(masterSeed);
	const needsTeams = !format.team;
	const builder = needsTeams ? new LegalTeamBuilder(formatid, new PRNG(seedFrom(master))) : null;
	const gz = zlib.createGzip();
	const file = fs.createWriteStream(path.join(outDir, `${formatid}.games.jsonl.gz`));
	gz.pipe(file);

	const agg = {
		formatid, games: n, masterSeed, playerMode: mode, patchedHiddenTrapped: 0, patchedHiddenDisabled: 0, finished: 0, winnerP1: 0, winnerP2: 0, ties: 0, turnLimitTies: 0,
		hangs: 0, crashes: 0, gamesWithRejected: 0, rejectedChoices: 0, rejectedSamples: [],
		crashSamples: [], bigerrorLines: 0, bigerrorSamples: [], errorLines: 0, teamPreviewGames: 0,
		turns: [], wallMs: [], requests: 0, mechanicEvents: {}, mechanicFlagRequests: {},
		gamesWithMechanicEvent: 0,
	};
	const tStart = Date.now();
	for (let i = 0; i < n; i++) {
		const battleSeed = seedFrom(master);
		const p1Seed = seedFrom(master);
		const p2Seed = seedFrom(master);
		const teamSeeds = [seedFrom(master), seedFrom(master)];
		const teams = needsTeams ? [builder.build(), builder.build()] : null;
		const r = await playGame(formatid, battleSeed, p1Seed, p2Seed, teams, teamSeeds, CountingRandomAI, WATCHDOG_MS, mode);
		r.index = i;
		if (r.finished) agg.finished++;
		if (r.winner === 'Bot 1') agg.winnerP1++;
		if (r.winner === 'Bot 2') agg.winnerP2++;
		if (r.tie) agg.ties++;
		if (r.turnLimitTie) agg.turnLimitTies++;
		if (r.hang) agg.hangs++;
		if (r.crashErrors.length) {
			agg.crashes++;
			if (agg.crashSamples.length < 10) agg.crashSamples.push({index: i, battleSeed, errors: r.crashErrors});
		}
		if (r.rejectedChoices.length) {
			agg.gamesWithRejected++;
			agg.rejectedChoices += r.rejectedChoices.length;
			if (agg.rejectedSamples.length < 10) agg.rejectedSamples.push({index: i, battleSeed, rejected: r.rejectedChoices});
		}
		// The "auto-tie at turn 1000" warning (Endless Battle Clause) is a bigerror line too; keep it apart.
		const realBig = r.bigerrors.filter(l => !/auto-tie/.test(l));
		agg.bigerrorLines += realBig.length;
		if (realBig.length && agg.bigerrorSamples.length < 10) agg.bigerrorSamples.push({index: i, lines: realBig});
		agg.errorLines += r.errorLines.length;
		if (r.teamPreview) agg.teamPreviewGames++;
		agg.turns.push(r.turns);
		agg.wallMs.push(r.wallMs);
		agg.requests += r.requests;
		agg.patchedHiddenTrapped += r.patchedHiddenTrapped;
		agg.patchedHiddenDisabled += r.patchedHiddenDisabled;
		if (Object.keys(r.mechanicEvents).length) agg.gamesWithMechanicEvent++;
		for (const [k, v] of Object.entries(r.mechanicEvents)) agg.mechanicEvents[k] = (agg.mechanicEvents[k] || 0) + v;
		for (const f of r.mechanicFlags) {
			for (const [k, v] of Object.entries(f)) agg.mechanicFlagRequests[k] = (agg.mechanicFlagRequests[k] || 0) + v;
		}
		gz.write(JSON.stringify(r) + '\n');
	}
	gz.end();
	await new Promise(res => file.on('finish', res));
	agg.elapsedS = (Date.now() - tStart) / 1000;
	agg.teamBuilder = builder ? builder.stats : 'format generator';
	const sorted = [...agg.turns].sort((a, b) => a - b);
	agg.turnStats = {
		min: sorted[0], median: sorted[Math.floor(sorted.length / 2)], mean: sorted.reduce((a, b) => a + b, 0) / sorted.length,
		p99: sorted[Math.floor(sorted.length * 0.99)], max: sorted[sorted.length - 1],
	};
	const w = [...agg.wallMs].sort((a, b) => a - b);
	agg.wallMsStats = {median: w[Math.floor(w.length / 2)], mean: w.reduce((a, b) => a + b, 0) / w.length, max: w[w.length - 1]};
	delete agg.turns;
	delete agg.wallMs;
	fs.writeFileSync(path.join(outDir, `${formatid}.summary.json`), JSON.stringify(agg, null, 1));
	const pass = agg.finished === n && agg.crashes === 0 && agg.rejectedChoices === 0 && agg.hangs === 0;
	console.log(`${formatid}: finished ${agg.finished}/${n}, crashes ${agg.crashes}, hangs ${agg.hangs}, ` +
		`rejected ${agg.rejectedChoices}, ties ${agg.ties}, mega events ${agg.mechanicEvents.mega || 0}, ` +
		`${agg.elapsedS.toFixed(1)} s -> ${pass ? 'PASS' : 'FAIL'}`);
	return pass;
}

// Negative control: a player that sends one invalid choice must be counted as a rejected choice
// and the game must not be counted as finished (the stock AI throws on it, so the game stalls
// and the watchdog fires). Shows the counters can detect the failures the trust check is about.
class BadChoiceAI extends CountingRandomAI {
	receiveRequest(request) {
		if (request.active && !this.didBad) {
			this.didBad = true;
			this.requests++;
			this.choose('move 9, move 9');
			return;
		}
		super.receiveRequest(request);
	}
}

async function selftest() {
	const r = await playGame('gen9championsrandomdoublesbattle', 'sodium,00000000000000000000000000000002',
		'sodium,00000000000000000000000000000003', 'sodium,00000000000000000000000000000004', null,
		['sodium,00000000000000000000000000000005', 'sodium,00000000000000000000000000000006'], BadChoiceAI, 3000);
	const ok = r.rejectedChoices.length >= 1 && !r.finished;
	console.log(`selftest: rejected=${r.rejectedChoices.length} (${r.rejectedChoices[0]}), finished=${r.finished}, ` +
		`hang=${r.hang}, crashErrors=${r.crashErrors.length} -> ${ok ? 'detector works' : 'DETECTOR BROKEN'}`);
	return ok;
}

(async () => {
	const [cmd, ...args] = process.argv.slice(2);
	if (cmd === 'selftest') process.exit((await selftest()) ? 0 : 1);
	if (cmd === 'formats') {
		const out = args[0];
		const list = championsFormats().map(formatInfo);
		fs.mkdirSync(path.dirname(out), {recursive: true});
		fs.writeFileSync(out, JSON.stringify({totalFormats: Dex.formats.all().length, champions: list}, null, 1));
		console.log(`champions formats: ${list.length} of ${Dex.formats.all().length}`);
	} else if (cmd === 'games') {
		const [formatid, n, masterSeed, outDir, mode = 'requestOnly'] = args;
		if (!['requestOnly', 'trueLegal'].includes(mode)) throw new Error(`bad player mode ${mode}`);
		const ok = await runGames(formatid, Number(n), masterSeed, outDir, mode);
		process.exit(ok ? 0 : 1);
	} else {
		console.error('usage: inv01_champions_doubles.js formats <outFile> | selftest | games <formatid> <n> <masterSeed> <outDir> [requestOnly|trueLegal]');
		process.exit(2);
	}
})().catch(e => {
	console.error(e && e.stack || e);
	process.exit(3);
});
