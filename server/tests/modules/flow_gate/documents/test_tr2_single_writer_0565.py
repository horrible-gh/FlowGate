from pathlib import Path
from flowgate.delivery.report.tr2 import service as tr2

def test_all_three_entrypoints_reference_the_same_writer():
    root=Path(__file__).resolve().parents[4]
    inbox=(root/"flowgate/workspace/document/inbox/routes.py").read_text(encoding="utf-8")
    direct=(root/"flowgate/delivery/report/tr2/routes.py").read_text(encoding="utf-8")
    assert "tr2_service.create(" in inbox
    import inspect
    from flowgate.flow.card.document_edit.bridges import dedicated_windows
    from flowgate.flow.card.document_edit.rules import tr2_rules
    assert "card_edit(" in inbox
    assert "dedicated_write(" in inspect.getsource(tr2._save)
    assert "dedicated_save(" in inspect.getsource(dedicated_windows.tr2_save)
    assert "tr2.validate(" in inspect.getsource(tr2_rules.build)
    assert "tr2.save(" in direct
    assert callable(tr2.create) and callable(tr2.read) and callable(tr2.save)
