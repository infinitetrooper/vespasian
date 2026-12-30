#!/usr/bin/env node
// Generates pikapro-data's tables from Pokémon Showdown's data.
//
//   node sim/tools/datagen.mjs          write the generated files
//   node sim/tools/datagen.mjs --check  exit 1 if any is out of date
//
// It writes sim/data/src/{gen9,champions}.rs (the dexes) and
// sim/data/src/regulation/data.rs (the Champions regulations), from the
// Showdown this repository pins (package.json), so the data and the
// comparisons always agree. Copied from pikapro-engine (sim/README.md).
//
// IDs are append-only (sim/data/src/ids/, see `stableIds`).
// Both dexes share one ID space: an entry is included if it is standard,
// Past, Future or Unobtainable in either dex (CAP, LGPE and Custom entries,
// Gigantamax formes, Z-Moves and Max Moves are left out). gen9.rs holds the
// full tables; champions.rs patches only the fields that differ.

import { readFileSync, writeFileSync } from 'node:fs';
import { execFileSync } from 'node:child_process';
import { createRequire } from 'node:module';
import { fileURLToPath } from 'node:url';
import { dirname, join } from 'node:path';

const here = dirname(fileURLToPath(import.meta.url));
const root = join(here, '..');
const require = createRequire(import.meta.url);
const { Dex, toID } = require('pokemon-showdown');
const { installedShowdownCommit } = require('../../engine/src/format.js');
const showdownVersion = `${require('pokemon-showdown/package.json').version}+${installedShowdownCommit().slice(0, 7)}`;

const DEXES = { gen9: Dex.forGen(9), champions: Dex.mod('champions') };
const ALLOWED = new Set([undefined, null, 'Past', 'Future', 'Unobtainable']);
const NONSTANDARD = { Past: 'Some(Past)', Future: 'Some(Future)', Unobtainable: 'Some(Unobtainable)' };
const TYPES = ['Normal', 'Fire', 'Water', 'Electric', 'Grass', 'Ice', 'Fighting', 'Poison', 'Ground',
  'Flying', 'Psychic', 'Bug', 'Rock', 'Ghost', 'Dragon', 'Dark', 'Steel', 'Fairy'];
const STATUS = { brn: 'Burn', par: 'Paralysis', slp: 'Sleep', frz: 'Freeze', psn: 'Poison', tox: 'Toxic' };
const TARGETS = { normal: 'Normal', adjacentFoe: 'AdjacentFoe', adjacentAlly: 'AdjacentAlly',
  adjacentAllyOrSelf: 'AdjacentAllyOrSelf', any: 'Any', allAdjacentFoes: 'AllAdjacentFoes',
  allAdjacent: 'AllAdjacent', self: 'User', allies: 'Allies', allySide: 'AllySide', foeSide: 'FoeSide',
  all: 'All', randomNormal: 'RandomNormal', allyTeam: 'AllyTeam', scripted: 'Scripted' };
// Showdown flag name -> `MoveFlags` constant.
const MOVE_FLAGS = { allyanim: 'ALLY_ANIM', bypasssub: 'BYPASS_SUB', bite: 'BITE', bullet: 'BULLET',
  cantusetwice: 'CANT_USE_TWICE', charge: 'CHARGE', contact: 'CONTACT', dance: 'DANCE', defrost: 'DEFROST',
  distance: 'DISTANCE', failcopycat: 'FAIL_COPYCAT', failencore: 'FAIL_ENCORE', failinstruct: 'FAIL_INSTRUCT',
  failmefirst: 'FAIL_ME_FIRST', failmimic: 'FAIL_MIMIC', futuremove: 'FUTURE_MOVE', gravity: 'GRAVITY',
  heal: 'HEAL', metronome: 'METRONOME', minimize: 'MINIMIZE', mirror: 'MIRROR', mustpressure: 'MUST_PRESSURE',
  noassist: 'NO_ASSIST', nonsky: 'NON_SKY', noparentalbond: 'NO_PARENTAL_BOND', nosketch: 'NO_SKETCH',
  nosleeptalk: 'NO_SLEEP_TALK', pledgecombo: 'PLEDGE_COMBO', powder: 'POWDER', protect: 'PROTECT',
  pulse: 'PULSE', punch: 'PUNCH', recharge: 'RECHARGE', reflectable: 'REFLECTABLE', slicing: 'SLICING',
  snatch: 'SNATCH', sound: 'SOUND', wind: 'WIND' };
const ABILITY_FLAGS = { breakable: 'BREAKABLE', cantsuppress: 'CANT_SUPPRESS', failroleplay: 'FAIL_ROLE_PLAY',
  failskillswap: 'FAIL_SKILL_SWAP', noentrain: 'NO_ENTRAIN', noreceiver: 'NO_RECEIVER', notrace: 'NO_TRACE',
  notransform: 'NO_TRANSFORM' };
const STAT_ORDER = ['atk', 'def', 'spa', 'spd', 'spe', 'accuracy', 'evasion'];
// Showdown events abilities and items handle, spelled as the `Event`
// variants in sim/data/src/dex.rs (same order).
const EVENTS = ['Accuracy', 'AfterBoost', 'AfterEachBoost', 'AfterFaint', 'AfterMega', 'AfterMove',
  'AfterMoveSecondary', 'AfterMoveSecondarySelf', 'AfterSetStatus', 'AfterSubDamage', 'AfterTerastallization',
  'AfterUseItem', 'Attract', 'BasePower', 'BeforeMove', 'BeforeSwitchIn', 'ChangeBoost', 'ChargeMove', 'CheckShow',
  'CriticalHit', 'Damage', 'DamagingHit', 'DeductPP', 'DisableMove', 'DragOut', 'Eat', 'EatItem', 'Effectiveness',
  'EmergencyExit', 'End', 'Faint', 'Flinch', 'FractionalPriority', 'Hit', 'HitProtect', 'Immunity',
  'Invulnerability', 'MaybeTrapPokemon', 'ModifyAccuracy', 'ModifyAtk', 'ModifyBoost', 'ModifyCritRatio',
  'ModifyDamage', 'ModifyDef', 'ModifyMove', 'ModifyPriority', 'ModifySTAB', 'ModifySecondaries', 'ModifySpA',
  'ModifySpD', 'ModifySpe', 'ModifyType', 'ModifyWeight', 'NegateImmunity', 'PrepareHit', 'PseudoWeatherChange',
  'RedirectTarget', 'Residual', 'SetAbility', 'SetStatus', 'SetWeather', 'SideConditionStart', 'Start', 'SwitchIn',
  'SwitchOut', 'TakeItem', 'TerrainChange', 'TrapPokemon', 'TryAddVolatile', 'TryBoost', 'TryEatItem', 'TryHeal',
  'TryHit', 'TryHitSide', 'TryMove', 'TryPrimaryHit', 'Update', 'Use', 'UseItem', 'Weather', 'WeatherChange',
  'WeatherModifyDamage'];
