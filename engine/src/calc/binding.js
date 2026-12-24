'use strict';
// Loads the fact calculator: the napi-rs native addon built from calc/ (decisions.md, "Phase 3 binding: napi-rs
// native addon"; checks 3.17d, 3.17e, 3.19a, 3.19b, 3.21). The calculator runs inside the calling Node process
// (a simulator worker); nothing is sent to another process.
//
//   load({mode = 'production', addonPath = DEFAULT_ADDON, manifestPath = MANIFEST_PATH, planted = false}) -> calc
//     Checks, in this order; the first failure throws CalcLoadError with .code:
//       'ADDON'     the addon file is missing or cannot be loaded (message names the path);
//       'MANIFEST'  mode 'production': calc/manifest.json is missing, unreadable, or does not match the
//                   installed Showdown (commit and every file's sha256) or the addon's build hash;
//                   mode 'verify' (Phase 3 harnesses only): the installed Showdown does not match the port list
//                   calc/data/sources.json;
//       'BUILD'     the addon's build hash is not the one expected: in 'verify' mode the source tree's
//                   (engine/src/calc/buildhash.js; the planted addon's is plantedHash of it), in 'production'
//                   mode the manifest's; or the addon decodes a different input layout than pack.js writes.
//     planted: true loads the separate planted-errors addon (3.13b; 'verify' mode only).
//   calc.binding === 'napi-rs'; calc.buildHash(); calc.planted; calc.mode; calc.addonPath
//   calc.damage(input, {attacker, target, move, hit = 1}) -> {kind, rolls, critRolls, dealt, critDealt, typeMod,
//       accuracy, notComputed}   input: the state reader's output (engine/src/calc/state.js); slots 'p1a', 'p2b', ...
//       notComputed is false for an exact answer, {cause} otherwise [C12]; a marked answer has kind, rolls,
//       critRolls, typeMod and accuracy null. accuracy: an integer, true (no roll, hits) or false (no roll, misses).
//       dealt / critDealt (U8, 3.2c): the 16 values after Showdown's damage step (Battle.spreadDamage: at least 1,
//       the Damage event, the cap at the target's HP), for kind 'damage' when the target's exact HP is in the
//       input; null otherwise. hit: which hit of a multi-hit move (move.hit).
//   calc.damagePacked(packed, requestInts)   the same from an already packed input (pack.packState)
//   calc.speeds(input) -> {notComputed: {cause}} | speeds (filled by the speed unit)
//   calc.speedsPacked(packed)   the same from an already packed input (U12: the fact path packs each input once)
//   calc.speedsGuessesPacked(packed, side, index, [[hp, atk, def, spa, spd, spe], ...]) -> [speeds answer, ...]
//       (U12) the answers with that Pokémon's stats set to each guess in turn (the same as speeds on each guessed
//       input; one call for every guess of a pair)
//   calc.decodeInput(input) -> the input as the Rust side decoded it (tests)
//   (U11) calc.loadBuckets(json), calc.hiddenPair(input, request, {row, which, range, band}),
//     calc.hiddenPairPacked(packed, requestInts, opts), calc.narrowHitPacked(packed, requestInts, row, remaining,
//     observation), calc.bucketMemberStats(row, species), calc.spreadStats(species, nature, sp): see odds.js
//   calc.narrowOrderPacked(packed, {hiddenSlot, hiddenMove, hiddenIndex, mySlot, myMove, hiddenFirst}, {lens, stats},
//     remaining) -> {speeds, kept}: the order observation's walk in one call (narrow.js observeOrder); {lens, stats}:
//     odds.memberStatsFlat; speeds: how many distinct Speeds were asked; kept: true or false per remaining bucket
//   (U12) calc.loadFactData(json, names, offsets, weights), calc.factsPacked(packed, opts) -> {text, rows, notComputed,
//     illusion}, calc.factPairPacked(packed, requestInts, opts), calc.whatIfInputPacked(packed, whatIfInts),
//     calc.koExact(damaging, multi, dealt, critDealt, hp): see engine/src/calc/index.js
//   calc.registry() -> the ported-handler registry
//   calc.plants() -> [{id, description}] the planted errors compiled in ([] on the production build)
//   calc.setPlant(id)   switches on planted error `id` alone (0 = none); throws on the production build (3.13b)
//   loadAddon({addonPath?, checkBuild?}) -> the raw addon (the generator's registry read; no Showdown check)
//   CalcLoadError, DEFAULT_ADDON, PLANTED_ADDON

const fs = require('node:fs');
const path = require('node:path');
const pack = require('./pack');
const {buildHash: sourceBuildHash, plantedHash} = require('./buildhash');
const {checkManifest, SOURCES_PATH, MANIFEST_PATH, ROOT} = require('./manifest');

const DEFAULT_ADDON = path.join(ROOT, 'calc/target/release/vespasian_calc.node');
const PLANTED_ADDON = path.join(ROOT, 'calc/target/release/vespasian_calc_planted.node');
const MODES = new Set(['production', 'verify']);

