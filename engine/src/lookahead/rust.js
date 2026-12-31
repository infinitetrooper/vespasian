'use strict';
// Look-ahead's simulated turns on the Rust engine (battles/core/src/look, built by python -m vespasian.rsbattles.build).
//
//   load({buckets, sets, addonPath = ADDON}) -> engine      the files of a team pack; refuses an add-on of other sources
//   engine.player(side (0 | 1), team (packed), closed, hideNames) -> player     a real player, which is told all it sees:
//       player.lines(lines); player.ask(request text, refused); player.rows(); player.chose(i)
//   player.world(worldText(battle), seed) -> world          the world of a turn's choices, as that player imagines it
//   engine.preview([p1's team, p2's], seed, player) -> world    team preview; both players are followed
//   world.position(side) -> {choices, places, block}        a side that is followed: its choices and the model's rows
//   world.cell(seed of the drawn replacements, keep lines) -> cell
//   cell.play(p1's choice, p2's) -> null (both owe a move) | [score of p1, of p2] | [] (a choice was refused)
//   cell.position(side)        cell.lines(side)        cell.draw() -> the next number of its luck, 0 to below 1

const fs = require('node:fs');
const path = require('node:path');
const zlib = require('node:zlib');
const {buildHash} = require('../inputs/buildhash');

const ROOT = path.resolve(__dirname, '..', '..', '..');
const ADDON = path.join(ROOT, 'battles/target/release/vespasian_battles.node');
const TOPS = ['battles', 'calc', 'encoder', 'inputs', 'sim'];
const text = file => zlib.gunzipSync(fs.readFileSync(file)).toString('utf8');

function load({buckets, sets, addonPath = ADDON}) {
	if (!fs.existsSync(addonPath)) throw new Error(`the add-on ${addonPath} does not exist: python -m vespasian.rsbattles.build`);
	// eslint-disable-next-line import/no-dynamic-require
	const addon = require(addonPath);
	if (addon.buildHash() !== buildHash(TOPS)) {
		throw new Error(`the add-on ${addonPath} was built from other sources: python -m vespasian.rsbattles.build`);
	}
	return new addon.Engine(ROOT, text(buckets), text(sets));
}

module.exports = {load, ADDON};
