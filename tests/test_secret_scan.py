"""Y4: secrets are hidden from tool results and files Lucy sends; normal text and code are left alone."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from lucy import secret_scan as S  # noqa: E402

SECRETS = {
    "OpenAI-style key": "sk-proj-abcdefghijklmnopqrstuvwxyz012345",
    "Anthropic key": "sk-ant-api03-abcdefghijklmnopqrstuvwxyz",
    "GitHub token": "ghp_" + "a" * 36,
    "Hugging Face token": "hf_" + "B" * 34,
    "Google API key": "AIza" + "x" * 35,
    "Google OAuth token": "ya29.a0AfH6SMBabcdefghijklmnop",
    "Google client secret": "GOCSPX-abcdefghijklmnopqrstu",
    "AWS key id": "AKIAABCDEFGHIJKLMNOP",
    "Slack token": "xoxb-1234567890-abcdefghij",
    "JSON web token": "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.abcdefghijklmnop",
}


@pytest.mark.parametrize("kind,secret", sorted(SECRETS.items()))
def test_known_formats_are_hidden(kind, secret):
    out = S.mask(f"here: {secret} end")
    assert secret not in out and f"[secret hidden: {kind}]" in out and out.startswith("here: ") and out.endswith(" end")


def test_private_key_block_and_settings():
    pem = "-----BEGIN RSA PRIVATE KEY-----\nMIIEow\nabc\n-----END RSA PRIVATE KEY-----"
    assert "MIIEow" not in S.mask("key:\n" + pem + "\nafter") and S.mask("x\n" + pem + "\nafter").endswith("after")
    env = 'DB_PASSWORD=hunter2hunter2\nGITHUB_TOKEN="abcdef123456789"\n"client_secret": "s3cr3t-value-123"'
    out = S.mask(env)
    for v in ("hunter2hunter2", "abcdef123456789", "s3cr3t-value-123"):
        assert v not in out
    assert "DB_PASSWORD=" in out                                  # the name stays, only the value is hidden


def test_lucys_own_key_and_registered_values(monkeypatch):
    monkeypatch.setenv("DEV_API_KEY", "q" * 40)
    S.register("my-connector-token-value")
    out = S.mask("key " + "q" * 40 + " and my-connector-token-value")
    assert "q" * 40 not in out and "my-connector-token-value" not in out


@pytest.mark.parametrize("text", [
    "password = input('Password: ')", "max_tokens = 4096", "token_count = 12345678", 'tokenizer = "gpt2-large"',
    "The secret to good tea is patience.", "def get_token(self):\n    return self._token", "sk-short",
    "api_key = os.environ['API_KEY']", "password: ********", "password = None", "https://example.com/a?b=c",
    "const API_KEY = process.env.DEV_API_KEY || 'dev-harness';", "SET token = excluded.token,",
    "_CLIENT_SECRET = _ga.CLIENT_SECRET",
])
def test_normal_text_and_code_are_untouched(text):
    assert S.mask(text) == text


def test_file_secrets(tmp_path):
    (tmp_path / ".env").write_text("OPENAI_API_KEY=sk-abcdefghijklmnopqrstuvwxyz1234\n", encoding="utf-8")
    (tmp_path / "notes.txt").write_text("buy milk", encoding="utf-8")
    (tmp_path / "pic.png").write_bytes(b"\x89PNG\x00\x00sk-abcdefghijklmnopqrstuvwxyz1234")
    assert S.file_secrets(tmp_path / ".env") and S.file_secrets(tmp_path / "notes.txt") == []
    assert S.file_secrets(tmp_path / "pic.png") == [] and S.file_secrets(tmp_path / "missing") == []
