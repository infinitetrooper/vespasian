'use strict';
// TEST MACHINERY (docs/verification/look-ahead/LA7.md): what a player has been shown when its look-ahead starts in a real
// worker, and leaks put in on purpose. Preloaded like lookahead_probe.js, so the product holds no code for it.
//
//   NODE_OPTIONS="--require <this file>" [VESPASIAN_LA_PLANT=NAME] node engine/src/worker.js ...
//
// Every `la_done` frame then carries spy: the sha256 of the player's view lines so far and its request, taken from the game
// itself and not from the look-ahead. VESPASIAN_LA_PLANT: a leak of harness/lookahead_leak.js (PLANTS for open sheets,
// CLOSED_PLANTS for closed ones) is written into every root text.

const crypto = require('node:crypto');
const seam = require('../lookahead_seam'); // (loads no module of the look-ahead)

const forWorker = seam.forWorker;
seam.forWorker = ctx => {
	const root = require('../lookahead/root');
	let now = null; // {game, side, closed} of the text being written
	if (process.env.VESPASIAN_LA_PLANT) {
		const {PLANTS, CLOSED_PLANTS} = require('./lookahead_leak');
		const name = process.env.VESPASIAN_LA_PLANT;
		const plant = r => (now.closed ? CLOSED_PLANTS[name] : PLANTS[name].root)(r, now.game, now.side);
		const {fromPlayer, rootText} = root;
		root.fromPlayer = (player, request, o) => fromPlayer(player, request, {...o, plant});
		root.rootText = o => rootText({...o, plant});
	}
	const seen = new Map(); // q -> hash
	const la = forWorker({...ctx, send: msg => {
		if (msg.t === 'la_done') msg.spy = seen.get(msg.q);
		ctx.send(msg);
	}});
	return {...la, on: m => {
		const p = m.t === 'la' && ctx.pending.get(m.q);
		if (p) {
			now = {game: p.st.game, side: m.s, closed: p.st.rules === 'closed'};
			const lines = p.st.game.viewLines(m.s).filter(l => !(now.closed && l.startsWith('|showteam|')));
			const {rqid, ...request} = p.st.game.request(m.s);
			seen.set(m.q, crypto.createHash('sha256').update(`${lines.join('\n')}\n${JSON.stringify(request)}`).digest('hex'));
		}
		la.on(m);
	}};
};
