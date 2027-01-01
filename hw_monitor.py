# -*- coding: utf-8 -*-
"""Desktop top-right real-time CPU / RAM / GPU monitor (Win32, zero third-party deps).

Layout: a single transparent horizontal strip; the window background uses a
colour-key so only text / bars are visible on top of the desktop.
"""
import ctypes
import json
import os
import subprocess
import sys
import time
import traceback
from ctypes import wintypes

LOG_PATH = os.path.join(os.environ.get("APPDATA") or os.path.expanduser("~"), "hw_monitor.log")


def log_line(msg):
    try:
        with open(LOG_PATH, "a", encoding="utf-8") as f:
            f.write("%s %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), msg))
    except Exception:
        pass


user32 = ctypes.windll.user32
gdi32 = ctypes.windll.gdi32
kernel32 = ctypes.windll.kernel32

try:
    user32.SetProcessDPIAware()
except Exception:
    pass

# colour key for transparent background (magenta, never used by text colours)
KEY = 0xFE00FE
RIGHT_MARGIN = 170   # default gap from right screen edge (moved left a bit)
TOP_MARGIN = 10
PAD_X = 18
CLOSE_W = 34
BTN_W = 68           # width reserved for the pin/unpin button
H = 58
BTN_TOP = 8
BTN_H = 32

W = 900  # replaced in main() by a measured width
WIN_X = 0
WIN_Y = 0
LOCKED = False

STATE_PATH = os.path.join(os.environ.get("APPDATA") or os.path.expanduser("~"), "hw_monitor_state.json")


def load_state():
    try:
        with open(STATE_PATH, "r", encoding="utf-8") as f:
            d = json.load(f)
        return int(d.get("x", 0)), int(d.get("y", TOP_MARGIN)), bool(d.get("locked", False))
    except Exception:
        return None


def save_state():
    try:
        with open(STATE_PATH, "w", encoding="utf-8") as f:
            json.dump({"x": WIN_X, "y": WIN_Y, "locked": LOCKED}, f)
    except Exception:
        pass

WM_PAINT = 0x000F
WM_CLOSE = 0x0010
WM_DESTROY = 0x0002
WM_MOUSEMOVE = 0x0200
WM_LBUTTONDOWN = 0x0201
WM_LBUTTONUP = 0x0202
WM_RBUTTONDOWN = 0x0204
WM_TIMER = 0x0113

WS_POPUP = 0x80000000
WS_VISIBLE = 0x10000000
WS_EX_TOPMOST = 0x00000008
WS_EX_LAYERED = 0x00080000
WS_EX_TOOLWINDOW = 0x00000080
LWA_COLORKEY = 0x00000001
LWA_ALPHA = 0x00000002
HWND_TOPMOST = wintypes.HWND(-1)
SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_SHOWWINDOW = 0x0040


class PAINTSTRUCT(ctypes.Structure):
    _fields_ = [
        ("hdc", wintypes.HDC),
        ("fErase", wintypes.BOOL),
        ("rcPaint", wintypes.RECT),
        ("fRestore", wintypes.BOOL),
        ("fIncUpdate", wintypes.BOOL),
        ("rgbReserved", ctypes.c_byte * 32),
    ]


WNDPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, wintypes.HWND, wintypes.UINT, ctypes.c_size_t, ctypes.c_ssize_t)


class WNDCLASSW(ctypes.Structure):
    _fields_ = [
        ("style", wintypes.UINT),
        ("lpfnWndProc", WNDPROC),
        ("cbClsExtra", ctypes.c_int),
        ("cbWndExtra", ctypes.c_int),
        ("hInstance", wintypes.HINSTANCE),
        ("hIcon", wintypes.HANDLE),
        ("hCursor", wintypes.HANDLE),
        ("hbrBackground", wintypes.HBRUSH),
        ("lpszMenuName", wintypes.LPCWSTR),
        ("lpszClassName", wintypes.LPCWSTR),
    ]


