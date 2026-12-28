"""Windows-only focus protection for a browser created by this batch."""
import sys


def prevent_activation(browser_pid):
    """Keep Windows from picking the minimized helper when the current app closes.

    The PID is taken from this batch's private Playwright connection. Never look
    up a browser by name or modify the user's existing browser or dashboard.
    """
    if sys.platform != "win32" or type(browser_pid) is not int or browser_pid <= 0:
        return False

    import ctypes
    from ctypes import wintypes as win

    api = ctypes.WinDLL("user32", use_last_error=True)
    callback = ctypes.WINFUNCTYPE(win.BOOL, win.HWND, win.LPARAM)
    api.EnumWindows.argtypes = [callback, win.LPARAM]
    api.GetWindowThreadProcessId.argtypes = [win.HWND, ctypes.POINTER(win.DWORD)]
    api.GetClassNameW.argtypes = [win.HWND, win.LPWSTR, ctypes.c_int]
    api.IsWindowVisible.argtypes = [win.HWND]
    api.IsIconic.argtypes = [win.HWND]
    api.GetWindowLongW.argtypes = [win.HWND, ctypes.c_int]
    api.GetWindowLongW.restype = win.LONG
    api.SetWindowLongW.argtypes = [win.HWND, ctypes.c_int, win.LONG]
    api.SetWindowPos.argtypes = [win.HWND, win.HWND, ctypes.c_int, ctypes.c_int,
                                 ctypes.c_int, ctypes.c_int, win.UINT]
    windows = []

    def owned(hwnd):
        owner = win.DWORD()
        api.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
        return owner.value == browser_pid

    @callback
    def find(hwnd, _):
        if owned(hwnd) and api.IsWindowVisible(hwnd) and api.IsIconic(hwnd):
            name = ctypes.create_unicode_buffer(64)
            api.GetClassNameW(hwnd, name, len(name))
            if name.value == "Chrome_WidgetWin_1":
                windows.append(hwnd)
        return True

    api.EnumWindows(find, 0)
    if len(windows) != 1:
        return False
    hwnd = windows[0]
    exstyle, no_activate = -20, 0x08000000  # GWL_EXSTYLE, WS_EX_NOACTIVATE
    previous = api.GetWindowLongW(hwnd, exstyle)
    if not previous or not owned(hwnd) or not api.IsIconic(hwnd):
        return False
    if not previous & no_activate:
        api.SetWindowLongW(hwnd, exstyle, previous | no_activate)
        if not owned(hwnd) or not api.GetWindowLongW(hwnd, exstyle) & no_activate:
            return False
        # Preserve position, size, z-order and focus while applying the style.
        api.SetWindowPos(hwnd, None, 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0004 | 0x0010 | 0x0020)
    return True
