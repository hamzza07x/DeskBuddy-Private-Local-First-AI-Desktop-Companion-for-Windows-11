"""Original vector mascot renderer using QPainter only (no external images).

The mascot is a small pastel desktop creature called Pip. Every state is drawn
from primitives so it stays crisp at any size and in packaging.
"""

from __future__ import annotations

import math

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import (
    QBrush,
    QColor,
    QFont,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QRadialGradient,
)

from app.mascot.states import MascotState, STATE_STYLE, coerce_state

INK = QColor("#14213D")
MINT = QColor("#8BE9D0")
LILAC = QColor("#B9A7FF")
PEACH = QColor("#FFC5A8")
PINK = QColor("#FF9CC8")
GOLD = QColor("#FFD166")
DANGER = QColor("#FF7A90")
WHITE = QColor("#FFFFFF")


def _color(value: str, alpha: int = 255) -> QColor:
    colour = QColor(value)
    colour.setAlpha(alpha)
    return colour


def _pen(colour: QColor, width: float) -> QPen:
    pen = QPen(colour, width)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    return pen


def _star_path(cx: float, cy: float, outer: float, inner: float) -> QPainterPath:
    path = QPainterPath()
    for index in range(8):
        angle = -math.pi / 2 + index * math.pi / 4
        radius = outer if index % 2 == 0 else inner
        point = QPointF(cx + math.cos(angle) * radius, cy + math.sin(angle) * radius)
        if index == 0:
            path.moveTo(point)
        else:
            path.lineTo(point)
    path.closeSubpath()
    return path


def _draw_sparkles(painter: QPainter, phase: float, strength: float = 1.0) -> None:
    specs = [
        (34, 58, 7.0, "#FFD166", 0.0),
        (170, 92, 6.0, "#FF9CC8", 1.3),
        (44, 128, 5.0, "#8BE9D0", 2.4),
        (158, 150, 5.5, "#B9A7FF", 3.1),
    ]
    for cx, cy, size, colour, offset in specs:
        twinkle = 0.55 + 0.45 * math.sin(phase * 3.2 + offset)
        alpha = int(max(0, min(255, 255 * twinkle * strength)))
        if alpha <= 3:
            continue
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(_color(colour, alpha))
        painter.drawPath(_star_path(cx, cy, size * (0.75 + 0.35 * twinkle), size * 0.32))


def _draw_eye_oval(painter: QPainter, cx: float, cy: float, rx: float, ry: float,
                   highlight_dx: float = -3.0, highlight_dy: float = -4.0) -> None:
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(INK)
    painter.drawEllipse(QPointF(cx, cy), rx, ry)
    painter.setBrush(WHITE)
    painter.drawEllipse(QPointF(cx + highlight_dx, cy + highlight_dy), rx * 0.36, ry * 0.33)
    highlight = _color("#FFFFFF", 185)
    painter.setBrush(highlight)
    painter.drawEllipse(QPointF(cx - highlight_dx * 0.55, cy + ry * 0.36), rx * 0.18, ry * 0.16)


def _draw_sprout(painter: QPainter, state: MascotState, sway: float) -> None:
    if state == MascotState.WARNING:
        leaf_a, leaf_b, stem = _color("#FFD166"), _color("#FFB347"), _color("#D69E2E")
    elif state in (MascotState.HAPPY, MascotState.REPORTING):
        leaf_a, leaf_b, stem = _color("#8BE9D0"), _color("#FF9CC8"), _color("#47B8A2")
    elif state == MascotState.SLEEPING:
        leaf_a, leaf_b, stem = _color("#8FB8D8"), _color("#9A9BE0"), _color("#5C7CA8")
    else:
        leaf_a, leaf_b, stem = _color("#8BE9D0"), _color("#B9A7FF"), _color("#49BDA6")
    painter.save()
    painter.translate(100, 48)
    painter.rotate(sway * 4.5)
    painter.translate(-100, -48)
    stem_path = QPainterPath()
    stem_path.moveTo(100, 48)
    stem_path.cubicTo(99, 38, 101, 30, 106, 24)
    painter.setPen(_pen(stem, 4.2))
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.drawPath(stem_path)
    left = QPainterPath()
    left.moveTo(100, 38)
    left.cubicTo(84, 39, 74, 27, 77, 17)
    left.cubicTo(92, 17, 102, 25, 100, 38)
    left.closeSubpath()
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(leaf_a)
    painter.drawPath(left)
    right = QPainterPath()
    right.moveTo(104, 33)
    right.cubicTo(107, 19, 121, 11, 130, 15)
    right.cubicTo(126, 29, 117, 36, 104, 33)
    right.closeSubpath()
    painter.setBrush(leaf_b)
    painter.drawPath(right)
    # tiny leaf highlights
    painter.setBrush(_color("#FFFFFF", 95))
    painter.drawEllipse(QPointF(86, 24), 4.0, 2.3)
    painter.drawEllipse(QPointF(119, 21), 4.0, 2.2)
    painter.restore()


