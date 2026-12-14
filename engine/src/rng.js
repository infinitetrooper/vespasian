'use strict';
// Small seeded random-number generator for bots and harnesses (sfc32 seeded through splitmix32), so a
// bot's choices are repeatable from its seed. Not used by the battle itself (Showdown has its own PRNG).

function splitmix32(a) {
	return () => {
		a = (a + 0x9e3779b9) | 0;
		let t = a ^ (a >>> 16);
		t = Math.imul(t, 0x21f0aaad);
		t ^= t >>> 15;
		t = Math.imul(t, 0x735a2d97);
		return (t ^ (t >>> 15)) >>> 0;
	};
}

class Rng {
	/** @param {number} seed any 32-bit integer */
	constructor(seed) {
		if (!Number.isFinite(seed)) throw new Error(`Rng needs a numeric seed, got ${seed}`);
		const sm = splitmix32(seed >>> 0);
		this.a = sm(); this.b = sm(); this.c = sm(); this.d = sm();
		for (let i = 0; i < 12; i++) this.u32();
	}
	/** Uniform 32-bit unsigned integer. */
	u32() {
		const t = (((this.a + this.b) | 0) + this.d) | 0;
		this.d = (this.d + 1) | 0;
		this.a = this.b ^ (this.b >>> 9);
		this.b = (this.c + (this.c << 3)) | 0;
		this.c = (this.c << 21) | (this.c >>> 11);
		this.c = (this.c + t) | 0;
		return t >>> 0;
	}
	/** Uniform integer in [0, n), exactly uniform (rejection sampling). */
	int(n) {
		if (!(n >= 1 && n <= 0x100000000) || !Number.isInteger(n)) throw new Error(`Rng.int: bad n ${n}`);
		const limit = 0x100000000 - (0x100000000 % n);
		for (;;) {
			const x = this.u32();
			if (x < limit) return x % n;
		}
	}
	/** Uniform float in [0, 1). */
	float() {
		return this.u32() / 0x100000000;
	}
	pick(arr) {
		return arr[this.int(arr.length)];
	}
}

module.exports = {Rng};
