"""Mascot state machine, renderer and transparent window tests (offscreen Qt)."""

from __future__ import annotations

from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QMenu

from app.mascot import window as mascot_window
from app.mascot.states import (
    ANIMATION_INTERVAL_MS,
    LOW_RESOURCE_INTERVAL_MS,
    STATE_DESCRIPTIONS,
    STATE_LABELS,
    STATE_STYLE,
    MascotState,
    coerce_state,
)
from app.mascot.window import MascotWindow, render_mascot_pixmap

EXPECTED_STATES = ["idle", "working", "thinking", "happy", "sleeping", "warning", "reporting"]


def test_exactly_seven_mascot_states_with_metadata():
    assert [state.value for state in MascotState] == EXPECTED_STATES
    assert len(MascotState) == 7
    assert set(STATE_LABELS) == set(MascotState)
    assert set(STATE_DESCRIPTIONS) == set(MascotState)
    assert set(STATE_STYLE) == set(MascotState)
    labels = [STATE_LABELS[state] for state in MascotState]
    assert labels == ["Idle", "Working", "Thinking", "Happy", "Sleeping", "Warning", "Reporting"]
    assert len(set(labels)) == 7
    for state in MascotState:
        assert STATE_DESCRIPTIONS[state]
        assert STATE_STYLE[state]["badge"] == STATE_LABELS[state]


def test_coerce_state_handles_enums_strings_case_and_garbage():
    for state in MascotState:
        assert coerce_state(state) is state
        assert coerce_state(state.value) is state
        assert coerce_state(state.value.upper()) is state
    assert coerce_state(None) is MascotState.IDLE
    assert coerce_state("") is MascotState.IDLE
    assert coerce_state("daydreaming") is MascotState.IDLE
    assert coerce_state(123) is MascotState.IDLE


def test_render_mascot_pixmap_is_transparent_and_state_specific(qapp):
    pixmaps = {}
    for state in MascotState:
        pixmap = render_mascot_pixmap(state, 160, phase=0.4)
        assert not pixmap.isNull()
        assert (pixmap.width(), pixmap.height()) == (160, 160)
        image = pixmap.toImage()
        assert image.hasAlphaChannel()
        # The corners outside the creature stay fully transparent.
        assert QColor.fromRgba(image.pixel(0, 0)).alpha() == 0
        # The creature itself paints opaque pixels somewhere in the middle.
        opaque = 0
        for y in range(20, 140, 4):
            for x in range(20, 140, 4):
                if QColor.fromRgba(image.pixel(x, y)).alpha() > 200:
                    opaque += 1
        assert opaque > 25, f"{state} rendered almost nothing"
        pixmaps[state] = pixmap.toImage()

    # Different states must produce visibly different renders (not an identical sprite).
    unique_hashes = {bytes(image.constBits()) for image in pixmaps.values()}
    assert len(unique_hashes) == len(MascotState)


def test_render_mascot_pixmap_with_status_badge(qapp):
    plain = render_mascot_pixmap(MascotState.WORKING, 140)
    badged = render_mascot_pixmap(
        MascotState.WORKING, 140, badge_text="Monitoring on", badge_active=True, badge_accent="#8BE9D0"
    )
    assert (plain.width(), plain.height()) == (140, 140)
    assert badged.height() > plain.height()
    assert badged.height() == 140 + max(18, int(140 * 0.16)) + 4
    assert not badged.isNull()


# --------------------------------------------------------------------------- window
def test_mascot_window_is_frameless_transparent_topmost_and_non_activating(qtbot):
    window = MascotWindow(size_px=150, opacity=0.9)
    qtbot.addWidget(window)
    flags = window.windowFlags()
    assert flags & Qt.WindowType.FramelessWindowHint
    assert flags & Qt.WindowType.WindowStaysOnTopHint
    assert flags & Qt.WindowType.Tool
    assert flags & Qt.WindowType.WindowDoesNotAcceptFocus
    assert window.testAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
    assert window.testAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
    assert abs(window.windowOpacity() - 0.9) < 0.02
    assert window.state() is MascotState.IDLE
    assert window._monitoring_enabled is False
    assert window._monitoring_active is False
    assert window._status_text == "Monitoring off"


def test_mascot_window_clamps_size_and_opacity(qtbot):
    window = MascotWindow(size_px=10, opacity=0.01)
    qtbot.addWidget(window)
    assert window._size_px == 96
    assert abs(window.windowOpacity() - 0.45) < 0.02
    window.apply_opacity(5.0)
    assert abs(window.windowOpacity() - 1.0) < 0.02
    window.apply_settings_size(999)
    assert window._size_px == 260
    window.apply_settings_size(1)
    assert window._size_px == 96
    window.apply_settings_size(180)
    assert window._size_px == 180
    assert window.width() == 180
    assert window.height() == 180 + window._pill_h + 6


def test_mascot_window_state_and_base_state(qtbot):
    window = MascotWindow()
    qtbot.addWidget(window)
    window.set_state("working")
    assert window.state() is MascotState.WORKING
    window.set_state(MascotState.THINKING)
    assert window.state() is MascotState.THINKING
    window.set_state("nonsense")
    assert window.state() is MascotState.IDLE
    window.set_state(MascotState.WORKING)
    window.set_base_state(MascotState.SLEEPING)
    assert window.state() is MascotState.SLEEPING


