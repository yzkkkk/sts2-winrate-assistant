"""Pure Win32 GDI window capture with Vulkan/DirectX client-area fallback."""
from __future__ import annotations

import ctypes
import struct
from ctypes import wintypes
from dataclasses import dataclass

user32 = ctypes.windll.user32
gdi32 = ctypes.windll.gdi32

SRCCOPY = 0x00CC0020
DIB_RGB_COLORS = 0
BI_RGB = 0
PW_RENDERFULLCONTENT = 0x00000002


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", wintypes.DWORD),
        ("biWidth", wintypes.LONG),
        ("biHeight", wintypes.LONG),
        ("biPlanes", wintypes.WORD),
        ("biBitCount", wintypes.WORD),
        ("biCompression", wintypes.DWORD),
        ("biSizeImage", wintypes.DWORD),
        ("biXPelsPerMeter", wintypes.LONG),
        ("biYPelsPerMeter", wintypes.LONG),
        ("biClrUsed", wintypes.DWORD),
        ("biClrImportant", wintypes.DWORD),
    ]


@dataclass
class CapturedFrame:
    width: int
    height: int
    bgr_top_down: bytes  # 24-bit BGR, stride padded to 4 bytes

    def to_bmp_bytes(self) -> bytes:
        row_stride = ((self.width * 3 + 3) // 4) * 4
        pixel_size = row_stride * self.height
        file_size = 14 + 40 + pixel_size
        file_header = struct.pack("<2sIHHI", b"BM", file_size, 0, 0, 54)
        info_header = struct.pack(
            "<IiiHHIIiiII",
            40,
            self.width,
            -self.height,
            1,
            24,
            BI_RGB,
            pixel_size,
            2835,
            2835,
            0,
            0,
        )
        return file_header + info_header + self.bgr_top_down

    def sample_rgb(self, nx: float, ny: float) -> tuple[int, int, int]:
        """Sample (R, G, B) at normalized coordinates (0..1, 0..1)."""
        x = max(0, min(self.width - 1, int(nx * self.width)))
        y = max(0, min(self.height - 1, int(ny * self.height)))
        row_stride = ((self.width * 3 + 3) // 4) * 4
        idx = y * row_stride + x * 3
        b = self.bgr_top_down[idx]
        g = self.bgr_top_down[idx + 1]
        r = self.bgr_top_down[idx + 2]
        return (r, g, b)

    def is_client_area_blank(self) -> bool:
        """Check whether the center game area is all-black (typical of PrintWindow on Vulkan)."""
        samples = [
            self.sample_rgb(0.25, 0.35),
            self.sample_rgb(0.50, 0.50),
            self.sample_rgb(0.70, 0.45),
            self.sample_rgb(0.35, 0.75),
            self.sample_rgb(0.55, 0.80),
        ]
        return all(r == 0 and g == 0 and b == 0 for r, g, b in samples)


def capture_window(hwnd: int, rect: tuple[int, int, int, int]) -> CapturedFrame | None:
    """Capture window contents into a 24-bit top-down BGR frame."""
    left, top, right, bottom = rect
    w = right - left
    h = bottom - top
    if w <= 10 or h <= 10:
        return None

    hwnd_dc = user32.GetWindowDC(hwnd)
    if not hwnd_dc:
        return None
    mem_dc = gdi32.CreateCompatibleDC(hwnd_dc)
    bmp = gdi32.CreateCompatibleBitmap(hwnd_dc, w, h)
    old_obj = gdi32.SelectObject(mem_dc, bmp)

    try:
        row_stride = ((w * 3 + 3) // 4) * 4
        buf_size = row_stride * h
        buf = (ctypes.c_ubyte * buf_size)()

        bmi = BITMAPINFOHEADER()
        bmi.biSize = ctypes.sizeof(BITMAPINFOHEADER)
        bmi.biWidth = w
        bmi.biHeight = -h
        bmi.biPlanes = 1
        bmi.biBitCount = 24
        bmi.biCompression = BI_RGB
        bmi.biSizeImage = buf_size

        ok = user32.PrintWindow(hwnd, mem_dc, PW_RENDERFULLCONTENT)
        raw = b""
        if ok:
            lines = gdi32.GetDIBits(mem_dc, bmp, 0, h, buf, ctypes.byref(bmi), DIB_RGB_COLORS)
            if lines > 0:
                raw = bytes(buf)

        frame = CapturedFrame(width=w, height=h, bgr_top_down=raw) if raw else None
        # Godot 4 Vulkan client area often renders black under PrintWindow even when title bar paints:
        # fall back to BitBlt from desktop screen DC.
        if frame is None or frame.is_client_area_blank():
            screen_dc = user32.GetDC(0)
            gdi32.BitBlt(mem_dc, 0, 0, w, h, screen_dc, left, top, SRCCOPY)
            user32.ReleaseDC(0, screen_dc)
            lines = gdi32.GetDIBits(mem_dc, bmp, 0, h, buf, ctypes.byref(bmi), DIB_RGB_COLORS)
            if lines == 0:
                return None
            frame = CapturedFrame(width=w, height=h, bgr_top_down=bytes(buf))

        return frame
    finally:
        gdi32.SelectObject(mem_dc, old_obj)
        gdi32.DeleteObject(bmp)
        gdi32.DeleteDC(mem_dc)
        user32.ReleaseDC(hwnd, hwnd_dc)
