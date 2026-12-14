'use strict';
// The legal-action list, built ONLY from the request the player is shown [C1]. This module loads no
// simulator code and never sees a battle object (check 1.2f); everything comes from the request.
//
// legalActions(request, {exclude?: string[]}) -> {kind: 'preview'|'move'|'switch'|'wait', actions: Action[]}
//   Action = {choice, slots: [SlotOption, SlotOption]}                     (turns: one joint choice [A5])
//          | {choice: 'team ABCD', bring: [4 team positions], lead: [2 of them]}  (team preview)
//   SlotOption = {type: 'move', move: 1-4, id, target: null|1|2|-1|-2, mega: boolean}
//              | {type: 'switch', to: team position 1-6} | {type: 'pass'}
//   (A Mega X / Mega Y option also carries megaEvent: 'megax' | 'megay'; Champions has none today.)
//
// Rules applied (each mirrors what Showdown accepts for that request):
//   - Preview: every bring-4 / lead-2 combination once (90); canonical string = the two leads in
//     ascending order, then the two benched in ascending order.
//   - A fainted or commanding active, or a slot not asked to switch in a forced-switch request, has
//     the single option 'pass'.
//   - Moves: every move the request does not mark disabled; a locked move (no target type in the
//     request) is sent without a target. Targets: every target location Showdown's target check accepts
//     for the move's target type, the partner included [C6]; non-choosable target types take none.
//   - Mega Evolution: offered with each move while the request allows it; at most one slot per turn.
//   - Switches: to every live benched Pokémon unless the request shows the slot as trapped (a hidden
//     trap is not shown, so the switch stays on the list and a refusal is handled by C1); both slots
//     can't switch to the same Pokémon. Forced switches: switch-ins and passes exactly as Showdown counts
//     them (a Revival Blessing slot counts as a flagged slot and may pass when no live Pokémon is benched).

const PREVIEW_COUNT = 90;
const CHOOSABLE_TARGETS = new Set(['normal', 'any', 'adjacentAlly', 'adjacentAllyOrSelf', 'adjacentFoe']);
const MEGA_FLAGS = [['canMegaEvo', 'mega'], ['canMegaEvoX', 'megax'], ['canMegaEvoY', 'megay']];

function isFainted(mon) {
	return !mon || / fnt$/.test(mon.condition || '');
}

function combos(arr, k) {
	if (k === 0) return [[]];
	if (arr.length < k) return [];
	const [h, ...t] = arr;
	return [...combos(t, k - 1).map(c => [h, ...c]), ...combos(t, k)];
}

/** Target locations a move of this target type may name, for a user in slot `slot` (0-based). */
function targetLocs(targetType, slot, nSlots) {
	if (!CHOOSABLE_TARGETS.has(targetType)) return [null];
	const sourceLoc = -(slot + 1);
	const out = [];
	for (const loc of [1, 2, 3, -1, -2, -3]) {
		if (Math.abs(loc) > nSlots) continue;
		const isSelf = loc === sourceLoc;
		const isFoe = loc > 0;
		const across = -(nSlots + 1 - loc);
		const isAdjacent = loc > 0 ? Math.abs(across - sourceLoc) <= 1 : Math.abs(loc - sourceLoc) === 1;
		let ok;
		switch (targetType) {
		case 'normal': ok = isAdjacent; break;
		case 'adjacentAlly': ok = isAdjacent && !isFoe; break;
		case 'adjacentAllyOrSelf': ok = (isAdjacent && !isFoe) || isSelf; break;
		case 'adjacentFoe': ok = isAdjacent && isFoe; break;
		case 'any': ok = !isSelf; break;
		default: ok = false;
		}
		if (ok) out.push(loc);
	}
	return out;
}

function previewActions(request) {
	const team = (request.side && request.side.pokemon) || [];
	const positions = team.map((_, i) => i + 1);
	const bringN = Math.min(request.maxChosenTeamSize || positions.length, positions.length);
	const leadN = Math.min(2, bringN);
	const actions = [];
	for (const bring of combos(positions, bringN)) {
		for (const lead of combos(bring, leadN)) {
			const bench = bring.filter(p => !lead.includes(p));
			actions.push({choice: `team ${[...lead, ...bench].join('')}`, bring: bring.slice(), lead: lead.slice()});
		}
	}
	return actions;
}

function moveString(o) {
	let s = `move ${o.move}`;
	if (o.target !== null) s += ` ${o.target}`;
	if (o.mega) s += ` ${o.megaEvent || 'mega'}`;
	return s;
}

function slotString(o) {
	if (o.type === 'move') return moveString(o);
	if (o.type === 'switch') return `switch ${o.to}`;
	return 'pass';
}

/** Live benched Pokémon a slot may switch to (team positions, 1-based). */
function benchTargets(team, nActive) {
	const out = [];
	for (let i = nActive; i < team.length; i++) if (!isFainted(team[i])) out.push(i + 1);
	return out;
}

