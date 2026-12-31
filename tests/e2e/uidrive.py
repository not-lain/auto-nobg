"""Find a window by title, screenshot it, optionally click at fractional coords. Windows only.

  uidrive.py <exact window title> [shot=out.png] [click=fx,fy] [sleep=seconds]
"""
import ctypes, sys, time
from ctypes import wintypes
from PIL import ImageGrab
u = ctypes.windll.user32
u.SetProcessDPIAware()
def find(title, timeout=20):
    t0 = time.time()
    while time.time() - t0 < timeout:
        h = u.FindWindowW(None, title)
        if h: return h
        time.sleep(0.2)
    sys.exit(f"window {title!r} not found")
def windows_of(pid):
    """(handle, title) of the visible top-level windows that process `pid` owns."""
    found = []
    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def visit(h, _):
        owner = wintypes.DWORD()
        u.GetWindowThreadProcessId(h, ctypes.byref(owner))
        if owner.value == pid and u.IsWindowVisible(h):
            text = ctypes.create_unicode_buffer(256)
            u.GetWindowTextW(h, text, 256)
            found.append((h, text.value))
        return True
    u.EnumWindows(visit, 0)
    return found
def rect(h):
    r = wintypes.RECT(); u.GetWindowRect(h, ctypes.byref(r)); return r.left, r.top, r.right, r.bottom
def shot(h, path):
    from PIL import Image
    g = ctypes.windll.gdi32
    u.SetForegroundWindow(h); time.sleep(0.3)
    l, t, r, b = rect(h); w, ht = r - l, b - t
    hdc = u.GetWindowDC(h); mdc = g.CreateCompatibleDC(hdc); bmp = g.CreateCompatibleBitmap(hdc, w, ht)
    g.SelectObject(mdc, bmp); ok = u.PrintWindow(h, mdc, 2)
    class BIH(ctypes.Structure):
        _fields_ = [("biSize", wintypes.DWORD), ("biWidth", ctypes.c_long), ("biHeight", ctypes.c_long), ("biPlanes", wintypes.WORD), ("biBitCount", wintypes.WORD), ("biCompression", wintypes.DWORD), ("biSizeImage", wintypes.DWORD), ("a", ctypes.c_long), ("b", ctypes.c_long), ("c", wintypes.DWORD), ("d", wintypes.DWORD)]
    bi = BIH(ctypes.sizeof(BIH), w, -ht, 1, 32, 0, 0, 0, 0, 0, 0)
    buf = ctypes.create_string_buffer(w * ht * 4)
    g.GetDIBits(mdc, bmp, 0, ht, buf, ctypes.byref(bi), 0)
    Image.frombuffer("RGBA", (w, ht), buf, "raw", "BGRA", 0, 1).convert("RGB").save(path)
    g.DeleteObject(bmp); g.DeleteDC(mdc); u.ReleaseDC(h, hdc); print("saved", path, (l, t, r, b), "printwindow", ok)
def click(h, fx, fy):
    """Click at a fraction of the window with posted messages. The real mouse never moves."""
    l, t, r, b = rect(h)
    pt = wintypes.POINT(int(l + (r - l) * fx), int(t + (b - t) * fy))
    u.ScreenToClient(h, ctypes.byref(pt))
    lp = (pt.y << 16) | (pt.x & 0xFFFF)
    u.PostMessageW(h, 0x200, 0, lp); time.sleep(0.2)  # WM_MOUSEMOVE
    u.PostMessageW(h, 0x201, 1, lp); time.sleep(0.08)  # WM_LBUTTONDOWN
    u.PostMessageW(h, 0x202, 0, lp); time.sleep(0.2)  # WM_LBUTTONUP
    print("clicked", pt.x, pt.y)
if __name__ == "__main__":
    h = find(sys.argv[1]); cmds = sys.argv[2:]
    for c in cmds:
        k, _, a = c.partition("=")
        if k == "shot": shot(h, a)
        elif k == "click": fx, fy = map(float, a.split(",")); click(h, fx, fy)
        elif k == "sleep": time.sleep(float(a))
