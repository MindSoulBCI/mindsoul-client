from bci_xrdemo import config


def test_discovery_uses_single_port_by_default(monkeypatch):
    monkeypatch.delenv("DISCOVERY_DESKTOP_LISTEN_PORT", raising=False)

    assert config.discovery_desktop_listen_port() == 47777


def test_device_id_uses_env_override(monkeypatch):
    monkeypatch.setenv("DEVICE_ID", "xr-fixed")

    assert config.device_id() == "xr-fixed"


def test_device_id_defaults_to_generated_value(monkeypatch):
    monkeypatch.delenv("DEVICE_ID", raising=False)

    generated = config.device_id()

    assert generated.startswith("xr-")
    assert len(generated) > len("xr-")
