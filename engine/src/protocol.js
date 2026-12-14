'use strict';
// Bridge frames, Node side (check 1.5). The same byte format as vespasian/bridge/protocol.py.
//
//   header (12 bytes, big-endian): magic u32 = 0x56455350 ('VESP') | body length u32 | CRC32 of body u32
//   body: UTF-8 JSON (one object per frame)
//
//   encode(obj) -> Buffer
//   encodeBody(jsonString) -> Buffer     (for callers that build the JSON text themselves)
//   new FrameDecoder(); dec.push(chunk) -> array of decoded objects. Handles frames split across chunks
//     and several frames in one chunk. A bad magic, a body over MAX_BODY or a CRC mismatch throws
//     FrameError; the decoder is then unusable (the connection must be dropped).
//   crc32(buf) -> unsigned 32-bit integer (standard CRC-32, the same as Python's zlib.crc32).

const zlib = require('zlib');

const MAGIC = 0x56455350;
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
			if (magic !== MAGIC) {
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
				obj = JSON.parse(body.toString('utf8'));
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

module.exports = {MAGIC, HEADER, MAX_BODY, FrameError, FrameDecoder, encode, encodeBody, crc32};
