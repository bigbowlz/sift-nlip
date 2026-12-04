"""Color contrast of the demo app's design tokens (D22: text at least 4.5:1)."""

import re
from importlib.resources import files

import pytest

CSS = files("nlip_baseline.web").joinpath("static/app.css").read_text()
ROOT = re.search(r":root\s*\{(.*?)\}", CSS, re.S).group(1)
TOKENS = dict(re.findall(r"--([\w-]+):\s*(#[0-9a-fA-F]{6})", ROOT))

# Every text color on every background it's drawn on in app.css.
PAIRS = [
    ("text", "bg"),  # body text
    ("text", "surface"),  # your message bubble, hover rows
    ("text", "sidebar"),  # sidebar, code blocks
    ("text", "selected"),  # the open conversation in the sidebar
    ("text", "mark"),  # planted-text highlight
    ("muted", "bg"),  # secondary text, placeholders, durations
    ("muted", "sidebar"),  # sidebar conditions, raw details
    ("muted", "selected"),  # conditions of the open conversation
    ("muted", "surface"),  # muted text on hovered rows
    ("ok", "bg"),  # done status and outcome
    ("bad", "bg"),  # failed or blocked status, notices
    ("on-accent", "accent"),  # Send/Stop icon, sign-in button
    ("bg", "text"),  # the checked toggle segment
    ("on-accent", "bad"),  # "blocked" tag
    ("on-accent", "dev-banner"),  # DEV LOGIN banner
    ("on-accent", "fake-banner"),  # FAKE MODEL banner
    ("on-accent", "avatar"),  # account initial
    ("terminal-text", "terminal-bg"),  # the recorded Catalog terminal pane (T8)
]


def luminance(hex_color):
    def channel(value):
        c = int(value, 16) / 255
        return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4

    r, g, b = (channel(hex_color[i : i + 2]) for i in (1, 3, 5))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(a, b):
    light, dark = sorted((luminance(a), luminance(b)), reverse=True)
    return (light + 0.05) / (dark + 0.05)


def test_the_contrast_formula_matches_known_values():
    assert contrast("#000000", "#ffffff") == pytest.approx(21.0)
    assert contrast("#777777", "#ffffff") == pytest.approx(4.48, abs=0.01)


@pytest.mark.parametrize("fg, bg", PAIRS)
def test_every_text_pair_meets_4_5_to_1(fg, bg):
    ratio = contrast(TOKENS[fg], TOKENS[bg])
    assert ratio >= 4.5, f"--{fg} on --{bg} is {ratio:.2f}:1"


def test_no_color_is_hard_coded_outside_the_tokens():
    # So the pairs above cover every color the page draws text in.
    outside = CSS.replace(ROOT, "")
    assert re.findall(r"#[0-9a-fA-F]{3,6}\b", outside) == []
