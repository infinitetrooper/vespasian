'use strict';
// TEST MACHINERY (check LA2.5, docs/think-ahead-plan.md 5): the real battle is untouched by a look-ahead in a real worker.
// Preloaded into the worker process, so the product holds no code for it and the decision path no copy of a battle:
//
//   NODE_OPTIONS="--require <this file>" node engine/src/worker.js ...
//
// Every `la_done` frame then carries check: {text, run}: the real battle's JSON, its random generator included, was the
// same before and after the root text was written, and from before the run to its end. run is null when the other
// player's choice was entered in between: then there is nothing to compare.

const seam = require('../lookahead_seam'); // (loads no module of the look-ahead)
const {State} = require('pokemon-showdown/dist/sim/state');

const json = st => JSON.stringify(State.serializeBattle(st.game.battle));
const forWorker = seam.forWorker;

seam.forWorker = ctx => {
	const open = new Map(); // q -> {st, check, at, sent}
	const send = msg => {
		const x = msg.t === 'la_done' && open.get(msg.q);
		if (x) {
			open.delete(msg.q);
			x.check.run = x.at !== null && x.sent === x.st.decisions ? json(x.st) === x.at : null;
			msg.check = x.check;
		}
		ctx.send(msg);
	};
	const la = forWorker({...ctx, send});
	const on = m => {
		const p = m.t === 'la' && ctx.pending.get(m.q);
		if (!p) return la.on(m);
		const x = {st: p.st, check: {text: null, run: null}, at: null, sent: 0};
		open.set(m.q, x);
		setImmediate(() => { // before the run starts, after the choices that came in the same read
			x.at = json(x.st);
			x.sent = x.st.decisions;
		});
		const before = json(x.st);
		la.on(m);
		x.check.text = json(x.st) === before;
	};
	return {...la, on};
};
