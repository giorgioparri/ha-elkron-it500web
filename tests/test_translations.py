"""Checks the interface translations against en.json, run as a plain script.

en.json is the reference: every other language must have exactly its keys,
the same {placeholders} in each string, and no empty strings. A missing key
falls back to English in Home Assistant without warning, and a missing or
misspelled placeholder breaks the string at runtime, so both are caught here.
"""

import json
import re
import sys
from pathlib import Path

TRANSLATIONS = (
    Path(__file__).parent.parent / "custom_components" / "elkron_it500web" / "translations"
)
# Languages that must ship. A new file is checked even when not listed here.
REQUIRED = ("en", "it", "fr", "de")
PLACEHOLDER = re.compile(r"\{(\w+)\}")


def flatten(node, prefix=""):
    """Map "a.b.c" -> string for every leaf of the nested translation dict."""
    leaves = {}
    for key, value in node.items():
        path = f"{prefix}{key}"
        if isinstance(value, dict):
            leaves.update(flatten(value, f"{path}."))
        else:
            leaves[path] = value
    return leaves


def load(language):
    with (TRANSLATIONS / f"{language}.json").open(encoding="utf-8") as handle:
        return flatten(json.load(handle))


def languages():
    return sorted(path.stem for path in TRANSLATIONS.glob("*.json"))


REFERENCE = load("en")


def test_required_languages_present():
    missing = [language for language in REQUIRED if language not in languages()]
    assert not missing, f"missing translation files: {missing}"


def test_same_keys_as_english():
    problems = []
    for language in languages():
        keys = set(load(language))
        for key in sorted(set(REFERENCE) - keys):
            problems.append(f"{language}: missing {key}")
        for key in sorted(keys - set(REFERENCE)):
            problems.append(f"{language}: extra {key}")
    assert not problems, "\n".join(problems)


def test_same_placeholders_as_english():
    problems = []
    for language in languages():
        strings = load(language)
        for key, text in REFERENCE.items():
            if key not in strings:
                continue  # reported by test_same_keys_as_english
            expected = sorted(PLACEHOLDER.findall(text))
            found = sorted(PLACEHOLDER.findall(strings[key]))
            if found != expected:
                problems.append(f"{language}: {key} has {found}, expected {expected}")
    assert not problems, "\n".join(problems)


def test_no_empty_strings():
    problems = [
        f"{language}: {key} is empty"
        for language in languages()
        for key, text in load(language).items()
        if not isinstance(text, str) or not text.strip()
    ]
    assert not problems, "\n".join(problems)


def main():
    tests = [(name, fn) for name, fn in globals().items() if name.startswith("test_")]
    failed = 0
    for name, fn in tests:
        try:
            fn()
        except Exception as err:  # noqa: BLE001 - report every failing test
            failed += 1
            print(f"FAIL {name}: {err}")
        else:
            print(f"ok   {name}")
    print(f"{len(tests) - failed}/{len(tests)} passed")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
