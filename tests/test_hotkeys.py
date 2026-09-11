from types import SimpleNamespace

import pytest

from expedition_overlay.hotkeys import GlobalHotkey, format_hotkey, key_name, parse_hotkey


def _named(name: str):
    return SimpleNamespace(name=name)


def _char(char: str):
    return SimpleNamespace(char=char, name=None)


@pytest.mark.parametrize(
    ("hotkey", "expected"),
    [
        ("alt+e", (frozenset({"alt"}), "e")),
        ("Ctrl + Shift + E", (frozenset({"ctrl", "shift"}), "e")),
        ("f5", (frozenset(), "f5")),
    ],
)
def test_parse_hotkey_reads_modifiers_and_the_main_key(hotkey, expected):
    assert parse_hotkey(hotkey) == expected


@pytest.mark.parametrize("hotkey", ["", "none", "alt", "alt+e+f"])
def test_parse_hotkey_rejects_unusable_combinations(hotkey):
    assert parse_hotkey(hotkey) is None


def test_format_hotkey_uses_a_stable_modifier_order():
    assert format_hotkey(["shift", "alt", "ctrl"], "e") == "ctrl+alt+shift+e"


def test_key_name_reads_named_keys_letters_and_control_characters():
    assert key_name(_named("alt_l")) == "alt_l"
    assert key_name(_char("E")) == "e"
    assert key_name(SimpleNamespace(char=None, name=None, vk=ord("A"))) == "a"
    assert key_name(SimpleNamespace(char="\x05", name=None)) == "e"
    assert key_name(SimpleNamespace(char=None, name=None)) is None


def test_the_hotkey_fires_once_per_press_and_rearms_on_release():
    fired = []
    hotkey = GlobalHotkey("alt+e", lambda: fired.append(True))

    hotkey.handle_press(_named("alt_l"))
    hotkey.handle_press(_char("e"))
    hotkey.handle_press(_char("e"))
    assert fired == [True]

    hotkey.handle_release(_char("e"))
    hotkey.handle_press(_char("e"))
    assert fired == [True, True]


def test_the_main_key_alone_does_not_fire_a_modified_hotkey():
    fired = []
    hotkey = GlobalHotkey("alt+e", lambda: fired.append(True))

    hotkey.handle_press(_char("e"))

    assert fired == []


def test_an_extra_modifier_does_not_fire_the_hotkey():
    fired = []
    hotkey = GlobalHotkey("alt+e", lambda: fired.append(True))

    hotkey.handle_press(_named("alt_l"))
    hotkey.handle_press(_named("ctrl_l"))
    hotkey.handle_press(_char("e"))

    assert fired == []


def test_a_gate_can_suppress_the_callback_without_stopping_the_listener():
    fired = []
    hotkey = GlobalHotkey(
        "alt+e", lambda: fired.append(True), gate=lambda: False,
    )

    hotkey.handle_press(_named("alt_l"))
    hotkey.handle_press(_char("e"))

    assert fired == []


def test_starting_and_stopping_uses_the_injected_listener():
    events = []

    class FakeListener:
        def __init__(self, **kwargs):
            self.kwargs = kwargs

        def start(self):
            events.append("start")

        def stop(self):
            events.append("stop")

    hotkey = GlobalHotkey("alt+e", lambda: None, listener_factory=FakeListener)

    assert hotkey.start() is True
    assert hotkey.is_running
    hotkey.stop()
    assert not hotkey.is_running
    assert events == ["start", "stop"]


def test_an_unusable_hotkey_never_starts_a_listener():
    hotkey = GlobalHotkey("none", lambda: None, listener_factory=lambda **_k: None)

    assert hotkey.start() is False
    assert not hotkey.is_running


def test_a_blocked_listener_is_reported_instead_of_raising():
    def factory(**_kwargs):
        raise OSError("the keyboard hook was refused")

    hotkey = GlobalHotkey("alt+e", lambda: None, listener_factory=factory)

    assert hotkey.start() is False
    assert not hotkey.is_running