class MEMORYSTATUSEX(ctypes.Structure):
    _fields_ = [
        ("dwLength", wintypes.DWORD),
        ("dwMemoryLoad", wintypes.DWORD),
        ("ullTotalPhys", ctypes.c_ulonglong),
        ("ullAvailPhys", ctypes.c_ulonglong),
        ("ullTotalPageFile", ctypes.c_ulonglong),
        ("ullAvailPageFile", ctypes.c_ulonglong),
        ("ullTotalVirtual", ctypes.c_ulonglong),
        ("ullAvailVirtual", ctypes.c_ulonglong),
        ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
    ]


pdh = ctypes.windll.pdh
PDH_FMT_DOUBLE = 0x00000200


class PDH_FMT_COUNTERVALUE(ctypes.Structure):
    _fields_ = [("CStatus", wintypes.DWORD), ("pad", wintypes.DWORD), ("doubleValue", ctypes.c_double)]


pdh.PdhOpenQueryW.argtypes = [wintypes.LPCWSTR, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
pdh.PdhAddCounterW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
pdh.PdhCollectQueryData.argtypes = [ctypes.c_void_p]
pdh.PdhGetFormattedCounterValue.argtypes = [
    ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD), ctypes.POINTER(PDH_FMT_COUNTERVALUE)
]
pdh.PdhCloseQuery.argtypes = [ctypes.c_void_p]

_pdh_query = ctypes.c_void_p()
_pdh_counter = ctypes.c_void_p()
_last_cpu = 0.0


def init_cpu():
    if pdh.PdhOpenQueryW(None, None, ctypes.byref(_pdh_query)) != 0:
        return False
    if pdh.PdhAddCounterW(_pdh_query, r"\Processor(_Total)\% Processor Time", None, ctypes.byref(_pdh_counter)) != 0:
        return False
    pdh.PdhCollectQueryData(_pdh_query)  # prime baseline sample
    return True


init_cpu()


def cpu_usage():
    global _last_cpu
    if not _pdh_query.value:
        init_cpu()
    if pdh.PdhCollectQueryData(_pdh_query) != 0:
        return _last_cpu
    val = PDH_FMT_COUNTERVALUE()
    if pdh.PdhGetFormattedCounterValue(_pdh_counter, PDH_FMT_DOUBLE, None, ctypes.byref(val)) != 0:
        return _last_cpu
    _last_cpu = max(0.0, min(100.0, val.doubleValue))
    return _last_cpu


def mem_usage():
    m = MEMORYSTATUSEX()
    m.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
    if not kernel32.GlobalMemoryStatusEx(ctypes.byref(m)):
        return 0.0, 0.0, 0.0
    total = m.ullTotalPhys / (1024.0 ** 3)
    used = (m.ullTotalPhys - m.ullAvailPhys) / (1024.0 ** 3)
    return float(m.dwMemoryLoad), used, total


GPU_FIELDS = (
    "utilization.gpu,memory.used,memory.total,temperature.gpu,"
    "power.draw,power.limit,clocks.sm,fan.speed,name"
)


def gpu_usage():
    """Query GPU telemetry once via nvidia-smi (single subprocess call)."""
    try:
        raw = subprocess.check_output(
            ["nvidia-smi", "--query-gpu=" + GPU_FIELDS, "--format=csv,noheader,nounits"],
            creationflags=0x08000000,
            stderr=subprocess.DEVNULL,
            timeout=4,
        ).decode("utf-8", "ignore").strip().splitlines()
        if not raw:
            return None
        parts = [p.strip() for p in raw[0].split(",")]

        def num(i):
            if i >= len(parts):
                return None
            t = parts[i].replace("[N/A]", "").replace("N/A", "").strip()
            if not t:
                return None
            try:
                return float(t)
            except ValueError:
                return None

        util = num(0)
        mem_used = num(1)
        mem_total = num(2)
        if util is None or mem_used is None or mem_total is None:
            return None
        return {
            "util": max(0.0, min(100.0, util)),
            "mem_used": mem_used / 1024.0,
            "mem_total": mem_total / 1024.0,
            "temp": num(3),
            "power": num(4),
            "power_limit": num(5),
            "clock": num(6),
            "fan": num(7),
            "name": parts[8] if len(parts) > 8 else "NVIDIA GPU",
        }
    except Exception:
        return None


