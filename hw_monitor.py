# -*- coding: utf-8 -*-
"""Desktop top-right real-time CPU / RAM / GPU monitor (Win32, zero third-party deps)."""
import ctypes
import subprocess
import sys
from ctypes import wintypes

user32 = ctypes.windll.user32
gdi32 = ctypes.windll.gdi32
kernel32 = ctypes.windll.kernel32

try:
    user32.SetProcessDPIAware()
except Exception:
    pass

W, H = 258, 196
MARGIN = 14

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
LWA_ALPHA = 0x00000002
HWND_TOPMOST = wintypes.HWND(-1)
SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_SHOWWINDOW = 0x0040


class FILETIME(ctypes.Structure):
    _fields_ = [("dwLowDateTime", wintypes.DWORD), ("dwHighDateTime", wintypes.DWORD)]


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
    """Query GPU telemetry once via nvidia-smi (single subprocess call).

    Returns a dict with keys util/mem_used/mem_total/temp/power/power_limit/
    clock/fan/name, or None when nvidia-smi is unavailable. Missing metrics
    are None.
    """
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
user32.SetLayeredWindowAttributes.argtypes = [wintypes.HWND, wintypes.COLORREF, wintypes.BYTE, wintypes.DWORD]
gdi32.CreateSolidBrush.argtypes = [wintypes.COLORREF]
gdi32.CreateSolidBrush.restype = wintypes.HBRUSH
gdi32.CreateFontW.argtypes = [ctypes.c_int] * 13 + [wintypes.LPCWSTR]
gdi32.CreateFontW.restype = wintypes.HFONT
gdi32.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
gdi32.SelectObject.restype = wintypes.HGDIOBJ
gdi32.SetBkMode.argtypes = [wintypes.HDC, ctypes.c_int]
gdi32.SetTextColor.argtypes = [wintypes.HDC, wintypes.COLORREF]
user32.FillRect.argtypes = [wintypes.HDC, ctypes.POINTER(wintypes.RECT), wintypes.HBRUSH]
gdi32.Rectangle.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int]


def rect(x, y, w, h):
    r = wintypes.RECT()
    r.left, r.top, r.right, r.bottom = x, y, x + w, y + h
    return r


def fill(hdc, x, y, w, h, color):
    brush = gdi32.CreateSolidBrush(color)
    user32.FillRect(hdc, ctypes.byref(rect(x, y, w, h)), brush)
    gdi32.DeleteObject(brush)


def draw_text(hdc, x, y, text, color, font):
    gdi32.SelectObject(hdc, font)
    gdi32.SetTextColor(hdc, color)
    gdi32.TextOutW(hdc, x, y, text, len(text))


def draw_bar(hdc, x, y, w, h, pct):
    fill(hdc, x, y, w, h, 0x353535)
    fw = int(w * max(0.0, min(100.0, pct)) / 100.0)
    if pct >= 85:
        color = 0x3366FF
    elif pct >= 60:
        color = 0x20B0FF
    else:
        color = 0x55C966
    if fw > 0:
        fill(hdc, x, y, fw, h, color)


_font_title = None
_font_main = None
_font_small = None
_dragging = False
_drag_pt = (0, 0)


def render(hwnd, hdc):
    cpu = cpu_usage()
    mem, m_used, m_total = mem_usage()
    gpu = gpu_usage()

    gdi32.SetBkMode(hdc, 1)  # TRANSPARENT
    fill(hdc, 0, 0, W, H, 0x1C1C1C)
    fill(hdc, 0, 0, W, 30, 0x262626)
    draw_text(hdc, 12, 6, "硬件实时监控", 0xF2F2F2, _font_title)
    draw_text(hdc, W - 24, 5, "x", 0x999999, _font_title)

    rows = [
        ("CPU", cpu, "%3.0f%%" % cpu, ""),
        ("内存", mem, "%3.0f%%" % mem, "%.1f/%.1f GB" % (m_used, m_total)),
    ]
    if gpu:
        rows.append(("显卡", gpu["util"], "%3.0f%%" % gpu["util"], "%.1f/%.1f GB" % (gpu["mem_used"], gpu["mem_total"])))
    else:
        rows.append(("显卡", 0.0, " N/A", "未检测到 NVIDIA GPU"))

    y = 40
    for label, pct, val, detail in rows:
        draw_text(hdc, 12, y, label, 0xDADADA, _font_main)
        draw_text(hdc, 62, y, val, 0xFFFFFF, _font_main)
        draw_text(hdc, 122, y + 2, detail, 0x9A9A9A, _font_small)
        draw_bar(hdc, 12, y + 22, W - 24, 6, pct)
        y += 34

    if gpu:
        temp = "N/A" if gpu["temp"] is None else "%.0f°C" % gpu["temp"]
        if gpu["power"] is not None and gpu["power_limit"] is not None:
            power = "%.0f/%.0fW" % (gpu["power"], gpu["power_limit"])
        elif gpu["power"] is not None:
            power = "%.0fW" % gpu["power"]
        else:
            power = "N/A"
        clock = "N/A" if gpu["clock"] is None else "%.0fMHz" % gpu["clock"]
        fan = "N/A" if gpu["fan"] is None else "%.0f%%" % gpu["fan"]
        temp_color = 0x3366FF if (gpu["temp"] is not None and gpu["temp"] >= 85) else 0xCCCCCC
        draw_text(hdc, 12, 144, "温度 %s" % temp, temp_color, _font_small)
        draw_text(hdc, 120, 144, "功耗 %s" % power, 0xCCCCCC, _font_small)
        draw_text(hdc, 12, 160, "核心 %s" % clock, 0xCCCCCC, _font_small)
        draw_text(hdc, 120, 160, "风扇 %s" % fan, 0xCCCCCC, _font_small)

    footer = gpu["name"] if gpu else "点右上角 x 或右键关闭"
    if len(footer) > 34:
        footer = footer[:34]
    draw_text(hdc, 12, H - 16, footer, 0x777777, _font_small)


