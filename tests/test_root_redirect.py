from fastapi.testclient import TestClient

from jarvis.desktop_app import build_app


def test_root_redirects_to_ui():
    client = TestClient(build_app(), follow_redirects=False)
    response = client.get("/")
    assert response.status_code == 307
    assert response.headers["location"] == "/api/system/ui"
