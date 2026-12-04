import { amount, check, ServiceError } from "./core.js";
// Only completed, engine-generated rounds may enter this selector. Never
// synthesize a payout by rounding a winning result or truncating a free round.
export class RoundChoice {
    range;
    basisMinor;
    low;
    high;
    searchLimit;
    basis;
    ceiling;
    best;
    constructor(range, basisMinor, low, high, searchLimit = 3000) {
        this.range = range;
        this.basisMinor = basisMinor;
        this.low = low;
        this.high = high;
        this.searchLimit = searchLimit;
        amount(basisMinor);
        check(basisMinor > 0, "AMOUNT_INVALID");
        this.basis = BigInt(basisMinor);
        this.ceiling = (this.basis * high.n) / high.d;
    }
    above(total) {
        return BigInt(amount(total)) * this.high.d > this.high.n * this.basis;
    }
    within(total) {
        return (!this.above(total) &&
            (this.low.n < 0n || BigInt(total) * this.low.d >= this.low.n * this.basis));
    }
    consider(candidate, total, attempt) {
        if (this.above(total))
            return false;
        if (!this.best || total > this.best.total)
            this.best = { candidate, total, attempt };
        // Reaching the integer monetary ceiling also proves there can be no closer
        // amount below the requested target, even when that target is fractional.
        return this.within(total) || BigInt(total) === this.ceiling;
    }
    finish(attempts) {
        if (!this.best)
            throw new ServiceError("PREBET_RANGE_UNREACHABLE", "No complete legal round at or below requested upper bound; no debit", 503);
        const { candidate, total, attempt } = this.best, matched = this.within(total);
        return {
            ...candidate,
            attempts,
            resolution: {
                requested_range: this.range,
                basis_minor: this.basisMinor,
                actual_credit_minor: total,
                actual_multiplier: { numerator: total, denominator: this.basisMinor },
                selection: matched ? "within_range" : "nearest_lower_candidate",
                nearest_scope: matched
                    ? "requested_range"
                    : BigInt(total) === this.ceiling
                        ? "monetary_ceiling"
                        : "searched_candidates",
                search_attempts: attempts,
                selected_attempt: attempt,
                search_limit: this.searchLimit,
            },
        };
    }
}