def _draw_body(painter: QPainter, state: MascotState) -> None:
    # Feet
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(_color("#8ED9C8"))
    painter.drawEllipse(QRectF(60, 164, 34, 21))
    painter.setBrush(_color("#A9D7F2"))
    painter.drawEllipse(QRectF(106, 164, 34, 21))
    painter.setBrush(_color("#FFFFFF", 70))
    painter.drawEllipse(QRectF(67, 169, 10, 5))
    painter.drawEllipse(QRectF(113, 169, 10, 5))

    body = QPainterPath()
    body.moveTo(100, 43)
    body.cubicTo(146, 35, 174, 70, 171, 114)
    body.cubicTo(168, 155, 139, 176, 100, 176)
    body.cubicTo(61, 176, 32, 155, 29, 114)
    body.cubicTo(26, 70, 54, 35, 100, 43)
    body.closeSubpath()

    # Soft outer glow
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(_color("#8BE9D0", 28))
    painter.drawPath(body.translated(0, 2))

    gradient = QLinearGradient(38, 46, 164, 178)
    if state == MascotState.WARNING:
        gradient.setColorAt(0.0, _color("#FFE3A8"))
        gradient.setColorAt(0.55, _color("#FFD3B8"))
        gradient.setColorAt(1.0, _color("#F5B7D2"))
    elif state == MascotState.SLEEPING:
        gradient.setColorAt(0.0, _color("#B7D9E8"))
        gradient.setColorAt(0.55, _color("#B8C4F2"))
        gradient.setColorAt(1.0, _color("#B7A9E8"))
    else:
        gradient.setColorAt(0.0, _color("#B7F5E3"))
        gradient.setColorAt(0.5, _color("#A9D8F5"))
        gradient.setColorAt(1.0, _color("#C3B2FF"))
    painter.setBrush(QBrush(gradient))
    painter.setPen(_pen(_color("#FFFFFF", 120), 2.4))
    painter.drawPath(body)

    # Belly patch
    belly = QLinearGradient(70, 128, 132, 172)
    belly.setColorAt(0.0, _color("#FFFFFF", 95))
    belly.setColorAt(1.0, _color("#FFFFFF", 35))
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QBrush(belly))
    painter.drawEllipse(QRectF(68, 126, 64, 48))

    # Top gloss highlight
    gloss = QPainterPath()
    gloss.moveTo(56, 72)
    gloss.cubicTo(66, 53, 86, 48, 100, 48)
    painter.setPen(_pen(_color("#FFFFFF", 115), 4.5))
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.drawPath(gloss)


def _draw_cheeks(painter: QPainter, strength: int = 92) -> None:
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(_color("#FF8FB8", strength))
    painter.drawEllipse(QPointF(53, 124), 10.5, 5.6)
    painter.drawEllipse(QPointF(147, 124), 10.5, 5.6)


