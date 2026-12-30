#!/usr/bin/env node
// Plays battles on the pinned Pokémon Showdown and prints their raw logs: the
// reference sim/check compares the engine with. Copied from pikapro-engine
// and changed to play one battle per line of input (sim/README.md).
//
// Each input line is JSON:
//   {
//     "formatid": "gen9customgame",          // any Showdown format id
//     "seed": "gen5,0001000200030004",       // gen5 LCG seed, 4 x 16-bit hex words
//     "teams": ["<export text>", "<export text>"],
//     "choices": ["p1 team 123456", "p2 team 123456", "p1 move 1", ...]
//   }
// and gives one output line, {"log": [...], "error": null or text}. The log is
// what Showdown's BattleStream sends in its `update` chunks (`|split|pN`
// blocks included), with these added where they happened:
//   |rng|random|<args>|<result>     every draw
//   |request|<side>|<JSON>          every request, its JSON as sent
// `error` says which choice Showdown refused, or on which it threw.

import { createInterface } from 'node:readline';
import { createRequire } from 'node:module';

const require = createRequire(import.meta.url);
const { BattleStream, Teams } = require('pokemon-showdown');

function packTeam(text) {
  const sets = Teams.import(text);
  if (!sets) throw new Error(`could not parse team:\n${text}`);
  return Teams.pack(sets);
}

async function play({ formatid, seed, teams, choices }) {
  // `noCatch`: an exception reaches the write that caused it, instead of
  // the stream's error buffer, which drops the log not yet read.
  const stream = new BattleStream({ debug: false, noCatch: true });
  const log = [];
  const errors = [];
  const reader = (async () => {
    for await (const chunk of stream) {
      const [type, ...rest] = chunk.split('\n');
      if (type === 'update') {
        log.push(...rest);
      } else if (type === 'sideupdate') {
        const [side, ...lines] = rest;
        for (const line of lines) {
          if (line.startsWith('|error|')) errors.push(`${side} ${line}`);
          else if (line.startsWith('|request|')) log.push(`|request|${side}|${line.slice(9)}`);
        }
      }
    }
  })();
  stream.write(`>start ${JSON.stringify({ formatid, seed })}`);
  const battle = stream.battle;
  const prng = battle.prng;
  const random = prng.random.bind(prng);
  prng.random = (...args) => {
    const result = random(...args);
    battle.add('rng', 'random', args.join(','), String(result));
    return result;
  };
  for (const i of [0, 1]) stream.write(`>player p${i + 1} ${JSON.stringify({ name: `p${i + 1}`, team: packTeam(teams[i]) })}`);
  for (const choice of choices) {
    try {
      stream.write(`>${choice}`);
    } catch (e) {
      errors.unshift(`Showdown threw: ${e.stack}`);
      // What the throwing write logged before the throw (`_write` sends it
      // only when the write returns).
      stream.battle?.sendUpdates();
      break;
    }
  }
  await stream.writeEnd();
  await reader;
  return { log, error: errors.length ? errors.join('\n') : null };
}

for await (const line of createInterface({ input: process.stdin })) {
  process.stdout.write(`${JSON.stringify(await play(JSON.parse(line)))}\n`);
}
