import pytest
from nexus_core.research.request_policy import (
    retrieval_query_allowance,
    supplemental_query_allowance,
)


def test_five_tasks_keep_room_for_supplements_rebuild_and_report_with_twenty_four_cap() -> None:
    remaining = 24 - 2  # Successful scope and decomposition.
    searches = []
    for pending in range(4, -1, -1):
        allowance = retrieval_query_allowance(
            remaining_requests=remaining,
            pending_tasks=pending,
            query_allowance=14 - sum(searches) - pending,
            supplemental=False,
        )
        assert allowance >= 1
        searches.append(allowance)
        remaining -= allowance
    assert sum(searches) == 6
    remaining -= 2  # First ledger and assessment.
    assert supplemental_query_allowance(remaining) == 2
    for pending in [1, 0]:
        assert (
            retrieval_query_allowance(
                remaining_requests=remaining,
                pending_tasks=pending,
                query_allowance=2 - pending,
                supplemental=True,
            )
            == 1
        )
        remaining -= 1
    remaining -= 4  # Empty-response retry for both rebuilt structured stages.
    assert remaining >= 6  # Synthesis, review, repair-review with one empty retry each.


def test_low_allowance_skips_optional_supplement_and_never_drops_report_reserve() -> None:
    assert supplemental_query_allowance(10) == 0
    assert supplemental_query_allowance(11) == 1
    assert (
        retrieval_query_allowance(
            remaining_requests=10, pending_tasks=0, query_allowance=3, supplemental=False
        )
        == 0
    )


def test_two_tasks_three_generations_keep_report_after_empty_structured_retries() -> None:
    remaining = 24 - 4  # Scope and decomposition each retried one empty response.
    searches = []
    for pending in [1, 0]:
        allowance = retrieval_query_allowance(
            remaining_requests=remaining,
            pending_tasks=pending,
            query_allowance=14 - sum(searches) - pending,
            supplemental=False,
            query_request_cost=3,
        )
        searches.append(allowance)
        remaining -= allowance * 3
        assert remaining >= 10 + pending * 3
    assert searches == [1, 2]
    remaining -= 4  # First ledger and assessment also retried empty responses.
    assert remaining == 7
    assert supplemental_query_allowance(remaining, query_request_cost=3) == 0
    remaining -= 6  # Synthesis and both report reviews each retry once.
    assert remaining == 1


@pytest.mark.parametrize(
    ("remaining", "cost", "expected"),
    [(12, 3, 0), (13, 3, 1), (15, 3, 1), (16, 3, 2), (18, 9, 0), (19, 9, 1)],
)
def test_supplement_requires_whole_physical_query_cost(
    remaining: int, cost: int, expected: int
) -> None:
    assert supplemental_query_allowance(remaining, query_request_cost=cost) == expected


def test_retry_bound_preserves_each_pending_task_or_refuses_search() -> None:
    assert (
        retrieval_query_allowance(
            remaining_requests=27,
            pending_tasks=1,
            query_allowance=2,
            supplemental=False,
            query_request_cost=9,
        )
        == 0
    )
    assert (
        retrieval_query_allowance(
            remaining_requests=28,
            pending_tasks=1,
            query_allowance=2,
            supplemental=False,
            query_request_cost=9,
        )
        == 1
    )
