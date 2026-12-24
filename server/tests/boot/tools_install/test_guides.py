"""What a person is told about a tool that cannot be installed: the reason, the command or page, and the server."""
import os

import pytest

import tools_install

pytestmark = pytest.mark.skipif(os.name == "nt", reason="the fake tools are shell scripts")

DEBIAN = 'NAME="Debian GNU/Linux"\nID=debian\n'
REDHAT = 'NAME="Rocky Linux"\nID="rocky"\nID_LIKE="rhel centos fedora"\n'
ALPINE = 'NAME="Alpine Linux"\nID=alpine\n'
ARCH = 'NAME="Arch Linux"\nID=arch\n'
GIT_PAGE = "https://git-scm.com/downloads"
NODE_PAGE = "https://nodejs.org/en/download"
OFFICE_PAGE = "https://www.libreoffice.org/download/download-libreoffice/"


def guides(installer) -> dict:
    """``{tool: (reason, command, url)}`` of the tools that have a guide."""
    rows = tools_install.snapshot(installer.data_dir)["tools"]
    assert all(row["can_install"] is (row["guide"] is None) for row in rows if row["state"] in ("missing", "failed"))
    return {row["tool"]: (row["guide"]["reason"], row["guide"]["command"], row["guide"]["url"])
            for row in rows if row["guide"]}


@pytest.mark.parametrize("distribution, command", [
    (DEBIAN, "sudo apt-get update && sudo apt-get install -y {}"),
    (REDHAT, "sudo dnf install -y {}")])
def test_packages_need_an_administrator(installer, distribution, command):
    installer.linux(distribution, administrator=False)

    assert guides(installer) == {tool: ("needs_admin", command.format(tool), None) for tool in ("git", "libreoffice")}


@pytest.mark.parametrize("distribution", [DEBIAN, REDHAT])
def test_administrator_needs_no_guide(installer, distribution):
    installer.linux(distribution)

    assert guides(installer) == {}


def test_linux_without_a_known_package_manager_shows_the_pages(installer):
    installer.linux(ARCH)

    assert guides(installer) == {"git": ("by_hand", None, GIT_PAGE), "libreoffice": ("by_hand", None, OFFICE_PAGE)}
    assert installer.view("git")["guide"]["server"] == "Arch Linux"


def test_alpine_without_node(installer):
    installer.linux(ALPINE, administrator=False)
    installer.musl()

    assert guides(installer) == {
        "git": ("needs_admin", "sudo apk add git", None),
        "node": ("by_hand", "sudo apk add nodejs npm", None),
        "claude": ("needs_node", None, None),
        "codex": ("needs_node", None, None),
        "gemini": ("unsupported", None, None),
        "libreoffice": ("needs_admin", "sudo apk add libreoffice", None),
        "browser": ("unsupported", None, None)}
    assert installer.view("gemini")["guide"]["server"] == "Alpine Linux"


def test_alpine_with_its_own_node_installs_the_ai_tools(installer):
    installer.linux(ALPINE)
    installer.musl()
    installer.system("node", "v22.3.0")
    installer.system_npm()

    assert set(guides(installer)) == {"gemini", "browser"}
    items = installer.install("claude", "gemini", "browser")
    assert [(tool, item["error"]) for tool, item in items.items()] == [
        ("claude", None), ("gemini", "unsupported_platform"), ("browser", "unsupported_platform")]


def test_node_archive_for_glibc_is_not_installed_on_musl(installer):
    installer.musl()

    items = installer.install("claude")

    assert [(tool, item["error"]) for tool, item in items.items()] == [
        ("node", "unsupported_platform"), ("claude", "node_failed")]
    assert installer.server.requests == []


@pytest.mark.parametrize("system, machine, name", [
    ("Windows", "ARM64", "Windows ARM64"), ("Darwin", "x86_64", "macOS x64")])
def test_system_without_archives_shows_the_pages(installer, system, machine, name):
    installer.computer(system, machine)

    assert guides(installer) == {
        "git": ("by_hand", None, GIT_PAGE), "node": ("by_hand", None, NODE_PAGE),
        "claude": ("needs_node", None, None), "codex": ("needs_node", None, None),
        "libreoffice": ("by_hand", None, OFFICE_PAGE)}
    assert installer.view("git")["guide"]["server"] == name


def test_processor_without_releases_is_unsupported(installer):
    installer.computer("Linux", "riscv64")

    found = guides(installer)

    assert found["gemini"] == found["browser"] == ("unsupported", None, None)
    assert "excel" not in found and installer.view("gemini")["guide"]["server"] == "Linux riscv64"


@pytest.mark.parametrize("administrator", [False, True])
def test_browser_without_system_packages_outside_debian_is_unsupported(installer, administrator):
    installer.linux(REDHAT, administrator=administrator)
    installer.browser_libraries(False)
    assert "browser" not in guides(installer)

    assert installer.install("browser")["browser"]["error"] == "system_packages_required"

    assert guides(installer)["browser"] == ("unsupported", None, None)


def test_tool_that_is_there_has_no_guide(installer):
    installer.computer("Windows", "ARM64")
    installer.system("git", "git version 2.40.1")
    installer.system("node", "v12.0.0")

    assert {"git", "node"} & set(guides(installer)) == set()
    assert guides(installer)["claude"] == ("needs_node", None, None)
