'use strict';
// Chi-square goodness of fit with its p-value (check 1.6a). No packages: the upper-tail probability of
// the chi-square distribution is the regularized upper incomplete gamma function Q(df/2, x/2), computed
// by its series (x < a + 1) or continued fraction (Numerical Recipes, gser / gcf).

function logGamma(z) {
	// Lanczos approximation (g = 7, n = 9); |error| < 1e-13 for z > 0
	const c = [0.99999999999980993, 676.5203681218851, -1259.1392167224028, 771.32342877765313,
		-176.61502916214059, 12.507343278686905, -0.13857109526572012, 9.9843695780195716e-6,
		1.5056327351493116e-7];
	if (z < 0.5) return Math.log(Math.PI / Math.sin(Math.PI * z)) - logGamma(1 - z);
	z -= 1;
	let x = c[0];
	for (let i = 1; i < 9; i++) x += c[i] / (z + i);
	const t = z + 7.5;
	return 0.5 * Math.log(2 * Math.PI) + (z + 0.5) * Math.log(t) - t + Math.log(x);
}

/** Regularized upper incomplete gamma Q(a, x). */
function gammaQ(a, x) {
	if (x < 0 || a <= 0) throw new Error('gammaQ: bad arguments');
	if (x === 0) return 1;
	const gln = logGamma(a);
	if (x < a + 1) {
		let ap = a, sum = 1 / a, del = sum;
		for (let n = 0; n < 10000; n++) {
			ap += 1;
			del *= x / ap;
			sum += del;
			if (Math.abs(del) < Math.abs(sum) * 1e-15) break;
		}
		return 1 - sum * Math.exp(-x + a * Math.log(x) - gln);
	}
	const FPMIN = 1e-300;
	let b = x + 1 - a, c = 1 / FPMIN, d = 1 / b, h = d;
	for (let i = 1; i < 10000; i++) {
		const an = -i * (i - a);
		b += 2;
		d = an * d + b;
		if (Math.abs(d) < FPMIN) d = FPMIN;
		c = b + an / c;
		if (Math.abs(c) < FPMIN) c = FPMIN;
		d = 1 / d;
		const del = d * c;
		h *= del;
		if (Math.abs(del - 1) < 1e-15) break;
	}
	return Math.exp(-x + a * Math.log(x) - gln) * h;
}

/** Upper-tail p-value of a chi-square statistic with df degrees of freedom. */
function chiSquareP(stat, df) {
	if (!(df > 0)) throw new Error('chiSquareP: df must be positive');
	if (stat <= 0) return 1;
	return gammaQ(df / 2, stat / 2);
}

/** Goodness of fit of observed counts to a uniform distribution over the categories. */
function chiSquareUniform(counts) {
	const k = counts.length;
	if (k < 2) throw new Error('chiSquareUniform: need at least 2 categories');
	const n = counts.reduce((a, b) => a + b, 0);
	const e = n / k;
	let stat = 0;
	for (const o of counts) stat += (o - e) * (o - e) / e;
	const df = k - 1;
	return {stat, df, p: chiSquareP(stat, df), n};
}

module.exports = {chiSquareP, chiSquareUniform, gammaQ, logGamma};
