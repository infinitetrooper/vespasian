'use strict';
// The bot's look-ahead, the client's side (docs/think-ahead-plan.md, LA5; the brain's: showdown_live/look_ahead.py). Loaded
// only when the brain says that it is on.
//
//   new LookAhead({brain, settings, now = Date.now})      brain: client.js tcpBrain; settings: its .lookAhead, the engine's
//                                                         settings with budget_ms, the longest a turn may take
//     .wants(out) -> whether this is a decision to look ahead at: a turn with more than one option, and team preview when
//         the settings' `preview` is above 0 (open sheets; with closed sheets the engine answers 'unsupported:preview-closed')
//     .decide({pipe, request, refused, out, head, t0}) -> Promise<{reply, look}>
//         reply: the brain's answer, as without a look-ahead: {i, value, chat}; look: for decisions.jsonl, {reason: null when
//         the move is the look-ahead's, raw: the raw policy's move, ms, rows}. It is there before t0 + budget_ms whatever the
//         look-ahead does; only the raw policy's own answer is waited for, as at depth 0.
//     .end(id)      the game is over: its look-aheads stop
//
// The position is written down (engine/src/lookahead/root.js) before anything is awaited; from there on the player and its
// lines are not read again. All that can go wrong here ends in the raw policy's move, with a reason:
//   budget            no time was left for one, or too little of the table was there when it ran out
//   late              the time ran out while the brain was busy
//   unsupported:...   a position the engine does not simulate; closed sheets for a model without guesses
//   error:...         a failure of the engine or of the brain

const {fromPlayer} = require('../../engine/src/lookahead/root');
const {open} = require('../../engine/src/lookahead');

// kept back from the time for the turn: the last simulated step and forward pass, the choice from the table, the sending
const reserve = budget => Math.max(50, Math.min(400, budget / 5));

class LookAhead {
	constructor({brain, settings, now = Date.now}) {
		Object.assign(this, {brain, settings, now, runs: new Set()});
	}

	wants(out) {
		return out.n > 1 && (out.kind === 'move' || (out.kind === 'preview' && this.settings.preview > 0));
	}

	async decide({pipe, request, refused, out, head, t0}) {
		const {brain, settings} = this;
		const {budget_ms: budget, ...cfg} = settings;
		const left = () => t0 + budget - this.now();
		let text = null, reason = null;
		if (left() <= reserve(budget)) reason = 'budget';
		else if (!pipe.calc || !pipe.encoder) reason = 'unsupported:no-facts';
		else {
			try {
				text = fromPlayer(pipe, request, {refused});
			} catch (e) {
				reason = `error:${e.message}`.slice(0, 200);
			}
		}
		const raw = await brain({head: {...head, look: reason || true}, block: out.block});
		if (!raw || raw.t !== 'la') return {reply: raw, look: raw && raw.t === 'act' ? {reason: reason || 'top_prob', raw: raw.i} : null};

		const {g, q} = head;
		const run = {g, search: null};
		this.runs.add(run);
		let timer = null;
		const late = new Promise(resolve => { timer = setTimeout(resolve, Math.max(0, left() - reserve(budget) / 4), 'late'); });
		const stopped = new Promise(resolve => { run.stop = () => resolve('ended'); });
		let ids = 0;
		const evaluate = rows => Promise.all(rows.map(async r => {
			const row = {t: 'la_eval', g, q, id: ++ids, want: r.want, n: r.n, m: r.m};
			const a = r.want !== 'predict' ? await brain.ask(row, r.block) :
				await brain.ask({...row, tk: r.tk, on: r.opp.n, otk: r.opp.tk, split: r.block.length}, Buffer.concat([r.block, r.opp.block]));
			return {v: a.v, top: a.top};
		}));
		const search = async () => {
			let done;
			try {
				const la = open({calc: pipe.calc, encoder: pipe.encoder, evaluate, table: pipe.table, odds: pipe.setOdds});
				const time = Math.floor(left() - reserve(budget));
				if (time < 1) done = {skipped: 'budget', worlds: []};
				else {
					run.search = la.run(text, {...cfg, budget_ms: time, cand: raw.cand, prior: raw.prior || null, value: raw.value, seed: raw.seed});
					done = await run.search;
				}
			} catch (e) {
				done = {skipped: `error:${e.message}`.slice(0, 200), worlds: []};
			}
			return {done, reply: await brain.ask({t: 'la_done', g, q, ...done})};
		};
		const got = await Promise.race([search().catch(e => ({error: e})), late, stopped]);
		clearTimeout(timer);
		this.runs.delete(run);
		if (run.search) run.search.abort();
		brain.forget(g, q);
		const ms = this.now() - t0;
		const use = got.reply && Number.isInteger(got.reply.i) && got.reply.i >= 0 && got.reply.i < out.n;
		const i = use ? got.reply.i : raw.i;
		brain.tell({t: 'la_played', g, q, i});
		const why = typeof got === 'string' ? got : got.error ? `error:${got.error.message}`.slice(0, 200) : got.done.skipped;
		return {reply: {t: 'act', g, q, i, value: raw.value, chat: raw.chat},
			look: {reason: why || (use ? null : 'error:no answer'), raw: raw.i, ms, rows: ids}};
	}

	end(g) {
		for (const run of this.runs) if (run.g === g) run.stop();
		this.brain.tell({t: 'la_end', g});
	}
}

module.exports = {LookAhead, reserve};
