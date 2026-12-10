"""Jarvis: offline answers, event logging, owner-only access, obeys the monitoring switch, no PII to an LLM."""
from eia import auth, jarvis
from eia.audit import run_all_audits
from conftest import OWNER_PW, VIEWER_PW, login, token_from


def _owner(conn):
    return conn.execute("SELECT * FROM users WHERE username='owner'").fetchone()


def test_events_logged_once_per_flag(sample_conn, cfg):
    n_alerts = sample_conn.execute("SELECT COUNT(*) FROM jarvis_events WHERE kind='alert'").fetchone()[0]
    assert n_alerts > 0
    run_all_audits(sample_conn, cfg)   # second run must not duplicate
    assert sample_conn.execute("SELECT COUNT(*) FROM jarvis_events WHERE kind='alert'").fetchone()[0] == n_alerts
    assert all(r["occurred_at"] for r in sample_conn.execute("SELECT occurred_at FROM jarvis_events"))


def test_precinct_question(sample_conn, cfg):
    reply = jarvis.answer(sample_conn, cfg, "what's wrong in precinct 2?")
    assert reply.intent == "precinct" and reply.flag_ids and "Precinct 2" in reply.text
    none = jarvis.answer(sample_conn, cfg, "what's wrong in precinct 99?")
    assert "no open flags" in none.text


def test_summary_and_urgent_and_module_questions(sample_conn, cfg):
    assert "open flags" in jarvis.answer(sample_conn, cfg, "summary of today").text
    assert jarvis.answer(sample_conn, cfg, "anything critical?").intent == "urgent"
    assert jarvis.answer(sample_conn, cfg, "how are the observers doing").intent == "module"


def test_answers_are_deterministic(sample_conn, cfg):
    q = "what is wrong in precinct 2"
    assert jarvis.answer(sample_conn, cfg, q).text == jarvis.answer(sample_conn, cfg, q).text


def test_jarvis_stops_when_monitoring_off(sample_conn, cfg):
    auth.create_user(sample_conn, "owner", OWNER_PW, "owner")
    auth.set_monitoring(sample_conn, cfg, False, _owner(sample_conn))
    before = sample_conn.execute("SELECT COUNT(*) FROM jarvis_events").fetchone()[0]
    assert jarvis.record_activity(sample_conn, cfg, "x", "should not be logged") is False
    assert jarvis.observe_flags(sample_conn, cfg) == 0
    assert jarvis.answer(sample_conn, cfg, "summary").intent == "disabled"
    assert sample_conn.execute("SELECT COUNT(*) FROM jarvis_events").fetchone()[0] == before


def test_jarvis_page_is_owner_only_and_shows_disabled(app, sample_conn, cfg):
    viewer = app.test_client()
    login(viewer, "viewer", VIEWER_PW)
    assert viewer.get("/jarvis").status_code == 403
    assert "Jarvis" not in viewer.get("/").get_data(as_text=True).split("<main>")[0]  # no nav link for viewers
    anon = app.test_client()
    assert anon.get("/jarvis").status_code == 302
    owner = app.test_client()
    login(owner, "owner", OWNER_PW)
    page = owner.get("/jarvis")
    assert page.status_code == 200 and b"Ask Jarvis" in page.data
    reply = owner.post("/jarvis", data={"question": "precinct 2", "csrf_token": token_from(owner, "/jarvis")})
    assert b"Precinct 2" in reply.data
    owner.post("/monitoring/toggle", data={"enabled": "0", "csrf_token": token_from(owner, "/")})
    off = owner.get("/jarvis")
    assert b"Jarvis is disabled" in off.data and b"Ask Jarvis" not in off.data


def test_llm_is_off_by_default_and_payload_has_no_pii(sample_conn, monkeypatch):
    monkeypatch.delenv("EIA_JARVIS_LLM_API_KEY", raising=False)
    assert jarvis.llm_enabled() is False
    assert jarvis.llm_rephrase(sample_conn, "x") is None
    monkeypatch.setenv("EIA_JARVIS_LLM_API_KEY", "k")
    assert jarvis.llm_enabled() is False          # model name also required
    payload = repr(jarvis.aggregate_payload(sample_conn))
    for forbidden in ("SV0", "Sample Voter", "Voter 0", "Street", "1890", "Observer Sample", "Official Sample"):
        assert forbidden not in payload
