"""Card defaults agree with dispatch without writing over stored choices. Times are seconds (``time_limit_sec``);
an old minutes row (``time_limit``) is read as seconds."""
from copy import deepcopy

import pytest

from flowgate.flow.card.settings import fields as f


@pytest.mark.parametrize("node_type,doc_type", [
    *(('document', doc) for doc in ('N', 'T', 'T2', 'D', 'P', 'L', 'DB', 'WP')),
    ('custom', None),
])
def test_unstored_execution_defaults_match_display_and_dispatch(node_type, doc_type):
    kind = f.card_kind(node_type, doc_type)
    stored = {}
    view = f.view(kind, stored, (-1, 0, 1, 2, 3))
    plan = f.run_plan(kind, stored, node_type, doc_type)
    assert view['restart']['value'] == view['restart']['default'] == plan['restart_max'] == 3
    # a time not stored shows null; its default is what the run uses
    assert view['time_limit_sec']['value'] is None and view['time_limit_sec']['default'] == 14400
    assert plan['step_timeout_sec'] == view['time_limit_sec']['default']
    assert not view['restart']['stored'] and not view['time_limit_sec']['stored']
    assert stored == plan['settings'] == {}


@pytest.mark.parametrize('kind', [f.RUN, f.PLAN])
@pytest.mark.parametrize('restart,seconds', [(-1, 1800), (0, 3600), (1, 5400), (2, 7200), (3, 14400)])
def test_explicit_values_including_old_defaults_and_unlimited_are_preserved(kind, restart, seconds):
    stored = {'restart': restart, 'time_limit_sec': seconds}
    original = deepcopy(stored)
    view = f.view(kind, stored, (-1, 0, 1, 2, 3))
    plan = f.run_plan(kind, stored)
    assert view['restart']['value'] == plan['restart_max'] == restart
    assert view['time_limit_sec']['value'] == plan['step_timeout_sec'] == seconds
    assert view['restart']['stored'] and view['time_limit_sec']['stored']
    assert stored == original == plan['settings']


@pytest.mark.parametrize('kind', [f.RUN, f.PLAN])
def test_an_old_minutes_row_is_read_as_seconds_and_left_as_it_is(kind):
    stored = {'restart': 1, 'time_limit': 90}
    view = f.view(kind, stored, (-1, 0, 1, 2, 3))
    plan = f.run_plan(kind, stored)
    assert view['time_limit_sec'] == {**view['time_limit_sec'], 'value': 5400, 'stored': True}
    assert plan['step_timeout_sec'] == 5400 and plan['settings'] == {'restart': 1, 'time_limit_sec': 5400}
    assert stored == {'restart': 1, 'time_limit': 90}


@pytest.mark.parametrize('stored,expected', [
    ({'restart': 0}, (0, 14400)),
    ({'time_limit_sec': 3600}, (3, 3600)),
    ({'time_limit': 60}, (3, 3600)),                     # an old minutes row
    ({'restart': -1}, (-1, 14400)),
])
def test_each_missing_field_uses_its_own_default(stored, expected):
    plan = f.run_plan(f.RUN, stored)
    assert (plan['restart_max'], plan['step_timeout_sec']) == expected


def test_settings_port_reads_current_choices_without_persisting_defaults(monkeypatch):
    from flowgate.flow.card.settings import settings

    stored = {}
    monkeypatch.setattr(settings.repository, 'available', lambda: True)
    monkeypatch.setattr(settings.repository, 'values', lambda *_: dict(stored))
    def unexpected_write(*_args, **_kwargs):
        pytest.fail('Reading execution defaults must not write settings')
    monkeypatch.setattr(settings.repository, 'put', unexpected_write)
    node = dict(node_key='card', node_type='document', doc_type='T')
    assert settings.run_settings('flow', node)['restart_max'] == 3
    stored.update(restart=0, time_limit_sec=3600)
    plan = settings.run_settings('flow', node)
    assert (plan['restart_max'], plan['step_timeout_sec']) == (0, 3600)
    stored.clear()  # PATCH null removes the row, restoring shared defaults.
    plan = settings.run_settings('flow', node)
    assert (plan['restart_max'], plan['step_timeout_sec']) == (3, 14400)


def test_engine_receives_card_defaults_as_explicit_overrides(monkeypatch):
    from flowgate.ai.invoke.engine import admission

    monkeypatch.setattr(admission.ai_execution_policy_service, 'repeat_count_choices',
                        lambda **_: (-1, 0, 1, 2, 3))
    plan = f.run_plan(f.RUN, {})
    assert admission._resolve_timeout_sec('single', 1, False, plan['step_timeout_sec']) == 14400
    # The engine returns total attempts: one initial attempt plus three restarts.
    assert admission._resolve_restart_max_attempts(plan['restart_max']) == 4


def test_review_rework_defaults_stay_within_existing_loop_constraints():
    plan = f.review_loop({'review_count': 1}, reviewer='r', reworker='w')
    assert (plan['rework_timeout_sec'], plan['failure_restart_max_attempts']) == (7200, 2)
    explicit = f.review_loop({'review_count': 1, 'restart': 0, 'time_limit_sec': 3600}, reviewer='r', reworker='w')
    assert (explicit['rework_timeout_sec'], explicit['failure_restart_max_attempts']) == (3600, 0)


@pytest.mark.parametrize('kind', [f.TEST, f.REQUIREMENT, f.CHECK, None])
def test_cards_without_execution_fields_do_not_gain_execution_overrides(kind):
    plan = f.run_plan(kind, {})
    assert 'restart_max' not in plan and 'step_timeout_sec' not in plan