class CalcLoadError extends Error {
	constructor(code, message) {
		super(`fact calculator not loaded (${code}): ${message}`);
		this.name = 'CalcLoadError';
		this.code = code;
	}
}

function readJson(p, code, what) {
	if (!fs.existsSync(p)) throw new CalcLoadError(code, `${what} ${p} does not exist`);
	try {
		return JSON.parse(fs.readFileSync(p, 'utf8'));
	} catch (e) {
		throw new CalcLoadError(code, `${what} ${p} could not be read: ${e.message}`);
	}
}

function requireAddon(addonPath) {
	if (!fs.existsSync(addonPath)) {
		throw new CalcLoadError('ADDON', `the addon ${addonPath} does not exist (build it with python -m vespasian.calc.build)`);
	}
	try {
		// eslint-disable-next-line import/no-dynamic-require
		return require(addonPath);
	} catch (e) {
		throw new CalcLoadError('ADDON', `the addon ${addonPath} could not be loaded: ${e.message}`);
	}
}

/** The addon decodes exactly the layout pack.js writes (same version, dictionary and schema). */
function checkLayout(addon) {
	const theirs = JSON.parse(addon.layout());
	const ours = {version: pack.LAYOUT.version, dictSha256: pack.LAYOUT.dictSha256, schema: pack.LAYOUT.schema};
	if (theirs.version !== ours.version || theirs.dictSha256 !== ours.dictSha256 ||
		JSON.stringify(theirs.schema) !== JSON.stringify(ours.schema)) {
		throw new CalcLoadError('BUILD', 'the addon was built for a different input layout than engine/src/calc/pack.js ' +
			'writes; regenerate calc/data/layout.json (node engine/tools/calc_gen.js inputs) and rebuild');
	}
}

function loadAddon({addonPath = DEFAULT_ADDON, checkBuild = true, planted = false} = {}) {
	const addon = requireAddon(addonPath);
	if (checkBuild) {
		const src = sourceBuildHash(ROOT);
		const want = planted ? plantedHash(src) : src;
		if (addon.buildHash() !== want) {
			throw new CalcLoadError('BUILD', `the addon ${addonPath} is build ${addon.buildHash()}, but the source tree ` +
				`is build ${want}; rebuild with python -m vespasian.calc.build`);
		}
	}
	checkLayout(addon);
	return addon;
}

function shapeDamage(r) {
	if (r.notComputed !== undefined && r.notComputed !== null) {
		return {kind: null, rolls: null, critRolls: null, typeMod: null, accuracy: null,
			notComputed: {cause: r.notComputed}, dealt: null, critDealt: null};
	}
	const accuracy = r.accuracyKind === 'percent' ? r.accuracy : r.accuracyKind === 'always' ? true :
		r.accuracyKind === 'never' ? false : null;
	return {kind: r.kind, rolls: r.rolls === undefined ? null : r.rolls, critRolls: r.critRolls === undefined ? null : r.critRolls,
		typeMod: r.typeMod === undefined ? null : r.typeMod, accuracy, notComputed: false,
		dealt: r.dealt === undefined ? null : r.dealt, critDealt: r.critDealt === undefined ? null : r.critDealt};
}

