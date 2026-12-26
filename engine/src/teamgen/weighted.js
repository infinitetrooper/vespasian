'use strict';
/** The index of the first entry of the rising list `cum` that is above x (the last entry when rounding leaves none). */
function indexAbove(cum, x) {
	let lo = 0, hi = cum.length - 1;
	while (lo < hi) {
		const mid = (lo + hi) >> 1;
		if (cum[mid] > x) hi = mid;
		else lo = mid + 1;
	}
	return lo;
}

module.exports = {indexAbove};