const EVENT_SET = new Set(EVENTS);
const EVENT_PREFIXES = ['Source', 'Ally', 'Foe', 'Any'];
// `on*` keys that are data, not callbacks (read through their own fields).
const DATA_CALLBACKS = new Set(['onPlate', 'onMemory', 'onDrive']);

// Move fields the schema represents, and pure metadata to ignore. Anything
// else (including every callback) is listed in `unmodelled`.
const MOVE_FIELDS = new Set(['num', 'name', 'accuracy', 'basePower', 'category', 'pp', 'priority', 'flags',
  'target', 'type', 'critRatio', 'multihit', 'drain', 'recoil', 'heal', 'status', 'volatileStatus', 'boosts',
  'self', 'secondary', 'secondaries', 'selfSwitch', 'forceSwitch', 'ohko', 'selfdestruct', 'sideCondition',
  'slotCondition', 'weather', 'terrain', 'pseudoWeather', 'isNonstandard']);
const MOVE_METADATA = new Set(['contestType', 'zMove', 'maxMove', 'desc', 'shortDesc', 'gen', 'tags']);
const SECONDARY_FIELDS = new Set(['chance', 'status', 'volatileStatus', 'boosts', 'self']);

function fail(message) {
  console.error(`datagen: ${message}`);
  process.exit(1);
}

// ---------------------------------------------------------------- ID space

function included(kind, entry) {
  if (!entry?.exists || !ALLOWED.has(entry.isNonstandard)) return false;
  if (kind === 'species') return entry.forme !== 'Gmax' && !entry.forme?.endsWith('-Gmax');
  if (kind === 'moves') return !entry.isZ && !entry.isMax;
  return true;
}

// Ordered IDs per kind: the base dex's data order, then mod-only entries.
function idSpace(kind, table) {
  const ids = [];
  const seen = new Set();
  for (const dex of Object.values(DEXES)) {
    for (const id of Object.keys(dex.data[table])) {
      if (seen.has(id)) continue;
      if (Object.values(DEXES).some((d) => included(kind, d[kind].get(id)))) {
        ids.push(id);
        seen.add(id);
      }
    }
  }
  return ids;
}

// The Gen 9 random-battle data (`data/random-battles/gen9/`): the
// generator's sets, by species ID in Showdown's key order.
const RANDOM_BATTLE_DIR = join(dirname(require.resolve('pokemon-showdown/package.json')), 'dist', 'data', 'random-battles', 'gen9');
const RANDOM_BATTLE_TABLES = {
  singles: JSON.parse(readFileSync(join(RANDOM_BATTLE_DIR, 'sets.json'), 'utf8')),
  doubles: JSON.parse(readFileSync(join(RANDOM_BATTLE_DIR, 'doubles-sets.json'), 'utf8')),
};

// Cosmetic formes Showdown makes up from a species' `cosmeticFormes` when
// asked for them (`Sawsbuck-Summer`: `dex.species.get` copies Sawsbuck)
// have no Pokedex entry. Those the Gen 9 random-battle generator can draw
// (`getForme` samples a species' cosmetic formes) are added after every
// other species, so the other IDs stay as they were.
function drawnCosmeticFormes(ids) {
  const dex = DEXES.gen9;
  const seen = new Set(ids);
  const added = [];
  for (const table of Object.values(RANDOM_BATTLE_TABLES)) {
    for (const key of Object.keys(table)) {
      const species = dex.species.get(key);
      if (!species.exists) fail(`random-battle species ${key} does not exist`);
      if (typeof species.battleOnly === 'string') continue;
      for (const forme of species.cosmeticFormes ?? []) {
        const id = toID(forme);
        if (seen.has(id)) continue;
        if (!included('species', dex.species.get(id))) fail(`cosmetic forme ${forme} is not standard`);
        seen.add(id);
        added.push(id);
      }
    }
  }
  return added;
}

const SPECIES_IDS = idSpace('species', 'Pokedex');
const ADDED_COSMETIC_FORMES = drawnCosmeticFormes(SPECIES_IDS);

// IDs are append-only across Showdown versions. The ledger
// (sim/data/src/ids/<kind>.txt, one Showdown ID per line) holds
// the order of every ID given out so far; entries new to the ID space are
// appended to it in Showdown's data order, and no entry ever moves. An entry
// that leaves the ID space keeps its slot (retired) and is marked Past.
const LEDGER_DIR = join(root, 'data', 'src', 'ids');
const ID_TYPE = { species: 'SpeciesId', moves: 'MoveId', abilities: 'AbilityId', items: 'ItemId' };
function ledgerPath(kind) {
  return join(LEDGER_DIR, `${kind}.txt`);
}
function readLedger(kind) {
  let text;
  try {
    text = readFileSync(ledgerPath(kind), 'utf8');
  } catch {
    fail(`${ledgerPath(kind)} is missing: the ${kind} ID ledger fixes every existing ID and is never rebuilt`);
  }
  const ids = text.split('\n').filter((line) => line && !line.startsWith('#'));
  if (!ids.length) fail(`${ledgerPath(kind)} is empty`);
  const seen = new Set();
  for (const id of ids) {
    if (id !== toID(id)) fail(`${ledgerPath(kind)}: "${id}" is not a Showdown ID`);
    if (seen.has(id)) fail(`${ledgerPath(kind)}: ${id} is listed twice`);
    seen.add(id);
  }
  return ids;
}
function ledgerText(kind, ids) {
  return `# The ${kind} ID ledger: the n-th Showdown ID below is ${ID_TYPE[kind]}(n).\n`
    + '# Append-only: sim/tools/datagen.mjs adds new entries at the end and never\n'
    + '# moves or removes one, so an ID keeps its meaning across Showdown versions.\n'
    + `${ids.join('\n')}\n`;
}
/** The IDs of a kind in ID order (`ids`), and the ledger's entries no
 * longer in the ID space (`retired`). */