function handle(addon, {mode, addonPath, planted}) {
	return {
		binding: 'napi-rs',
		mode,
		addonPath,
		planted: addon.planted(),
		expectedPlanted: planted,
		buildHash: () => addon.buildHash(),
		damagePacked(packed, requestInts) {
			return shapeDamage(addon.damage(packed.ints, packed.strings, requestInts));
		},
		damage(input, request) {
			const packed = pack.packState(input);
			const req = pack.packRequest(request, packed);
			return shapeDamage(addon.damage(packed.ints, packed.strings, req));
		},
		speeds(input) {
			const packed = pack.packState(input);
			return JSON.parse(addon.speeds(packed.ints, packed.strings));
		},
		// (U12) the same from an already packed input (pack.packState / pack.withGuessPacked)
		speedsPacked(packed) {
			return JSON.parse(addon.speeds(packed.ints, packed.strings));
		},
		// (U12) the speed answers with one Pokémon's stats set to each guess in turn (one decode for all)
		speedsGuessesPacked(packed, side, index, statsList) {
			const flat = [];
			for (const st of statsList) {
				if (!Array.isArray(st) || st.length !== 6) throw new Error('speedsGuessesPacked: a guess needs 6 stats');
				flat.push(...st);
			}
			return JSON.parse(addon.speedsGuesses(packed.ints, packed.strings, side === 'p1' ? 0 : 1, index, flat));
		},
		decodeInput(input) {
			const packed = pack.packState(input);
			return JSON.parse(addon.decodeInput(packed.ints, packed.strings));
		},
		registry: () => JSON.parse(addon.registry()),
		// (U12, check 3.7) the cost counters: costCounters(true) switches them on; costTake() -> {damageNs, rollsNs,
		// computations} since the last take (they only read the clock; no value changes)
		costCounters: on => addon.costCounters(!!on),
		costTake() {
			const [damageNs, rollsNs, computations] = addon.costTake();
			return {damageNs, rollsNs, computations};
		},
		// planted errors (3.13b): only the planted addon has any; setPlant throws on the production build
		plants: () => JSON.parse(addon.plants()),
		setPlant(id) {
			addon.setPlant(id);
		},
		// (U11) hidden spreads [C11]: engine/src/calc/odds.js and narrow.js use these
		loadBuckets: json => addon.loadBuckets(json),
		hiddenPairPacked(packed, requestInts, {row = null, which = [], range = true, band = false} = {}) {
			return JSON.parse(addon.hiddenPair(packed.ints, packed.strings, requestInts, row, which, range, band));
		},
		hiddenPair(input, request, opts) {
			const packed = pack.packState(input);
			return this.hiddenPairPacked(packed, pack.packRequest(request, packed), opts);
		},
		narrowHitPacked(packed, requestInts, row, remaining, observation) {
			return JSON.parse(addon.narrowHit(packed.ints, packed.strings, requestInts, row, remaining, observation));
		},
		narrowOrderPacked(packed, {hiddenSlot, hiddenMove, hiddenIndex, mySlot, myMove, hiddenFirst}, {lens, stats}, remaining) {
			const slots = [hiddenSlot, mySlot].flatMap(s => [s.charCodeAt(1) - 49, s.charCodeAt(2) - 97]); // 'p2a' -> 1, 0
			const [speeds, ...kept] = addon.narrowOrder(packed.ints, packed.strings, slots, hiddenIndex, hiddenMove, myMove,
				hiddenFirst, lens, stats, remaining);
			return {speeds, kept: kept.map(x => x === 1)};
		},
		bucketMemberStats: (row, species) => JSON.parse(addon.bucketMemberStats(row, species)),
		// (U12, check 3.7) the whole fact assembly of one decision (calc/core/src/facts.rs; engine/src/calc/index.js)
		loadFactData: (json, names, offsets, weights) => addon.loadFactData(json, names, offsets, weights),
		factsPacked(packed, o) {
			return addon.facts(packed.ints, packed.strings, o.teamSize, o.rows, o.remLens, o.remFlat, !!o.koOnly);
		},
		factPairPacked(packed, requestInts, o) {
			const values = JSON.parse(addon.factPair(packed.ints, packed.strings, requestInts, o.teamSize, o.rows, o.remLens,
				o.remFlat, !!o.koOnly));
			const {VALUE_FIELDS} = require('./facts');
			const out = {notComputed: values[0]};
			VALUE_FIELDS.forEach((k, i) => { out[k] = values[i + 1]; });
			return out;
		},
		whatIfInputPacked: (packed, w) => JSON.parse(addon.whatIfInput(packed.ints, packed.strings, w)),
		koExact: (damaging, multi, dealt, critDealt, hp) => addon.koExact(!!damaging, !!multi, dealt, critDealt, hp),
		jsNumbersText: values => addon.jsNumbersText(values), // tests: facts.rs's number writer
		spreadStats: (species, nature, sp) => addon.spreadStats(species, nature, sp),
	};
}

function load({mode = 'production', addonPath = undefined, manifestPath = MANIFEST_PATH, planted = false} = {}) {
	if (!MODES.has(mode)) throw new CalcLoadError('MANIFEST', `unknown load mode ${JSON.stringify(mode)}`);
	if (planted && mode !== 'verify') throw new CalcLoadError('ADDON', 'the planted addon is loaded in verify mode only');
	const file = addonPath || (planted ? PLANTED_ADDON : DEFAULT_ADDON);
	const addon = requireAddon(file);
	if (addon.planted() !== planted) {
		throw new CalcLoadError('BUILD', `the addon ${file} ${addon.planted() ? 'has' : 'does not have'} the planted ` +
			'errors compiled in');
	}
	if (mode === 'production') {
		const manifest = readJson(manifestPath, 'MANIFEST', 'the manifest');
		const res = checkManifest({manifest});
		if (!res.ok) throw new CalcLoadError('MANIFEST', `${manifestPath} does not match: ${res.reasons.join('; ')}`);
		if (manifest.build_hash !== addon.buildHash()) {
			throw new CalcLoadError('BUILD', `the addon ${file} is build ${addon.buildHash()}, the verified build in ` +
				`${manifestPath} is ${manifest.build_hash}`);
		}
		loadAddon({addonPath: file, checkBuild: false});
	} else {
		const sources = readJson(SOURCES_PATH, 'MANIFEST', 'the port list');
		const res = checkManifest({manifest: sources});
		if (!res.ok) throw new CalcLoadError('MANIFEST', `the installed Showdown does not match ${SOURCES_PATH}: ${res.reasons.join('; ')}`);
		loadAddon({addonPath: file, checkBuild: true, planted});
	}
	return handle(addon, {mode, addonPath: file, planted});
}

module.exports = {load, loadAddon, CalcLoadError, DEFAULT_ADDON, PLANTED_ADDON};
