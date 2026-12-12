"""The project license and the third-party notices the repository and the image ship.

* ``LICENSE`` is the MIT grant with its copyright line and ``README.md`` says so; no older license is named.
* Every icon library a client component names in a comment is registered in ``third_party/icon_attributions.json``
  for that file (gaps of today: ``allowlist/structure/restored/icon_attribution_gaps.txt``, which only shrinks), and
  every registered library, license file and component appears in ``THIRD_PARTY_NOTICES.md``.
* Every license file under ``third_party/licenses`` listed in ``license_sources.json`` still has its upstream bytes,
  and the compound notices keep the parts other projects require.
* Both Docker stages copy the project license, the notices and ``third_party/``.
* The voice license window has its messages in every client locale, one per catalog notice key.
"""
import hashlib
import json
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
COPYRIGHT = "Copyright (c) 2026 horrible-gh"
LOCALES = ("ko", "en", "ja")
TEMPLATE = re.compile(r"`([^`]*)`")
VOICE_KEYS = {"test_upload", "test_no_file", "system"}


def read(relative: str) -> str:
    return (ROOT / relative).read_text(encoding="utf-8")


def attribution_errors(sources: dict, registry: dict) -> list[tuple[str, str]]:
    """``(file, library)`` for every library a file names in a comment without being registered for it."""
    errors = []
    for path, text in sources.items():
        comments = "\n".join(re.findall(r"<!--.*?-->|/\*.*?\*/|//[^\n]*", text, re.S))
        libraries = set(re.findall(r"\b(Phosphor|Lucide|Feather)\b", comments))
        libraries.update(re.findall(r"@third-party\s+([\w@/.-]+)", comments))
        errors += [(path, name) for name in sorted(libraries)
                   if name not in registry or path not in registry[name]["files"]]
    return errors


def client_components() -> dict:
    return {path.relative_to(ROOT).as_posix(): path.read_text(encoding="utf-8")
            for path in sorted((ROOT / "client_gui" / "src").rglob("*.vue"))}


def test_root_license_is_the_mit_grant_with_its_copyright():
    text = read("LICENSE")

    assert text.startswith("MIT License\n")
    assert COPYRIGHT in text
    assert "Permission is hereby granted, free of charge" in text
    assert "The above copyright notice and this permission notice" in text
    assert "FSL-1.1-ALv2" not in text


def test_readme_license_section_names_the_mit_license():
    section = read("README.md").split("## License\n", 1)[1]

    assert "FlowGate v0.2 is available under the [MIT License](LICENSE)" in section
    assert COPYRIGHT in section
    assert "FSL" not in section and "source-available" not in section


def test_every_icon_library_a_component_names_is_registered_for_it(ratchet):
    registry = json.loads(read("third_party/icon_attributions.json"))
    gaps = attribution_errors(client_components(), registry)

    ratchet.check("restored/icon_attribution_gaps", {f"{path} {library}": 1 for path, library in gaps})


def test_registered_icon_libraries_are_listed_in_the_notices_with_their_files():
    registry = json.loads(read("third_party/icon_attributions.json"))
    components = client_components()
    notices = read("THIRD_PARTY_NOTICES.md")

    for name, entry in registry.items():
        assert name in notices and entry["license_file"] in notices
        assert (ROOT / entry["license_file"]).is_file()
        for path in entry["files"]:
            assert path in components and path in notices, (name, path)


def test_attribution_scan_reports_a_new_library_and_a_new_file():
    registry = {"Lucide": {"files": ["known.vue"]}}

    assert attribution_errors({"new.vue": "<!-- Lucide icon -->"}, registry) == [("new.vue", "Lucide")]
    assert attribution_errors({"known.vue": "// @third-party OtherIcons"}, registry) == [("known.vue", "OtherIcons")]
    assert attribution_errors({"known.vue": "<!-- Lucide icon -->"}, registry) == []


