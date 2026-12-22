'use strict';
// Which Pokémon on the field a player's own lines prove to be shown as themselves: an attack's hit ends Illusion.
//
//   const d = new DirectHits(); d.line(line)   // every view line, in order
//   d.hit('p2a')                               // the Pokémon now in (or last in) that slot has taken an attack's hit in
//                                              // this stay on the field and no |replace| followed: it is no Illusion user
//
// In the pinned Showdown every attack that deals damage runs DamagingHit on its targets, a knockout included, before the
// faint line (sim/battle-actions.js spreadMoveHit, champions/scripts.js the same); Illusion's onDamagingHit then ends the
// disguise with |replace|. That holds for each hit of a multi-hit move, each target of a spread move and a delayed Future
// Sight; a hit taken by a Substitute damages nobody and has no |-damage| line. Such damage is the only kind written with
// no tag on a Pokémon that is not using a move: battle.js writes '[from] ...' for every other source (weather, status,
// items, abilities, recoil, crashes, Curse, traps), and the untagged costs (Curse, Substitute, Belly Drum, ...) fall on
// the move's own user during its move.

const slotOf = ident => (/^(p[12][ab]): /.exec(ident || '') || [])[1] || null;

class DirectHits {
	constructor() {
		this.hits = new Set();
		this.mover = null; // the slot whose move is being read
	}

	line(line) {
		const parts = line.split('|');
		const cmd = parts[1];
		if (!cmd || cmd === 'upkeep' || cmd === 'turn') {
			this.mover = null;
			return;
		}
		const slot = slotOf(parts[2]);
		if (!slot) return;
		if (cmd === 'move') this.mover = slot;
		else if (cmd === '-damage') {
			if (slot !== this.mover && !parts.slice(4).some(Boolean)) this.hits.add(slot);
		} else if (cmd === 'switch' || cmd === 'drag' || cmd === 'replace') this.hits.delete(slot);
		else if (cmd === 'swap' && Number(parts[3]) !== 'ab'.indexOf(slot[2])) {
			const mate = slot.slice(0, 2) + (slot[2] === 'a' ? 'b' : 'a');
			const [a, b] = [this.hits.delete(slot), this.hits.delete(mate)];
			if (a) this.hits.add(mate);
			if (b) this.hits.add(slot);
			if (this.mover === slot) this.mover = mate;
			else if (this.mover === mate) this.mover = slot;
		}
	}

	hit(slot) {
		return this.hits.has(slot);
	}
}

module.exports = {DirectHits};
