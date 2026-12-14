'use strict';
// A player's own view of the battle [B2, check 1.3]: Showdown's log cut for that player's channel by
// Showdown's own splitter (public lines plus that side's own |split| lines, never the other side's),
// without wall-clock |t:| lines, and with every nature removed from the opponent's open team sheet.
//
// playerView(log: string[], side) -> string     the view, lines joined with '\n'
// viewLines(log: string[], side) -> string[]    the same, as lines (log may be any chunk that starts on
//                                               a log-entry boundary; Showdown adds a |split| triple at once)
// filterOpponentNature(line, side) -> line      only touches '|showteam|<opponent>|' lines

const {extractChannelMessages} = require('pokemon-showdown/dist/sim/battle');

const CHANNEL = {p1: 1, p2: 2};
const OPPONENT = {p1: 'p2', p2: 'p1'};
const NATURE_FIELD = 5; // Teams.pack: name|species|item|ability|moves|nature|evs|gender|ivs|...

function filterOpponentNature(line, side) {
	const prefix = `|showteam|${OPPONENT[side]}|`;
	if (!line.startsWith(prefix)) return line;
	const sets = line.slice(prefix.length).split(']').map(set => {
		const fields = set.split('|');
		if (fields.length > NATURE_FIELD) fields[NATURE_FIELD] = '';
		return fields.join('|');
	});
	return prefix + sets.join(']');
}

function viewLines(log, side) {
	const channel = CHANNEL[side];
	if (!channel) throw new Error(`unknown side ${side}`);
	const out = [];
	for (const line of extractChannelMessages(log.join('\n'), [channel])[channel]) {
		if (line.startsWith('|t:|')) continue;
		out.push(filterOpponentNature(line, side));
	}
	return out;
}

function playerView(log, side) {
	return viewLines(log, side).join('\n');
}

module.exports = {playerView, viewLines, filterOpponentNature};
