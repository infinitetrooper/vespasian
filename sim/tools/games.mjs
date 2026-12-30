#!/usr/bin/env node
// Plays games through our own `Game` (engine/src/game.js) and prints all that each player was sent, for
// sim/check's `played` to compare with the engine line by line.
//
// Each input line is a game, its fields separated by tabs: the seed, both packed teams, then every choice
// (`p1 move 1 2, switch 3`), the refused ones too. The answer is a line with the number of lines that follow,
// then, at the start and after each choice: how the choice went, each side's new log lines, and each side's request.

import { createInterface } from 'node:readline';
import { createRequire } from 'node:module';

const require = createRequire(import.meta.url);
const { extractChannelMessages } = require('pokemon-showdown/dist/sim/battle');
const { Game } = require('../../engine/src/game.js');

const SIDES = ['p1', 'p2'];

function play(line) {
  const [seed, p1, p2, ...choices] = line.split('\t');
  const game = new Game({ gameId: seed, seed, teams: { p1, p2 } });
  const out = [];
  let read = 0;
  const look = () => {
    const chunk = game.battle.log.slice(read).join('\n');
    read = game.battle.log.length;
    if (chunk) {
      const views = extractChannelMessages(chunk, [1, 2]);
      SIDES.forEach((side, i) => {
        for (const l of views[i + 1]) if (!l.startsWith('|t:|')) out.push(`${side} ${l}`);
      });
    }
    for (const side of SIDES) if (!game.ended) out.push(`${side} request ${JSON.stringify(game.request(side))}`);
  };
  look();
  for (const text of choices) {
    const side = text.slice(0, 2);
    const { ok, message } = game.choose(side, text.slice(3));
    out.push(`${side} ${ok ? 'accepted' : message}`);
    look();
  }
  out.push(game.ended ? `${game.result.winner} ${game.result.turns}` : 'not over');
  return out;
}

for await (const line of createInterface({ input: process.stdin })) {
  const out = play(line);
  process.stdout.write(`${out.length}\n${out.join('\n')}\n`);
}
