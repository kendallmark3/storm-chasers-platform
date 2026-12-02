import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from app.github.app_auth import make_token_provider
from app.github.client import GitHubClient, InvalidRepoUrl, RepoAccessDenied, parse_repo_url
from helpers import RecordedGitHub


@pytest.mark.parametrize("url,owner,name,ref", [
    ("https://github.com/kendallmark3/mapstory", "kendallmark3", "mapstory", None),
    ("https://github.com/kendallmark3/mapstory.git", "kendallmark3", "mapstory", None),
    ("https://github.com/kendallmark3/mapstory/", "kendallmark3", "mapstory", None),
    ("https://github.com/a-b/c.d_e/tree/feature/x", "a-b", "c.d_e", "feature/x"),
])
def test_parse_valid(url, owner, name, ref):
    r = parse_repo_url(url)
    assert (r.owner, r.name, r.ref) == (owner, name, ref)


@pytest.mark.parametrize("url", [
    "http://github.com/a/b", "https://gitlab.com/a/b", "https://github.com/a", "https://github.com/a/b/c",
    "https://github.com/a/b?x=1", "file:///etc/passwd", "https://github.com.evil.com/a/b", "",
    "https://github.com/../b",
])
def test_parse_invalid(url):
    with pytest.raises(InvalidRepoUrl):
        parse_repo_url(url)


def test_parse_rejects_bad_ref():
    with pytest.raises(InvalidRepoUrl):
        parse_repo_url("https://github.com/a/b", ref="../../etc")


def test_public_snapshot_uses_raw_for_files(github):
    c = GitHubClient(transport=github)
    snap = c.snapshot(parse_repo_url("https://github.com/acme/orders"))
    assert snap.auth_mode == "anonymous" and snap.visibility == "public"
    assert snap.commit_sha == github.sha and "app/main.py" in snap.tree
    f = c.read_file(snap, "app/main.py", max_bytes=10_000)
    assert "SELECT" in f.content
    assert github.requests[-1].url.host == "raw.githubusercontent.com"
    assert all("Authorization" not in r.headers for r in github.requests)


def test_private_without_app_is_denied(sample_files):
    t = RecordedGitHub("acme", "secret", sample_files, private=True)
    with pytest.raises(RepoAccessDenied, match="not public"):
        GitHubClient(transport=t).snapshot(parse_repo_url("https://github.com/acme/secret"))


def _key():
    k = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    return k.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.TraditionalOpenSSL,
                           serialization.NoEncryption()).decode()


def test_private_with_github_app_installation_token(sample_files):
    t = RecordedGitHub("acme", "secret", sample_files, private=True)
    provider = make_token_provider("123", _key(), transport=t)
    c = GitHubClient(transport=t, app_token_provider=provider)
    snap = c.snapshot(parse_repo_url("https://github.com/acme/secret"))
    assert snap.auth_mode == "github_app" and snap.visibility == "private"
    f = c.read_file(snap, "README.md", 10_000)
    assert "Sample Service" in f.content
    assert "/contents/README.md" in str(t.requests[-1].url)
    jwt_calls = [r for r in t.requests if r.url.path.endswith("/installation")]
    assert jwt_calls and jwt_calls[0].headers["Authorization"].startswith("Bearer ey")


def test_private_app_not_installed(sample_files):
    t = RecordedGitHub("acme", "secret", sample_files, private=True, installed=False)
    c = GitHubClient(transport=t, app_token_provider=make_token_provider("123", _key(), transport=t))
    with pytest.raises(RepoAccessDenied, match="not installed"):
        c.snapshot(parse_repo_url("https://github.com/acme/secret"))


def test_read_file_not_in_tree(github):
    c = GitHubClient(transport=github)
    snap = c.snapshot(parse_repo_url("https://github.com/acme/orders"))
    with pytest.raises(Exception):
        c.read_file(snap, "../../etc/passwd", 100)
