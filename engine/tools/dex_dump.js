'use strict';
// The encoder's vocabulary (Phase 2): every id in Showdown's Champions data, as sorted lists.
//
//   node engine/tools/dex_dump.js -> one JSON object {species, moves, items, abilities, types}
//
// "In the Champions data" = the entry exists in Dex.mod('champions') and is not marked non-standard there
// (Showdown marks everything outside Champions as Past, CAP, etc.). Types are all the type ids.

const {Dex} = require('pokemon-showdown');

const DEX = Dex.mod('champions');
const ids = list => [...new Set(list.filter(x => x.exists && !x.isNonstandard).map(x => x.id))].sort();

function dump() {
	return {
		species: ids(DEX.species.all()),
		moves: ids(DEX.moves.all()),
		items: ids(DEX.items.all()),
		abilities: ids(DEX.abilities.all()),
		types: [...new Set(DEX.types.all().filter(t => t.exists).map(t => t.id))].sort(),
	};
}

module.exports = {dump};

if (require.main === module) process.stdout.write(`${JSON.stringify(dump())}\n`);
