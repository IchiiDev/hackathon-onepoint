from core.repo_tools import RepoTools, glob_to_regex, redact
from conftest import RAW_SECRETS


def test_glob_semantics():
    r = glob_to_regex("**/node_modules/**")
    assert r.match("node_modules/x") and r.match("a/b/node_modules/x/y") and not r.match("a/b.js")
    assert glob_to_regex(".github/workflows/*.yml").match(".github/workflows/ci.yml")
    assert not glob_to_regex("*.py").match("a/b.py")


def test_redact_masks_secrets_but_keeps_placeholders():
    assert "sk_live_***[len=" in redact('K = "sk_live_51Hx9aQ2eZvKYlo2C0x8mT3bWq7"')
    assert redact('password = "correct horse battery"') == 'password = "***[len=21]"'   # nothing of a spaced value leaks
    assert "***[len=9]@" in redact("postgres://u:hunter2ab@host/db")
    assert redact("SESSION_SECRET=change-me") == "SESSION_SECRET=change-me"           # placeholder stays readable
    assert redact("tokenizer = build()") == "tokenizer = build()"                      # not a literal
    assert redact("x = 5  # nothing") == "x = 5  # nothing"


def test_iter_files_sees_dot_directories_and_only_tracked_files(repo):
    t = RepoTools(repo, {"content_exclude": ["**/node_modules/**"]})
    files = {str(p) for p in t.iter_files()}
    assert ".github/workflows/ci.yml" in files and ".env" in files           # dot-dirs and dotfiles
    assert "secrets/server.pem" not in files                                  # git-ignored: not in a fresh clone
    t2 = RepoTools(repo, {"tracked_only": False})
    assert "secrets/server.pem" in {str(p) for p in t2.iter_files()}


def test_paths_cannot_escape_the_repo(repo):
    t = RepoTools(repo)
    assert t.read_text("../outside.txt") is None and not t.exists("../../etc/passwd")


def test_read_context_is_redacted(repo):
    ctx = RepoTools(repo).read_context("src/config.py", 3, 1)
    assert not any(s in ctx for s in RAW_SECRETS)