def _draw_face(painter: QPainter, state: MascotState, phase: float) -> None:
    blink_cycle = phase % 3.9
    blinking = state in (MascotState.IDLE, MascotState.THINKING, MascotState.REPORTING) and blink_cycle > 3.72

    if state == MascotState.HAPPY:
        _draw_cheeks(painter, 120)
        painter.setPen(_pen(INK, 5.0))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawArc(QRectF(61, 93, 27, 24), 18 * 16, 144 * 16)
        painter.drawArc(QRectF(112, 93, 27, 24), 18 * 16, 144 * 16)
        mouth = QPainterPath()
        mouth.moveTo(84, 123)
        mouth.quadTo(100, 151, 116, 123)
        mouth.closeSubpath()
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(INK)
        painter.drawPath(mouth)
        painter.save()
        painter.setClipPath(mouth)
        painter.setBrush(_color("#FF9CC8"))
        painter.drawEllipse(QRectF(93, 134, 14, 9))
        painter.restore()
        return

    if state == MascotState.SLEEPING:
        _draw_cheeks(painter, 74)
        painter.setPen(_pen(INK, 4.4))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        left = QPainterPath()
        left.moveTo(62, 104)
        left.quadTo(74, 113, 86, 104)
        painter.drawPath(left)
        right = QPainterPath()
        right.moveTo(114, 104)
        right.quadTo(126, 113, 138, 104)
        painter.drawPath(right)
        painter.setPen(_pen(INK, 3.8))
        painter.drawArc(QRectF(94, 125, 12, 9), 200 * 16, 140 * 16)
        return

    if state == MascotState.WARNING:
        _draw_cheeks(painter, 80)
        # Wide eyes
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(WHITE)
        painter.drawEllipse(QPointF(74, 105), 14.5, 15.5)
        painter.drawEllipse(QPointF(126, 105), 14.5, 15.5)
        painter.setBrush(INK)
        painter.drawEllipse(QPointF(74, 107), 6.4, 7.2)
        painter.drawEllipse(QPointF(126, 107), 6.4, 7.2)
        painter.setBrush(WHITE)
        painter.drawEllipse(QPointF(71.5, 104), 2.2, 2.2)
        painter.drawEllipse(QPointF(123.5, 104), 2.2, 2.2)
        # Worried eyebrows
        painter.setPen(_pen(INK, 4.2))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawLine(QPointF(61, 87), QPointF(84, 81))
        painter.drawLine(QPointF(139, 87), QPointF(116, 81))
        # Wavy mouth
        wavy = QPainterPath()
        wavy.moveTo(88, 132)
        wavy.cubicTo(93, 124, 97, 139, 101, 131)
        wavy.cubicTo(105, 124, 109, 139, 113, 132)
        painter.setPen(_pen(INK, 3.8))
        painter.drawPath(wavy)
        return

    if state == MascotState.THINKING:
        _draw_cheeks(painter, 88)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(WHITE)
        painter.drawEllipse(QPointF(74, 104), 13.0, 14.0)
        painter.drawEllipse(QPointF(126, 104), 13.0, 14.0)
        look_x = 3.6 + math.sin(phase * 1.4) * 0.8
        look_y = -4.2
        painter.setBrush(INK)
        painter.drawEllipse(QPointF(74 + look_x, 104 + look_y), 7.2, 8.4)
        painter.drawEllipse(QPointF(126 + look_x, 104 + look_y), 7.2, 8.4)
        painter.setBrush(WHITE)
        painter.drawEllipse(QPointF(71.2 + look_x, 100.6 + look_y), 2.5, 2.5)
        painter.drawEllipse(QPointF(123.2 + look_x, 100.6 + look_y), 2.5, 2.5)
        # one raised brow
        painter.setPen(_pen(INK, 3.8))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawArc(QRectF(111, 80, 26, 13), 20 * 16, 120 * 16)
        # small 'o' mouth
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(INK)
        painter.drawEllipse(QPointF(100, 132), 4.1, 4.7)
        return

    if state == MascotState.WORKING:
        _draw_cheeks(painter, 88)
        if blinking:
            painter.setPen(_pen(INK, 4.2))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawLine(QPointF(64, 105), QPointF(84, 105))
            painter.drawLine(QPointF(116, 105), QPointF(136, 105))
        else:
            _draw_eye_oval(painter, 74, 108, 10.0, 10.2, -2.5, -2.6)
            _draw_eye_oval(painter, 126, 108, 10.0, 10.2, -2.5, -2.6)
            # determined little brow lines
            painter.setPen(_pen(_color("#14213D", 165), 3.0))
            painter.drawLine(QPointF(63, 95), QPointF(82, 98))
            painter.drawLine(QPointF(137, 95), QPointF(118, 98))
        painter.setPen(_pen(INK, 3.8))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawArc(QRectF(93, 125, 14, 9), 200 * 16, 140 * 16)
        return

    # IDLE and REPORTING
    _draw_cheeks(painter, 92)
    if blinking:
        painter.setPen(_pen(INK, 4.2))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawLine(QPointF(64, 105), QPointF(84, 105))
        painter.drawLine(QPointF(116, 105), QPointF(136, 105))
    elif state == MascotState.REPORTING:
        _draw_eye_oval(painter, 74, 108, 9.6, 10.8, -2.8, 1.8)
        _draw_eye_oval(painter, 126, 108, 9.6, 10.8, -2.8, 1.8)
        painter.setBrush(_color("#B9A7FF", 150))
        painter.setPen(_pen(_color("#14213D", 190), 2.6))
        # little study glasses
        painter.drawEllipse(QRectF(59, 93, 30, 28))
        painter.drawEllipse(QRectF(111, 93, 30, 28))
        painter.drawLine(QPointF(89, 104), QPointF(111, 104))
    else:
        _draw_eye_oval(painter, 75, 105, 10.0, 12.0)
        _draw_eye_oval(painter, 125, 105, 10.0, 12.0)
        # small curious brow dots
        painter.setPen(_pen(_color("#14213D", 120), 3.4))
        painter.drawLine(QPointF(64, 87), QPointF(80, 84))
        painter.drawLine(QPointF(136, 87), QPointF(120, 84))
    painter.setPen(_pen(INK, 4.0))
    painter.setBrush(Qt.BrushStyle.NoBrush)
    smile = QPainterPath()
    smile.moveTo(91, 127)
    smile.quadTo(100, 136, 109, 127)
    painter.drawPath(smile)


