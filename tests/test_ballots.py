import pytest

from eia.audit import run_all_audits
from eia.modules import ballots
from eia.utils import ValidationError
from conftest import flag_codes


def test_sample_flags(sample_conn):
    codes = flag_codes(sample_conn, "ballots")
    assert {"DUPLICATE_BALLOT_ID", "DUPLICATE_IMAGE_HASH", "BATCH_RESCANNED", "COUNT_MISMATCH_MANIFEST",
            "BATCH_NOT_IN_MANIFEST", "COUNT_CHANGED_IN_CUSTODY", "CUSTODY_COUNT_VS_MANIFEST"} <= codes


def test_duplicate_id_and_hash(conn, cfg):
    ballots.import_ballots(conn, "ballot_id,batch_id,image_hash\nb1,X,aa\nb1,X,bb\nb2,X,cc\nb3,X,cc\n")
    run_all_audits(conn, cfg)
    codes = flag_codes(conn, "ballots")
    assert "DUPLICATE_BALLOT_ID" in codes and "DUPLICATE_IMAGE_HASH" in codes


def test_rescan_detected_from_time_gap(conn, cfg):
    rows = "ballot_id,batch_id,scan_time\na,X,2026-11-03 20:00\nb,X,2026-11-03 20:01\nc,X,2026-11-04 09:00\n"
    ballots.import_ballots(conn, rows)
    run_all_audits(conn, cfg)
    assert "BATCH_RESCANNED" in flag_codes(conn, "ballots")


def test_manifest_mismatch(conn, cfg):
    ballots.import_manifest(conn, "batch_id,expected_count\nX,3\nY,1\n")
    ballots.import_ballots(conn, "ballot_id,batch_id\na,X\nb,X\n")
    run_all_audits(conn, cfg)
    codes = flag_codes(conn, "ballots")
    assert "COUNT_MISMATCH_MANIFEST" in codes and "BATCH_NOT_TABULATED" in codes


def test_clean_data_has_no_flags(conn, cfg):
    ballots.import_manifest(conn, "batch_id,expected_count\nX,2\n")
    ballots.import_ballots(conn, "ballot_id,batch_id,image_hash\na,X,1\nb,X,2\n")
    run_all_audits(conn, cfg)
    assert flag_codes(conn, "ballots") == set()


def test_manifest_validation(conn):
    with pytest.raises(ValidationError):
        ballots.import_manifest(conn, "batch_id,expected_count\nX,many\n")
    with pytest.raises(ValidationError, match="twice"):
        ballots.import_manifest(conn, "batch_id,expected_count\nX,1\nX,2\n")
