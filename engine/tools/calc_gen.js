'use strict';
// The fact calculator's generator (implementation-plan.md, Phase 3, "What is built" 2; decisions.md, "Made during
// build", rows "Phase 3 handler table and status sources", "Phase 3 manifest files", "Phase 3 packed input").
// Everything it writes comes from the pinned Showdown itself or from the state reader's schema; nothing is
// typed by hand.
//
// usage:
//   node engine/tools/calc_gen.js inputs   writes the inputs the Rust build compiles in, then the arithmetic fixture:
//                                          calc/data/dex.json, calc/data/layout.json, calc/data/handler-rows.json
//                                          (the table's rows without statuses; added in U4: the calculator marks
//                                          'not computed' any computation where a row it has not ported is present)
//                                          (and an empty calc/data/handler-status.json if there is none),
//                                          calc/fixtures/arith.json
//   node engine/tools/calc_gen.js table    needs the built addon (python -m vespasian.calc.build); writes
//                                          calc/data/handler-table.json and calc/data/sources.json
//   node engine/tools/calc_gen.js check    regenerates everything in memory and exits non-zero naming every
//                                          committed file that differs (the addon must be built)
// Order after any change: inputs, build, table.
//
// Exports:
//   DAMAGE_SPEED_EVENTS   Showdown events that feed a damage, accuracy, type, speed or order computation (below)
//   handlerRows() -> [{kind: 'item'|'ability'|'move'|'condition', id, events: string[]}]   every entry of the
//       pinned Champions data (exists, not non-standard; all of Reg M-D) with a handler on one of those events
//   dexData(), layoutData(), arithFixture(), sourcesData(registry), handlerTable(rows, registry, statuses)
//
// What makes a row (each row's `events` names why):
//   'on<Event>', 'onAlly<Event>', 'onFoe<Event>', 'onSource<Event>', 'onAny<Event>'   a handler on one of
//       DAMAGE_SPEED_EVENTS, on the entry itself: a function, or a constant such as Battle Armor's
//       `onCriticalHit: false` (runEvent takes a constant handler as the event's result; added in U4);
//   'condition.<handler>'   the same inside the entry's embedded condition (a move's side or field condition,
//       an ability's volatile such as Flash Fire's boost);
//   'basePowerCallback', 'damageCallback'   a move's callbacks getDamage calls directly;
//   'data:<field>'   a move or ability data field that changes how the core formula computes damage, accuracy
//       or type (MOVE_DATA_FIELDS, ABILITY_DATA_FIELDS), e.g. Foul Play's overrideOffensivePokemon;
//   'code:<function>'   the entry's id is tested by name inside one of Showdown's own damage, accuracy, immunity,
//       type, stat or speed functions (CODE_FUNCTIONS), e.g. Levitate in Pokemon.isGrounded, burn in
//       modifyDamage. A condition id resolves to its owner: data/conditions.ts, else the move, ability or item
//       whose embedded condition it is.
// Conditions are the entries of data/conditions.ts (with the Champions mod's changes): statuses, weathers and the
// like. Moves' and abilities' embedded conditions are part of their own rows; an embedded condition whose owner is
// not in the format is a row too when an in-format entry gives or names it (givenConditionIds: Heal Block's volatile,
// given by Psychic Noise; added after formal run 2).

const crypto = require('node:crypto');
const fs = require('node:fs');
const path = require('node:path');
const {Dex, Teams} = require('pokemon-showdown');
const {Battle} = require('pokemon-showdown/dist/sim/battle');
const {FORMAT_ID, SHOWDOWN_COMMIT, sameRules} = require('../src/config');
const {installedShowdownCommit} = require('../src/format');
const pack = require('../src/calc/pack');
const {INPUT_FIELDS} = require('../src/calc/state');
const {showdownState, SHOWDOWN_DIR} = require('../src/calc/manifest');
const {TeamSource} = require('../src/teams');

const ROOT = path.resolve(__dirname, '..', '..');
const DATA = path.join(ROOT, 'calc/data');
const PATHS = {
	dex: path.join(DATA, 'dex.json'),
	layout: path.join(DATA, 'layout.json'),
	rows: path.join(DATA, 'handler-rows.json'),
	status: path.join(DATA, 'handler-status.json'),
	table: path.join(DATA, 'handler-table.json'),
	sources: path.join(DATA, 'sources.json'),
	arith: path.join(ROOT, 'calc/fixtures/arith.json'),
};
const KINDS = ['condition', 'item', 'ability', 'move'];

const DEX = Dex.mod('champions');

