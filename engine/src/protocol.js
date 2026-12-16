'use strict';
// Bridge frames, Node side (check 1.5). The same byte format as vespasian/bridge/protocol.py.
//
//   header (12 bytes, big-endian): magic u32 = 0x56455350 ('VESP') | body length u32 | CRC32 of body u32
//   body: UTF-8 JSON (one object per frame)
//   A 'VESB' frame (magic 0x56455342, the Rust encoder's arrays; docs/verification/phase-4.md, "Rust encoder") has the
//   same header; its body is u32 BE head length | UTF-8 JSON head | the wire block (bytes). The CRC covers the body.
//
//   encode(obj) -> Buffer
//   encodeBody(jsonString) -> Buffer     (for callers that build the JSON text themselves)
//   encodeWithBlock(head, block) / encodeBodyWithBlock(headJson, block) -> Buffer   a 'VESB' frame
//   new FrameDecoder(); dec.push(chunk) -> array of decoded objects (a VESB frame: its head, with .enc = the block). Handles frames split across chunks
//     and several frames in one chunk. A bad magic, a body over MAX_BODY or a CRC mismatch throws
//     FrameError; the decoder is then unusable (the connection must be dropped).
//   crc32(buf) -> unsigned 32-bit integer (standard CRC-32, the same as Python's zlib.crc32).

const zlib = require('zlib');

const MAGIC = 0x56455350;
const MAGIC_BLOCK = 0x56455342;
const HEADER = 12;
const MAX_BODY = 64 * 1024 * 1024;

class FrameError extends Error {
	constructor(message) {
		super(message);
		this.name = 'FrameError';
	}
}

function crc32(buf) {
	return zlib.crc32(buf) >>> 0;
}

function encodeBody(json) {
	const body = Buffer.from(json, 'utf8');
	if (body.length > MAX_BODY) throw new FrameError(`frame body too large: ${body.length} bytes`);
	const out = Buffer.allocUnsafe(HEADER + body.length);
	out.writeUInt32BE(MAGIC, 0);
	out.writeUInt32BE(body.length, 4);
	out.writeUInt32BE(crc32(body), 8);
	body.copy(out, HEADER);
	return out;
}

function encode(obj) {
	return encodeBody(JSON.stringify(obj));
}

function encodeBodyWithBlock(headJson, block) {
	const head = Buffer.from(headJson, 'utf8');
	const len = 4 + head.length + block.length;
	if (len > MAX_BODY) throw new FrameError(`frame body too large: ${len} bytes`);
	const out = Buffer.allocUnsafe(HEADER + len);
	out.writeUInt32BE(MAGIC_BLOCK, 0);
	out.writeUInt32BE(len, 4);
	out.writeUInt32BE(head.length, HEADER);
	head.copy(out, HEADER + 4);
	block.copy(out, HEADER + 4 + head.length);
	out.writeUInt32BE(crc32(out.subarray(HEADER)), 8);
	return out;
}

function encodeWithBlock(head, block) {
	return encodeBodyWithBlock(JSON.stringify(head), block);
}

class FrameDecoder {
	constructor() {
		this.buf = null; // unconsumed bytes
		this.broken = null;
	}

	push(chunk) {
		if (this.broken) throw this.broken;
		let buf = this.buf && this.buf.length ? Buffer.concat([this.buf, chunk]) : chunk;
		const out = [];
		let off = 0;
		while (buf.length - off >= HEADER) {
			const magic = buf.readUInt32BE(off);
			if (magic !== MAGIC && magic !== MAGIC_BLOCK) {
				this.broken = new FrameError(`bad magic 0x${magic.toString(16)} at byte ${off}`);
				throw this.broken;
			}
			const len = buf.readUInt32BE(off + 4);
			if (len > MAX_BODY) {
				this.broken = new FrameError(`frame body too large: ${len} bytes`);
				throw this.broken;
			}
			if (buf.length - off < HEADER + len) break;
			const want = buf.readUInt32BE(off + 8);
			const body = buf.subarray(off + HEADER, off + HEADER + len);
			if (crc32(body) !== want) {
				this.broken = new FrameError(`CRC mismatch in a ${len}-byte frame`);
				throw this.broken;
			}
			let obj;
			try {
				if (magic === MAGIC) {
					obj = JSON.parse(body.toString('utf8'));
				} else {
					if (len < 4 || body.readUInt32BE(0) > len - 4) throw new Error('VESB head length past the body');
					const hl = body.readUInt32BE(0);
					obj = JSON.parse(body.subarray(4, 4 + hl).toString('utf8'));
					obj.enc = Buffer.from(body.subarray(4 + hl));
				}
			} catch (e) {
				this.broken = new FrameError(`frame body is not JSON: ${e.message}`);
				throw this.broken;
			}
			out.push(obj);
			off += HEADER + len;
		}
		// Keep only the unconsumed tail (copied, so a large chunk is not held alive by a small tail).
		this.buf = off < buf.length ? Buffer.from(buf.subarray(off)) : null;
		return out;
	}
}

module.exports = {MAGIC, MAGIC_BLOCK, HEADER, MAX_BODY, FrameError, FrameDecoder, encode, encodeBody, encodeWithBlock,
	encodeBodyWithBlock, crc32};
