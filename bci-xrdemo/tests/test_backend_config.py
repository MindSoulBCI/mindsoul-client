from bci_xrdemo import config


def test_backend_url_defaults_to_documented_server(monkeypatch):
    monkeypatch.delenv("BACKEND_URL", raising=False)

    assert config.backend_url() == "https://mindsoul.cn"