def test_license_files_keep_the_bytes_recorded_from_upstream():
    manifest = json.loads(read("third_party/license_sources.json"))

    assert len(manifest["files"]) >= 12
    for item in manifest["files"]:
        assert hashlib.sha256((ROOT / item["path"]).read_bytes()).hexdigest() == item["sha256"], item["path"]


@pytest.mark.parametrize("name,markers", [
    ("marked-18.0.5-LICENSE.txt", ["John Gruber", "Redistribution"]),
    ("passlib-1.7.4-LICENSE.txt", ["BEER-WARE", "EFF"]),
    ("pillow-13.0.0-LICENSE.txt", ["FreeType", "libjpeg"]),
    ("psycopg2-binary-2.9.12-LICENSE.txt", ["OpenSSL", "Lesser"]),
])
def test_compound_notice_keeps_every_part(name, markers):
    text = read(f"third_party/licenses/{name}").lower()

    assert [marker for marker in markers if marker.lower() not in text] == []


def test_both_docker_stages_copy_the_license_the_notices_and_third_party():
    dockerfile = read("Dockerfile")
    client_stage, runtime_stage = dockerfile.split("FROM python:", 1)

    assert "COPY LICENSE THIRD_PARTY_NOTICES.md /build/" in client_stage
    assert "COPY third_party/ /build/third_party/" in client_stage
    assert "COPY LICENSE THIRD_PARTY_NOTICES.md ./" in runtime_stage
    assert "COPY third_party/ ./third_party/" in runtime_stage


def locale_section(locale: str, key: str) -> dict:
    """An object literal of a client locale file (``  licenses: {...}``), template strings read as plain strings."""
    tail = read(f"client_gui/src/app/i18n/{locale}.ts").split(f"\n  {key}: ", 1)[1]
    section, _end = json.JSONDecoder().raw_decode(TEMPLATE.sub(lambda match: json.dumps(match.group(1)), tail))
    return section


WINDOW_KEYS = {"window_title", "close", "tab_project", "col_component", "col_file", "col_license", "col_source",
               "source_link", "open_for", "open", "summary", "pending", "direct_download", "project_third_party",
               "project_license", "loading", "load_failed", "nav_title"}


@pytest.mark.parametrize("locale", LOCALES)
def test_license_window_has_every_message_in_each_locale(locale):
    messages = locale_section(locale, "licenses")

    assert [key for key in sorted(WINDOW_KEYS) if not str(messages.get(key, "")).strip()] == []
    assert "{name}" in messages["open_for"]
    assert "{engine}" in messages["summary"] and "{model}" in messages["summary"]
    assert {"engine", "weights", "runtime", "other"} <= messages["component_type"].keys()


@pytest.mark.parametrize("locale", LOCALES)
def test_voice_messages_of_each_locale_are_complete(locale):
    voice = locale_section(locale, "voice")

    assert set(voice) == set(locale_section("en", "voice")) and VOICE_KEYS <= set(voice)
    assert all(value.strip() if isinstance(value, str) else value for value in voice.values())
    assert set(voice["system"]) == {"default_unavailable", "download_upstream"}
    assert all(value.strip() for value in voice["system"].values())


def test_every_catalog_notice_and_component_has_a_message_in_each_locale():
    catalog = json.loads(read("server/flowgate/workspace/voice/voice_catalog.json"))
    locales = {locale: locale_section(locale, "licenses") for locale in LOCALES}
    keys, items = [], []
    for service in catalog["services"]:
        for build in service["builds"]:
            keys += build["notice_keys"]
            items += build["artifacts"]
        items += service["models"]
    licensed = [item for item in items if "license_url" in item]

    assert keys and licensed
    assert len(keys) == len(set(keys))
    for item in licensed:
        assert item.get("notices", [{}])[0].get("source_url") == item["license_url"], item.get("filename")
    for messages in locales.values():
        assert set(messages["notice"]) == set(keys) and all(messages["notice"].values())
        types = {item["component_type"] for item in items if "component_type" in item}
        assert [kind for kind in sorted(types) if not messages["component_type"].get(kind, "").strip()] == []
