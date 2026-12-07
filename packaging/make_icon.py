"""Generate a multi-resolution Windows .ico icon for MacOS Runner & WSM."""

from __future__ import annotations

import os
from pathlib import Path
import struct
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QBuffer, QIODevice, QRectF, Qt
from PySide6.QtGui import (
    QColor,
    QFont,
    QGuiApplication,
    QImage,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
)


def _render_icon_image(size: int) -> QImage:
    img = QImage(size, size, QImage.Format.Format_ARGB32)
    img.fill(Qt.GlobalColor.transparent)

    p = QPainter(img)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)

    margin = size * 0.06
    box = QRectF(margin, margin, size - 2 * margin, size - 2 * margin)
    radius = size * 0.22

    # Dark metallic background gradient
    bg = QLinearGradient(box.topLeft(), box.bottomRight())
    bg.setColorAt(0.0, QColor("#161b22"))
    bg.setColorAt(0.55, QColor("#0d1117"))
    bg.setColorAt(1.0, QColor("#13233a"))

    path = QPainterPath()
    path.addRoundedRect(box, radius, radius)
    p.fillPath(path, bg)

    # Neon border ring
    ring_grad = QLinearGradient(box.topLeft(), box.bottomRight())
    ring_grad.setColorAt(0.0, QColor("#388bfd"))
    ring_grad.setColorAt(0.5, QColor("#8957e5"))
    ring_grad.setColorAt(1.0, QColor("#3fb950"))
    pen = QPen(ring_grad, max(1.5, size * 0.045))
    p.setPen(pen)
    p.drawPath(path)

    # Inner display bezel representing macOS VM + WSM bridge
    inner_m = size * 0.20
    inner = QRectF(inner_m, inner_m, size - 2 * inner_m, size - 2 * inner_m)
    inner_path = QPainterPath()
    inner_path.addRoundedRect(inner, size * 0.10, size * 0.10)
    inner_grad = QLinearGradient(inner.topLeft(), inner.bottomRight())
    inner_grad.setColorAt(0.0, QColor("#1f6feb"))
    inner_grad.setColorAt(1.0, QColor("#6e40c9"))
    p.fillPath(inner_path, inner_grad)

    # Subtle traffic light dots at top of inner macOS card (only at >= 32 px)
    if size >= 32:
        dot_r = max(1.3, size * 0.032)
        dot_y = inner.top() + size * 0.085
        start_x = inner.left() + size * 0.085
        for idx, color_hex in enumerate(("#ff5f56", "#ffbd2e", "#27c93f")):
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(color_hex))
            cx = start_x + idx * (dot_r * 2.7)
            p.drawEllipse(QRectF(cx - dot_r, dot_y - dot_r, dot_r * 2, dot_r * 2))

    # Crisp stylized "M" glyph centered
    font = QFont("Segoe UI", int(max(7, size * 0.34)), QFont.Weight.Bold)
    p.setFont(font)
    p.setPen(QColor("#ffffff"))
    text_rect = QRectF(inner.left(), inner.top() + size * 0.05, inner.width(), inner.height() - size * 0.05)
    p.drawText(text_rect, Qt.AlignmentFlag.AlignCenter, "M")

    p.end()
    return img


def _qimage_to_dib_frame(img: QImage) -> bytes:
    """Encode QImage as a 32-bit BGRA bottom-up DIB with 1bpp AND mask (max Win32 + Inno compatibility)."""
    rgba = img.convertToFormat(QImage.Format.Format_ARGB32)
    w, h = rgba.width(), rgba.height()

    # BITMAPINFOHEADER (40 bytes), biHeight is 2*h (XOR + AND masks)
    header = struct.pack(
        "<IIIHHIIIIII",
        40,      # biSize
        w,       # biWidth
        h * 2,   # biHeight
        1,       # biPlanes
        32,      # biBitCount
        0,       # biCompression (BI_RGB)
        w * h * 4,
        0, 0, 0, 0,
    )

    # Pixel rows bottom-up (Format_ARGB32 on little-endian x86_64 stores bytes B, G, R, A)
    ptr = rgba.constBits()
    bpl = rgba.bytesPerLine()
    raw = bytes(ptr[: h * bpl])
    rows = []
    for y in range(h - 1, -1, -1):
        row = raw[y * bpl : y * bpl + w * 4]
        rows.append(row)
    xor_mask = b"".join(rows)

    # AND mask: 1 bit per pixel padded to 4-byte rows (all 0 since 32-bit alpha handles transparency)
    and_stride = ((w + 31) // 32) * 4
    and_mask = b"\x00" * (and_stride * h)
    return header + xor_mask + and_mask


def _qimage_to_png_bytes(img: QImage) -> bytes:
    buf = QBuffer()
    buf.open(QIODevice.OpenModeFlag.WriteOnly)
    img.save(buf, "PNG")
    return bytes(buf.data())


def build_ico(out_path: Path) -> Path:
    app = QGuiApplication.instance() or QGuiApplication([])
    _ = app

    sizes = [16, 32, 48, 256]
    frames: list[tuple[int, bytes]] = []
    for sz in sizes:
        img = _render_icon_image(sz)
        if sz >= 256:
            payload = _qimage_to_png_bytes(img)
        else:
            payload = _qimage_to_dib_frame(img)
        frames.append((sz, payload))

    out_path.parent.mkdir(parents=True, exist_ok=True)
    # ICONDIR: reserved(2)=0, type(2)=1, count(2)=len(frames)
    icondir = struct.pack("<HHH", 0, 1, len(frames))
    offset = 6 + 16 * len(frames)
    entries = []
    blobs = []
    for sz, payload in frames:
        w_byte = 0 if sz >= 256 else sz
        h_byte = 0 if sz >= 256 else sz
        entry = struct.pack(
            "<BBBBHHII",
            w_byte,
            h_byte,
            0,      # color count
            0,      # reserved
            1,      # planes
            32,     # bpp
            len(payload),
            offset,
        )
        entries.append(entry)
        blobs.append(payload)
        offset += len(payload)

    out_path.write_bytes(icondir + b"".join(entries) + b"".join(blobs))
    return out_path


def main() -> int:
    default_out = Path(__file__).resolve().parent / "assets" / "macos_runner.ico"
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else default_out
    build_ico(out)
    print(f"Generated icon: {out} ({out.stat().st_size} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