// Every event Showdown runs while it computes what the calculator reports: the move's preparation before damage
// (useMoveInner, trySpreadMoveHit, hitStepTryHitEvent, spreadMoveHit, tryPrimaryHitEvent), getDamage and the
// Champions modifyDamage, the accuracy step (hitStepAccuracy), the damage step (spreadDamage: the Damage event),
// stats (getStat, calculateStat), types (getTypes), type effectiveness and immunity (runEffectiveness,
// runImmunity), weight (getWeight), and speed and order (getActionSpeed, the queue's fractional priority).
// HitProtect (added in U5): raised inside the TryHit step by checkMoveBypassesProtect (sim/battle.ts), which the
// protection conditions' TryHit handlers call (Quick Guard, Wide Guard, the Protect family); a handler that lets
// the move through (Unseen Fist, Piercing Drill) sets bypassProtect, and the Champions modifyDamage then
// multiplies the damage by 0.25. Found by the U5 development run (seed 502).
// UseItem, TryEatItem, EatItem, AfterUseItem (added in U6): raised inside the damage computation by
// Pokemon.eatItem / Pokemon.useItem (sim/pokemon.ts), which the items' own handlers call: a resist berry's
// onSourceModifyDamage eats the berry (ModifyDamage), a Gem's onSourceTryPrimaryHit and Focus Sash's onDamage use
// the item up. Unnerve's onFoeTryEatItem stops the berry (and its 0.5x); EatItem and AfterUseItem handlers run on
// the same copy before the Damage step (Cheek Pouch's heal changes the HP cap of the dealt value; Symbiosis hands
// the ally's item over).
// TryMove (added after 4.20's first full-size run, user decision 2026-12-22): run by useMoveInner between ModifyMove and
// the hit. Electro Shot's own onTryMove raises its user's Sp. Atk and, in rain, hits in the same action.
const DAMAGE_SPEED_EVENTS = [
	'ModifyType', 'ModifyMove', 'TryMove', 'PrepareHit', 'TryHit', 'TryPrimaryHit', 'TryImmunity', 'NegateImmunity',
	'ModifyCritRatio', 'CriticalHit', 'BasePower', 'ModifyAtk', 'ModifyDef', 'ModifySpA', 'ModifySpD', 'ModifySpe',
	'ModifyBoost', 'WeatherModifyDamage', 'ModifySTAB', 'Effectiveness', 'ModifyDamage', 'Damage', 'ModifyAccuracy',
	'Accuracy', 'ModifyWeight', 'Type', 'ModifyPriority', 'FractionalPriority', 'HitProtect',
	'UseItem', 'TryEatItem', 'EatItem', 'AfterUseItem',
];
const EVENT_SET = new Set(DAMAGE_SPEED_EVENTS);
const PREFIXES = ['Ally', 'Foe', 'Source', 'Any', ''];
const MOVE_CALLBACKS = ['basePowerCallback', 'damageCallback'];
// Move data getDamage, modifyDamage, runImmunity, hitStepAccuracy and the hit loop read beyond the fields every
// move has (type, category, base power, accuracy, priority, target), with the test that makes one present.
const MOVE_DATA_FIELDS = {
	ohko: v => !!v, damage: v => v !== undefined && v !== null && v !== false, willCrit: v => v !== undefined,
	critRatio: v => v !== undefined && v !== 1, critModifier: v => v !== undefined,
	overrideOffensivePokemon: v => !!v, overrideOffensiveStat: v => !!v, overrideDefensivePokemon: v => !!v,
	overrideDefensiveStat: v => !!v, ignoreOffensive: v => !!v, ignoreDefensive: v => !!v,
	ignoreNegativeOffensive: v => !!v, ignorePositiveDefensive: v => !!v, ignoreImmunity: v => !!v,
	ignoreAbility: v => !!v, ignoreEvasion: v => !!v, ignoreAccuracy: v => !!v, forceSTAB: v => !!v,
	multihit: v => v !== undefined, multihitType: v => !!v, multiaccuracy: v => !!v, smartTarget: v => !!v,
};
const ABILITY_DATA_FIELDS = {suppressWeather: v => !!v};
// Showdown's own functions whose bodies are searched for ids tested by name ('code:<name>').
const CODE_FUNCTIONS = [
	['sim/battle-actions.ts', 'getDamage'], ['sim/battle-actions.ts', 'hitStepAccuracy'],
	['data/mods/champions/scripts.ts', 'modifyDamage'], ['data/mods/champions/scripts.ts', 'getActionSpeed'],
	['data/mods/champions/scripts.ts', 'getMoveTargets'],
	['sim/pokemon.ts', 'getStat'], ['sim/pokemon.ts', 'calculateStat'], ['sim/pokemon.ts', 'getWeight'],
	['sim/pokemon.ts', 'isGrounded'], ['sim/pokemon.ts', 'getTypes'], ['sim/pokemon.ts', 'hasType'],
	['sim/pokemon.ts', 'runEffectiveness'], ['sim/pokemon.ts', 'runImmunity'], ['sim/pokemon.ts', 'ignoringAbility'],
	['sim/pokemon.ts', 'ignoringItem'], ['sim/pokemon.ts', 'effectiveWeather'],
	['sim/field.ts', 'effectiveWeather'], ['sim/field.ts', 'suppressingWeather'],
	['sim/battle.ts', 'getActionSpeed'], ['sim/battle.ts', 'spreadDamage'],
	// added in U5: the two helpers the protection conditions' TryHit handlers (and contact-based handlers) call
	['sim/battle.ts', 'checkMoveBypassesProtect'], ['sim/battle.ts', 'checkMoveMakesContact'],
	// added in U6: the two item helpers the item handlers call inside the damage computation
	['sim/pokemon.ts', 'eatItem'], ['sim/pokemon.ts', 'useItem'],
];
// The Showdown files the core formula, the speed code and the generated data are ported from (sources.json lists
// these plus the file of every ported handler-table row).
const CORE_SOURCES = [
	'sim/battle-actions.ts', 'sim/battle.ts', 'sim/battle-queue.ts', 'sim/pokemon.ts', 'sim/field.ts', 'sim/side.ts',
	'sim/dex.ts', 'sim/dex-data.ts', 'sim/dex-moves.ts', 'sim/dex-items.ts', 'sim/dex-abilities.ts',
	'sim/dex-species.ts', 'sim/dex-conditions.ts', 'data/mods/champions/scripts.ts', 'data/mods/champions/rulesets.ts',
	'data/rulesets.ts', 'config/formats.ts', 'data/typechart.ts', 'data/natures.ts', 'data/pokedex.ts',
	'data/moves.ts', 'data/items.ts', 'data/abilities.ts', 'data/conditions.ts', 'data/mods/champions/moves.ts',
	'data/mods/champions/items.ts', 'data/mods/champions/abilities.ts', 'data/mods/champions/conditions.ts',
	'data/mods/champions/formats-data.ts', 'data/formats-data.ts',
];