def test_mascot_flash_state_reverts_to_base_and_can_be_superseded(qtbot):
    window = MascotWindow()
    qtbot.addWidget(window)
    window.set_state(MascotState.WORKING)
    window.flash_state(MascotState.HAPPY, duration_ms=600)
    assert window.state() is MascotState.HAPPY
    assert window._temp_timer.isActive()
    # Ongoing base updates while a flash is showing are remembered, not displayed.
    window.set_base_state(MascotState.THINKING)
    assert window.state() is MascotState.HAPPY
    window._revert_temporary()
    assert window.state() is MascotState.THINKING
    assert window._revert_state is None

    # An explicit set_state cancels a pending flash so the stale timer cannot revert it.
    window.set_state(MascotState.WORKING)
    window.flash_state(MascotState.HAPPY, duration_ms=600)
    window.set_state(MascotState.SLEEPING)
    window._revert_temporary()
    assert window.state() is MascotState.SLEEPING

    # A second flash supersedes the first: the first revert callback becomes stale.
    window.flash_state(MascotState.HAPPY, duration_ms=600)
    window.flash_state(MascotState.WARNING, duration_ms=600)
    assert window.state() is MascotState.WARNING
    window._revert_temporary()
    assert window.state() is MascotState.SLEEPING


def test_mascot_flash_timer_really_reverts(qtbot):
    window = MascotWindow()
    qtbot.addWidget(window)
    window.set_state(MascotState.IDLE)
    window.flash_state(MascotState.HAPPY, duration_ms=600)
    assert window.state() is MascotState.HAPPY
    qtbot.waitUntil(lambda: window.state() is MascotState.IDLE, timeout=2500)


def test_mascot_monitoring_indicator_and_animation_options(qtbot):
    window = MascotWindow()
    qtbot.addWidget(window)
    window.set_monitoring_indicator(
        monitoring_enabled=True, monitoring_active=True, status_text="Monitoring on", accent="#34d399"
    )
    assert window._monitoring_enabled and window._monitoring_active
    assert window._status_text == "Monitoring on"
    assert window._status_accent == "#34d399"

    window.set_animation_options(enabled=True, low_resource=True)
    assert window._timer.interval() == LOW_RESOURCE_INTERVAL_MS
    window.set_animation_options(enabled=True, low_resource=False)
    assert window._timer.interval() == ANIMATION_INTERVAL_MS

    window.show()
    qtbot.waitUntil(lambda: window._timer.isActive(), timeout=1500)
    window.set_animation_options(enabled=False)
    assert not window._timer.isActive()
    assert window._phase == 0.6
    window.hide()
    window.set_animation_options(enabled=True)
    assert not window._timer.isActive()  # hidden windows do not animate


def test_mascot_restore_position_clamps_into_screen(qtbot):
    window = MascotWindow()
    qtbot.addWidget(window)
    window.restore_position(None, None)
    assert window.x() >= 0 and window.y() >= 60  # offscreen screen geometry is 800x600-ish
    window.restore_position(-5000, -5000)
    assert window.x() >= 0 and window.y() >= 0
    window.restore_position(100, 120)
    assert (window.x(), window.y()) == (100, 120)


def test_mascot_context_menu_actions_and_signals(qtbot, monkeypatch):
    window = MascotWindow()
    qtbot.addWidget(window)
    captured = {}

    class RecordingMenu(QMenu):
        def exec(self, *args, **kwargs):  # noqa: A003 - Qt API name
            captured["menu"] = self
            captured["actions"] = [a for a in self.actions() if not a.isSeparator()]
            captured["order"] = [a.text() if not a.isSeparator() else "---" for a in self.actions()]
            return None

    monkeypatch.setattr(mascot_window, "QMenu", RecordingMenu)

    class FakeEvent:
        def __init__(self):
            self.accepted = False

        def globalPos(self):  # noqa: N802 - Qt API name
            return QPoint(10, 20)

        def accept(self):
            self.accepted = True

    event = FakeEvent()
    window.contextMenuEvent(event)
    assert event.accepted
    assert captured["order"] == [
        "Open Dashboard",
        "---",
        "Pause Monitoring",
        "Resume Monitoring",
        "Today\u2019s Activity",
        "Generate Report",
        "Settings",
        "---",
        "Exit",
    ]
    actions = {action.text(): action for action in captured["actions"]}
    assert actions["Pause Monitoring"].isEnabled() is False
    assert actions["Resume Monitoring"].isEnabled() is True

    emitted: list[str] = []
    for name, signal in [
        ("openDashboardRequested", window.openDashboardRequested),
        ("pauseRequested", window.pauseRequested),
        ("resumeRequested", window.resumeRequested),
        ("todayActivityRequested", window.todayActivityRequested),
        ("generateReportRequested", window.generateReportRequested),
        ("settingsRequested", window.settingsRequested),
        ("exitRequested", window.exitRequested),
    ]:
        signal.connect(lambda name=name: emitted.append(name))

    for action in captured["actions"]:
        if action.isEnabled():
            action.trigger()
    assert emitted == [
        "openDashboardRequested",
        "resumeRequested",
        "todayActivityRequested",
        "generateReportRequested",
        "settingsRequested",
        "exitRequested",
    ]

    # With monitoring enabled, Pause becomes available and Resume is disabled.
    window.set_monitoring_indicator(
        monitoring_enabled=True, monitoring_active=True, status_text="Monitoring on"
    )
    window.contextMenuEvent(FakeEvent())
    actions = {action.text(): action for action in captured["actions"]}
    assert actions["Pause Monitoring"].isEnabled() is True
    assert actions["Resume Monitoring"].isEnabled() is False
