"""Material Symbols icons for buttons and menu actions.

The glyphs are static SVGs (Rounded family, weight 500) from the Apache-2.0
``@material-symbols/svg-500`` package, bundled in ``app/resources/icons/material``
with their licence. Each is a single black path, so it is tinted at runtime to
the colour its button or menu item draws its text in, for the current theme, and
re-tinted when the theme changes. Nothing is pre-coloured on disk.

Usage::

    set_icon(button, "folder_open")        # reads the button's ``role`` property
    set_icon(action, "save")               # menu / toolbar action
    set_icon(play, "play_arrow", fill=True)

Call ``set_icon`` after the button's ``role`` property is set.
"""

from __future__ import annotations

import weakref
from pathlib import Path

from PySide6.QtCore import QEvent, QObject, QRectF, QSize, Qt
from PySide6.QtGui import QAction, QColor, QIcon, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QAbstractButton

from app.theme import RESOURCES, theme

ICON_DIR = RESOURCES / "icons" / "material"
ICON_SIZE = 18
_RENDER_SIZES = (18, 36)  # 1x and 2x, so HiDPI screens stay crisp

# (normal, disabled) glyph colours per button role, matching the QSS text colours.
_ROLE_COLOURS: dict[str, dict[str, tuple[str, str]]] = {
    "light": {
        "primary": ("#ffffff", "#627489"),
        "accent": ("#2a1a00", "#627489"),
        "outline": ("#0f2238", "#627489"),
        "outline-primary": ("#005792", "#627489"),
        "link": ("#4a5d72", "#627489"),
        "icon": ("#0f2238", "#627489"),
        "pill": ("#b6cde3", "#627489"),
        "menu": ("#0f2238", "#627489"),
    },
    "dark": {
        "primary": ("#06181b", "#88949b"),
        "accent": ("#2a1a00", "#88949b"),
        "outline": ("#e3e8ea", "#88949b"),
        "outline-primary": ("#00bbf0", "#88949b"),
        "link": ("#a3aeb4", "#88949b"),
        "icon": ("#e3e8ea", "#88949b"),
        "pill": ("#9aa6ad", "#88949b"),
        "menu": ("#e3e8ea", "#88949b"),
    },
}
_FALLBACK_ROLE = "outline"

_renderers: dict[str, QSvgRenderer] = {}
_cache: dict[tuple[str, str, bool, str], QIcon] = {}
_registry: list[tuple[weakref.ref, str, bool, str | None]] = []
_connected = False


class _RoleWatcher(QObject):
    """Re-tints a button when its ``role`` property changes (Next flips primary/accent)."""

    def __init__(self, target: QAbstractButton) -> None:
        super().__init__(target)
        self._target = target
        target.installEventFilter(self)

    def eventFilter(self, obj, event):  # noqa: N802 (Qt API)
        if event.type() == QEvent.Type.DynamicPropertyChange and event.propertyName() == b"role":
            for ref, name, fill, role in _registry:
                if ref() is self._target:
                    _apply(self._target, name, fill, role)
        return False


def icon_path(name: str, fill: bool = False) -> Path:
    return ICON_DIR / f"{name}{'-fill' if fill else ''}.svg"


def _renderer(name: str, fill: bool) -> QSvgRenderer:
    key = f"{name}{'-fill' if fill else ''}"
    r = _renderers.get(key)
    if r is None:
        path = icon_path(name, fill)
        if not path.is_file():
            raise FileNotFoundError(f"Material Symbols icon not bundled: {path.name}")
        r = QSvgRenderer(str(path))
        _renderers[key] = r
    return r


def _pixmap(name: str, fill: bool, colour: str, px: int) -> QPixmap:
    renderer = _renderer(name, fill)  # raises first if the glyph is not bundled
    pm = QPixmap(px, px)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    renderer.render(p, QRectF(0, 0, px, px))
    p.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceIn)
    p.fillRect(pm.rect(), QColor(colour))
    p.end()
    return pm


def make_icon(
    name: str, role: str | None = None, *, fill: bool = False, theme_name: str | None = None
) -> QIcon:
    """A tinted QIcon (Normal and Disabled) for *name* in the given role and theme."""
    theme_name = theme_name or theme.name
    palette = _ROLE_COLOURS.get(theme_name, _ROLE_COLOURS["light"])
    role = role if role in palette else _FALLBACK_ROLE
    key = (name, role, fill, theme_name)
    cached = _cache.get(key)
    if cached is not None:
        return cached
    normal, disabled = palette[role]
    icon = QIcon()
    for px in _RENDER_SIZES:
        icon.addPixmap(_pixmap(name, fill, normal, px), QIcon.Mode.Normal)
        icon.addPixmap(_pixmap(name, fill, disabled, px), QIcon.Mode.Disabled)
    _cache[key] = icon
    return icon


def _role_of(target: QAbstractButton | QAction, override: str | None) -> str | None:
    if override:
        return override
    if isinstance(target, QAction):
        return "menu"
    if target.objectName() == "ThemePill":
        return "pill"
    role = target.property("role")
    return str(role) if role else None


def _apply(target: QAbstractButton | QAction, name: str, fill: bool, role: str | None) -> None:
    target.setIcon(make_icon(name, _role_of(target, role), fill=fill))
    if isinstance(target, QAbstractButton):
        target.setIconSize(QSize(ICON_SIZE, ICON_SIZE))
        if target.text():  # icon + text pills get a tighter icon-side padding
            target.setProperty("hasIcon", True)
            target.style().unpolish(target)
            target.style().polish(target)


def set_icon(
    target: QAbstractButton | QAction, name: str, *, fill: bool = False, role: str | None = None
) -> None:
    """Give *target* the Material Symbols icon *name*, tinted for its role and theme.

    Re-tinted automatically when the theme changes. Pass ``fill=True`` for the
    filled variant (used for Run and play/pause), ``role=`` to force a role.
    Calling it again on the same target replaces the icon (e.g. play to pause).
    """
    global _connected
    if not _connected:
        theme.changed.connect(_refresh)
        _connected = True
    _registry[:] = [e for e in _registry if e[0]() is not None and e[0]() is not target]
    _registry.append((weakref.ref(target), name, fill, role))
    _apply(target, name, fill, role)
    if isinstance(target, QAbstractButton) and target.findChild(_RoleWatcher) is None:
        _RoleWatcher(target)


def _refresh(_theme_name: str = "") -> None:
    live = []
    for ref, name, fill, role in _registry:
        target = ref()
        if target is None:
            continue
        try:
            _apply(target, name, fill, role)
        except RuntimeError:  # underlying C++ object already deleted
            continue
        live.append((ref, name, fill, role))
    _registry[:] = live