const inData = x => x && x.exists && !x.isNonstandard;
const toID = t => String(t || '').toLowerCase().replace(/[^a-z0-9]+/g, '');
const sortById = (a, b) => (a.id < b.id ? -1 : a.id > b.id ? 1 : 0);
const rowKey = r => `${r.kind}:${r.id}`;
const kindOrder = r => KINDS.indexOf(r.kind);
const cmpRows = (a, b) => kindOrder(a) - kindOrder(b) || (a.id < b.id ? -1 : a.id > b.id ? 1 : 0);
const sha256 = b => crypto.createHash('sha256').update(b).digest('hex');

// ---------------------------------------------------------------------------------------------------------
// Handler rows

function handlerEvents(raw, prefix = '') {
	const out = [];
	if (!raw || typeof raw !== 'object') return out;
	for (const [k, v] of Object.entries(raw)) {
		// A handler may be a constant instead of a function (Battle Armor's `onCriticalHit: false`): runEvent
		// uses a non-function handler as the event's result, so it changes the computation just the same (U4).
		if (v === undefined) continue;
		if (typeof v !== 'function' && !/^on/.test(k)) continue;
		if (!prefix && MOVE_CALLBACKS.includes(k)) {
			out.push(k);
			continue;
		}
		const m = /^on(Ally|Foe|Source|Any)?([A-Z][A-Za-z]*)$/.exec(k);
		if (m && EVENT_SET.has(m[2])) out.push(prefix + k);
	}
	return out;
}

/** Function bodies by name in a Showdown TypeScript file (methods at any indentation, matched braces). */
function functionBodies(rel, name) {
	const text = fs.readFileSync(path.join(SHOWDOWN_DIR, rel), 'utf8');
	const re = new RegExp(`^\\s*(?:async\\s+)?${name}\\s*\\(`, 'gm');
	const bodies = [];
	let m;
	while ((m = re.exec(text))) {
		let i = text.indexOf('{', m.index + m[0].length);
		// skip a parameter list's braces: find the '{' that follows the closing ')' of the signature
		let depth = 0, j = m.index + m[0].length - 1;
		for (; j < text.length; j++) {
			if (text[j] === '(') depth++;
			else if (text[j] === ')' && --depth === 0) break;
		}
		i = text.indexOf('{', j);
		depth = 0;
		let k = i;
		for (; k < text.length; k++) {
			if (text[k] === '{') depth++;
			else if (text[k] === '}' && --depth === 0) break;
		}
		bodies.push(text.slice(i, k + 1));
	}
	if (!bodies.length) throw new Error(`calc_gen: ${name} not found in ${rel}`);
	return bodies;
}

