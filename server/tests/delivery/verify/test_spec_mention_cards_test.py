"""F172-31: the test card AI's mention keeps this card's values and points at cards/test for the method."""
import pytest

from flowgate.delivery.verify.runs import service as runs
from testkit.fakes.delivery_verify import empty_scenario  # noqa: F401

pytestmark = pytest.mark.usefixtures("empty_scenario")

API = "http://testserver/flowgate/api/v1"
TS = "flowgate.v02test.0172.0020-TS"
DOC = {"doc_id": TS, "project_id": "flowgate", "module": "v02test", "group_id": "flowgate.v02test.0172",
       "title": "scenario"}


@pytest.mark.parametrize("one_stage", [False, True])
def test_mention_carries_the_ts_and_bearer_and_points_at_cards_test(one_stage):
    text = runs._build_test_run_mention(doc=DOC, api_base_url=API, raw_token="tok", locale="ko",
                                        specification=True, one_stage=one_stage)

    assert f"TS: {TS}\n" in text
    assert f"GET {API}/help/items/cards/test" in text
    assert "Authorization: Bearer tok" in text
    for method in ("/test-spec/cases/<case_id>/run", "/test-spec/evidence", "/documents/test-results",
                   '"action": "test_run"'):
        assert method not in text