user32.BeginPaint.argtypes = [wintypes.HWND, ctypes.POINTER(PAINTSTRUCT)]
user32.BeginPaint.restype = wintypes.HDC
user32.EndPaint.argtypes = [wintypes.HWND, ctypes.POINTER(PAINTSTRUCT)]
gdi32.TextOutW.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.c_int, wintypes.LPCWSTR, ctypes.c_int]
gdi32.TextOutW.restype = wintypes.BOOL
gdi32.GetTextExtentPoint32W.argtypes = [wintypes.HDC, wintypes.LPCWSTR, ctypes.c_int, ctypes.POINTER(wintypes.SIZE)]
gdi32.GetTextExtentPoint32W.restype = wintypes.BOOL
user32.RegisterClassW.argtypes = [ctypes.POINTER(WNDCLASSW)]
user32.RegisterClassW.restype = wintypes.ATOM
user32.LoadCursorW.argtypes = [wintypes.HINSTANCE, ctypes.c_void_p]
user32.LoadCursorW.restype = wintypes.HANDLE
kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
kernel32.GetModuleHandleW.restype = wintypes.HINSTANCE
user32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, ctypes.c_size_t, ctypes.c_ssize_t]
user32.DefWindowProcW.restype = ctypes.c_ssize_t
user32.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
user32.GetMessageW.restype = wintypes.BOOL
user32.TranslateMessage.argtypes = [ctypes.POINTER(wintypes.MSG)]
user32.DispatchMessageW.argtypes = [ctypes.POINTER(wintypes.MSG)]
user32.ClientToScreen.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.POINT)]
user32.InvalidateRect.argtypes = [wintypes.HWND, wintypes.LPVOID, wintypes.BOOL]
user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
user32.SetTimer.argtypes = [wintypes.HWND, ctypes.c_size_t, wintypes.UINT, wintypes.LPVOID]
user32.DestroyWindow.argtypes = [wintypes.HWND]
user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
user32.UpdateWindow.argtypes = [wintypes.HWND]
user32.GetDC.argtypes = [wintypes.HWND]
user32.GetDC.restype = wintypes.HDC
user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
user32.CreateWindowExW.argtypes = [
    wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
    ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
    wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID,
]
user32.CreateWindowExW.restype = wintypes.HWND
user32.SetWindowPos.argtypes = [
    wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.UINT
]
user32.SetWindowPos.restype = wintypes.BOOL
user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
user32.GetWindowRect.restype = wintypes.BOOL
user32.SetCapture.argtypes = [wintypes.HWND]
user32.SetCapture.restype = wintypes.HWND
user32.ReleaseCapture.argtypes = []
user32.ReleaseCapture.restype = wintypes.BOOL
user32.SetLayeredWindowAttributes.argtypes = [wintypes.HWND, wintypes.COLORREF, wintypes.BYTE, wintypes.DWORD]
gdi32.CreateSolidBrush.argtypes = [wintypes.COLORREF]
gdi32.CreateSolidBrush.restype = wintypes.HBRUSH
gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
gdi32.DeleteObject.restype = wintypes.BOOL
gdi32.CreateFontW.argtypes = [ctypes.c_int] * 13 + [wintypes.LPCWSTR]
gdi32.CreateFontW.restype = wintypes.HFONT
gdi32.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
gdi32.SelectObject.restype = wintypes.HGDIOBJ
gdi32.SetBkMode.argtypes = [wintypes.HDC, ctypes.c_int]
gdi32.SetTextColor.argtypes = [wintypes.HDC, wintypes.COLORREF]
user32.FillRect.argtypes = [wintypes.HDC, ctypes.POINTER(wintypes.RECT), wintypes.HBRUSH]


def rect(x, y, w, h):
    r = wintypes.RECT()
    r.left, r.top, r.right, r.bottom = x, y, x + w, y + h
    return r


def fill(hdc, x, y, w, h, color):
    brush = gdi32.CreateSolidBrush(color)
    user32.FillRect(hdc, ctypes.byref(rect(x, y, w, h)), brush)
    gdi32.DeleteObject(brush)


def text_w(hdc, text, font):
    gdi32.SelectObject(hdc, font)
    size = wintypes.SIZE()
    gdi32.GetTextExtentPoint32W(hdc, text, len(text), ctypes.byref(size))
    return size.cx


def draw_text(hdc, x, y, text, color, font):
    gdi32.SelectObject(hdc, font)
    gdi32.SetTextColor(hdc, color)
    gdi32.TextOutW(hdc, x, y, text, len(text))


