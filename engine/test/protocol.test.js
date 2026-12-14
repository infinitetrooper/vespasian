'use strict';
// Bridge frames, Node side (check 1.5). The same byte format is tested from Python in
// tests/phase1/test_protocol.py, which also round-trips frames through this module.
//
// Contract (engine/src/protocol.js):
//   MAGIC = 0x56455350 ('VESP'); header = 12 bytes: magic u32 BE, body length u32 BE, CRC32 of body u32 BE.
//   encode(obj) -> Buffer (body = UTF-8 JSON)
//   new FrameDecoder(); dec.push(chunk) -> array of decoded objects (handles split and merged chunks);
//     a bad magic or CRC throws FrameError.
//   crc32(buf) -> unsigned 32-bit integer (standard CRC-32, as Python's zlib.crc32).

const test = require('node:test');
const assert = require('node:assert/strict');

test('crc32 matches the standard check value', () => {
	const {crc32} = require('../src/protocol');
	assert.equal(crc32(Buffer.from('123456789')), 0xCBF43926);
});

test('encode/decode round trip, including split and merged chunks', () => {
	const {encode, FrameDecoder} = require('../src/protocol');
	const msgs = [{t: 'decide', g: 'g1', s: 'p1', q: 1, actions: ['team 1234']}, {t: 'act', g: 'g1', s: 'p1', q: 1, a: 0}, {t: 'x', u: 'é✓'}];
	const all = Buffer.concat(msgs.map(encode));
	assert.equal(all.readUInt32BE(0), 0x56455350);
	const dec = new FrameDecoder();
	const out = [];
	for (let i = 0; i < all.length; i += 7) out.push(...dec.push(all.subarray(i, i + 7)));
	assert.deepEqual(out, msgs);
	assert.deepEqual(new FrameDecoder().push(all), msgs);
});

test('a corrupted body or bad magic is detected', () => {
	const {encode, FrameDecoder, FrameError} = require('../src/protocol');
	const f = Buffer.from(encode({a: 1}));
	f[f.length - 2] ^= 0xff;
	assert.throws(() => new FrameDecoder().push(f), FrameError);
	const g = Buffer.from(encode({a: 1}));
	g[0] = 0;
	assert.throws(() => new FrameDecoder().push(g), FrameError);
});