function stableIds(kind, current) {
  const ledger = readLedger(kind);
  const retired = new Set();
  const known = new Set(ledger);
  const inSpace = new Set(current);
  for (const id of ledger) {
    if (inSpace.has(id)) continue;
    // Its row still comes from Showdown's data; an entry gone from it
    // entirely would need a stub row, which the generator doesn't make yet.
    if (!Object.values(DEXES).some((d) => d[kind].get(id)?.exists)) {
      fail(`${kind} ${id} is gone from Showdown's data: its ID slot must stay, so give it a stub row`);
    }
    retired.add(id);
  }
  return { ids: [...ledger, ...current.filter((id) => !known.has(id))], retired };
}
const STABLE = {
  species: stableIds('species', [...SPECIES_IDS, ...ADDED_COSMETIC_FORMES]),
  moves: stableIds('moves', idSpace('moves', 'Moves')),
  abilities: stableIds('abilities', idSpace('abilities', 'Abilities')),
  items: stableIds('items', idSpace('items', 'Items')),
};
const IDS = Object.fromEntries(Object.entries(STABLE).map(([kind, s]) => [kind, s.ids]));
/** A row's `nonstandard`: a retired entry's is Past. */
function nonstandard(kind, entry) {
  return STABLE[kind].retired.has(entry.id) ? 'Some(Past)' : (NONSTANDARD[entry.isNonstandard] ?? 'None');
}
if (IDS.abilities[0] !== 'noability') fail('"No Ability" must be ability 0');
const INDEX = Object.fromEntries(
  Object.entries(IDS).map(([kind, ids]) => [kind, new Map(ids.map((id, i) => [id, i]))]),
);

function ref(kind, nameOrId, ctx) {
  const id = toID(nameOrId);
  const index = INDEX[kind].get(id);
  if (index === undefined) fail(`${ctx}: ${kind} "${nameOrId}" is not in the ID space`);
  return index;
}

// ------------------------------------------------------------ rust helpers

const str = (s) => JSON.stringify(s);
const opt = (v, f = (x) => x) => (v === undefined || v === null ? 'None' : `Some(${f(v)})`);
const frac = ([n, d]) => `Fraction { numerator: ${n}, denominator: ${d} }`;
// Showdown applies and announces boosts in key order (Shell Smash: def, spd,
// atk, spa, spe), so a non-canonical order is recorded.
const boosts = (b) => {
  const stages = `[${STAT_ORDER.map((s) => b[s] ?? 0).join(', ')}]`;
  for (const k of Object.keys(b)) if (!STAT_ORDER.includes(k)) fail(`unknown boost ${k}`);
  const keys = Object.keys(b).map((s) => STAT_ORDER.indexOf(s));
  if (keys.every((s, i) => i === 0 || keys[i - 1] < s)) return `B::new(${stages})`;
  const order = [...keys, ...[...STAT_ORDER.keys()].filter((s) => !keys.includes(s))];
  return `B::ordered(${stages}, [${order.join(', ')}])`;
};
const strs = (list) => (list.length ? `&[${list.map(str).join(', ')}]` : '&[]');

function type(t, ctx) {
  if (!TYPES.includes(t)) fail(`${ctx}: unknown type ${t}`);
  return t;
}

function status(s, ctx) {
  if (!STATUS[s]) fail(`${ctx}: unknown status ${s}`);
  return `St::${STATUS[s]}`;
}

