"""``status.connection_failure``: what a failed connection test means. Digits in an address, a port or a duration are not
an HTTP status; a refused login is told before the "unable to access" its text also holds."""
import pytest

from flowgate.infra.git import status

UNREACHABLE = ("unreachable", False, None)
AUTH_FAILED = ("auth_failed", True, False)
GIT_ERROR = ("git_error", True, None)


@pytest.mark.parametrize("stderr, expected", [
    pytest.param("fatal: unable to access 'https://git.example.test/team403/repo.git/': "
                 "Could not resolve host: git.example.test", UNREACHABLE, id="digits-in-the-path"),
    pytest.param("fatal: unable to access 'https://git.example.test/repo.git/': "
                 "Failed to connect to git.example.test port 443 after 1403 ms: Connection refused",
                 UNREACHABLE, id="digits-in-the-duration"),
    pytest.param("fatal: unable to access 'https://git.example.test:4031/repo.git/': Connection timed out",
                 UNREACHABLE, id="digits-in-the-port"),
    pytest.param("fatal: unable to access 'https://git.example.test/team401/repo.git/': "
                 "The requested URL returned error: 404", UNREACHABLE, id="another-http-status"),
    pytest.param("remote: Repository not found.\nfatal: repository 'https://git.example.test/team403/repo.git/' not found",
                 GIT_ERROR, id="missing-repository"),
    pytest.param("", GIT_ERROR, id="no-text"),
])
def test_digits_in_the_text_are_not_a_refused_login(stderr, expected):
    assert status.connection_failure(stderr) == expected


@pytest.mark.parametrize("stderr", [
    "fatal: unable to access 'https://git.example.test/repo.git/': The requested URL returned error: 401",
    "fatal: unable to access 'https://git.example.test/repo.git/': The requested URL returned error: 403",
    "fatal: Authentication failed for 'https://git.example.test/repo.git/'",
    "git@git.example.test: Permission denied (publickey).\nfatal: Could not read from remote repository.",
])
def test_a_refused_login_is_an_authentication_failure(stderr):
    assert status.connection_failure(stderr) == AUTH_FAILED
