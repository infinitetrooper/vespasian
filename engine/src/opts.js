'use strict';
// The structured form of a legal list (Phase 2), for the encoder: opts[i] describes actions[i] by what it
// does, in terms of the side's own request. Built from the request and the legal list only. Pokémon are
// named by request index; obs.own[i] (engine/src/obs.js) is the same Pokémon, so obs.own[i].key (base
// species id, unique within a team) joins either side's options to an observation. The active Pokémon
// are the first ones of the request, so the Pokémon acting in field slot `pos` is request index `pos`.
// Kept compact (no field that can be read from obs): a decide frame carries one entry per joint option.
//
//   structuredOptions(legal, request) -> opts
//   preview:  {kind: 'preview', bring: [4 request indices, 0-based], lead: [2 of them]}
//   turn:     {kind: 'move' | 'switch', slots: [SlotOpt, SlotOpt]}   (slots[pos] = field slot pos's part)
//     SlotOpt {type: 'move', move (0-3 index into the Pokémon's request move list), id (move id), target
//              (null | 1 | 2 | -1 | -2, Showdown's target location: positive = the opponent's field slot
//              1 or 2, negative = the player's own), mega}
//           | {type: 'switch', to (request index of the Pokémon coming in)}
//           | {type: 'pass'}

function slotOpt(s) {
	if (s.type === 'move') return {type: 'move', move: s.move - 1, id: s.id, target: s.target, mega: !!s.mega};
	if (s.type === 'switch') return {type: 'switch', to: s.to - 1};
	return {type: 'pass'};
}

function structuredOptions(legal) {
	if (legal.kind === 'preview') {
		return legal.actions.map(a => ({kind: 'preview', bring: a.bring.map(p => p - 1), lead: a.lead.map(p => p - 1)}));
	}
	return legal.actions.map(a => ({kind: legal.kind, slots: a.slots.map(slotOpt)}));
}

module.exports = {structuredOptions};
