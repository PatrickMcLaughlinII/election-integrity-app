import json

import pytest

from eia.audit import run_all_audits
from eia.modules import checklist
from eia.utils import ValidationError
from conftest import flag_codes


def test_sample_flags(sample_conn):
    assert {"ITEM_INCOMPLETE", "ITEM_LATE", "CHECKLIST_NOT_STARTED"} <= flag_codes(sample_conn, "checklist")


def test_precinct_with_everything_on_time_has_no_flags(sample_conn):
    rows = sample_conn.execute("SELECT * FROM flags WHERE module='checklist' AND entity_id='P-01'").fetchall()
    assert rows == []


def test_duplicate_completion_rejected(sample_conn, cfg):
    with pytest.raises(ValidationError, match="already recorded"):
        checklist.add_completion(sample_conn, cfg, precinct_id="P-01", item_id="open-01", worker_name="X",
                                 completed_at="2026-11-03 06:00")


def test_unknown_item_and_precinct(sample_conn, cfg):
    with pytest.raises(ValidationError):
        checklist.add_completion(sample_conn, cfg, precinct_id="P-01", item_id="nope", worker_name="X", completed_at="2026-11-03 06:00")
    with pytest.raises(ValidationError):
        checklist.add_completion(sample_conn, cfg, precinct_id="P-99", item_id="open-01", worker_name="X", completed_at="2026-11-03 06:00")


def test_bad_checklist_file_gives_plain_error(tmp_path):
    bad = tmp_path / "c.json"
    bad.write_text(json.dumps({"checklists": [{"id": "a", "items": [{"id": "i", "text": "t", "due": "25:99"}]}]}))
    with pytest.raises(ValidationError, match="24-hour"):
        checklist.load_checklists(bad)
    bad.write_text("{not json")
    with pytest.raises(ValidationError, match="not valid JSON"):
        checklist.load_checklists(bad)
