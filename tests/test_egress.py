"""Y3: every network tool only talks to the host it is meant for (regression guard for what exists)."""
import pytest


def test_github_only_talks_to_api_github_com():
    from lucy.tools import github_tool as G
    assert G._url("/repos/o/r/issues").startswith("https://api.github.com/repos/o/r/issues")
    for bad in ("https://evil.example/x", "//evil.example/x", "/repos/o/r@evil.example", "repos/o/r", "/a b"):
        with pytest.raises(G.GhError):
            G._url(bad)


def test_huggingface_only_talks_to_huggingface_co():
    from lucy.tools import hf_tool as H
    assert H.hf_url("/api/models/u/m") == "https://huggingface.co/api/models/u/m"
    for bad in ("https://evil.example/", "//evil.example/", "/api@evil.example", "api/models"):
        with pytest.raises(H.HfToolError):
            H.hf_url(bad)


def test_git_remote_needs_https_and_drops_credentials():
    from lucy.tools import git_remote as R
    assert R._clean_url("owner/repo") == "https://github.com/owner/repo"
    assert R._clean_url("https://user:pass@github.com/o/r.git") == "https://github.com/o/r.git"
    for bad in ("http://github.com/o/r", "git@github.com:o/r.git", "file:///C:/repo", "ssh://github.com/o/r"):
        with pytest.raises(R.GitRemoteError):
            R._clean_url(bad)


def test_mcp_http_servers_must_be_web_addresses():
    from lucy.mcp.client import HttpTransport, McpError
    for bad in ("file:///etc/passwd", "ftp://x/", "C:/Windows/system32"):
        with pytest.raises(McpError):
            HttpTransport(bad, {})


def test_web_extract_refuses_private_addresses():
    from lucy.tools.web_reader import BlockedURL, check_url
    for bad in ("http://127.0.0.1:8090/api/x", "http://192.168.0.1/", "http://169.254.169.254/latest"):
        with pytest.raises(BlockedURL):
            check_url(bad, lambda h: ["93.184.216.34"])
