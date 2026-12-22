"""The three dictionaries stay complete and no interface text bypasses them."""
from __future__ import annotations

import json
import re
from html.parser import HTMLParser
from pathlib import Path

import pytest

from test_frontend import NODE, run_js

ROOT = Path(__file__).resolve().parents[1]
FRONTEND = ROOT / "frontend"
LANGS = ("en", "ru", "kk")
DICTS = {lang: json.loads((FRONTEND / "i18n" / f"{lang}.json").read_text(encoding="utf-8")) for lang in LANGS}
PLURAL_FORMS = {"en": {"one", "other"}, "ru": {"one", "few", "many", "other"}, "kk": {"one", "other"}}
PAGES = sorted(FRONTEND.glob("*.html"))
SCRIPTS = sorted((FRONTEND / "js").glob("*.js"))


def placeholders(value) -> set[str]:
    texts = value.values() if isinstance(value, dict) else [value]
    return {name for text in texts for name in re.findall(r"\{(\w+)\}", text)}


@pytest.mark.parametrize("lang", ["ru", "kk"])
def test_dictionaries_have_the_same_keys_and_placeholders(lang):
    english, other = DICTS["en"], DICTS[lang]
    assert set(other) == set(english)
    for key, value in english.items():
        assert isinstance(other[key], dict) == isinstance(value, dict), key
        assert placeholders(other[key]) == placeholders(value), key


@pytest.mark.parametrize("lang", LANGS)
def test_plural_forms_are_complete_and_nothing_is_empty(lang):
    for key, value in DICTS[lang].items():
        if isinstance(value, dict):
            assert set(value) == PLURAL_FORMS[lang], key
            assert all(text.strip() for text in value.values()), key
        else:
            assert value.strip(), key


def test_every_used_key_exists():
    used = set()
    for path in PAGES:
        used.update(re.findall(r'data-i18n(?:-placeholder|-aria)?="([^"]+)"', path.read_text(encoding="utf-8")))
    for path in SCRIPTS + PAGES:
        source = path.read_text(encoding="utf-8")
        used.update(re.findall(r"""\bt\(\s*'([a-z]+\.[A-Za-z0-9_.]+)'""", source))
        used.update(re.findall(r"""iconButton\('[a-z-]+', '([A-Za-z.]+)'""", source))
    assert used - set(DICTS["en"]) == set()


def test_every_server_error_code_is_translated():
    from backend.errors import ERRORS

    for code, (_status, text) in ERRORS.items():
        assert f"error.{code}" in DICTS["en"], code
        assert placeholders(DICTS["en"][f"error.{code}"]) == placeholders(text), code


class VisibleText(HTMLParser):
    """Collects text and labels that no data-i18n attribute would replace."""

    def __init__(self):
        super().__init__()
        self.stack: list[tuple[str, bool]] = []
        self.loose: list[str] = []

    def handle_starttag(self, tag, attrs):
        names = dict(attrs)
        for attribute, hook in (("placeholder", "data-i18n-placeholder"), ("aria-label", "data-i18n-aria")):
            if names.get(attribute) and hook not in names:
                self.loose.append(names[attribute])
        if tag not in {"meta", "link", "input", "br", "use"}:
            self.stack.append((tag, "data-i18n" in names or tag in {"script", "style"}))

    def handle_endtag(self, tag):
        while self.stack and self.stack.pop()[0] != tag:
            pass

    def handle_data(self, data):
        text = data.strip()
        if any(c.isalpha() for c in text) and not any(covered for _tag, covered in self.stack):
            self.loose.append(text)


@pytest.mark.parametrize("page", PAGES, ids=lambda p: p.name)
def test_pages_have_no_hard_coded_text(page):
    parser = VisibleText()
    parser.feed(page.read_text(encoding="utf-8"))
    assert [t for t in parser.loose if t not in {"Adal Eval", "Excel", "ID"}] == []


@pytest.mark.parametrize("script", SCRIPTS, ids=lambda p: p.name)
def test_scripts_have_no_cyrillic_text(script):
    source = script.read_text(encoding="utf-8")
    source = re.sub(r"/\*.*?\*/|^\s*//.*$|\s//\s.*$", "", source, flags=re.M | re.S)
    source = source.replace("'Оценка от '", "")  # prefix of notes stored by the demo data
    assert re.findall(r"[^\n]*[А-Яа-яЁёӘәҒғҚқҢңӨөҰұҮүҺһІі][^\n]*", source) == []


@pytest.mark.skipif(NODE is None, reason="Node.js is not installed")
def test_language_choice_and_plurals(tmp_path):
    ru = json.dumps(DICTS["ru"], ensure_ascii=False)
    result = run_js(tmp_path, "common.js", f"""
        const chosen = [
          detectLang(null, ['kk-KZ', 'ru']), detectLang(null, ['de-DE', 'fr']), detectLang('ru', ['en']),
          detectLang('xx', ['ru-RU']),
        ];
        setDictionary('ru', {ru});
        return {{ chosen, plural: [1, 2, 5, 21].map(count => t('eval.ratings', {{ count }})) }};
    """)
    assert result["chosen"] == ["kk", "en", "ru", "ru"]
    assert result["plural"] == ["1 оценка", "2 оценки", "5 оценок", "21 оценка"]


@pytest.mark.skipif(NODE is None, reason="Node.js is not installed")
def test_kazakh_dates_and_numbers_do_not_depend_on_kazakh_browser_data(tmp_path):
    kk = json.dumps(DICTS["kk"], ensure_ascii=False)
    result = run_js(tmp_path, "common.js", f"""
        setDictionary('kk', {kk});
        return [fmtDate('2030-12-22T12:00:00'), formatNumber(9, 1)];
    """)
    assert result == ["22.12.2030, 21:00", "9,0"]


@pytest.mark.skipif(NODE is None, reason="Node.js is not installed")
def test_switching_the_language_happens_in_place(tmp_path):
    ru = json.dumps(DICTS["ru"], ensure_ascii=False)
    result = run_js(tmp_path, "common.js", f"""
        const heard = [];
        location = {{ reload: () => heard.push('reload') }};
        CustomEvent = class {{ constructor(type) {{ this.type = type; }} }};
        document.dispatchEvent = event => heard.push(event.type);
        fetch = async () => ({{ ok: true, json: async () => ({ru}) }});
        await switchLang('ru');
        return {{ heard, lang: getLang(), text: t('common.save'), html: document.documentElement.lang }};
    """)
    assert result == {"heard": ["langchange"], "lang": "ru", "text": "Сохранить", "html": "ru"}
