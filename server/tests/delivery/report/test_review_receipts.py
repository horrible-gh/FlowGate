"""The stored receipt of a review dry run: which claim takes it."""
from flowgate.delivery.report.repository import review_receipts
from testkit import seed

ISSUED, CLAIMED, EXPIRES = "2026-01-05T09:00:00+09:00", "2026-01-05T10:00:00+09:00", "2026-01-06T09:00:00+09:00"


def test_a_claim_without_a_time_takes_no_receipt_and_leaves_it_usable(flow, tr, admin_user, store):
    token = seed.tokens.issue_worker_token(tr, admin_user, action_scope="review")
    named = {"receipt_id": "receipt-1", "token_id": token["token_id"], "project_id": flow["project_id"],
             "group_id": flow["group_id"], "doc_id": tr["doc_id"], "revision_no": 1, "payload_identity": "p"}
    review_receipts.create(**named, issued_at=ISSUED, expires_at=EXPIRES, encoding_provenance=None)

    with store.transaction():
        without_a_time = review_receipts.claim(**named, claimed_at=None)
    unused = review_receipts.get("receipt-1")["used_at"]
    with store.transaction():
        in_time = review_receipts.claim(**named, claimed_at=CLAIMED)

    assert (without_a_time, unused) == (False, None)
    assert in_time is True and review_receipts.get("receipt-1")["used_at"] == CLAIMED