def _draw_working_accessory(painter: QPainter, phase: float) -> None:
    # Laptop
    painter.setPen(_pen(_color("#8BE9D0", 220), 2.6))
    screen_rect = QRectF(61, 136, 78, 42)
    painter.setBrush(_color("#121C33", 245))
    painter.drawRoundedRect(screen_rect, 6, 6)
    # code lines with an animated typing caret
    colours = ["#8BE9D0", "#B9A7FF", "#FFC5A8", "#7DD3FC"]
    rows = [(71, 146, 30), (78, 154, 40), (74, 162, 24), (84, 170, 34)]
    for index, (x, y, width) in enumerate(rows):
        active = int(phase * 2.2) % len(rows) == index
        colour = QColor(colours[index % len(colours)])
        colour.setAlpha(255 if active else 165)
        painter.setPen(_pen(colour, 3.3))
        painter.drawLine(QPointF(x, y), QPointF(x + width, y))
    painter.setPen(_pen(_color("#FFFFFF", 130), 2.0))
    painter.setBrush(_color("#9FB2E8"))
    painter.drawRoundedRect(QRectF(55, 176, 90, 10), 4.5, 4.5)
    painter.setBrush(_color("#6F82BD"))
    painter.drawRoundedRect(QRectF(88, 177, 24, 4), 2, 2)
    # paws resting on the base
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(_color("#A8F1DF"))
    painter.drawEllipse(QPointF(59, 177), 8.5, 6.0)
    painter.drawEllipse(QPointF(141, 177), 8.5, 6.0)
    painter.setBrush(_color("#FFFFFF", 90))
    painter.drawEllipse(QPointF(57, 175), 3.0, 2.0)
    painter.drawEllipse(QPointF(139, 175), 3.0, 2.0)


