'use strict';
// Which answers of the opponent a look-ahead plays out, and how much each one counts (setting `replies`).
//
//   cover(actions, top, width, stalls) -> {picked: [index], sigma: [number]}
//     actions   the opponent's legal joint choices (engine/src/actions.js)
//     top       [[index, logp], ...] of ALL of them, best first: the model in the opponent's seat
//     width     how many of the likeliest are taken as they come
//     stalls    move id -> whether it is a protecting move
//   widen(actions, cand, prior, stalls) -> [index]     my own candidates with the same four added where they are missing
//   Taken: the `width` likeliest, then, where none of those does it, for each of its Pokémon the likeliest choice in which it
//   protects itself and the likeliest in which it is switched out. So at most width + 4.
//   Every other choice hands its probability to the taken one most like it (the same move on the same target, the same move, the
//   same kind of thing, slot by slot; equal: the likelier one). sigma is therefore the opponent's whole mix, not a cut of it.

const kind = (o, stalls) => (o.type !== 'move' ? o.type : stalls(o.id) ? 'protect' : 'act');

function alike(a, b, stalls) {
	if (kind(a, stalls) !== kind(b, stalls)) return 0;
	if (a.type === 'pass') return 4;
	if (a.type === 'switch') return a.to === b.to ? 4 : 2;
	return a.id !== b.id ? 1 : a.target === b.target ? (a.mega === b.mega ? 4 : 3.5) : 2.5;
}

/** My candidates with, for each slot, my own likeliest Protect and switch added. prior: as `top`, of all my choices. */
function widen(actions, cand, prior, stalls) {
	return added(actions, cand.slice(), prior, stalls);
}

function added(actions, picked, top, stalls) {
	const does = (i, slot, what) => kind(actions[i].slots[slot], stalls) === what;
	for (const what of ['protect', 'switch']) {
		for (const slot of [0, 1]) {
			if (slot >= actions[picked[0]].slots.length || picked.some(i => does(i, slot, what))) continue;
			const more = top.find(([i]) => does(i, slot, what));
			if (more) picked.push(more[0]);
		}
	}
	return picked;
}

function cover(actions, top, width, stalls) {
	const picked = added(actions, top.slice(0, width).map(([i]) => i), top, stalls);
	const at = new Map(picked.map((i, j) => [i, j]));
	const sigma = picked.map(() => 0);
	for (const [i, lp] of top) {
		let best = at.get(i);
		if (best === undefined) {
			let most = -1;
			picked.forEach((k, j) => { // (picked is not sorted past `width`, but those are the rarer ones)
				const s = actions[i].slots.reduce((sum, o, slot) => sum + alike(o, actions[k].slots[slot], stalls), 0);
				if (s > most) [most, best] = [s, j];
			});
		}
		sigma[best] += Math.exp(lp);
	}
	const sum = sigma.reduce((a, b) => a + b, 0);
	return {picked, sigma: sigma.map(x => x / sum)};
}

module.exports = {cover, widen};
