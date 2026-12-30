#!/usr/bin/env node
// Every rule of Showdown's that is code, with a hash of its source.
//
// The engine's rules are written by hand from this code, so a new Showdown
// that changes a rule's body must be noticed. sim/showdown-handlers.tsv lists
// what the engine was written from; engine/test/sim_handlers.test.js compares
// it with the installed Showdown and names every rule that differs.
//
//   node sim/tools/handlers.mjs            lists the differences, exit 1 if any
//   node sim/tools/handlers.mjs --write    writes the list, once the engine follows it
//
// One line per function: dex, path, hash. Of a condition its other fields are
// listed too (`<path>.fields`), because the engine writes their durations and
// orders by hand; those of abilities, items and moves come from datagen.mjs.

import { createHash } from 'node:crypto';
import { readFileSync, writeFileSync } from 'node:fs';
import { createRequire } from 'node:module';

const require = createRequire(import.meta.url);
const { Dex, Battle, Pokemon, Side, PRNG } = require('pokemon-showdown');
const sim = (file) => require(`pokemon-showdown/dist/sim/${file}`);
const { FORMAT_ID } = require('../../engine/src/config.js');
const { installedShowdownCommit } = require('../../engine/src/format.js');

export const FILE = new URL('../showdown-handlers.tsv', import.meta.url);
const hash = (text) => createHash('sha256').update(text).digest('hex').slice(0, 16);

/** The functions of `value`, nested objects and lists included, as [path, source]. */
function functions(value, path, seen = new Set()) {
  if (typeof value === 'function') return [[path, value.toString()]];
  if (!value || typeof value !== 'object' || seen.has(value)) return [];
  seen.add(value);
  return Object.keys(value).flatMap((k) => functions(value[k], `${path}.${k}`, seen));
}

/** A condition's fields that are not functions. */
function fields(condition, path) {
  const data = Object.keys(condition).filter((k) => typeof condition[k] !== 'function' && k !== 'desc' && k !== 'shortDesc').sort();
  return [[`${path}.fields`, JSON.stringify(data.map((k) => [k, condition[k]]))]];
}

export function installed() {
  const rows = new Map();
  const put = (dex, list) => list.forEach(([path, source]) => rows.set(`${dex}\t${path}`, hash(source)));
  for (const [name, dex] of [['gen9', Dex.forGen(9)], ['champions', Dex.mod('champions')]]) {
    for (const [kind, table] of [['ability', 'Abilities'], ['item', 'Items'], ['move', 'Moves'], ['condition', 'Conditions']]) {
      for (const id of Object.keys(dex.data[table])) {
        const entry = dex.data[table][id];
        // What the engine has no IDs for (datagen.mjs): made-up Pokémon's, and Z and Max Moves.
        if (['CAP', 'LGPE', 'Custom'].includes(entry.isNonstandard) || entry.isZ || entry.isMax) continue;
        put(name, functions(entry, `${kind}:${id}`));
        const condition = kind === 'condition' ? entry : entry.condition;
        if (condition) put(name, fields(condition, kind === 'condition' ? `condition:${id}` : `${kind}:${id}.condition`));
      }
    }
    put(name, functions(dex.data.Scripts, 'script'));
  }
  const format = Dex.formats.get(FORMAT_ID, true);
  for (const id of ['', ...Dex.formats.getRuleTable(format).keys()]) {
    const rule = id ? Dex.formats.get(id) : format;
    if (rule.exists) put('champions', functions({ ...rule, ruleTable: null }, `rule:${id || FORMAT_ID}`));
  }
  const classes = { Battle, Pokemon, Side, PRNG, Field: sim('field').Field, BattleActions: sim('battle-actions').BattleActions,
    BattleQueue: sim('battle-queue').BattleQueue, Gen5RNG: sim('prng').Gen5RNG, SodiumRNG: sim('prng').SodiumRNG };
  for (const [name, made] of Object.entries(classes)) {
    for (const [part, holder] of [['', made.prototype], ['static ', made]]) {
      for (const k of Object.getOwnPropertyNames(holder)) {
        const d = Object.getOwnPropertyDescriptor(holder, k);
        for (const f of [d.value, d.get, d.set]) {
          if (typeof f === 'function' && k !== 'prototype') put('sim', [[`${name}.${part}${k}`, f.toString()]]);
        }
      }
    }
  }
  return rows;
}

export function written(text = readFileSync(FILE, 'utf8')) {
  const lines = text.trimEnd().split('\n').filter((l) => !l.startsWith('#')).map((l) => l.split('\t'));
  return new Map(lines.map(([dex, path, h]) => [`${dex}\t${path}`, h]));
}

/** What `now` adds, drops and changes against `then`, one line each. */
export function differences(then, now) {
  const out = [];
  for (const [k, h] of now) if (then.get(k) !== h) out.push(`${then.has(k) ? 'changed' : 'added'}\t${k}`);
  for (const k of then.keys()) if (!now.has(k)) out.push(`dropped\t${k}`);
  return out.sort();
}

if (process.argv[1] === new URL(import.meta.url).pathname) {
  const now = installed();
  if (process.argv[2] === '--write') {
    const rows = [...now].map(([k, h]) => `${k}\t${h}`).sort();
    writeFileSync(FILE, `# Showdown's rules in code at ${installedShowdownCommit()}: sim/tools/handlers.mjs\n${rows.join('\n')}\n`);
    console.log(`${rows.length} written`);
  } else {
    const changes = differences(written(), now);
    if (changes.length) console.log(changes.join('\n'));
    process.exitCode = changes.length ? 1 : 0;
  }
}
