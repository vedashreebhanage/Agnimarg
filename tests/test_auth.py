import time

import auth


def test_verify_credentials_correct_password():
    user = auth.verify_credentials("authority1", "demo-authority-pass")
    assert user == {"username": "authority1", "role": "authority"}


def test_verify_credentials_wrong_password():
    assert auth.verify_credentials("authority1", "wrong-password") is None


def test_verify_credentials_unknown_user():
    assert auth.verify_credentials("nobody", "whatever") is None


def test_issue_and_verify_token_roundtrip():
    token = auth.issue_token("authority1", "authority")
    payload = auth.verify_token(token)
    assert payload["username"] == "authority1"
    assert payload["role"] == "authority"


def test_verify_token_rejects_tampered_token():
    token = auth.issue_token("citizen1", "citizen")
    body, signature = token.split(".", 1)
    tampered = f"{body}x.{signature}"  # corrupt the payload, keep the old signature
    assert auth.verify_token(tampered) is None


def test_verify_token_rejects_garbage():
    assert auth.verify_token("not-a-real-token") is None
    assert auth.verify_token("") is None


def test_verify_token_rejects_expired(monkeypatch):
    token = auth.issue_token("authority1", "authority")
    # jump the clock past the TTL — capture real time first, since auth.time
    # IS the same `time` module object the test imports (patching one patches
    # both), so a lambda calling time.time() here would recurse into itself.
    future = time.time() + auth.TOKEN_TTL_SECONDS + 60
    monkeypatch.setattr(auth.time, "time", lambda: future)
    assert auth.verify_token(token) is None


def test_password_hashes_are_salted_and_verify():
    a, b = auth.hash_password("pw"), auth.hash_password("pw")
    assert a != b                                   # random salt: same password, different hash
    assert a.startswith("scrypt$") and "pw" not in a
    assert auth.verify_password("pw", a) and not auth.verify_password("other", a)


def test_verify_password_rejects_malformed_hashes():
    for bad in ("", "sha256$abc", "scrypt$1$2", "plaintext"):
        assert auth.verify_password("pw", bad) is False


def test_users_file_replaces_demo_users(tmp_path, monkeypatch):
    import json
    f = tmp_path / "users.json"
    f.write_text(json.dumps({"asha": {"password_hash": auth.hash_password("s3cret!"), "role": "official"}}))
    monkeypatch.setenv("AGNIMARG_USERS_FILE", str(f))
    users, demo = auth._load_users()
    assert demo is False and list(users) == ["asha"] and users["asha"]["role"] == "official"


def test_users_file_must_hold_scrypt_hashes(tmp_path, monkeypatch):
    import json
    import pytest
    f = tmp_path / "users.json"
    f.write_text(json.dumps({"asha": {"password_hash": "plain", "role": "official"}}))
    monkeypatch.setenv("AGNIMARG_USERS_FILE", str(f))
    with pytest.raises(ValueError, match="scrypt"):
        auth._load_users()