/** The row a condition id belongs to: data/conditions.ts, else the entry whose embedded condition it is. */
function conditionOwner(id) {
	if (DEX.data.Conditions[id]) return {kind: 'condition', id};
	for (const [kind, table] of [['move', 'Moves'], ['ability', 'Abilities'], ['item', 'Items']]) {
		if (DEX.data[table][id] && DEX.data[table][id].condition) return {kind, id};
	}
	return null;
}

const KIND_TABLE = {item: 'items', ability: 'abilities', move: 'moves'};

/** Ids tested by name in the CODE_FUNCTIONS bodies: [{kind, id, event: 'code:<function>'}]. */
function codeReferences() {
	const out = [];
	for (const [rel, fn] of CODE_FUNCTIONS) {
		for (const body of functionBodies(rel, fn)) {
			for (const line of body.split('\n')) {
				if (/^\s*\/\//.test(line)) continue;
				const re = /'([^'\n]+)'/g;
				let m;
				while ((m = re.exec(line))) {
					const id = toID(m[1]);
					if (!id) continue;
					const before = line.slice(0, m.index);
					const after = line.slice(m.index + m[0].length);
					let kind = null;
					if (/hasAbility\(\s*\[?[^)]*$/.test(before) || /\bability\s*[!=]==?\s*\(?\s*$/.test(before)) kind = 'ability';
					else if (/hasItem\(\s*\[?[^)]*$/.test(before) || /\bitem\s*[!=]==?\s*$/.test(before)) kind = 'item';
					else if (/move\.id\s*[!=]==?\s*$/.test(before) || /^[^)]*\]\s*\.includes\(\s*move\.id\s*\)/.test(after)) kind = 'move';
					else if (/(volatiles\[\s*|Volatile\(\s*|PseudoWeather\(\s*|pseudoWeather\[\s*|sideConditions\[\s*|SideCondition\(\s*|status\s*[!=]==?\s*|[Ww]eather\(\)\s*[!=]==?\s*|isWeather\(\s*\[?[^)]*|isTerrain\(\s*\[?[^)]*|\.id\s*[!=]==?\s*)$/.test(before) ||
						/^\s*in\s+[\w.]*(volatiles|pseudoWeather|sideConditions)\b/.test(after)) {
						kind = 'condition';
					}
					if (!kind) continue;
					let ref = null;
					if (kind === 'condition') ref = conditionOwner(id);
					else if (inData(DEX[KIND_TABLE[kind]].get(id))) ref = {kind, id};
					if (ref) out.push({...ref, event: `code:${fn}`});
				}
			}
		}
	}
	return out;
}

// The fields with which an entry gives a condition (a move's own, its secondary's, its secondaries' and its self
// effect's) (added after formal run 2).
const GIVES_FIELDS = ['volatileStatus', 'sideCondition', 'slotCondition', 'pseudoWeather', 'weather', 'terrain', 'status'];
// The same in handler code: a call that adds a condition by id, or a GIVES_FIELDS field set to an id (e.g. a
// ModifyMove handler's `move.self = {volatileStatus: '...'}`). Code that only tests or copies a condition that
// already exists (Psych Up's and Costar's volatile lists, Court Change's swap, `volatiles['skydrop']`) gives none.
const GIVES_CALL = /\b(?:add(?:Volatile|SideCondition|SlotCondition|PseudoWeather)|set(?:Weather|Terrain|Status)|trySetStatus)\(\s*['"]([^'"\n]+)['"]/g;
const GIVES_ASSIGN = /\b(?:volatileStatus|sideCondition|slotCondition|pseudoWeather|weather|terrain|status)\s*[:=]\s*['"]([^'"\n]+)['"]/g;

/**
 * Every condition id an entry of the pinned Champions data can give: the GIVES_FIELDS of every in-format move,
 * ability and item (and of its secondary, secondaries and self effect), and every id the handler code of those
 * entries and of data/conditions.ts adds (GIVES_CALL, GIVES_ASSIGN: addVolatile('...'), setWeather('...') and the
 * like).
 * Added after formal run 2 (3.2 seed 2212249900): Heal Block's volatile is embedded in the Heal Block move, which
 * is not in the Champions data, so `entries` never saw its handlers; but Psychic Noise, which is, gives that
 * volatile (`secondary: {volatileStatus: 'healblock'}`), and its onModifyMove stops Recover and the draining moves.
 */
function givenConditionIds() {
	const ids = new Set();
	const fromData = o => {
		if (!o || typeof o !== 'object') return;
		for (const f of GIVES_FIELDS) if (typeof o[f] === 'string' && o[f]) ids.add(toID(o[f]));
	};
	const fromCode = (o, depth = 0) => {
		if (!o || typeof o !== 'object' || depth > 4) return;
		for (const v of Object.values(o)) {
			if (typeof v === 'function') {
				const src = v.toString();
				for (const m of src.matchAll(GIVES_CALL)) ids.add(toID(m[1]));
				for (const m of src.matchAll(GIVES_ASSIGN)) ids.add(toID(m[1]));
			} else if (v && typeof v === 'object') {
				fromCode(v, depth + 1);
			}
		}
	};
	for (const [table, list] of [['Moves', DEX.moves.all()], ['Abilities', DEX.abilities.all()], ['Items', DEX.items.all()]]) {
		for (const x of list.filter(inData)) {
			const raw = DEX.data[table][x.id];
			if (!raw) continue;
			fromData(raw);
			fromData(raw.self);
			fromData(raw.secondary);
			if (raw.secondary) fromData(raw.secondary.self);
			for (const sec of raw.secondaries || []) {
				fromData(sec);
				fromData(sec && sec.self);
			}
			fromCode(raw);
		}
	}
	for (const raw of Object.values(DEX.data.Conditions)) fromCode(raw);
	// Showdown's own simulator code adds a few by id too (Curse's ghost check, Follow Me's Dynamax rule, trapping)
	for (const rel of CORE_SOURCES.filter(f => f.startsWith('sim/') || f.startsWith('data/mods/champions/'))) {
		const text = fs.readFileSync(path.join(SHOWDOWN_DIR, rel), 'utf8');
		for (const m of text.matchAll(GIVES_CALL)) ids.add(toID(m[1]));
	}
	ids.delete('');
	return ids;
}

function handlerRows() {
	const rows = new Map();
	const add = (kind, id, events) => {
		if (!events.length) return;
		const key = `${kind}:${id}`;
		if (!rows.has(key)) rows.set(key, {kind, id, events: new Set()});
		for (const e of events) rows.get(key).events.add(e);
	};
	const entries = (list, table, kind, dataFields) => {
		for (const x of list.filter(inData).sort(sortById)) {
			const raw = DEX.data[table][x.id];
			const ev = [...handlerEvents(raw), ...handlerEvents(raw && raw.condition, 'condition.')];
			for (const [f, test] of Object.entries(dataFields)) if (raw && test(raw[f])) ev.push(`data:${f}`);
			add(kind, x.id, ev);
		}
	};
	entries(DEX.items.all(), 'Items', 'item', {});
	entries(DEX.abilities.all(), 'Abilities', 'ability', ABILITY_DATA_FIELDS);
	entries(DEX.moves.all(), 'Moves', 'move', MOVE_DATA_FIELDS);
	for (const id of Object.keys(DEX.data.Conditions).sort()) add('condition', id, handlerEvents(DEX.data.Conditions[id]));
	// a condition embedded in an entry that is not in the format, given by one that is (Heal Block's volatile, from
	// Psychic Noise): its handlers are the owner's row, as if the owner were in the format (added after formal run 2)
	for (const id of [...givenConditionIds()].sort()) {
		const owner = conditionOwner(id);
		if (!owner || owner.kind === 'condition') continue;
		const table = {move: 'Moves', ability: 'Abilities', item: 'Items'}[owner.kind];
		if (inData(DEX[KIND_TABLE[owner.kind]].get(id))) continue; // already a row of `entries`
		add(owner.kind, id, handlerEvents(DEX.data[table][id].condition, 'condition.'));
	}
	for (const r of codeReferences()) add(r.kind, r.id, [r.event]);
	return [...rows.values()].map(r => ({kind: r.kind, id: r.id, events: [...r.events].sort()})).sort(cmpRows);
}

// ---------------------------------------------------------------------------------------------------------
// Generated inputs

/** A data entry with its functions removed (plain JSON). */
function plain(v) {
	if (typeof v === 'function') return undefined;
	if (Array.isArray(v)) return v.map(plain).filter(x => x !== undefined);
	if (v && typeof v === 'object') {
		const o = {};
		for (const k of Object.keys(v).sort()) {
			const x = plain(v[k]);
			if (x !== undefined) o[k] = x;
		}
		return o;
	}
	return v;
}

/** Showdown's Champions data the calculator is built from: every entry in the Champions data, plain fields. */
function dexData() {
	const pick = (list, table) => {
		const o = {};
		for (const x of list.filter(inData).sort(sortById)) o[x.id] = plain(DEX.data[table][x.id]);
		return o;
	};
	const conditions = {};
	for (const id of Object.keys(DEX.data.Conditions).sort()) conditions[id] = plain(DEX.data.Conditions[id]);
	const typechart = {};
	for (const id of Object.keys(DEX.data.TypeChart).sort()) typechart[id] = plain(DEX.data.TypeChart[id]);
	const natures = {};
	for (const id of Object.keys(DEX.data.Natures).sort()) natures[id] = plain(DEX.data.Natures[id]);
	return {
		showdown_commit: SHOWDOWN_COMMIT, mod: 'champions', format: FORMAT_ID,
		species: pick(DEX.species.all(), 'Pokedex'), moves: pick(DEX.moves.all(), 'Moves'),
		items: pick(DEX.items.all(), 'Items'), abilities: pick(DEX.abilities.all(), 'Abilities'),
		conditions, typechart, natures,
	};
}

/**
 * The handler table's rows without statuses (U4), compiled into the calculator: a computation in which any row
 * that is neither ported nor reviewed 'not damage- or speed-affecting' is present is marked 'not computed' with
 * that row as its cause [C12]. Independent of the addon, so it is written with the other inputs.
 */
function handlerRowsData() {
	return {generatedFrom: {showdown_commit: SHOWDOWN_COMMIT, generator: 'engine/tools/calc_gen.js'},
		rows: handlerRows()};
}

/** The packed input's layout for the Rust side: pack.js's LAYOUT, the dictionary and the request's fields. */
function layoutData() {
	return {...pack.LAYOUT, dict: pack.DICT, request: pack.REQUEST_FIELDS, inputFields: INPUT_FIELDS};
}

// ---------------------------------------------------------------------------------------------------------
// The arithmetic fixture: Showdown's own trunc, modify, chainModify (through a real event) and randomizer

const MODS = [[1, 1], [0, 1], [3, 4], [1, 2], [3, 2], [2, 1], [5, 4], [13, 10], [6, 5], [12, 10], [9, 10], [11, 10],
	[4, 3], [2, 3], [1, 3], [1, 4], [5325, 4096], [6144, 4096], [2048, 4096], [4915, 4096], [5461, 4096],
	[2732, 4096], [4505, 4096], [3072, 4096], [8192, 4096], [3, 1], [100, 1], [7, 8], [10, 9]];
const DECIMALS = [1.5, 1.3, 1.2, 1.1, 0.75, 0.5, 2, 1.33, 0.25, 1.25, 0.9, 1, 0.667, 1.333, 0.3, 1.0625];
const VALUES = [0, 1, 2, 3, 7, 10, 25, 50, 99, 100, 101, 150, 255, 300, 511, 1000, 4095, 4096, 4097, 9999, 65535,
	100000, 1000000];

function fixtureBattle() {
	const src = new TeamSource({seed: 1});
	const battle = new Battle({formatid: FORMAT_ID, seed: [1, 2, 3, 4]});
	battle.setPlayer('p1', {name: 'p1', team: Teams.pack(src.next())});
	battle.setPlayer('p2', {name: 'p2', team: Teams.pack(src.next())});
	return battle;
}

function arithFixture() {
	const battle = fixtureBattle();
	const target = battle.sides[0].pokemon[0];
	// A real event: format-level handlers registered on an event no effect handles, so each handler's
	// chainModify is Showdown's own and runEvent applies the chain with its own final modify.
	let current = [];
	battle.onEvent('VespasianArithFixture', battle.format, function () {
		for (const m of current) {
			if (Array.isArray(m)) this.chainModify(m);
			else this.chainModify(m);
		}
	});
	const runChain = (mods, value) => {
		current = mods;
		return battle.runEvent('VespasianArithFixture', target, null, null, value);
	};
	const trunc = [];
	const tv = [0, 1, 2, 1000, 2 ** 31 - 1, 2 ** 31, 2 ** 32 - 1, 2 ** 32, 2 ** 32 + 5, -1, -5, -(2 ** 31), 65535, 65536,
		70000, 123456789, 10000000000, 8191, 8192, 9999, 10000 - 300, 10000 - 10500];
	for (const v of tv) for (const bits of [0, 8, 13, 16]) trunc.push([v, bits, battle.trunc(v, bits)]);
	const modify = [];
	for (const v of VALUES) for (const [n, d] of MODS) modify.push([v, n, d, battle.modify(v, [n, d])]);
	const modifyDecimal = [];
	for (const v of VALUES) for (const f of DECIMALS) modifyDecimal.push([v, f, battle.modify(v, f)]);
	// chains: every pair and triple drawn deterministically from MODS, plus overflowing ones
	const chain = [];
	let s = 7;
	const next = n => { s = (s * 1103515245 + 12345) % 2147483648; return s % n; };
	for (let i = 0; i < 400; i++) {
		const len = 1 + next(4);
		const mods = [];
		for (let j = 0; j < len; j++) mods.push(MODS[next(MODS.length)]);
		const v = VALUES[next(VALUES.length)];
		chain.push([mods, v, runChain(mods.map(m => [...m]), v)]);
	}
	for (const mods of [[[100, 1], [100, 1]], [[100, 1], [100, 1], [3, 2]], [[8192, 4096], [8192, 4096], [8192, 4096]], []]) {
		for (const v of [0, 1, 100, 65535]) chain.push([mods, v, runChain(mods.map(m => [...m]), v)]);
	}
	const chainDecimal = [];
	for (let i = 0; i < 200; i++) {
		const len = 1 + next(3);
		const mods = [];
		for (let j = 0; j < len; j++) mods.push(DECIMALS[next(DECIMALS.length)]);
		const v = VALUES[next(VALUES.length)];
		chainDecimal.push([mods, v, runChain(mods, v)]);
	}
	const randomizer = [];
	const realRandom = battle.random;
	for (const base of [0, 1, 2, 10, 50, 99, 100, 101, 255, 1000, 5000, 65535, 100000]) {
		for (let i = 0; i < 16; i++) {
			battle.random = n => {
				if (n !== 16) throw new Error(`randomizer drew random(${n})`);
				return 15 - i;
			};
			randomizer.push([base, i, battle.randomizer(base)]);
		}
	}
	battle.random = realRandom;
	const clamp = [];
	for (const v of [-7, 0, 1, 5, 6, 7, 100]) {
		for (const [lo, hi] of [[1, undefined], [-6, 6], [0, 4], [undefined, 5]]) {
			clamp.push([v, lo === undefined ? null : lo, hi === undefined ? null : hi, battle.clampIntRange(v, lo, hi)]);
		}
	}
	return {showdown_commit: installedShowdownCommit(ROOT), trunc, modify, modifyDecimal, chain, chainDecimal,
		randomizer, clamp};
}

// ---------------------------------------------------------------------------------------------------------
// The handler table and the port list

/** The ported registry from the built addon (its build hash must be the source tree's). */
function loadRegistry() {
	const {loadAddon} = require('../src/calc/binding');
	const addon = loadAddon({checkBuild: true});
	return JSON.parse(addon.registry());
}

function readStatuses() {
	return fs.existsSync(PATHS.status) ? JSON.parse(fs.readFileSync(PATHS.status, 'utf8')) : {rows: {}};
}

/**
 * The table: every row with its status. Ported rows come from the registry (which must port every event of the
 * row); the others from handler-status.json; a row with neither has status null (fails 3.1b until it gets one).
 * Throws on a registry entry or status that is not a row, or a row with both.
 */
function handlerTable(rows, registry, statuses) {
	const byKey = new Map(rows.map(r => [rowKey(r), r]));
	const ported = new Map();
	const problems = [];
	for (const p of registry) {
		const key = rowKey(p);
		const row = byKey.get(key);
		if (!row) problems.push(`registry entry ${key} is not a handler-table row`);
		else {
			const missing = row.events.filter(e => !p.events.includes(e));
			if (missing.length) problems.push(`registry entry ${key} does not port ${missing.join(', ')}`);
		}
		if (ported.has(key)) problems.push(`registry entry ${key} appears twice`);
		ported.set(key, p);
	}
	const reviewed = (statuses && statuses.rows) || {};
	for (const key of Object.keys(reviewed)) {
		if (!byKey.has(key)) problems.push(`handler-status.json row ${key} is not a handler-table row`);
		if (ported.has(key)) problems.push(`${key} is both ported and in handler-status.json`);
	}
	if (problems.length) throw new Error(`calc_gen: handler table:\n  ${problems.join('\n  ')}`);
	const out = rows.map(r => {
		const key = rowKey(r);
		if (ported.has(key)) {
			const p = ported.get(key);
			return {...r, status: 'ported', source: p.source, reads: p.reads};
		}
		if (reviewed[key]) {
			const st = reviewed[key];
			return st.status === 'not_computed' ? {...r, status: 'not_computed', cause: st.cause} :
				{...r, status: st.status, reason: st.reason};
		}
		return {...r, status: null};
	});
	const counts = {};
	for (const r of out) {
		counts[r.kind] = counts[r.kind] || {rows: 0, ported: 0, not_computed: 0, not_affecting: 0, unassigned: 0};
		counts[r.kind].rows++;
		counts[r.kind][r.status || 'unassigned']++;
	}
	return {generatedFrom: {showdown_commit: SHOWDOWN_COMMIT, generator: 'engine/tools/calc_gen.js'},
		events: DAMAGE_SPEED_EVENTS, counts, rows: out};
}

/** The port list: the core sources plus the file of every ported row, with the installed checksums. */
function sourcesData(registry) {
	const files = new Set(CORE_SOURCES);
	for (const p of registry) files.add(p.source.file);
	const state = showdownState([...files]);
	const missing = Object.entries(state.files).filter(([, v]) => v === null).map(([k]) => k);
	if (missing.length) throw new Error(`calc_gen: Showdown files not found: ${missing.join(', ')}`);
	return state;
}

// ---------------------------------------------------------------------------------------------------------

const text = o => `${JSON.stringify(o, null, 1)}\n`;

/**
 * A file whose content another Showdown commit does not change keeps the commit it was first made from: the calculator's
 * build hash covers these files, so a new stamp alone would make another build of the same calculator. The port list
 * (sources.json) is not such a file: it always names the installed commit.
 */
function keepStamp(fresh, file) {
	if (!fs.existsSync(file)) return fresh;
	const old = fs.readFileSync(file, 'utf8');
	const stamp = (old.match(/"showdown_commit": "([0-9a-f]{40})"/) || [])[1];
	return stamp && sameRules(stamp) && fresh.replace(SHOWDOWN_COMMIT, stamp) === old ? old : fresh;
}

function generate(which) {
	const out = {};
	if (which === 'inputs' || which === 'all') {
		out.dex = text(dexData());
		out.layout = text(layoutData());
		out.rows = text(handlerRowsData());
		out.arith = text(arithFixture());
	}
	if (which === 'table' || which === 'all') {
		const registry = loadRegistry();
		out.table = text(handlerTable(handlerRows(), registry, readStatuses()));
		out.sources = text(sourcesData(registry));
	}
	for (const k of Object.keys(out)) if (k !== 'sources') out[k] = keepStamp(out[k], PATHS[k]);
	return out;
}

function main(argv) {
	const cmd = argv[0];
	if (!['inputs', 'table', 'check'].includes(cmd)) {
		process.stderr.write('usage: node engine/tools/calc_gen.js inputs | table | check\n');
		return 2;
	}
	if (cmd === 'check') {
		const out = generate('all');
		const differ = Object.entries(out).filter(([k, v]) => !fs.existsSync(PATHS[k]) || fs.readFileSync(PATHS[k], 'utf8') !== v)
			.map(([k]) => path.relative(ROOT, PATHS[k]));
		if (differ.length) {
			process.stderr.write(`calc_gen check: these files differ from a fresh generation: ${differ.join(', ')}\n`);
			return 1;
		}
		process.stdout.write('calc_gen check: every generated file is up to date\n');
		return 0;
	}
	const out = generate(cmd);
	if (cmd === 'inputs' && !fs.existsSync(PATHS.status)) out.status = text({rows: {}});
	for (const [k, v] of Object.entries(out)) {
		fs.mkdirSync(path.dirname(PATHS[k]), {recursive: true});
		fs.writeFileSync(PATHS[k], v);
		process.stdout.write(`wrote ${path.relative(ROOT, PATHS[k])} (${v.length} bytes, sha256 ${sha256(v).slice(0, 12)})\n`);
	}
	return 0;
}

module.exports = {givenConditionIds, DAMAGE_SPEED_EVENTS, MOVE_DATA_FIELDS, ABILITY_DATA_FIELDS, CODE_FUNCTIONS, CORE_SOURCES,
	handlerRows, handlerRowsData, codeReferences, dexData, layoutData, arithFixture, handlerTable, sourcesData, readStatuses, PATHS};

if (require.main === module) process.exitCode = main(process.argv.slice(2));
