"""``capability_warning_findings`` of the work plan service: which T/TR assignments the server asks to be confirmed.

A step with no provider never warns; a T or TR step whose provider cannot write source and run tests warns once through the T
step of a pair when both sides ask the same question, and once for each side when they differ. Real providers come from the AI
settings (``seed.providers``: every registered one is capable); a provider that is not capable has no real counterpart, so
those cases use the ``effective_providers`` fake."""
from testkit.seed import flow_workplan, providers

WEAK = {"exec_type": "", "enabled": True}


def pair(t_provider, tr_provider):
    from flowgate.flow.workplan.plan import service as wp

    t, tr = wp.make_step("T", 1, "TR#1", "instruction"), wp.make_step("TR", 1, "T#1", "result")
    t["provider_id"], tr["provider_id"] = t_provider, tr_provider
    return [t, tr]


def findings(project, steps):
    from flowgate.flow.workplan.plan import service as wp

    return wp.capability_warning_findings({"steps": steps}, project["project_id"])


def keys(project, steps):
    return [f["step_key"] for f in findings(project, steps)]


def test_steps_with_no_provider_never_warn(project):
    assert findings(project, pair(None, None)) == []


def test_only_t_and_tr_are_asked_about(project, effective_providers):
    from flowgate.flow.workplan.plan import service as wp

    effective_providers.append({"id": "aip_weak", "name": "Weak", **WEAK})
    design, plan = wp.make_step("D", 1, None, "single"), wp.make_step("P", 1, None, "single")
    design["provider_id"], plan["provider_id"] = "aip_weak", "aip_gone"

    assert findings(project, [design, plan]) == []


def test_a_weak_provider_on_the_t_side_alone_warns_for_t_only(project, effective_providers):
    effective_providers.append({"id": "aip_weak_a", "name": "Weak A", **WEAK})

    [finding] = findings(project, pair("aip_weak_a", None))

    assert (finding["step_key"], finding["step_type"], finding["provider_id"], finding["provider_name"]) == (
        "T#1", "T", "aip_weak_a", "Weak A")
    assert finding["missing_capabilities"] == ["source_write", "test"]


def test_the_same_weak_provider_on_both_sides_warns_once_through_t(project, effective_providers):
    effective_providers.append({"id": "aip_weak_a", "name": "Weak A", **WEAK})

    assert keys(project, pair("aip_weak_a", "aip_weak_a")) == ["T#1"]


def test_different_weak_providers_on_the_two_sides_keep_a_warning_each(project, effective_providers):
    effective_providers.extend([{"id": "aip_weak_a", "name": "Weak A", **WEAK}, {"id": "aip_weak_b", "name": "Weak B", **WEAK}])

    result = findings(project, pair("aip_weak_a", "aip_weak_b"))

    assert {f["step_key"]: f["provider_id"] for f in result} == {"T#1": "aip_weak_a", "TR#1": "aip_weak_b"}


def test_a_weak_provider_beside_a_capable_one_warns_for_its_own_side_only(project, effective_providers):
    effective_providers.extend([{"id": "aip_weak_a", "name": "Weak A", **WEAK},
                                {"id": "aip_cli", "name": "Capable", "exec_type": "cli", "enabled": True}])

    assert keys(project, pair("aip_weak_a", "aip_cli")) == ["T#1"]
    assert keys(project, pair("aip_cli", "aip_weak_a")) == ["TR#1"]


def test_an_unregistered_provider_and_a_disabled_one_are_asked_about_separately(project, effective_providers):
    effective_providers.append({"id": "aip_disabled", "name": "Disabled", "exec_type": "cli", "enabled": False})

    result = findings(project, pair("aip_never_registered", "aip_disabled"))

    assert {f["step_key"]: f["provider_id"] for f in result} == {"T#1": None, "TR#1": "aip_disabled"}


def test_registered_providers_never_warn(project):
    first, second = providers.register_provider(), providers.register_provider()

    assert findings(project, pair(first["id"], second["id"])) == []


def test_an_unregistered_provider_warns_only_for_its_own_side_of_a_pair(project):
    registered = providers.register_provider()

    assert keys(project, pair("aip_gone", registered["id"])) == ["T#1"]
    assert keys(project, pair(registered["id"], "aip_gone")) == ["TR#1"]


def test_two_unregistered_ids_ask_the_same_question_once_for_the_pair(project):
    assert keys(project, pair("aip_gone", "aip_lost")) == ["T#1"]
    assert findings(project, pair("aip_gone", "aip_lost"))[0]["provider_id"] is None


def test_a_switched_off_provider_is_asked_about_like_an_unregistered_one(project):
    provider = providers.register_provider()
    flow_workplan.disable_provider(provider["id"])

    assert keys(project, pair(provider["id"], None)) == ["T#1"]
    assert keys(project, pair(provider["id"], "aip_gone")) == ["T#1"]
