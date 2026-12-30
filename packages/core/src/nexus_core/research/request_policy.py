"""Allocate optional retrieval without consuming the report's physical request allowance."""

from __future__ import annotations

# Each structured call can retry an empty response once. Report review can repair once
# and review the repair: 2 synthesis + 2 first review + 2 repair review = 6.
REPORT_REQUEST_RESERVE = 6
LEDGER_ASSESSMENT_RESERVE = 4
SUPPLEMENTAL_REQUEST_RESERVE = 2 + LEDGER_ASSESSMENT_RESERVE
INITIAL_REQUEST_RESERVE = (
    REPORT_REQUEST_RESERVE + LEDGER_ASSESSMENT_RESERVE + SUPPLEMENTAL_REQUEST_RESERVE
)


def retrieval_query_allowance(
    *,
    remaining_requests: int,
    pending_tasks: int,
    query_allowance: int,
    supplemental: bool,
    query_request_cost: int = 1,
) -> int:
    """Share searches fairly; planned queries already replace a second model rewrite.

    Keep room for one search per remaining task and downstream structured stages. If
    the optional supplement reserve cannot fit, keep the mandatory first-pass/report
    reserve. One query can embed against multiple generations, with transport retries
    on each target. Reserve that conservative physical cost before optional searches.
    """
    mandatory = REPORT_REQUEST_RESERVE + LEDGER_ASSESSMENT_RESERVE
    cost = max(1, query_request_cost)
    reserve = mandatory if supplemental else INITIAL_REQUEST_RESERVE
    if remaining_requests < reserve + (pending_tasks + 1) * cost:
        reserve = mandatory
    available = remaining_requests - reserve
    fair_share = available // ((pending_tasks + 1) * cost)
    return max(0, min(1 if supplemental else 2, query_allowance, fair_share))


def supplemental_query_allowance(remaining_requests: int, *, query_request_cost: int = 1) -> int:
    # A supplement may change evidence, requiring both ledger and assessment to rebuild.
    return max(
        0,
        min(
            2,
            (remaining_requests - REPORT_REQUEST_RESERVE - LEDGER_ASSESSMENT_RESERVE)
            // max(1, query_request_cost),
        ),
    )