def draw_text_outlined(hdc, x, y, text, color, font):
    # thin black outline keeps text readable on both light and dark wallpapers
    gdi32.SelectObject(hdc, font)
    gdi32.SetTextColor(hdc, 0x000000)
    for dx, dy in ((-1, 0), (1, 0), (0, -1), (0, 1), (1, 1)):
        gdi32.TextOutW(hdc, x + dx, y + dy, text, len(text))
    gdi32.SetTextColor(hdc, color)
    gdi32.TextOutW(hdc, x, y, text, len(text))


def bar_color(pct):
    if pct >= 85:
        return 0x4A6BFF  # red
    if pct >= 60:
        return 0x40B0FF  # orange
    return 0x66DD77  # green


def draw_bar(hdc, x, y, w, h, pct):
    fill(hdc, x, y, w, h, 0x4A4A4A)
    fw = int(w * max(0.0, min(100.0, pct)) / 100.0)
    if fw > 0:
        fill(hdc, x, y, fw, h, bar_color(pct))


_font_label = None
_font_val = None
_font_det = None
_font_cn = None
_dragging = False
_drag_pt = (0, 0)

COL_LABEL = 0xE6E6E6
COL_DIM = 0xC0C0C0
COL_CPU = 0xFFD47F
COL_MEM = 0x79D4FF
COL_GPU = 0x7FE08B
COL_HOT = 0x4A6BFF


def build_items(cpu, mem, m_used, m_total, gpu):
    """Return (items, bars); items = [(text, font, color, gap_after)], bars = [(item_idx, pct)]."""
    items = []
    bars = []

    def add(text, font, color, gap):
        items.append((text, font, color, gap))
        return len(items) - 1

    add("CPU", _font_label, COL_LABEL, 6)
    bars.append((add("%3.0f%%" % cpu, _font_val, COL_CPU, 14), cpu))
    add("内存", _font_label, COL_LABEL, 6)
    bars.append((add("%3.0f%%" % mem, _font_val, COL_MEM, 8), mem))
    add("%4.1f/%4.1fG" % (m_used, m_total), _font_det, COL_DIM, 14)

    add("显卡", _font_label, COL_LABEL, 6)
    if gpu:
        bars.append((add("%3.0f%%" % gpu["util"], _font_val, COL_GPU, 8), gpu["util"]))
        add("%4.1f/%4.1fG" % (gpu["mem_used"], gpu["mem_total"]), _font_det, COL_DIM, 14)

        temp = gpu["temp"]
        tcol = COL_HOT if (temp is not None and temp >= 85) else 0xFFFFFF
        add("N/A" if temp is None else "%2.0f°C" % temp, _font_det, tcol, 8)

        if gpu["power"] is not None and gpu["power_limit"] is not None:
            power = "%3.0f/%3.0fW" % (gpu["power"], gpu["power_limit"])
        elif gpu["power"] is not None:
            power = "%3.0fW" % gpu["power"]
        else:
            power = "N/A"
        add(power, _font_det, 0xFFFFFF, 8)

        clock = "N/A" if gpu["clock"] is None else "%4.0fMHz" % gpu["clock"]
        add(clock, _font_det, 0xFFFFFF, 8)

        add("风扇", _font_cn, COL_LABEL, 4)
        fan = "N/A" if gpu["fan"] is None else "%2.0f%%" % gpu["fan"]
        add(fan, _font_det, 0xFFFFFF, 0)
    else:
        add("N/A", _font_val, COL_GPU, 0)
    return items, bars


def layout_items(hdc, items):
    out = []
    x = PAD_X
    for text, font, color, gap in items:
        w = text_w(hdc, text, font)
        out.append((x, text, font, color, w))
        x += w + gap
    return out