def _draw_reporting_accessory(painter: QPainter, phase: float) -> None:
    painter.save()
    painter.translate(100, 156)
    painter.rotate(-4.0 + math.sin(phase * 1.8) * 1.8)
    painter.translate(-100, -156)
    # sheet
    painter.setPen(_pen(_color("#B9A7FF", 230), 2.4))
    painter.setBrush(_color("#F8FAFF", 248))
    painter.drawRoundedRect(QRectF(75, 133, 50, 50), 6, 6)
    painter.setPen(_pen(_color("#94A3B8"), 3.0))
    painter.drawLine(QPointF(83, 143), QPointF(115, 143))
    painter.setPen(_pen(_color("#B9A7FF"), 2.8))
    painter.drawLine(QPointF(83, 151), QPointF(108, 151))
    painter.drawLine(QPointF(83, 158), QPointF(102, 158))
    # mini bars
    bar_colours = ["#8BE9D0", "#B9A7FF", "#FFC5A8"]
    heights = [9, 15, 11]
    for index, (colour, height) in enumerate(zip(bar_colours, heights)):
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(colour))
        painter.drawRoundedRect(QRectF(84 + index * 10, 174 - height, 6.5, height), 2, 2)
    # pencil
    painter.setPen(_pen(_color("#FFB86B"), 4.2))
    painter.drawLine(QPointF(116, 166), QPointF(133, 148))
    painter.setPen(_pen(_color("#FF7A90"), 4.2))
    painter.drawLine(QPointF(113, 169), QPointF(117, 165))
    painter.restore()
    # paws holding the sheet
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(_color("#A8F1DF"))
    painter.drawEllipse(QPointF(68, 168), 9.0, 7.0)
    painter.drawEllipse(QPointF(133, 172), 9.0, 7.0)
    painter.setBrush(_color("#FFFFFF", 90))
    painter.drawEllipse(QPointF(66, 166), 3.0, 2.2)
    painter.drawEllipse(QPointF(131, 170), 3.0, 2.2)


def _draw_thought_bubble(painter: QPainter, phase: float) -> None:
    painter.setPen(Qt.PenStyle.NoPen)
    # cloud puffs
    painter.setBrush(_color("#F4F7FF", 235))
    for cx, cy, rx, ry in ((152, 31, 16, 13), (166, 28, 15, 13), (176, 38, 13, 11),
                           (140, 39, 12, 10), (158, 42, 24, 13)):
        painter.drawEllipse(QPointF(cx, cy), rx, ry)
    # trailing bubbles
    painter.setBrush(_color("#F4F7FF", 215))
    painter.drawEllipse(QPointF(139, 55), 6.0, 6.0)
    painter.drawEllipse(QPointF(130, 64), 3.6, 3.6)
    colours = [_color("#8BE9D0"), _color("#B9A7FF"), _color("#FF9CC8")]
    for index, cx in enumerate((149, 160, 171)):
        pulse = 0.5 + 0.5 * math.sin(phase * 3.2 - index * 0.9)
        colour = QColor(colours[index])
        colour.setAlpha(int(120 + 135 * pulse))
        painter.setBrush(colour)
        painter.drawEllipse(QPointF(cx, 34 - pulse * 1.2), 3.3, 3.3)


def _draw_sleeping_extras(painter: QPainter, phase: float) -> None:
    # crescent moon
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(_color("#FFD166", 220))
    moon = QPainterPath()
    moon.addEllipse(QRectF(28, 32, 26, 26))
    cut = QPainterPath()
    cut.addEllipse(QRectF(36, 27, 25, 25))
    painter.drawPath(moon.subtracted(cut))
    # floating z z z
    font = QFont("Segoe UI", 1, QFont.Weight.Bold)
    specs = [(152, 46, 15, 0.0), (165, 30, 19, 1.1), (179, 13, 23, 2.2)]
    for x, y, size, offset in specs:
        drift = math.sin(phase * 1.4 + offset) * 2.2
        alpha = int(160 + 80 * (0.5 + 0.5 * math.sin(phase * 1.8 + offset)))
        colour = _color("#C7D2FE", alpha)
        font.setPixelSize(size)
        painter.setFont(font)
        painter.setPen(colour)
        painter.drawText(QPointF(x, y + drift), "z")


def _draw_warning_badge(painter: QPainter, phase: float) -> None:
    pulse = 1.0 + 0.05 * math.sin(phase * 5.0)
    cx, cy, radius = 163.0, 34.0, 19.0 * pulse
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(_color("#FFD166", 55))
    painter.drawEllipse(QPointF(cx, cy), radius + 6, radius + 6)
    painter.setBrush(_color("#FFD166"))
    painter.setPen(_pen(_color("#FFFFFF", 170), 2.0))
    painter.drawEllipse(QPointF(cx, cy), radius, radius)
    font = QFont("Segoe UI", 1, QFont.Weight.Black)
    font.setPixelSize(27)
    painter.setFont(font)
    painter.setPen(QColor("#5B3A00"))
    painter.drawText(QRectF(cx - radius, cy - radius - 1, radius * 2, radius * 2), Qt.AlignmentFlag.AlignCenter, "!")


