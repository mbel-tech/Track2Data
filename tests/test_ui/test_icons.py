"""Material Symbols icon helper (app/icons.py) and the buttons that use it."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

pytest.importorskip("PySide6")

from PySide6.QtGui import QAction
from PySide6.QtWidgets import QPushButton

from app import icons
from app.theme import theme

REPO = Path(__file__).resolve().parents[2]


def test_every_icon_name_used_in_code_is_bundled() -> None:
    used = set()
    for path in [*(REPO / "ui").rglob("*.py"), REPO / "app" / "main_window.py"]:
        text = path.read_text(encoding="utf-8")
        used |= set(re.findall(r'set_icon\(\s*[^,]+,\s*"([a-z_]+)"', text))
        used |= set(re.findall(r'_icon_action\(\s*"[^"]*",\s*"([a-z_]+)"', text))
        used |= set(re.findall(r'"(play_arrow|pause)" if', text))
    used |= {"check", "file_export", "arrow_forward", "light_mode", "dark_mode", "pause"}
    missing = sorted(n for n in used if not icons.icon_path(n).is_file())
    assert not missing, missing
    assert icons.icon_path("play_arrow", fill=True).is_file()
    assert icons.icon_path("pause", fill=True).is_file()


def test_licence_bundled() -> None:
    assert (icons.ICON_DIR / "LICENSE-Apache-2.0.txt").is_file()


def test_set_icon_tints_per_theme_and_disabled(qtbot) -> None:
    btn = QPushButton("Save")
    qtbot.addWidget(btn)
    btn.setProperty("role", "primary")
    icons.set_icon(btn, "save")
    assert not btn.icon().isNull()
    assert btn.property("hasIcon") is True
    light = icons.make_icon("save", "primary", theme_name="light").pixmap(18).toImage()
    dark = icons.make_icon("save", "primary", theme_name="dark").pixmap(18).toImage()
    assert light != dark  # light primary glyph is white, dark primary is near-black
    off = (
        icons.make_icon("save", "primary", theme_name="light")
        .pixmap(18, mode=icons.QIcon.Mode.Disabled)
        .toImage()
    )
    assert off != light


def test_action_gets_menu_icon(qtbot) -> None:
    act = QAction("Open", None)
    icons.set_icon(act, "folder_open")
    assert not act.icon().isNull()


def test_role_change_retints(qtbot) -> None:
    btn = QPushButton("Next")
    qtbot.addWidget(btn)
    btn.setProperty("role", "primary")
    icons.set_icon(btn, "arrow_forward")
    before = btn.icon().pixmap(18).toImage()
    btn.setProperty("role", "accent")
    assert btn.icon().pixmap(18).toImage() != before


def test_missing_icon_raises(qtbot) -> None:
    with pytest.raises(FileNotFoundError):
        icons.make_icon("no_such_icon_xyz", "outline")


def test_theme_switch_refreshes(qtbot) -> None:
    btn = QPushButton("Open")
    qtbot.addWidget(btn)
    btn.setProperty("role", "outline")
    icons.set_icon(btn, "folder_open")
    before = btn.icon().pixmap(18).toImage()
    theme.apply("dark" if theme.name == "light" else "light", persist=False)
    assert btn.icon().pixmap(18).toImage() != before