/** UPPER_SNAKE constant from a display name ("Farfetch’d" -> FARFETCHD). */
function constName(name) {
  const c = name.normalize('NFD').replace(/[̀-ͯ]/g, '').replace(/['’.:%]/g, '')
    .replace(/[^A-Za-z0-9]+/g, '_').replace(/^_|_$/g, '').toUpperCase();
  if (!/^[A-Z]/.test(c)) fail(`cannot make a constant from "${name}"`);
  return c;
}

// -------------------------------------------------------------------- rows
// Each row is a list of [field, rust expression] so dexes can be diffed.

function speciesRow(dex, id) {
  const s = dex.species.get(id);
  const ctx = `species ${s.name}`;
  const t = s.types.map((x) => type(x, ctx));
  const a = s.abilities;
  const ab = (n) => opt(n, (x) => ref('abilities', x, ctx));
  let gender;
  if (s.gender === 'M') gender = 'GenderRule::Male';
  else if (s.gender === 'F') gender = 'GenderRule::Female';
  else if (s.gender === 'N') gender = 'GenderRule::Genderless';
  else gender = `GenderRule::Ratio { male_per_mille: ${Math.round((s.genderRatio?.M ?? 0.5) * 1000)} }`;
  const required = [...(s.requiredItems ?? (s.requiredItem ? [s.requiredItem] : []))]
    .map((i) => `ItemId(${ref('items', i, ctx)})`);
  const st = s.baseStats;
  return [
    ['name', str(s.name)],
    ['num', s.num],
    ['types', t.length === 1 ? `TypeSet::mono(${t[0]})` : `TypeSet::dual(${t[0]}, ${t[1]})`],
    ['base_stats', `Stats::new(${st.hp}, ${st.atk}, ${st.def}, ${st.spa}, ${st.spd}, ${st.spe})`],
    ['abilities', `slots(${ref('abilities', a[0], ctx)}, ${ab(a[1])}, ${ab(a.H)}, ${ab(a.S)})`],
    ['weight_hg', Math.round(s.weightkg * 10)],
    ['gender', gender],
    ['base_species', `SpeciesId(${ref('species', s.baseSpecies, ctx)})`],
    ['forme', str(s.forme ?? '')],
    ['required_items', required.length ? `&[${required.join(', ')}]` : '&[]'],
    ['battle_only', String(!!s.battleOnly)],
    ['required_tera_type', opt(s.requiredTeraType, (x) => (x === 'Stellar' ? 'TeraType::Stellar' : `TeraType::Type(${type(x, ctx)})`))],
    ['max_hp', opt(s.maxHP)],
    ['nfe', String(!!s.nfe)],
    ['paradox', String((s.tags || []).includes('Paradox'))],
    ['nonstandard', nonstandard('species', s)],
  ];
}

function secondaryExpr(sec, ctx) {
  const unmodelled = Object.keys(sec).filter((k) => !SECONDARY_FIELDS.has(k) || typeof sec[k] === 'function');
  let selfBoosts = 'None';
  if (sec.self) {
    const extra = Object.keys(sec.self).filter((k) => k !== 'boosts' || typeof sec.self[k] === 'function');
    if (extra.length) unmodelled.push('self');
    if (sec.self.boosts) selfBoosts = `Some(${boosts(sec.self.boosts)})`;
  }
  return `Secondary { chance: ${sec.chance ?? 100}, status: ${opt(sec.status, (x) => status(x, ctx))}, `
    + `volatile_status: ${opt(sec.volatileStatus, str)}, boosts: ${opt(sec.boosts, boosts)}, `
    + `self_boosts: ${selfBoosts}, unmodelled: ${strs(unmodelled)} }`;
}

function moveRow(dex, id) {
  const raw = dex.data.Moves[id];
  const m = dex.moves.get(id);
  const ctx = `move ${m.name}`;
  const unmodelled = Object.keys(raw)
    .filter((k) => typeof raw[k] === 'function' || (!MOVE_FIELDS.has(k) && !MOVE_METADATA.has(k)))
    .sort();
  const flags = Object.keys(m.flags).sort().map((f) => {
    if (!MOVE_FLAGS[f]) fail(`${ctx}: unknown flag ${f}`);
    return `F::${MOVE_FLAGS[f]}`;
  });
  let selfBoosts = 'None';
  let selfVolatile = 'None';
  if (raw.self) {
    const extra = Object.keys(raw.self).filter((k) => !['boosts', 'volatileStatus'].includes(k) || typeof raw.self[k] === 'function');
    if (extra.length && !unmodelled.includes('self')) unmodelled.push('self');
    if (raw.self.boosts) selfBoosts = `Some(${boosts(raw.self.boosts)})`;
    if (raw.self.volatileStatus) selfVolatile = `Some(${str(raw.self.volatileStatus)})`;
  }
  if (typeof raw.ohko === 'string') unmodelled.push('ohko');
  if (raw.selfdestruct && raw.selfdestruct !== 'always') unmodelled.push('selfdestruct');
  const secondaries = (m.secondaries ?? []).map((s) => secondaryExpr(s, ctx));
  const multihit = Array.isArray(m.multihit) ? m.multihit : m.multihit ? [m.multihit, m.multihit] : null;
  const selfSwitch = { true: 'Switch', copyvolatile: 'CopyVolatile', shedtail: 'ShedTail' }[String(m.selfSwitch)];
  if (m.selfSwitch && !selfSwitch) fail(`${ctx}: unknown selfSwitch ${m.selfSwitch}`);
  return [
    ['name', str(m.name)],
    ['num', m.num],
    ['ty', type(m.type, ctx)],
    ['category', m.category],
    ['base_power', m.basePower],
    ['accuracy', m.accuracy === true ? 'None' : `Some(${m.accuracy})`],
    ['pp', m.pp],
    ['priority', m.priority],
    ['target', `T::${TARGETS[m.target] ?? fail(`${ctx}: unknown target ${m.target}`)}`],
    ['flags', flags.length ? `F::of(&[${flags.join(', ')}])` : 'F::NONE'],
    ['crit_ratio', m.critRatio ?? 1],
    ['multihit', multihit ? `Some((${multihit[0]}, ${multihit[1]}))` : 'None'],
    ['drain', opt(m.drain, frac)],
    ['recoil', opt(m.recoil, frac)],
    ['heal', opt(m.heal, frac)],
    ['status', opt(m.status, (x) => status(x, ctx))],
    ['volatile_status', opt(m.volatileStatus, str)],
    ['boosts', opt(m.boosts, boosts)],
    ['self_boosts', selfBoosts],
    ['self_volatile', selfVolatile],
    ['secondaries', secondaries.length ? `&[${secondaries.join(', ')}]` : '&[]'],
    ['self_switch', selfSwitch ? `Some(SelfSwitch::${selfSwitch})` : 'None'],
    ['force_switch', String(!!m.forceSwitch)],
    ['ohko', String(!!m.ohko)],
    ['self_destruct', String(!!m.selfdestruct)],
    ['side_condition', opt(m.sideCondition, str)],
    ['slot_condition', opt(m.slotCondition, str)],
    ['weather', opt(m.weather, str)],
    ['terrain', opt(m.terrain, str)],
    ['pseudo_weather', opt(m.pseudoWeather, str)],
    ['nonstandard', nonstandard('moves', m)],
    ['unmodelled', strs(unmodelled)],
  ];
}

/**
 * The event callbacks of an ability or item, with the ordering data
 * Showdown's `resolvePriority` reads (`on<Callback>Order`, `...Priority`,
 * `...SubOrder`; 0 counts as absent, as there). Also the `SwitchIn` handler
 * `getCallback` makes of `onStart` when there is neither `onSwitchIn` nor
 * `onAnySwitchIn`.
 */
function eventHandlers(entry, ctx) {
  const has = (k) => entry[k] !== undefined && entry[k] !== null;
  const ordering = (callback) => {
    let h = `H::new(E::${callback.event}, P::${callback.prefix})`;
    const order = entry[`${callback.key}Order`] || 0;
    const priority = entry[`${callback.key}Priority`] || 0;
    const subOrder = entry[`${callback.key}SubOrder`] || 0;
    for (const [what, v, min, max] of [['order', order, 0, 255], ['priority', priority, -128, 127], ['subOrder', subOrder, 0, 255]]) {
      if (!Number.isInteger(v) || v < min || v > max) fail(`${ctx}: ${callback.key} ${what} ${v} out of range`);
    }
    if (order) h += `.order(${order})`;
    if (priority) h += `.priority(${priority})`;
    if (subOrder) h += `.sub_order(${subOrder})`;
    return h;
  };
  const out = [];
  const events = new Set();
  const prefixed = new Set();
  for (const key of Object.keys(entry)) {
    if (!/^on[A-Z]/.test(key) || !has(key) || DATA_CALLBACKS.has(key)) continue;
    // An ordering key of a callback the entry has (or of the `onStart`
    // fallback below).
    const base = key.replace(/(SubOrder|Priority|Order)$/, '');
    if (base !== key && (has(base) || base === 'onSwitchIn')) continue;
    let event = key.slice(2);
    let prefix = 'On';
    for (const p of EVENT_PREFIXES) {
      if (event.startsWith(p) && EVENT_SET.has(event.slice(p.length))) {
        prefix = p;
        event = event.slice(p.length);
        break;
      }
    }
    if (!EVENT_SET.has(event)) fail(`${ctx}: unknown event callback ${key}`);
    out.push(ordering({ key, event, prefix }));
    events.add(event);
    if (prefix !== 'On') prefixed.add(event);
  }
  if (has('onStart') && !has('onSwitchIn') && !has('onAnySwitchIn')) {
    out.push(`${ordering({ key: 'onSwitchIn', event: 'SwitchIn', prefix: 'On' })}.via_start()`);
    events.add('SwitchIn');
  }
  const setOf = (s) => {
    const list = [...s].sort((a, b) => EVENTS.indexOf(a) - EVENTS.indexOf(b)).map((e) => `E::${e}`);
    return list.length ? `EventSet::of(&[${list.join(', ')}])` : 'EventSet::EMPTY';
  };
  return [
    ['handlers', out.length ? `&[${out.join(', ')}]` : '&[]'],
    ['events', setOf(events)],
    ['events_prefixed', setOf(prefixed)],
  ];
}

function abilityRow(dex, id) {
  const a = dex.abilities.get(id);
  const flags = Object.keys(a.flags ?? {}).map((f) => {
    if (!ABILITY_FLAGS[f]) fail(`ability ${a.name}: unknown flag ${f}`);
    return `AbilityFlags::${ABILITY_FLAGS[f]}.0`;
  });
  return [
    ['name', str(a.name)],
    ['num', a.num],
    ['flags', flags.length ? `AbilityFlags(${flags.join(' | ')})` : 'AbilityFlags(0)'],
    ['nonstandard', nonstandard('abilities', a)],
    ...eventHandlers(a, `ability ${a.name}`),
    ['suppress_weather', String(!!a.suppressWeather)],
  ];
}

function itemRow(dex, id) {
  const it = dex.items.get(id);
  const ctx = `item ${it.name}`;
  const mega = Object.entries(it.megaStone ?? {})
    .map(([base, forme]) => `(SpeciesId(${ref('species', base, ctx)}), SpeciesId(${ref('species', forme, ctx)}))`);
  return [
    ['name', str(it.name)],
    ['num', it.num],
    ['fling_power', opt(it.fling?.basePower)],
    ['is_berry', String(!!it.isBerry)],
    ['is_gem', String(!!it.isGem)],
    ['is_choice', String(!!it.isChoice)],
    ['mega', mega.length ? `&[${mega.join(', ')}]` : '&[]'],
    ['nonstandard', nonstandard('items', it)],
    ...eventHandlers(it, ctx),
    ['ignore_klutz', String(!!it.ignoreKlutz)],
    ['is_primal_orb', String(!!it.isPrimalOrb)],
    ['is_pokeball', String(!!it.isPokeball)],
    ['boosts', opt(it.boosts, boosts)],
    ['plate', opt(it.onPlate, (x) => type(x, ctx))],
    ['is_z_crystal', String(!!it.zMove)],
  ];
}

// --------------------------------------------------------------- emitters

const KINDS = [
  { kind: 'species', table: 'SPECIES_TABLE', rowType: 'SpeciesData', row: speciesRow, idType: 'SpeciesId' },
  { kind: 'moves', table: 'MOVE_TABLE', rowType: 'MoveData', row: moveRow, idType: 'MoveId' },
  { kind: 'abilities', table: 'ABILITY_TABLE', rowType: 'AbilityData', row: abilityRow, idType: 'AbilityId' },
  { kind: 'items', table: 'ITEM_TABLE', rowType: 'ItemData', row: itemRow, idType: 'ItemId' },
];

// Field values a blank row has; rows list only the fields that differ and
// fill the rest from the blank (`..BLANK_*`).
const BLANKS = {
  species: { forme: '""', required_items: '&[]', battle_only: 'false', required_tera_type: 'None', max_hp: 'None',
    nfe: 'false', paradox: 'false', nonstandard: 'None' },
  moves: { accuracy: 'None', priority: '0', flags: 'F::NONE', crit_ratio: '1', multihit: 'None', drain: 'None',
    recoil: 'None', heal: 'None', status: 'None', volatile_status: 'None', boosts: 'None', self_boosts: 'None',
    self_volatile: 'None', secondaries: '&[]', self_switch: 'None', force_switch: 'false', ohko: 'false',
    self_destruct: 'false', side_condition: 'None', slot_condition: 'None', weather: 'None', terrain: 'None',
    pseudo_weather: 'None', nonstandard: 'None', unmodelled: '&[]' },
  abilities: { flags: 'AbilityFlags(0)', nonstandard: 'None', handlers: '&[]', events: 'EventSet::EMPTY', events_prefixed: 'EventSet::EMPTY',
    suppress_weather: 'false' },
  items: { fling_power: 'None', is_berry: 'false', is_gem: 'false', is_choice: 'false', mega: '&[]',
    nonstandard: 'None', handlers: '&[]', events: 'EventSet::EMPTY', events_prefixed: 'EventSet::EMPTY', ignore_klutz: 'false', is_primal_orb: 'false',
    is_pokeball: 'false', boosts: 'None', plate: 'None', is_z_crystal: 'false' },
};
const BLANK_NAME = { species: 'BLANK_SPECIES', moves: 'BLANK_MOVE', abilities: 'BLANK_ABILITY', items: 'BLANK_ITEM' };

function rowExpr(spec, fields) {
  const blank = BLANKS[spec.kind];
  const set = fields.filter(([k, v]) => blank[k] !== String(v));
  const rest = set.length < fields.length ? `, ..${BLANK_NAME[spec.kind]}` : '';
  return `${spec.rowType} { ${set.map(([k, v]) => `${k}: ${v}`).join(', ')}${rest} }`;
}

// Placeholders for the fields every row sets.
const REQUIRED = {
  species: { name: '""', num: '0', types: 'TypeSet::mono(Normal)', base_stats: 'Stats::splat(0)',
    abilities: 'slots(0, None, None, None)', weight_hg: '0', gender: 'GenderRule::Genderless',
    base_species: 'SpeciesId(0)' },
  moves: { name: '""', num: '0', ty: 'Normal', category: 'Status', base_power: '0', pp: '0', target: 'T::Normal' },
  abilities: { name: '""', num: '0' },
  items: { name: '""', num: '0' },
};

/** The blank row every generated row is completed from. */
function blankRow(spec) {
  const fields = Object.entries({ ...REQUIRED[spec.kind], ...BLANKS[spec.kind] }).map(([k, v]) => `${k}: ${v}`);
  return `const ${BLANK_NAME[spec.kind]}: ${spec.rowType} = ${spec.rowType} { ${fields.join(', ')} };\n`;
}

// A dex's view of an entry it does not include (e.g. only standard in the
// other dex): take the other dex's row but keep this dex's availability.
function rowFor(dexName, spec, id) {
  const dex = DEXES[dexName];
  const entry = dex[spec.kind].get(id);
  if (entry?.exists) return spec.row(dex, id);
  const [other] = Object.entries(DEXES).filter(([n, d]) => n !== dexName && d[spec.kind].get(id)?.exists);
  if (!other) fail(`${spec.kind} ${id} exists in no dex`);
  return spec.row(other[1], id).map(([k, v]) => (k === 'nonstandard' ? [k, 'Some(Unobtainable)'] : [k, v]));
}

const HEADER = (what) => `// @generated by sim/tools/datagen.mjs from pokemon-showdown ${showdownVersion}.
// Do not edit by hand: run \`node sim/tools/datagen.mjs\`.
//
// ${what}
//
// Data from Pokémon Showdown (https://github.com/smogon/pokemon-showdown),
// MIT License, Copyright (c) 2011-2026 Guangcong Luo and other contributors.
`;

function genGen9() {
  let out = HEADER('Generation 9 (Scarlet/Violet) tables. Entries not in Scarlet/Violet are\n// tagged `nonstandard`.');
  out += `
use crate::MoveCategory::*;
use crate::Nonstandard::*;
use crate::Type::*;
use crate::{
    AbilityData, AbilityFlags, AbilityId, AbilitySlots, Dex, Event as E, EventHandler as H, EventPrefix as P, EventSet,
    Fraction, GenderRule, ItemData, ItemId, MoveData, MoveFlags as F, MoveTarget as T, NameIndex, Secondary,
    SelfSwitch, SpeciesData, SpeciesId, StatBoosts as B, Stats, StatusId as St, TeraType, TypeSet,
};

/// The Scarlet/Violet dex (Showdown's \`gen9\`).
pub static DEX: Dex = Dex {
    name: "gen9",
    species: &SPECIES_TABLE,
    moves: &MOVE_TABLE,
    abilities: &ABILITY_TABLE,
    items: &ITEM_TABLE,
    names: &NAMES,
};
`;
  out += '\n';
  for (const spec of KINDS) out += blankRow(spec);
  out += `
/// Ability slots from ability indices.
pub(crate) const fn slots(primary: u16, secondary: Option<u16>, hidden: Option<u16>, special: Option<u16>) -> AbilitySlots {
    const fn id(i: Option<u16>) -> Option<AbilityId> {
        match i {
            Some(i) => Some(AbilityId(i)),
            None => None,
        }
    }
    AbilitySlots { primary: AbilityId(primary), secondary: id(secondary), hidden: id(hidden), special: id(special) }
}
`;
  for (const spec of KINDS) {
    const ids = IDS[spec.kind];
    out += `\n/// The ${spec.kind} table by value, so variant dexes can derive patched copies at\n/// compile time. Each dex materialises it once, in a \`static\`.\n#[rustfmt::skip]\n#[allow(clippy::large_const_arrays)]\npub(crate) const ${spec.table}: [${spec.rowType}; ${ids.length}] = [\n`;
    for (const id of ids) out += `    ${rowExpr(spec, rowFor('gen9', spec, id))},\n`;
    out += '];\n';
  }
  for (const spec of KINDS) {
    const mod = spec.kind;
    out += `\n/// The ${ID_DOC[mod]} IDs of both dexes, one constant per entry, named after it.\n#[rustfmt::skip]\npub mod ${mod} {\n    use crate::${spec.idType};\n`;
    const seen = new Map();
    IDS[spec.kind].forEach((id, i) => {
      const name = displayName(spec.kind, id);
      const c = constName(name);
      if (seen.has(c)) fail(`${spec.kind}: constant ${c} for both ${seen.get(c)} and ${name}`);
      seen.set(c, name);
      out += `    /// ${name}\n    pub const ${c}: ${spec.idType} = ${spec.idType}(${i});\n`;
    });
    out += '}\n';
  }
  out += genNameIndex();
  out += genTypeChartCheck();
  return out;
}

/** The kind of entry each ID module holds, for its doc. */
const ID_DOC = { species: 'species', moves: 'move', abilities: 'ability', items: 'item' };

/** An entry's display name (the other dex's for an entry only it has). */
function displayName(kind, id) {
  return DEXES.gen9[kind].get(id).name || DEXES.champions[kind].get(id).name;
}

// Each table's rows sorted by their names' `toID`, which the dex's name
// lookups binary-search. IDs must be unique and at most `MAX_ID_LEN` long.
const MAX_ID_LEN = 64;
function genNameIndex() {
  let out = `\n/// Each table's rows in the order of their names' Showdown IDs (\`toID\`), for\n/// [\`Dex\`]'s name lookups. Both dexes use it: their names are the same.\n#[rustfmt::skip]\npub static NAMES: NameIndex = NameIndex {\n`;
  for (const spec of KINDS) {
    const rows = IDS[spec.kind].map((id, i) => [toID(displayName(spec.kind, id)), i]);
    rows.sort((a, b) => (a[0] < b[0] ? -1 : a[0] > b[0] ? 1 : 0));
    rows.forEach(([id], k) => {
      if (!id || id.length > MAX_ID_LEN) fail(`${spec.kind}: name id ${JSON.stringify(id)} is empty or too long`);
      if (k > 0 && rows[k - 1][0] === id) fail(`${spec.kind}: two names with the id ${id}`);
    });
    out += `    ${spec.kind}: &[\n${numbers(rows.map(([, i]) => i), '        ')}\n    ],\n`;
  }
  return out + '};\n';
}

function genTypeChartCheck() {
  const code = { 0: 'N', 1: 'S', 2: 'R', 3: 'I' };
  const rows = TYPES.map((atk) => `        [${TYPES.map((def) => code[DEXES.gen9.types.get(def).damageTaken[atk]]).join(', ')}],`);
  return `
/// Showdown's type chart, \`[attacker][defender]\`, to check the hand-written
/// chart in \`types.rs\` against.
#[cfg(test)]
#[rustfmt::skip]
mod type_chart_check {
    use crate::{Effectiveness, Type};

    const N: Effectiveness = Effectiveness::NEUTRAL;
    const S: Effectiveness = Effectiveness::Exp(1);
    const R: Effectiveness = Effectiveness::Exp(-1);
    const I: Effectiveness = Effectiveness::Immune;

    const SHOWDOWN: [[Effectiveness; 18]; 18] = [
${rows.join('\n')}
    ];

    #[test]
    fn type_chart_matches_showdown() {
        for a in Type::ALL {
            for d in Type::ALL {
                assert_eq!(a.against(d), SHOWDOWN[a as usize][d as usize], "{a:?} vs {d:?}");
            }
        }
    }
}
`;
}

function genChampions() {
  let out = HEADER("Pokémon Champions tables: the Gen 9 tables with the fields that Showdown's\n// `champions` mod changes. IDs are shared with `gen9`.");
  out += `
#![allow(unused_imports)]

use crate::MoveCategory::*;
use crate::Nonstandard::*;
use crate::Type::*;
use crate::gen9;
use crate::{
    AbilityData, AbilityFlags, AbilityId, AbilitySlots, Dex, Event as E, EventHandler as H, EventPrefix as P, EventSet,
    Fraction, GenderRule, ItemData, ItemId, MoveData, MoveFlags as F, MoveTarget as T, Secondary, SelfSwitch,
    SpeciesData, SpeciesId, StatBoosts as B, Stats, StatusId as St, TeraType, TypeSet,
};

use crate::gen9::slots;

pub use crate::gen9::{abilities, items, moves, species};

/// The Pokémon Champions dex (Showdown's \`champions\` mod).
pub static DEX: Dex = Dex {
    name: "champions",
    species: &SPECIES_TABLE,
    moves: &MOVE_TABLE,
    abilities: &ABILITY_TABLE,
    items: &ITEM_TABLE,
    names: &gen9::NAMES,
};
`;
  for (const spec of KINDS) {
    const ids = IDS[spec.kind];
    const name = spec.table;
    const patches = [];
    ids.forEach((id, i) => {
      const base = new Map(rowFor('gen9', spec, id));
      for (const [field, value] of rowFor('champions', spec, id)) {
        if (base.get(field) === value) continue;
        // The dexes share \`gen9::NAMES\`.
        if (field === 'name') fail(`${spec.kind} ${id}: its name differs between the dexes`);
        patches.push(`    t[${i}].${field} = ${value};`);
      }
    });
    out += `\n/// ${patches.length} field overrides.\n#[rustfmt::skip]\nstatic ${name}: [${spec.rowType}; ${ids.length}] = {\n    let mut t = gen9::${name};\n${patches.join('\n')}${patches.length ? '\n' : ''}    t\n};\n`;
  }
  return out;
}

/** Wraps a list of numbers into lines of at most ~110 characters. */
function numbers(list, indent) {
  const lines = [];
  let line = '';
  for (const n of list) {
    const item = `${n},`;
    if (line && line.length + item.length + 1 > 110 - indent.length) {
      lines.push(indent + line);
      line = '';
    }
    line += (line ? ' ' : '') + item;
  }
  if (line) lines.push(indent + line);
  return lines.join('\n');
}

/** Formats Rust source with the repository's rustfmt configuration. */
function rustfmt(source) {
  return execFileSync('rustfmt', ['--edition', '2024', '--config-path', join(root, 'rustfmt.toml'), '--emit', 'stdout'], {
    input: source,
    encoding: 'utf8',
    maxBuffer: 64 * 1024 * 1024,
  });
}

// ------------------------------------------------------------- regulations
// Pokémon Champions' regulations, read from Showdown's formats
// (`config/formats.ts`): each regulation's VGC, VGC best-of-3 and BSS
// formats, their rulesets and their banlist. A regulation is a
// `gen9championsvgc2026reg<x>` format on the `champions` mod; one on a mod
// of its own (Reg M-B's frozen `championsregmb`) plays with other data and
// is left out. The list is pinned: a regulation Showdown adds or drops
// stops the generator, so a re-pin decides which one is current.

const REGULATIONS = ['M-D'];
const CURRENT_REGULATION = 'M-D';
// A regulation's formats, in the order of `RegulationFormatKind::ALL`
// (`regulation.rs`: Vgc, VgcBestOf3, Bss), with the rulesets
// upstream's pikapro-validate ports (Flat Rules and what only the battle or the
// client reads).
const REGULATION_FORMATS = [
  { id: (x) => `gen9championsvgc2026reg${x}`, gameType: 'doubles', ruleset: ['Flat Rules', 'VGC Timer', 'Open Team Sheets'] },
  { id: (x) => `gen9championsvgc2026reg${x}bo3`, gameType: 'doubles', ruleset: ['Flat Rules', 'VGC Timer', 'Force Open Team Sheets', 'Best of = 3'] },
  { id: (x) => `gen9championsbssreg${x}`, gameType: 'singles', ruleset: ['Flat Rules', 'VGC Timer'] },
];

function regulations() {
  const found = [];
  for (const format of Dex.formats.all()) {
    const m = /^gen9championsvgc2026reg([a-z]+)$/.exec(format.id);
    if (!m) continue;
    if (format.mod !== 'champions') continue; // Reg M-B: `championsregmb`
    const name = /Reg (M-[A-Z])$/.exec(format.name)?.[1];
    if (!name || toID(name) !== m[1]) fail(`regulation format ${format.id}: unexpected name ${format.name}`);
    found.push({ code: m[1], name });
  }
  found.sort((a, b) => (a.code < b.code ? -1 : 1));
  const names = found.map((r) => r.name);
  if (names.join() !== REGULATIONS.join()) {
    fail(`Showdown's Champions regulations are ${names.join(', ')}, datagen knows ${REGULATIONS.join(', ')}: update REGULATIONS (and CURRENT_REGULATION)`);
  }
  if (!REGULATIONS.includes(CURRENT_REGULATION)) fail(`CURRENT_REGULATION ${CURRENT_REGULATION} isn't a regulation`);
  return found.map(({ code, name }) => {
    const formats = REGULATION_FORMATS.map((k) => {
      const f = Dex.formats.get(k.id(code));
      if (!f.exists) fail(`regulation ${name}: no format ${k.id(code)}`);
      if (f.mod !== 'champions') fail(`${f.id}: mod ${f.mod}, not champions`);
      if ((f.gameType ?? 'singles') !== k.gameType) fail(`${f.id}: game type ${f.gameType}`);
      if (JSON.stringify(f.ruleset) !== JSON.stringify(k.ruleset)) {
        fail(`${f.id}: ruleset ${JSON.stringify(f.ruleset)}, which upstream's pikapro-validate doesn't port (expected ${JSON.stringify(k.ruleset)})`);
      }
      if ((f.unbanlist ?? []).length || (f.restricted ?? []).length) fail(`${f.id}: an unbanlist or restricted list`);
      return { id: f.id, name: f.name, ruleset: f.ruleset, banlist: f.banlist ?? [] };
    });
    const banlist = formats[0].banlist;
    for (const f of formats) {
      if (JSON.stringify(f.banlist) !== JSON.stringify(banlist)) fail(`${f.id}: a banlist other than ${formats[0].id}'s`);
    }
    // Each entry as Showdown's rule table reads it (`validateRule` of
    // `-<entry>`): a ban of one species, move, ability or item is a `Ban`
    // variant upstream's pikapro-validate checks; any other kind (a tag, a type, a
    // nature, `item:noitem`, a numeric rule, a complex ban `A + B`) stops
    // the generator, so a new kind is ported (a `Ban` variant and its
    // check) before it is generated.
    const bans = banlist.map((entry) => {
      const ctx = `${formats[0].id} ban ${entry}`;
      const validated = Dex.formats.validateRule(`-${entry}`);
      if (typeof validated !== 'string' || !validated.startsWith('-')) {
        fail(`${ctx}: ${JSON.stringify(validated)} isn't a single ban; upstream's pikapro-validate ports no complex bans`);
      }
      const rule = validated.slice(1);
      const parts = rule.split(':');
      if (parts.length !== 2) fail(`${ctx}: ${rule} isn't a species, move, ability or item ban`);
      const [kind, id] = parts;
      if (rule === 'item:noitem') fail(`${ctx}: ${rule} isn't an item ban upstream's pikapro-validate ports`);
      switch (kind) {
        case 'item': return `super::Ban::Item(crate::ItemId(${ref('items', id, ctx)}))`;
        case 'move': return `super::Ban::Move(crate::MoveId(${ref('moves', id, ctx)}))`;
        case 'ability': return `super::Ban::Ability(crate::AbilityId(${ref('abilities', id, ctx)}))`;
        case 'pokemon': return `super::Ban::Pokemon(crate::SpeciesId(${ref('species', id, ctx)}))`;
        case 'basepokemon': return `super::Ban::BasePokemon(crate::SpeciesId(${ref('species', id, ctx)}))`;
        default: return fail(`${ctx}: ${rule} isn't a species, move, ability or item ban`);
      }
    });
    return { name, variant: toID(name).toUpperCase(), formats, bans };
  });
}

function genRegulations() {
  const regs = regulations();
  const current = regs.find((r) => r.name === CURRENT_REGULATION);
  const strs = (list) => `&[${list.map(str).join(', ')}]`;
  return `${HEADER("Pokémon Champions' regulations, from Showdown's formats (`config/formats.ts`).\n// The types and methods are in `regulation.rs`.")}
use super::{RegulationInfo, RegulationShowdownFormat};

/// A Pokémon Champions regulation Showdown plays on the \`champions\` mod.
/// [\`Regulation::CURRENT\`] is the one the \`championsvgc\` and
/// \`championsbss\` presets follow.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash, PartialOrd, Ord)]
#[non_exhaustive]
pub enum Regulation {
${regs.map((r) => `    /// Regulation ${r.name} (\`${r.formats[0].name}\`).\n    ${r.variant},`).join('\n')}
}

${regs.map((r) => `const ${r.variant}: RegulationInfo = RegulationInfo {
    name: ${str(r.name)},
    formats: [
${r.formats.map((f) => `        RegulationShowdownFormat { id: ${str(f.id)}, name: ${str(f.name)}, ruleset: ${strs(f.ruleset)} },`).join('\n')}
    ],
    bans: &[${r.bans.join(', ')}],
};`).join('\n\n')}

impl Regulation {
    /// Every regulation, oldest first.
    pub const ALL: &'static [Regulation] = &[${regs.map((r) => `Regulation::${r.variant}`).join(', ')}];

    /// The current regulation, which \`championsvgc\` and \`championsbss\`
    /// follow (${current.name} as of this release).
    pub const CURRENT: Regulation = Regulation::${current.variant};

    /// What the regulation is.
    pub const fn info(self) -> &'static RegulationInfo {
        match self {
${regs.map((r) => `            Regulation::${r.variant} => &${r.variant},`).join('\n')}
        }
    }
}
`;
}

const outputs = {
  [join(root, 'data/src/gen9.rs')]: rustfmt(genGen9()),
  [join(root, 'data/src/champions.rs')]: rustfmt(genChampions()),
  [join(root, 'data/src/regulation/data.rs')]: rustfmt(genRegulations()),
  ...Object.fromEntries(Object.entries(IDS).map(([kind, ids]) => [ledgerPath(kind), ledgerText(kind, ids)])),
};

const check = process.argv.includes('--check');
let stale = false;
for (const [path, content] of Object.entries(outputs)) {
  let current = '';
  try {
    current = readFileSync(path, 'utf8');
  } catch {}
  if (current === content) continue;
  if (check) {
    console.error(`datagen: ${path} is out of date`);
    stale = true;
  } else {
    writeFileSync(path, content);
    console.log(`wrote ${path}`);
  }
}
const counts = Object.entries(IDS).map(([k, v]) => `${v.length} ${k}`).join(', ');
console.log(`datagen: ${counts} (pokemon-showdown ${showdownVersion})${check && !stale ? ', up to date' : ''}`);
process.exitCode = stale ? 1 : 0;