def render(hwnd, hdc):
    cpu = cpu_usage()
    mem, m_used, m_total = mem_usage()
    gpu = gpu_usage()

    gdi32.SetBkMode(hdc, 1)  # TRANSPARENT
    fill(hdc, 0, 0, W, H, KEY)

    items, bars = build_items(cpu, mem, m_used, m_total, gpu)
    laid = layout_items(hdc, items)

    y_main = 4
    y_det = 11
    for idx, (x, text, font, color, w) in enumerate(laid):
        yy = y_main if font in (_font_val, _font_label) else y_det
        draw_text_outlined(hdc, x, yy, text, color, font)

    bar_y = 42
    bar_h = 4
    for idx, pct in bars:
        x, text, font, color, w = laid[idx]
        draw_bar(hdc, x, bar_y, w, bar_h, pct)

    # close button: solid chip so the whole area is clickable and visible
    close_x = W - CLOSE_W
    fill(hdc, close_x, BTN_TOP, CLOSE_W - 2, BTN_H, 0x2B2B2B)
    draw_text_outlined(hdc, close_x + 9, 12, "×", 0xD4D4D4, _font_label)

    # pin toggle: solid chip, label states the current status explicitly
    lock_x = W - CLOSE_W - BTN_W
    chip_bg = 0x1F4E79 if LOCKED else 0x2B2B2B
    fill(hdc, lock_x, BTN_TOP, BTN_W - 4, BTN_H, chip_bg)
    lock_label = "已固定" if LOCKED else "固定"
    lock_color = 0xFFC266 if LOCKED else 0xD8D8D8
    draw_text_outlined(hdc, lock_x + 8, 13, lock_label, lock_color, _font_cn)


def wnd_proc(hwnd, msg, wparam, lparam):
    # never let a Python exception escape into the Win32 callback thread
    try:
        return _wnd_proc_raw(hwnd, msg, wparam, lparam)
    except Exception:
        log_line("wnd_proc exception:\n" + traceback.format_exc())
        return 0


def _wnd_proc_raw(hwnd, msg, wparam, lparam):
    global _dragging, _drag_pt
    if msg == WM_PAINT:
        ps = PAINTSTRUCT()
        hdc = user32.BeginPaint(hwnd, ctypes.byref(ps))
        try:
            render(hwnd, hdc)
        finally:
            user32.EndPaint(hwnd, ctypes.byref(ps))
        return 0
    if msg == WM_TIMER:
        user32.InvalidateRect(hwnd, None, True)
        return 0
    if msg == WM_LBUTTONDOWN:
        x = ctypes.c_short(lparam & 0xFFFF).value
        y = ctypes.c_short((lparam >> 16) & 0xFFFF).value
        in_chip_y = BTN_TOP - 4 <= y <= BTN_TOP + BTN_H + 4
        if in_chip_y and x >= W - CLOSE_W:
            user32.PostMessageW(hwnd, WM_CLOSE, 0, 0)
        elif in_chip_y and x >= W - CLOSE_W - BTN_W:
            globals()["LOCKED"] = not LOCKED
            save_state()
            user32.InvalidateRect(hwnd, None, True)
        elif LOCKED:
            return 0  # pinned: dragging disabled
        else:
            _dragging = True
            user32.SetCapture(hwnd)
            pt = wintypes.POINT(x, y)
            user32.ClientToScreen(hwnd, ctypes.byref(pt))
            _drag_pt = (pt.x - x, pt.y - y)
        return 0
    if msg == WM_MOUSEMOVE and _dragging:
        x = ctypes.c_short(lparam & 0xFFFF).value
        y = ctypes.c_short((lparam >> 16) & 0xFFFF).value
        user32.SetWindowPos(hwnd, HWND_TOPMOST, _drag_pt[0] + x, _drag_pt[1] + y, 0, 0, SWP_NOSIZE | SWP_SHOWWINDOW)
        return 0
    if msg == WM_LBUTTONUP:
        if _dragging:
            user32.ReleaseCapture()
            r = wintypes.RECT()
            user32.GetWindowRect(hwnd, ctypes.byref(r))
            globals()["WIN_X"] = r.left
            globals()["WIN_Y"] = r.top
            save_state()
        _dragging = False
        return 0
    if msg == WM_RBUTTONDOWN:
        user32.PostMessageW(hwnd, WM_CLOSE, 0, 0)
        return 0
    if msg == WM_CLOSE:
        save_state()
        user32.DestroyWindow(hwnd)
        return 0
    if msg == WM_DESTROY:
        user32.PostQuitMessage(0)
        return 0
    return user32.DefWindowProcW(hwnd, msg, wparam, lparam)


