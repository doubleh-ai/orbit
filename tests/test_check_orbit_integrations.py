"""Exercise the local configuration report with a clean, synthetic environment."""

import json
import subprocess
import sys
from pathlib import Path

from cryptography.fernet import Fernet

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "check_orbit_integrations.py"


def run_check(tmp_path, **settings):
    data = tmp_path / "must-not-be-created"
    result = subprocess.run([sys.executable, str(SCRIPT)], cwd=tmp_path,
                            env={"ORBIT_DATA_DIR": str(data), **settings}, capture_output=True, text=True, timeout=10)
    assert not data.exists()
    assert not result.stderr
    assert all(value not in result.stdout for key, value in settings.items()
               if key not in {"ORBIT_DEMO", "ORBIT_CALL_ENABLED"})
    return result.returncode, json.loads(result.stdout)


def test_complete_configuration_is_redacted(tmp_path):
    code, report = run_check(
        tmp_path, ORBIT_DEMO="0", ORBIT_GOOGLE_CLIENT_ID="fixture-client-account",
        ORBIT_GOOGLE_CLIENT_SECRET="fixture-google-secret", ORBIT_GOOGLE_TOKEN_KEY=Fernet.generate_key().decode(),
        ORBIT_GOOGLE_REDIRECT_URI="https://private-fixture.example.invalid/api/google/callback",
        ORBIT_GOOGLE_PICKER_KEY="fixture-picker-secret", ORBIT_GOOGLE_APP_ID="123456789",
        ORBIT_CALL_ENABLED="1", ORBIT_CALL_OPENAI_API_KEY="fixture-voice-secret",
    )
    assert code == 0
    assert set(report) == {"google_callback", "google_picker", "google_token_encryption", "realtime_voice"}
    assert all(value == {"ready": True, "issues": {}, "blocked_by": []} for value in report.values())


def test_missing_and_malformed_configuration_has_actionable_field_names(tmp_path):
    code, report = run_check(
        tmp_path, ORBIT_GOOGLE_REDIRECT_URI="https://bad-host.example.invalid:fake/api/google/callback",
        ORBIT_GOOGLE_TOKEN_KEY="malformed-fixture-encryption-key", ORBIT_GOOGLE_APP_ID="fixture-project-alias",
        ORBIT_CALL_ENABLED="0",
    )
    assert code == 1
    assert report["google_callback"]["issues"] == {
        "ORBIT_GOOGLE_CLIENT_ID": "missing", "ORBIT_GOOGLE_CLIENT_SECRET": "missing",
        "ORBIT_GOOGLE_REDIRECT_URI": "invalid",
    }
    assert report["google_callback"]["blocked_by"] == ["google_token_encryption"]
    assert report["google_picker"]["issues"] == {"ORBIT_GOOGLE_APP_ID": "invalid", "ORBIT_GOOGLE_PICKER_KEY": "missing"}
    assert report["google_picker"]["blocked_by"] == ["google_callback"]
    assert report["google_token_encryption"]["issues"] == {"ORBIT_GOOGLE_TOKEN_KEY": "invalid"}
    assert report["realtime_voice"]["issues"] == {"ORBIT_CALL_ENABLED": "disabled", "ORBIT_CALL_OPENAI_API_KEY": "missing"}


def test_demo_blocks_live_integrations_and_accepts_loopback_callback_shape(tmp_path):
    code, report = run_check(tmp_path, ORBIT_DEMO="1", ORBIT_GOOGLE_REDIRECT_URI="http://127.0.0.1:8156/api/google/callback",
                             ORBIT_CALL_ENABLED="1", ORBIT_CALL_OPENAI_API_KEY="fixture-voice-secret")
    assert code == 1
    assert "ORBIT_GOOGLE_REDIRECT_URI" not in report["google_callback"]["issues"]
    assert report["google_callback"]["blocked_by"] == ["demo_mode", "google_token_encryption"]
    assert report["realtime_voice"] == {"ready": False, "issues": {}, "blocked_by": ["demo_mode"]}


def test_unexpected_argument_is_not_echoed(tmp_path):
    value = "fixture-secret-accidentally-passed-as-an-argument"
    result = subprocess.run([sys.executable, str(SCRIPT), value], cwd=tmp_path, env={},
                            capture_output=True, text=True, timeout=10)
    assert result.returncode == 2
    assert value not in result.stdout + result.stderr


def test_check_respects_encrypted_pause_and_rejects_wrong_key(tmp_path):
    data = tmp_path / "settings"
    data.mkdir()
    key = Fernet.generate_key()
    settings = {"version": 1, "values": {"ORBIT_GOOGLE_ENABLED": "0", "ORBIT_CALL_ENABLED": "0"}}
    path = data / ".integrations.enc"
    path.write_bytes(Fernet(key).encrypt(json.dumps(settings).encode()))
    path.chmod(0o600)
    for secret in (key, Fernet.generate_key()):
        env = {"ORBIT_DATA_DIR": str(data), "ORBIT_INTEGRATIONS_KEY": secret.decode(),
               "ORBIT_CALL_ENABLED": "1", "ORBIT_GOOGLE_ENABLED": "1"}
        proc = subprocess.run([sys.executable, str(SCRIPT)], cwd=tmp_path, env=env,
                              capture_output=True, text=True, timeout=10)
        assert proc.returncode == 1 and not proc.stderr and secret.decode() not in proc.stdout
        report = json.loads(proc.stdout)
        if secret == key:
            assert report["google_callback"]["issues"]["ORBIT_GOOGLE_ENABLED"] == "disabled"
            assert report["realtime_voice"]["issues"]["ORBIT_CALL_ENABLED"] == "disabled"
        else:
            assert all(item["blocked_by"] == ["integration_locked"] for item in report.values())
    assert list(data.iterdir()) == [path]
