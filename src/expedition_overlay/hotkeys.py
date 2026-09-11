"""A single global hotkey, watched with pynput.

Kept free of Qt so the combo parsing and the press bookkeeping stay testable;
callbacks are invoked on the pynput listener thread, so the caller is
responsible for hopping back onto its own event loop.
"""

from __future__ import annotations

from typing import Callable, Iterable

MODIFIER_ALIASES = {
    "alt": "alt", "alt_l": "alt", "alt_r": "alt", "alt_gr": "alt",
    "ctrl": "ctrl", "ctrl_l": "ctrl", "ctrl_r": "ctrl",
    "shift": "shift", "shift_l": "shift", "shift_r": "shift",
}
MODIFIER_ORDER = ("ctrl", "alt", "shift")


def key_name(key) -> str | None:
    """Return a stable lowercase name for a pynput key, or ``None``."""
    name = getattr(key, "name", None)
    if name:
        return name.lower()

    char = getattr(key, "char", None)
    if char and char.isprintable():
        return char.lower()

    virtual_key = getattr(key, "vk", None)
    if isinstance(virtual_key, int):
        if ord("A") <= virtual_key <= ord("Z"):
            return chr(virtual_key).lower()
        if ord("0") <= virtual_key <= ord("9"):
            return chr(virtual_key)

    # Ctrl+letter arrives as an ASCII control character.
    if char and len(char) == 1 and 1 <= ord(char) <= 26:
        return chr(ord("a") + ord(char) - 1)
    return None


def parse_hotkey(hotkey: str) -> tuple[frozenset[str], str] | None:
    """Split ``"alt+e"`` into its modifiers and its main key."""
    parts = [
        part.strip().lower().replace(" ", "_")
        for part in str(hotkey or "").split("+")
        if part.strip()
    ]
    if not parts or str(hotkey).strip().casefold() == "none":
        return None
    modifiers = {MODIFIER_ALIASES[part] for part in parts if part in MODIFIER_ALIASES}
    main = [part for part in parts if part not in MODIFIER_ALIASES]
    if len(main) != 1:
        return None
    return frozenset(modifiers), main[0]


def format_hotkey(modifiers: Iterable[str], main_key: str) -> str:
    ordered = [name for name in MODIFIER_ORDER if name in set(modifiers)]
    return "+".join([*ordered, main_key])


class GlobalHotkey:
    """Fire one callback while a configured combination is held down."""

    def __init__(
        self,
        hotkey: str,
        on_activate: Callable[[], None],
        *,
        listener_factory: Callable[..., object] | None = None,
        gate: Callable[[], bool] | None = None,
    ):
        self._on_activate = on_activate
        self._listener_factory = listener_factory
        self._gate = gate
        self._listener = None
        self._pressed_modifiers: set[str] = set()
        self._triggered = False
        self._combo: tuple[frozenset[str], str] | None = None
        self.configure(hotkey)

    @property
    def is_running(self) -> bool:
        return self._listener is not None

    def configure(self, hotkey: str) -> None:
        self._combo = parse_hotkey(hotkey)
        if self.is_running:
            self.start()

    def start(self) -> bool:
        """Start watching; returns whether a listener is now active."""
        self.stop()
        if self._combo is None:
            return False
        factory = self._listener_factory
        if factory is None:
            from pynput import keyboard

            factory = keyboard.Listener
        try:
            self._listener = factory(
                on_press=self.handle_press, on_release=self.handle_release,
            )
            self._listener.start()
        except Exception:  # noqa: BLE001 - a blocked hook must not stop the app
            self._listener = None
            return False
        return True

    def stop(self) -> None:
        listener = self._listener
        self._listener = None
        self._pressed_modifiers.clear()
        self._triggered = False
        if listener is not None:
            listener.stop()

    def handle_press(self, key) -> None:
        name = key_name(key)
        if name is None or self._combo is None:
            return
        modifier = MODIFIER_ALIASES.get(name)
        if modifier:
            self._pressed_modifiers.add(modifier)
            return
        modifiers, main_key = self._combo
        if name != main_key or self._pressed_modifiers != set(modifiers):
            return
        if self._triggered:
            return
        self._triggered = True
        if self._gate is not None and not self._gate():
            return
        self._on_activate()

    def handle_release(self, key) -> None:
        name = key_name(key)
        if name is None:
            return
        modifier = MODIFIER_ALIASES.get(name)
        if modifier:
            self._pressed_modifiers.discard(modifier)
        self._triggered = False