function moveSlotOptions(request, slot) {
	const team = request.side.pokemon;
	const nActive = request.active.length;
	const mon = team[slot];
	const data = request.active[slot];
	if (!data || isFainted(mon) || mon.commanding) return [{type: 'pass'}];
	const opts = [];
	const megaEvents = MEGA_FLAGS.filter(([flag]) => data[flag]).map(([, ev]) => ev);
	(data.moves || []).forEach((m, k) => {
		if (m.disabled) return;
		for (const target of targetLocs(m.target, slot, nActive)) {
			opts.push({type: 'move', move: k + 1, id: m.id, target, mega: false});
			for (const ev of megaEvents) {
				const o = {type: 'move', move: k + 1, id: m.id, target, mega: true};
				if (ev !== 'mega') o.megaEvent = ev;
				opts.push(o);
			}
		}
	});
	if (!data.trapped) {
		for (const to of benchTargets(team, nActive)) opts.push({type: 'switch', to});
	}
	return opts;
}

function switchSlotOptions(request, slot, passAllowed) {
	const team = request.side.pokemon;
	const nActive = request.forceSwitch.length;
	if (!request.forceSwitch[slot]) return [{type: 'pass'}];
	const mon = team[slot];
	if (mon && mon.reviving) {
		// Revival Blessing: the slot picks any fainted Pokémon of its team to revive, an active partner
		// that fainted this turn included (Showdown's chooseSwitch allows an active slot here). It may pass
		// only when Showdown has a pass to give (no live Pokémon left on the bench; found by check 1.2b, U4).
		const out = [];
		for (let i = 0; i < team.length; i++) if (isFainted(team[i])) out.push({type: 'switch', to: i + 1});
		if (passAllowed) out.push({type: 'pass'});
		return out;
	}
	const opts = benchTargets(team, nActive).map(to => ({type: 'switch', to}));
	if (passAllowed) opts.push({type: 'pass'});
	return opts;
}

function jointActions(perSlot, check) {
	let partial = [[]];
	for (const opts of perSlot) {
		const next = [];
		for (const p of partial) for (const o of opts) next.push([...p, o]);
		partial = next;
	}
	const out = [];
	for (const slots of partial) {
		if (!check(slots)) continue;
		out.push({choice: slots.map(slotString).join(', '), slots});
	}
	return out;
}

function sameSwitchTarget(slots) {
	const tos = slots.filter(s => s.type === 'switch').map(s => s.to);
	return new Set(tos).size !== tos.length;
}

function legalActions(request, {exclude} = {}) {
	const ex = new Set(exclude || []);
	const finish = (kind, actions) => ({kind, actions: ex.size ? actions.filter(a => !ex.has(a.choice)) : actions});
	if (!request || request.wait) return {kind: 'wait', actions: []};
	if (request.teamPreview) return finish('preview', previewActions(request));
	if (request.forceSwitch) {
		// Showdown's own counts (Side.clearChoice): every flagged slot, a Revival Blessing slot included,
		// needs a switch-in or a pass; switch-ins = min(flagged, live bench), the rest are passes. A
		// switch-in needs a switch left when it is reached (otherwise Showdown throws), a revive uses one
		// up if any is left, and the choice is complete only when none is left (fixed by check 1.2b, U4).
		const team = request.side.pokemon;
		const nActive = request.forceSwitch.length;
		const flagged = request.forceSwitch.filter(Boolean).length;
		const canIn = benchTargets(team, nActive).length;
		const forcedSwitches = Math.min(flagged, canIn);
		const passes = flagged - forcedSwitches;
		const perSlot = request.forceSwitch.map((_, i) => switchSlotOptions(request, i, passes > 0));
		const actions = jointActions(perSlot, slots => {
			if (sameSwitchTarget(slots)) return false;
			let switchesLeft = forcedSwitches, passesLeft = passes;
			for (let i = 0; i < slots.length; i++) {
				if (!request.forceSwitch[i]) continue;
				const s = slots[i];
				if (s.type === 'pass') {
					if (passesLeft <= 0) return false;
					passesLeft--;
				} else if (team[i] && team[i].reviving) {
					switchesLeft = Math.max(0, switchesLeft - 1);
				} else {
					if (switchesLeft <= 0) return false;
					switchesLeft--;
				}
			}
			return switchesLeft === 0;
		});
		return finish('switch', actions);
	}
	if (request.active) {
		const perSlot = request.active.map((_, i) => moveSlotOptions(request, i));
		const actions = jointActions(perSlot, slots =>
			!sameSwitchTarget(slots) && slots.filter(s => s.type === 'move' && s.mega).length <= 1);
		return finish('move', actions);
	}
	return {kind: 'wait', actions: []};
}

module.exports = {legalActions, PREVIEW_COUNT, targetLocs, slotString};