def paint_mascot(
    painter: QPainter,
    rect: QRectF,
    state: MascotState | str = MascotState.IDLE,
    phase: float = 0.0,
) -> None:
    """Paint the mascot into ``rect`` (logical 200×200 design coordinates)."""
    current = coerce_state(state)
    style = STATE_STYLE[current]
    speed = float(style["bob_speed"])
    amplitude = float(style["bob_amp"])
    bob = math.sin(phase * speed) * amplitude if speed > 0 else 0.0
    shake = math.sin(phase * 9.0) * 1.1 if current == MascotState.WARNING else 0.0
    sway = math.sin(phase * 1.25)

    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
    painter.translate(rect.x(), rect.y())
    painter.scale(rect.width() / 200.0, rect.height() / 200.0)
    painter.setClipRect(QRectF(-4, -4, 208, 208))

    # Ground shadow stays still while the body bobs.
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor(5, 10, 24, 72))
    shadow_scale = 1.0 - abs(bob) * 0.012
    painter.drawEllipse(QRectF(100 - 53 * shadow_scale, 179, 106 * shadow_scale, 14))

    if current == MascotState.HAPPY:
        _draw_sparkles(painter, phase, 1.0)
    elif current == MascotState.REPORTING:
        _draw_sparkles(painter, phase, 0.55)

    painter.save()
    painter.translate(shake, bob)
    _draw_sprout(painter, current, sway)
    _draw_body(painter, current)
    _draw_face(painter, current, phase)
    if current == MascotState.WORKING:
        _draw_working_accessory(painter, phase)
    elif current == MascotState.REPORTING:
        _draw_reporting_accessory(painter, phase)
    painter.restore()

    if current == MascotState.THINKING:
        _draw_thought_bubble(painter, phase)
    elif current == MascotState.SLEEPING:
        _draw_sleeping_extras(painter, phase)
    elif current == MascotState.WARNING:
        _draw_warning_badge(painter, phase)

    painter.restore()


def paint_status_pill(
    painter: QPainter,
    rect: QRectF,
    text: str,
    *,
    active: bool,
    accent: str = "#8BE9D0",
    phase: float = 0.0,
    warning: bool = False,
) -> None:
    """Paint the persistent monitoring indicator pill at the bottom of the mascot."""
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    radius = rect.height() / 2.0
    painter.setPen(QPen(_color(accent, 150), 1.3))
    painter.setBrush(QColor(9, 15, 30, 232))
    painter.drawRoundedRect(rect, radius, radius)

    dot_colour = QColor("#FF7A90") if warning else QColor(accent)
    if active:
        pulse = 0.5 + 0.5 * math.sin(phase * 3.6)
        halo = QColor(dot_colour)
        halo.setAlpha(int(30 + 75 * (1.0 - pulse)))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(halo)
        dot_r = max(2.6, rect.height() * 0.105)
        painter.drawEllipse(QPointF(rect.x() + rect.height() * 0.52, rect.center().y()), dot_r * (1.55 + pulse * 0.5), dot_r * (1.55 + pulse * 0.5))
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(dot_colour)
    dot_r = max(2.4, rect.height() * 0.105)
    painter.drawEllipse(QPointF(rect.x() + rect.height() * 0.52, rect.center().y()), dot_r, dot_r)

    font = QFont("Segoe UI", 1, QFont.Weight.DemiBold)
    pixel = max(9, int(rect.height() * 0.42))
    font.setPixelSize(pixel)
    painter.setFont(font)
    painter.setPen(QColor("#EAF1FF"))
    text_rect = QRectF(rect.x() + rect.height() * 0.9, rect.y(), rect.width() - rect.height() * 1.0, rect.height())
    metrics = painter.fontMetrics()
    elided = metrics.elidedText(text, Qt.TextElideMode.ElideRight, int(text_rect.width()))
    painter.drawText(text_rect, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, elided)
    painter.restore()