def measure_width():
    hdc = user32.GetDC(None)
    sample_gpu = {
        "util": 100.0, "mem_used": 6.0, "mem_total": 6.0, "temp": 99.0,
        "power": 125.0, "power_limit": 125.0, "clock": 2100.0, "fan": 100.0,
    }
    items, _ = build_items(100.0, 100.0, 15.8, 15.8, sample_gpu)
    total = 0
    for text, font, color, gap in items:
        total += text_w(hdc, text, font) + gap
    user32.ReleaseDC(None, hdc)
    return PAD_X + total + 18 + BTN_W + CLOSE_W


def main():
    global W, WIN_X, WIN_Y, LOCKED, _font_label, _font_val, _font_det, _font_cn

    # single-instance guard: if another panel is already running, exit quietly
    kernel32.CreateMutexW.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR]
    kernel32.CreateMutexW.restype = wintypes.HANDLE
    _mutex = kernel32.CreateMutexW(None, False, "Local\\HwMonitorOverlayMutex")
    if _mutex and kernel32.GetLastError() == 183:  # ERROR_ALREADY_EXISTS
        return 0
    log_line("start pid=%d" % os.getpid())

    _font_label = gdi32.CreateFontW(-19, 0, 0, 0, 700, 0, 0, 0, 0, 0, 0, 0, 0, "Microsoft YaHei")
    _font_val = gdi32.CreateFontW(-24, 0, 0, 0, 700, 0, 0, 0, 0, 0, 0, 0, 0, "Consolas")
    _font_det = gdi32.CreateFontW(-17, 0, 0, 0, 700, 0, 0, 0, 0, 0, 0, 0, 0, "Consolas")
    _font_cn = gdi32.CreateFontW(-17, 0, 0, 0, 700, 0, 0, 0, 0, 0, 0, 0, 0, "Microsoft YaHei")

    W = measure_width()

    wc = WNDCLASSW()
    wc.lpfnWndProc = WNDPROC(wnd_proc)
    wc.hInstance = kernel32.GetModuleHandleW(None)
    wc.lpszClassName = "HwMonitorOverlayClass"
    wc.hCursor = user32.LoadCursorW(None, ctypes.c_void_p(32512))
    if not user32.RegisterClassW(ctypes.byref(wc)) and user32.GetLastError() != 1410:
        raise ctypes.WinError()

    sw = user32.GetSystemMetrics(0)
    sh = user32.GetSystemMetrics(1)
    saved = load_state()
    if saved:
        WIN_X, WIN_Y, LOCKED = saved
        WIN_X = max(0, min(WIN_X, sw - W))
        WIN_Y = max(0, min(WIN_Y, sh - H))
    else:
        WIN_X = sw - W - RIGHT_MARGIN
        WIN_Y = TOP_MARGIN
        save_state()

    hwnd = user32.CreateWindowExW(
        WS_EX_TOPMOST | WS_EX_LAYERED | WS_EX_TOOLWINDOW,
        "HwMonitorOverlayClass",
        "Hardware Monitor",
        WS_POPUP | WS_VISIBLE,
        WIN_X, WIN_Y, W, H,
        None, None, wc.hInstance, None,
    )
    if not hwnd:
        raise ctypes.WinError()

    user32.SetLayeredWindowAttributes(hwnd, KEY, 240, LWA_COLORKEY | LWA_ALPHA)
    user32.SetWindowPos(hwnd, HWND_TOPMOST, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_SHOWWINDOW)
    user32.SetTimer(hwnd, 1, 1000, None)
    user32.ShowWindow(hwnd, 5)
    user32.UpdateWindow(hwnd)

    msg = wintypes.MSG()
    while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
        user32.TranslateMessage(ctypes.byref(msg))
        user32.DispatchMessageW(ctypes.byref(msg))
    log_line("exit clean pid=%d" % os.getpid())
    return 0


if __name__ == "__main__":
    import faulthandler
    try:
        _logf = open(LOG_PATH, "a", encoding="utf-8")
        faulthandler.enable(file=_logf)
    except Exception:
        pass
    try:
        _rc = main()
    except Exception:
        log_line("fatal exit:\n" + traceback.format_exc())
        _rc = 1
    sys.exit(_rc)
