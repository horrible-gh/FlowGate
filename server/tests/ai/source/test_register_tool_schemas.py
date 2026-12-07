"""The register_document tool schemas an API provider's model sees: routing is the server's, never the model's."""
import pytest

from flowgate.ai.source.tools import api_server as tools

# Every routing name a model must never be able to set, in any spelling the inbox handlers accept.
SERVER_OWNED_FIELDS = sorted({
    "action", "project", "module", "group", "group_name", "doc_id", "doc_ref",
    "target_id", "prev_doc_id", "token", "raw_token", "cwd", "root", "source_root",
})


@pytest.mark.parametrize("scope", ["new", "edit", "review", "test_run"])
def test_register_schema_exposes_no_server_owned_field(scope):
    schema = tools.REGISTER_SCHEMAS[scope]
    assert set(schema["properties"]).isdisjoint(SERVER_OWNED_FIELDS)
    assert schema["additionalProperties"] is False


@pytest.mark.parametrize("scope", ["new", "edit", "review", "test_run"])
@pytest.mark.parametrize("field", SERVER_OWNED_FIELDS)
def test_register_input_naming_a_routing_field_is_refused(scope, field):
    with pytest.raises(tools.ToolError) as caught:
        tools.validate(tools.REGISTER_SCHEMAS[scope], {field: "injected"})
    assert caught.value.reason == "schema_validation_failed"
    assert caught.value.status == 422
