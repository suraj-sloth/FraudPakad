"""Accessibility checks on every page (the same things Lighthouse / axe flag), so the score can't silently regress."""
import re
from html.parser import HTMLParser

import pytest
from fastapi.testclient import TestClient

import accounts
import server

VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr"}


class Page(HTMLParser):
    """Collects what the checks need: tags with attributes, parent stack, headings, and text inside labels/buttons."""

    def __init__(self):
        super().__init__()
        self.stack: list[tuple[str, dict]] = []
        self.tags: list[tuple[str, dict, list[str]]] = []  # (tag, attrs, parent tag names)
        self.headings: list[int] = []
        self.button_text: list[str] = []
        self._button: list[str] | None = None

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        self.tags.append((tag, a, [t for t, _ in self.stack]))
        if re.fullmatch(r"h[1-6]", tag):
            self.headings.append(int(tag[1]))
        if tag == "button":
            self._button = [a.get("aria-label", "")]
        if tag not in VOID:
            self.stack.append((tag, a))

    def handle_endtag(self, tag):
        if tag == "button" and self._button is not None:
            self.button_text.append("".join(self._button).strip())
            self._button = None
        for i in range(len(self.stack) - 1, -1, -1):
            if self.stack[i][0] == tag:
                del self.stack[i:]
                break

    def handle_data(self, data):
        if self._button is not None:
            self._button.append(data)


def parse(html: str) -> Page:
    p = Page()
    p.feed(html)
    return p


def luminance(hex_color: str) -> float:
    rgb = [int(hex_color[i:i + 2], 16) / 255 for i in (0, 2, 4)]
    rgb = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in rgb]
    return 0.2126 * rgb[0] + 0.7152 * rgb[1] + 0.0722 * rgb[2]


def contrast(fg: str, bg: str) -> float:
    a, b = luminance(fg), luminance(bg)
    return (max(a, b) + 0.05) / (min(a, b) + 0.05)


@pytest.fixture
def pages(monkeypatch):
    monkeypatch.setitem(accounts.BOT, "username", "FraudPakadBot")
    accounts.upsert_user(50, "Asha", None)
    accounts.set_own_phone(50, "+919000000050")
    accounts.add_watch(50, "+919000000051", "Papa")
    anon = TestClient(server.app, base_url="https://testserver")
    me = TestClient(server.app, base_url="https://testserver")
    me.cookies.set(accounts.COOKIE, accounts.make_session(50))
    return {
        "landing": anon.get("/").text,
        "dashboard": me.get("/me?msg=Added+Papa").text,
        "live": me.get("/live").text,
    }


PAGES = ["landing", "dashboard", "live"]


@pytest.mark.parametrize("name", PAGES)
def test_document_basics(pages, name):
    html = pages[name]
    assert re.search(r'<html lang="en"', html), "missing <html lang>"
    assert re.search(r"<title>[^<]+</title>", html)
    assert 'name="viewport"' in html and "user-scalable=no" not in html and "maximum-scale" not in html
    assert parse(html).headings.count(1) == 1, "exactly one <h1>"


@pytest.mark.parametrize("name", PAGES)
def test_headings_do_not_skip_levels(pages, name):
    levels = parse(pages[name]).headings
    for prev, cur in zip(levels, levels[1:]):
        assert cur <= prev + 1, f"heading jumps from h{prev} to h{cur}"


@pytest.mark.parametrize("name", PAGES)
def test_has_main_landmark(pages, name):
    assert any(t == "main" for t, _, _ in parse(pages[name]).tags)


@pytest.mark.parametrize("name", PAGES)
def test_form_fields_have_labels(pages, name):
    for tag, a, parents in parse(pages[name]).tags:
        if tag in ("input", "select", "textarea") and a.get("type") != "hidden":
            assert "label" in parents or a.get("aria-label") or a.get("aria-labelledby"), f"unlabelled {tag} {a}"


@pytest.mark.parametrize("name", PAGES)
def test_buttons_and_images_have_names(pages, name):
    p = parse(pages[name])
    assert all(p.button_text), "button without an accessible name"
    for tag, a, _ in p.tags:
        if tag == "img":
            assert "alt" in a, f"img without alt: {a}"


@pytest.mark.parametrize("name", PAGES)
def test_lists_contain_only_list_items(pages, name):
    for tag, _, parents in parse(pages[name]).tags:
        if parents and parents[-1] in ("ul", "ol"):
            assert tag == "li", f"<{tag}> directly inside <{parents[-1]}>"


def test_hindi_text_is_marked_as_hindi(pages):
    devanagari = re.compile(r"[ऀ-ॿ]+")
    for name in ("landing", "dashboard"):
        text_outside_hi = re.sub(r'<(\w+)[^>]*lang="hi"[^>]*>.*?</\1>', "", pages[name], flags=re.S)
        assert not devanagari.search(text_outside_hi), f"{name}: Hindi text without lang=hi"


def test_telegram_login_iframe_gets_a_title(pages):
    assert "f.title='Log in with Telegram'" in pages["landing"]


def test_live_page_announces_changes_politely(pages):
    assert 'aria-live="polite"' in pages["live"]
    assert "key===last" in pages["live"], "live view must not re-render (and re-announce) every second"


def test_dashboard_status_message_is_announced(pages):
    assert 'role="status"' in pages["dashboard"]


@pytest.mark.parametrize("fg, bg, what", [
    ("ffffff", "176f9e", "primary button"),
    ("ffffff", "c0262d", "red button / SCAM badge"),
    ("ffffff", "333a45", "gray button"),
    ("ffffff", "2563eb", "step number"),
    ("ffffff", "1f7a3f", "SAFE badge"),
    ("1a1300", "e0a82e", "SUSPICIOUS badge"),
    ("8a93a3", "191c22", "muted text on card"),
    ("8a93a3", "14301f", "muted text on status note"),
    ("aab3bf", "191c22", "live meta text"),
    ("7cc4ff", "191c22", "link on card"),
])
def test_colour_contrast_meets_wcag_aa(fg, bg, what):
    assert contrast(fg, bg) >= 4.5, f"{what}: {contrast(fg, bg):.2f}:1"


def test_css_uses_the_checked_colours():
    """Guard: if someone changes the button or badge colours, the contrast test above must be updated too."""
    assert "background:#176f9e" in accounts.CSS and "#229ed9" not in accounts.CSS
    assert ".suspicious{background:#e0a82e;color:#1a1300}" in server.LIVE


def test_links_are_not_distinguished_by_colour_alone():
    assert re.search(r"a\{color:#7cc4ff;text-decoration:underline", accounts.CSS)
    assert ":focus-visible" in accounts.CSS and ":focus-visible" in server.LIVE
