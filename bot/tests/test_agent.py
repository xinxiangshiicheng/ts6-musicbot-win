import importlib.util
from pathlib import Path
from unittest.mock import Mock
import pytest

spec = importlib.util.spec_from_file_location("deploy_agent", Path(__file__).parents[2] / "agent.py")
agent = importlib.util.module_from_spec(spec)
spec.loader.exec_module(agent)


def test_config_is_exclusive_and_never_replaced(tmp_path, monkeypatch):
    monkeypatch.setattr(agent, "ROOT", tmp_path)
    monkeypatch.setattr(agent, "ENV", tmp_path / ".env")
    (tmp_path / ".env.example").write_text("TS_CHANNEL=Music")
    agent.initialize()
    assert agent.ENV.read_text() == "TS_CHANNEL=Music"
    agent.ENV.write_text("private")
    agent.initialize()
    assert agent.ENV.read_text() == "private"


def test_config_errors_only_return_keys():
    cfg = {"TS_QUERY_PASSWORD": "private", "TS_CHANNEL_ID": "4",
           "TS_WEBQUERY_PORT": "65536", "AUDIO_VOLUME": "not-a-number"}
    errors = agent.config_errors(cfg)
    assert "TS_QUERY_PASSWORD" not in errors and "private" not in str(errors)
    assert "TS_CHANNEL" not in errors
    assert {"TS_WEBQUERY_PORT", "AUDIO_VOLUME"} <= set(errors)


@pytest.mark.parametrize("index,ready", [(0, True), (1, False), (None, False), (-1, False)])
def test_audio_rejects_default_speakers(index, ready):
    sd = Mock()
    sd.query_devices.return_value = [
        dict(name="CABLE Input", max_output_channels=2, max_input_channels=0),
        dict(name="Speakers", max_output_channels=2, max_input_channels=0),
        dict(name="CABLE Output", max_output_channels=0, max_input_channels=2)]
    assert agent.audio(sd, index, 2) == {"cable_input": ready, "cable_output": True}


@pytest.mark.parametrize("cid,expected", [("7", True), ("", False), ("8", False)])
def test_verify_requires_unambiguous_channel_and_matching_client(monkeypatch, cid, expected):
    cfg = dict(TS_SERVER_HOST="localhost", TS_QUERY_PORT="10012", TS_CHANNEL_ID=cid,
               TS_CHANNEL="Music", TS_AUDIO_CLIENT_NICKNAME="Bot")
    monkeypatch.setattr(agent.socket, "create_connection", Mock(side_effect=OSError))
    monkeypatch.setattr(agent, "query", Mock(side_effect=[
        [{"cid": "7", "channel_name": "Music"}, {"cid": "8", "channel_name": "Music"}],
        [{"client_nickname": "bot", "cid": "7"}]]))
    result = agent.online(cfg)
    assert not result["ssh_banner"]
    assert result["audio_client_in_channel"] is expected


def test_webquery_rejects_error_in_http_200(monkeypatch):
    conn = Mock()
    conn.getresponse.return_value.status = 200
    conn.getresponse.return_value.read.return_value = b'{"status":{"code":256},"body":[]}'
    monkeypatch.setattr(agent.http.client, "HTTPConnection", Mock(return_value=conn))
    with pytest.raises(ValueError):
        agent.query(dict(TS_WEBQUERY_HOST="localhost", TS_WEBQUERY_PORT="1",
                         TS_WEBQUERY_APIKEY="dummy"), "clientlist")
    conn.close.assert_called_once()


def test_install_does_not_invoke_winget_when_available(monkeypatch, tmp_path):
    monkeypatch.setattr(agent, "PY", Path(__file__))
    monkeypatch.setattr(agent.shutil, "which", lambda name: "ffmpeg.exe")
    monkeypatch.setattr(agent, "initialize", Mock())
    run = Mock(return_value=Mock(returncode=0))
    monkeypatch.setattr(agent, "run", run)
    assert agent.install(True, False) is None
    assert run.call_count == 1
    assert "pip" in run.call_args.args[0]
