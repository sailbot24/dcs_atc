from pathlib import Path

from fastapi.testclient import TestClient

from app.logging_config import get_logger, setup_logging, tail_log
from app.web_server import app


def test_setup_logging_writes_file(tmp_path: Path):
    path = setup_logging(level="DEBUG", log_dir=tmp_path, force=True)
    assert path.exists()
    log = get_logger("test")
    log.info("hello diagnostics")
    import logging

    from app.logging_config import LOGGER_NAME

    for h in logging.getLogger(LOGGER_NAME).handlers:
        h.flush()
    text = path.read_text(encoding="utf-8")
    assert "hello diagnostics" in text
    tailed = tail_log(50)
    assert tailed["exists"] is True
    assert Path(tailed["path"]) == path


def test_api_logs_endpoint():
    client = TestClient(app)
    r = client.get("/api/logs?n=50")
    assert r.status_code == 200
    body = r.json()
    assert "path" in body
    assert "lines" in body
    assert "session_log" in body
    st = client.get("/api/state").json()
    assert "log_path" in st
