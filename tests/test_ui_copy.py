import json
import re
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
JSON_STRING = r'"(?:[^"\\]|\\.)*"'


def test_ops_console_copy_matches_bilingual_dictionary():
    ops = (ROOT / "server/static/ops/ops.js").read_text(encoding="utf-8")
    markup = (ROOT / "server/static/ops/index.html").read_text(encoding="utf-8")
    web = (ROOT / "web/src/i18n/dictionary.ts").read_text(encoding="utf-8")
    inline = {}
    for language in ("zh", "en"):
        start = f"    {language}: {{\n"
        block = ops.split(start, 1)[1].split("\n    },", 1)[0]
        entries = re.findall(rf"^      (\w+): ({JSON_STRING}),$", block, re.MULTILINE)
        assert len(entries) == len(block.splitlines())
        inline[language] = {key: json.loads(value) for key, value in entries}
        assert len(inline[language]) == len(entries)

    assert inline["zh"].keys() == inline["en"].keys()
    markup_keys = set(re.findall(r'data-i18n(?:-label|-ph)?="(\w+)"', markup))
    assert markup_keys <= inline["zh"].keys()
    dictionary = {
        key: (json.loads(zh), json.loads(en))
        for key, zh, en in re.findall(
            rf"^  (ops\w+): {{ zh: ({JSON_STRING}), en: ({JSON_STRING}) }},$",
            web,
            re.MULTILINE,
        )
    }
    for key, zh in inline["zh"].items():
        dictionary_key = key if key.startswith("ops") else f"ops{key[0].upper()}{key[1:]}"
        assert dictionary[dictionary_key] == (zh, inline["en"][key])


def test_release_catalog_matches_package_version():
    pkg = json.loads((ROOT / "web/package.json").read_text(encoding="utf-8"))
    releases_src = (ROOT / "web/src/releases.ts").read_text(encoding="utf-8")
    version_src = (ROOT / "web/src/releaseVersion.ts").read_text(encoding="utf-8")
    m = re.search(r'export const CURRENT_VERSION = "([^"]+)";', version_src)
    assert m is not None
    assert m.group(1) == f"v{pkg['version']}"
    assert f'version: "{m.group(1)}"' in releases_src


def test_no_legacy_triage_approval_slang_in_frontend():
    for path in (ROOT / "web/src").rglob("*"):
        if path.is_file() and path.suffix in {".ts", ".tsx"} and path.name != "releases.ts":
            assert "待拍板" not in path.read_text(encoding="utf-8"), f"Found 待拍板 in {path}"
            assert "待你拍板" not in path.read_text(encoding="utf-8"), f"Found 待你拍板 in {path}"