def wnd_proc(hwnd, msg, wparam, lparam):
    global _dragging, _drag_pt
    if msg == WM_PAINT:
        ps = PAINTSTRUCT()
        hdc = user32.BeginPaint(hwnd, ctypes.byref(ps))
        render(hwnd, hdc)
        user32.EndPaint(hwnd, ctypes.byref(ps))
        return 0
    if msg == WM_TIMER:
        user32.InvalidateRect(hwnd, None, True)
        return 0
    if msg == WM_LBUTTONDOWN:
        x = ctypes.c_short(lparam & 0xFFFF).value
        y = ctypes.c_short((lparam >> 16) & 0xFFFF).value
        if x >= W - 30 and y <= 30:
            user32.PostMessageW(hwnd, WM_CLOSE, 0, 0)
        else:
            _dragging = True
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
        _dragging = False
        return 0
    if msg == WM_RBUTTONDOWN:
        user32.PostMessageW(hwnd, WM_CLOSE, 0, 0)
        return 0
    if msg == WM_CLOSE:
        user32.DestroyWindow(hwnd)
        return 0
    if msg == WM_DESTROY:
        user32.PostQuitMessage(0)
        return 0
    return user32.DefWindowProcW(hwnd, msg, wparam, lparam)


def main():
    global _font_title, _font_main, _font_small
    _font_title = gdi32.CreateFontW(-15, 0, 0, 0, 700, 0, 0, 0, 0, 0, 0, 0, 0, "Microsoft YaHei")
    _font_main = gdi32.CreateFontW(-13, 0, 0, 0, 600, 0, 0, 0, 0, 0, 0, 0, 0, "Consolas")
    _font_small = gdi32.CreateFontW(-11, 0, 0, 0, 400, 0, 0, 0, 0, 0, 0, 0, 0, "Microsoft YaHei")

    wc = WNDCLASSW()
    wc.lpfnWndProc = WNDPROC(wnd_proc)
    wc.hInstance = kernel32.GetModuleHandleW(None)
    wc.lpszClassName = "HwMonitorOverlayClass"
    wc.hCursor = user32.LoadCursorW(None, ctypes.c_void_p(32512))
    if not user32.RegisterClassW(ctypes.byref(wc)) and user32.GetLastError() != 1410:
        raise ctypes.WinError()

    sw = user32.GetSystemMetrics(0)
    hwnd = user32.CreateWindowExW(
        WS_EX_TOPMOST | WS_EX_LAYERED | WS_EX_TOOLWINDOW,
        "HwMonitorOverlayClass",
        "Hardware Monitor",
        WS_POPUP | WS_VISIBLE,
        sw - W - MARGIN, MARGIN, W, H,
        None, None, wc.hInstance, None,
    )
    if not hwnd:
        raise ctypes.WinError()

    user32.SetLayeredWindowAttributes(hwnd, 0, 230, LWA_ALPHA)
    user32.SetWindowPos(hwnd, HWND_TOPMOST, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_SHOWWINDOW)
    user32.SetTimer(hwnd, 1, 1000, None)
    user32.ShowWindow(hwnd, 5)
    user32.UpdateWindow(hwnd)

    msg = wintypes.MSG()
    while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
        user32.TranslateMessage(ctypes.byref(msg))
        user32.DispatchMessageW(ctypes.byref(msg))
    return 0


if __name__ == "__main__":
    sys.exit(main())
