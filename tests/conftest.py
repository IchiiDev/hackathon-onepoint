import json
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

RAW_SECRETS = ["sk_live_51Hx9aQ2eZvKYlo2C0x8", "Sup3rS3cretPw", "Tr0ub4dor&3xyz99", "Zx81kd9PqL0vNmQ2wR7sTuV4"]


def build_fixture_repo(root: Path):
    """A small git repo seeded with known problems. Returns the path."""
    files = {
        "src/config.py": 'import os\nSTRIPE_SECRET_KEY = "sk_live_51Hx9aQ2eZvKYlo2C0x8mT3bWq7RnPdA4uJ6"\n'
                         'DB_URL = "postgres://admin:Sup3rS3cretPw@db.internal:5432/app"\n'
                         'admin_password = "Tr0ub4dor&3xyz99"\npassword = os.environ["APP_PASSWORD"]\nDEBUG = True\n',
        "tests/test_auth.py": 'API_KEY = "test_placeholder_key"\n',
        "docs/setup.md": 'api_key = "abcd1234efgh5678"\n',
        ".env": "SESSION_SECRET=Zx81kd9PqL0vNmQ2wR7sTuV4\nPORT=3000\n",
        ".env.example": "SESSION_SECRET=change-me\nPORT=3000\n",
        "secrets/server.pem": "-----BEGIN RSA PRIVATE KEY-----\nMIIfake\n-----END RSA PRIVATE KEY-----\n",
        ".gitignore": "secrets/\n",
        "Dockerfile": "FROM node:latest\nUSER root\nRUN curl -fsSL http://get.example.com/install.sh | sh\n",
        ".github/workflows/ci.yml": "on: [push]\npermissions: write-all\njobs:\n  b:\n    steps:\n      - uses: actions/checkout@main\n",
        "src/app.js": 'const cors = require("cors");\napp.use(cors());\n',
        "package.json": '{"name":"x","dependencies":{"react":"18"}}',
        "index.html": '<html><body><img src="a.png"></body></html>',
    }
    for rel, text in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
    run = lambda *a: subprocess.run(["git", "-C", str(root), *a], check=True, capture_output=True)
    run("init", "-q"); run("config", "user.email", "t@t"); run("config", "user.name", "t")
    run("add", "-A"); run("commit", "-qm", "init")
    return root


@pytest.fixture
def repo(tmp_path):
    return build_fixture_repo(tmp_path / "target")


class MockOllama:
    """Local stand-in for an Ollama server. verdict = dismissed for tests/.example files, else confirmed."""

    def __init__(self):
        self.calls, self.prompts, self.mode = 0, [], "ok"
        mock = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a): pass

            def _send(self, code, obj):
                b = json.dumps(obj).encode()
                self.send_response(code); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)

            def do_GET(self):
                self._send(200, {"models": [{"name": "qwen3:4b"}]}) if self.path == "/api/tags" else self._send(404, {})

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                mock.calls += 1
                prompt = body["messages"][-1]["content"]
                mock.prompts.append(prompt)
                if mock.mode == "down":
                    return self._send(500, {"error": "boom"})
                head = [l for l in prompt.splitlines() if l.startswith("- File:")]
                fake = bool(head) and any(k in head[0] for k in ("tests/", ".example"))
                self._send(200, {"message": {"content": json.dumps(
                    {"verdict": "dismissed" if fake else "confirmed", "confidence": 0.9, "reason": "mock"})},
                    "prompt_eval_count": 100, "eval_count": 10})

        self.server = HTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()


@pytest.fixture
def mock_ollama(monkeypatch):
    m = MockOllama()
    monkeypatch.setenv("OLLAMA_HOST", m.url)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("XAI_API_KEY", raising=False)
    yield m
    m.close()
