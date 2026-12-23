"""Keeps the project list stuck to the left side of the Claude window. Only moves windows; it reads nothing from Claude."""
import ctypes
import threading
import time
from ctypes import wintypes

user, dwm, gdi, kernel = (ctypes.WinDLL(name) for name in ("user32", "dwmapi", "gdi32", "kernel32"))
RECT, HWND = wintypes.RECT, wintypes.HWND
for name, takes, gives in (
        ("IsWindow", [HWND], wintypes.BOOL), ("IsWindowVisible", [HWND], wintypes.BOOL), ("IsIconic", [HWND], wintypes.BOOL),
        ("IsZoomed", [HWND], wintypes.BOOL), ("ShowWindow", [HWND, ctypes.c_int], wintypes.BOOL),
        ("GetWindowRect", [HWND, ctypes.POINTER(RECT)], wintypes.BOOL), ("GetForegroundWindow", [], HWND),
        ("SetForegroundWindow", [HWND], wintypes.BOOL), ("GetAncestor", [HWND, wintypes.UINT], HWND),
        ("MonitorFromWindow", [HWND, wintypes.DWORD], ctypes.c_void_p), ("GetMonitorInfoW", [ctypes.c_void_p, ctypes.c_void_p], wintypes.BOOL),
        ("GetAsyncKeyState", [ctypes.c_int], ctypes.c_short),
        ("GetCursorPos", [ctypes.POINTER(wintypes.POINT)], wintypes.BOOL), ("IsHungAppWindow", [HWND], wintypes.BOOL),
        ("GetWindowThreadProcessId", [HWND, ctypes.POINTER(wintypes.DWORD)], wintypes.DWORD),
        ("SetWindowRgn", [HWND, ctypes.c_void_p, wintypes.BOOL], ctypes.c_int),
        ("PostThreadMessageW", [wintypes.DWORD, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM], wintypes.BOOL),
        ("SetWinEventHook", [wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p, ctypes.c_void_p] + [wintypes.DWORD] * 3, ctypes.c_void_p),
        ("UnhookWinEvent", [ctypes.c_void_p], wintypes.BOOL),
        ("SetWindowPos", [HWND, HWND] + [ctypes.c_int] * 4 + [wintypes.UINT], wintypes.BOOL)):
    function = getattr(user, name)
    function.argtypes, function.restype = takes, gives
dwm.DwmGetWindowAttribute.argtypes = [HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD]
gdi.CreateRectRgn.argtypes, gdi.CreateRectRgn.restype = [ctypes.c_int] * 4, ctypes.c_void_p
gdi.CombineRgn.argtypes = [ctypes.c_void_p] * 3 + [ctypes.c_int]
gdi.DeleteObject.argtypes = [ctypes.c_void_p]
for library, name, takes, gives in (
        (user, "GetDC", [HWND], wintypes.HDC), (user, "GetWindowDC", [HWND], wintypes.HDC),
        (gdi, "GetPixel", [wintypes.HDC, ctypes.c_int, ctypes.c_int], wintypes.DWORD), (user, "ReleaseDC", [HWND, wintypes.HDC], ctypes.c_int),
        (user, "PrintWindow", [HWND, wintypes.HDC, wintypes.UINT], wintypes.BOOL), (user, "DestroyWindow", [HWND], wintypes.BOOL),
        (user, "CreateWindowExW", [wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD] + [ctypes.c_int] * 4
         + [HWND, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p], HWND),
        (user, "UpdateLayeredWindow", [HWND, wintypes.HDC, ctypes.c_void_p, ctypes.c_void_p, wintypes.HDC, ctypes.c_void_p,
                                       wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD], wintypes.BOOL),
        (user, "GetWindowLongW", [HWND, ctypes.c_int], wintypes.LONG), (user, "SetWindowLongW", [HWND, ctypes.c_int, wintypes.LONG], wintypes.LONG),
        (user, "SetLayeredWindowAttributes", [HWND, wintypes.DWORD, ctypes.c_ubyte, wintypes.DWORD], wintypes.BOOL),
        (user, "DispatchMessageW", [ctypes.c_void_p], ctypes.c_ssize_t),
        (gdi, "CreateCompatibleDC", [wintypes.HDC], wintypes.HDC), (gdi, "DeleteDC", [wintypes.HDC], wintypes.BOOL),
        (gdi, "CreateCompatibleBitmap", [wintypes.HDC, ctypes.c_int, ctypes.c_int], ctypes.c_void_p),
        (gdi, "SelectObject", [wintypes.HDC, ctypes.c_void_p], ctypes.c_void_p),
        (gdi, "StretchBlt", [wintypes.HDC] + [ctypes.c_int] * 4 + [wintypes.HDC] + [ctypes.c_int] * 4 + [wintypes.DWORD], wintypes.BOOL)):
    function = getattr(library, name)
    function.argtypes, function.restype = takes, gives
Moved = ctypes.WINFUNCTYPE(None, ctypes.c_void_p, wintypes.DWORD, HWND, wintypes.LONG, wintypes.LONG, wintypes.DWORD, wintypes.DWORD)
ORDER_ONLY, PLACE_ONLY = 0x4013, 0x4014  # without taking the focus, or waiting for the other program
TUCK = 60  # this much of the list lies behind Claude, so no gap can open between them while they move
CORNER = 12  # at rest only this shows, behind Claude's rounded corners
SMALLEST = 640  # don't squeeze Claude narrower than this


class Monitor(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("whole", RECT), ("work", RECT), ("flags", wintypes.DWORD)]


def sides(r):
    return r.left, r.top, r.right, r.bottom


def frame(hwnd):
    """The window's edges as you see them, without the invisible border Windows adds."""
    r = RECT()
    if dwm.DwmGetWindowAttribute(hwnd, 9, ctypes.byref(r), ctypes.sizeof(r)):
        user.GetWindowRect(hwnd, ctypes.byref(r))
    return sides(r)


def monitor(hwnd):
    info = Monitor(size=ctypes.sizeof(Monitor))
    user.GetMonitorInfoW(user.MonitorFromWindow(hwnd, 2), ctypes.byref(info))
    return sides(info.whole), sides(info.work)


def holding():
    """Is the mouse button down?"""
    return user.GetAsyncKeyState(1) < 0


class Picture:
    """A still of the list, `high` tall, that Windows can show at any height in one go."""
    def __init__(self, own, wide, high, seen, tall, ask=False):
        """`ask` has the window draw itself, which works off the screen but may only be done from its own thread:
        from another one it can leave Tk asleep. Otherwise what Windows has of it is copied."""
        self.wide, self.high, screen = wide, tall, user.GetDC(None)
        self.dc, taken = gdi.CreateCompatibleDC(screen), gdi.CreateCompatibleDC(screen)
        self.bitmap, shot = gdi.CreateCompatibleBitmap(screen, wide, tall), gdi.CreateCompatibleBitmap(screen, wide, high)
        user.ReleaseDC(None, screen)
        self.before, before = gdi.SelectObject(self.dc, self.bitmap), gdi.SelectObject(taken, shot)
        copy = 0x00CC0020
        if ask:
            self.good = bool(user.PrintWindow(own, taken, 2))
        else:
            source = user.GetWindowDC(own)
            self.good = bool(gdi.StretchBlt(taken, 0, 0, wide, high, source, 0, 0, wide, high, copy))
            user.ReleaseDC(own, source)
        # pure black is not one of the list's colours: there it hasn't been drawn yet
        self.good = self.good and all(gdi.GetPixel(taken, seen // 2, y) for y in (4, high // 2, high - 14, high - 3))
        gdi.StretchBlt(self.dc, 0, 0, seen, high, taken, 0, 0, seen, high, copy)
        gdi.StretchBlt(self.dc, seen, 0, wide - seen, high, taken, seen - 1, 0, 1, high, copy)  # the part behind Claude
        if tall > high:
            gdi.StretchBlt(self.dc, 0, high, wide, tall - high, self.dc, 0, high - 1, wide, 1, copy)
        gdi.SelectObject(taken, before)
        gdi.DeleteObject(shot)
        gdi.DeleteDC(taken)

    def show(self, hwnd, x, y, wide, high):
        at, size, start = wintypes.POINT(x, y), wintypes.SIZE(wide, min(high, self.high)), wintypes.POINT(0, 0)
        user.UpdateLayeredWindow(hwnd, None, ctypes.byref(at), ctypes.byref(size), self.dc, ctypes.byref(start), 0, None, 4)

    def drop(self):
        gdi.SelectObject(self.dc, self.before)
        gdi.DeleteObject(self.bitmap)
        gdi.DeleteDC(self.dc)


class Dock:
    def __init__(self, find):
        self.find, self.hwnd, self.looked = find, None, 0.0  # find() gives (handle, ...) of the Claude window, or None
        self.front, self.squeezed, self.was_full, self.moved = None, None, False, 0.0
        self.own, self.width, self.edge, self.last, self.clipped, self.held = None, 0, (0, 0, 0, 0), None, None, None
        # While Claude is being resized a picture stands in for the list, which can't draw itself fast enough.
        self.curtain, self.picture, self.covered, self.leaving = None, None, False, False
        self.busy, self.again, self.watching, self.thread = threading.Lock(), False, None, None

    def state(self):
        """'gone' (closed), 'hidden' (minimised, full screen or on another desktop) or 'beside'."""
        now = time.monotonic()
        if not self.hwnd or not user.IsWindow(self.hwnd) or not user.IsWindowVisible(self.hwnd):
            if now - self.looked < 1:
                return "gone"
            self.looked = now
            self.hwnd, self.front = (self.find() or (None,))[0], None
            if not self.hwnd:
                return "gone"
        cloaked = wintypes.DWORD()
        dwm.DwmGetWindowAttribute(self.hwnd, 14, ctypes.byref(cloaked), 4)
        if user.IsIconic(self.hwnd) or cloaked.value:
            return "hidden"
        if not user.IsZoomed(self.hwnd) and frame(self.hwnd) == monitor(self.hwnd)[0]:
            return "hidden"  # full screen
        return "beside"

    def make_room(self, width):
        """Shift or narrow Claude if the list doesn't fit to its left. Never while you are dragging."""
        left, top, right, bottom = frame(self.hwnd)
        work = monitor(self.hwnd)[1]
        if left - width >= work[0] or user.GetAsyncKeyState(1) < 0 or self.squeezed == (left, right, width):
            return
        if user.IsZoomed(self.hwnd):
            self.was_full = True
            user.ShowWindow(self.hwnd, 9)
            top, right, bottom = work[1:]
        left = work[0] + width
        right = min(max(right, left + SMALLEST), max(work[2], left + SMALLEST))
        seen, outer = frame(self.hwnd), RECT()
        user.GetWindowRect(self.hwnd, ctypes.byref(outer))
        edge = [o - s for o, s in zip(sides(outer), seen)]
        x, y, x2, y2 = (v + e for v, e in zip((left, top, right, bottom), edge))
        user.SetWindowPos(self.hwnd, None, x, y, x2 - x, y2 - y, PLACE_ONLY)
        self.squeezed = None

    def settle(self, width):
        """Remember a spot Claude wouldn't move from, so it isn't pushed again and again."""
        left, _, right, _ = frame(self.hwnd)
        self.squeezed = (left, right, width) if left - width < monitor(self.hwnd)[1][0] else None

    def beside(self, width):
        """(width, height, x, y) for the list, counting the part tucked behind Claude."""
        left, top, _, bottom = frame(self.hwnd)
        return width + TUCK, bottom - top, left - width, top

    def attach(self, own, width):
        """Keep this window beside Claude from now on."""
        if (own, width) != (self.own, self.width):
            self.own, self.width, self.last, self.clipped = own, width, None, None
            user.SetWindowLongW(own, -20, user.GetWindowLongW(own, -20) | 0x80000)  # able to turn see-through
            user.SetLayeredWindowAttributes(own, 0, 255, 2)
        if self.watching != self.hwnd:
            self.stop()
            self.watching = self.hwnd
            self.thread = threading.Thread(target=self.watch, args=(self.hwnd,), daemon=True)
            self.thread.start()
        outer = RECT()
        user.GetWindowRect(self.hwnd, ctypes.byref(outer))
        if time.monotonic() - self.moved > 0.3 and user.GetAsyncKeyState(1) >= 0:
            self.edge = tuple(s - o for s, o in zip(frame(self.hwnd), sides(outer)))
        self.place()
        if self.covered:
            if self.leaving:
                self.uncover()
            elif time.monotonic() - self.moved > 0.15 and not holding() and self.take():
                try:  # fit the real list in behind the picture, which goes at the next look
                    self.leaving = True
                    user.SetWindowPos(own, self.curtain, *self.last, 0x10)
                    user.SetLayeredWindowAttributes(own, 0, 255, 2)
                finally:
                    self.done()
        elif time.monotonic() - self.moved > 0.3 and not holding():
            self.clip()

    def watch(self, hwnd):
        """Windows calls this the moment Claude moves, so there is no waiting for the next look."""
        def moved(_hook, _event, which, thing, _child, _thread, _time):
            if which == hwnd and thing == 0 and self.watching == hwnd:
                self.place()

        call = Moved(moved)
        process = wintypes.DWORD()
        thread = user.GetWindowThreadProcessId(hwnd, ctypes.byref(process))
        kernel.SetThreadPriority(ctypes.c_void_p(-2), 2)
        # layered, never in the taskbar, never focused, and clicks go through it
        self.curtain = user.CreateWindowExW(0x080800A0, "STATIC", None, 0x80000000, 0, 0, 1, 1, None, None, None, None)
        curtain = self.curtain
        hook = user.SetWinEventHook(0x800B, 0x800B, None, ctypes.cast(call, ctypes.c_void_p), process.value, thread, 0)
        message = wintypes.MSG()
        while self.watching == hwnd and user.GetMessageW(ctypes.byref(message), None, 0, 0) > 0:
            user.DispatchMessageW(ctypes.byref(message))
        if hook:
            user.UnhookWinEvent(hook)
        if curtain:
            user.DestroyWindow(curtain)

    def stop(self):
        thread, self.thread, self.watching = self.thread, None, None
        if thread and thread.native_id:
            user.PostThreadMessageW(thread.native_id, 0x12, 0, 0)

    def take(self):
        """Neither thread ever waits for the other: moving a window can need both. Whoever is busy looks again after."""
        self.again = not self.busy.acquire(blocking=False)
        return not self.again

    def done(self):
        self.busy.release()
        if self.again:
            self.again = False
            self.place()

    def place(self):
        """Put the list against Claude's edge."""
        if not self.take():
            return
        try:
            hwnd, own, r = self.hwnd, self.own, RECT()
            if not own or not hwnd or user.IsIconic(hwnd) or not user.GetWindowRect(hwnd, ctypes.byref(r)):
                return
            left, top, _, bottom = (v + e for v, e in zip(sides(r), self.edge))
            spot = left - self.width, top, self.width + TUCK, bottom - top
            if spot == self.last:
                return
            if self.last:
                self.moved = time.monotonic()
                if self.clipped:
                    self.clipped = None
                    user.SetWindowPos(own, hwnd, 0, 0, 0, 0, 0x13)  # behind Claude before the tucked part shows
                    user.SetWindowRgn(own, None, True)
            resizing, self.last = self.last and self.last[3] != spot[3], spot
            if self.covered or resizing and holding() and self.cover(own, hwnd):
                self.picture.show(self.curtain, *spot)
                if self.leaving:  # it started again
                    self.leaving = False
                    self.away(own)
            else:
                user.SetWindowPos(own, hwnd, *spot, 0x10)
        finally:
            self.done()

    def cover(self, own, hwnd):
        """Put a picture of the list in its place."""
        r = RECT()
        if not self.curtain or not user.GetWindowRect(own, ctypes.byref(r)):
            return False
        whole = monitor(hwnd)[0]
        self.tall = max(whole[3] - whole[1], r.bottom - r.top)
        picture = Picture(own, r.right - r.left, r.bottom - r.top, self.width, self.tall)
        if not picture.good:
            picture.drop()
            return False
        self.picture, self.covered, self.leaving = picture, True, False
        picture.show(self.curtain, r.left, r.top, picture.wide, r.bottom - r.top)
        user.SetWindowPos(self.curtain, hwnd, 0, 0, 0, 0, 0x53)
        self.away(own)
        return True

    def away(self, own):
        """See-through, and as tall as the screen to have every row ready for the picture. Off the screen it wouldn't be drawn."""
        user.SetLayeredWindowAttributes(own, 0, 0, 2)
        user.SetWindowPos(own, None, self.last[0], monitor(self.hwnd)[0][1], self.width + TUCK, self.tall, 0x4014)

    def retake(self, keep):
        """The list has drawn itself at full height: use that, so more rows appear as Claude gets taller.
        The top `keep` lines, which don't change with the height, stay as they were."""
        r = RECT()
        if not self.covered or self.leaving:
            return False
        if not self.take():
            return True  # try again in a moment
        try:
            if user.GetWindowRect(self.own, ctypes.byref(r)) and r.bottom - r.top == self.tall and self.picture.high == self.tall:
                picture = Picture(self.own, r.right - r.left, self.tall, self.width, self.tall, ask=True)
                if picture.good:
                    gdi.StretchBlt(picture.dc, 0, 0, picture.wide, keep, self.picture.dc, 0, 0, picture.wide, keep, 0x00CC0020)
                    self.picture.drop()
                    self.picture = picture
                    picture.show(self.curtain, *self.last)
                else:
                    picture.drop()
                    return True
        finally:
            self.done()
        return False

    def uncover(self):
        if self.covered and self.take():
            try:
                if not self.leaving:
                    user.SetWindowPos(self.own, self.hwnd, *self.last, 0x10)
                    user.SetLayeredWindowAttributes(self.own, 0, 255, 2)
                self.covered = self.leaving = False
                user.ShowWindow(self.curtain, 0)
                self.picture.drop()
            finally:
                self.done()

    def clip(self):
        """At rest, cut the tucked part off so it can't cover Claude when the list is clicked."""
        if self.clipped == self.last or not self.last or not self.take():
            return
        try:
            high, wide = self.last[3], self.width
            shape = gdi.CreateRectRgn(0, 0, wide, high)
            for top in (0, high - CORNER):
                corner = gdi.CreateRectRgn(wide, top, wide + CORNER, top + CORNER)
                gdi.CombineRgn(shape, shape, corner, 2)
                gdi.DeleteObject(corner)
            user.SetWindowRgn(self.own, shape, True)  # Windows owns the shape from here
            self.clipped = self.last
        finally:
            self.done()

    # dragging both by the list
    def grab(self):
        point, r = wintypes.POINT(), RECT()
        self.held = None
        if self.hwnd and user.GetCursorPos(ctypes.byref(point)) and user.GetWindowRect(self.hwnd, ctypes.byref(r)):
            self.held = point.x, point.y, r.left, r.top, False

    def drag(self):
        point = wintypes.POINT()
        if not self.held or not user.GetCursorPos(ctypes.byref(point)) or user.IsHungAppWindow(self.hwnd):
            return
        x, y, left, top, going = self.held
        if not going and max(abs(point.x - x), abs(point.y - y)) < 4:
            return  # only a click
        self.held = x, y, left, top, True
        user.SetWindowPos(self.hwnd, None, left + point.x - x, top + point.y - y, 0, 0, 0x15)
        self.place()

    def drop(self):
        self.held = None

    def together(self, own):
        """When one of the two comes to the front, bring the other along. Claude is always just in front of the list."""
        front = user.GetForegroundWindow()
        if front == self.front:
            return
        self.front = front
        if front and front != self.hwnd and (front == own or user.GetAncestor(front, 3) == own):
            user.SetWindowPos(self.hwnd, own, 0, 0, 0, 0, ORDER_ONLY & ~0x4000)
        elif front != self.hwnd:
            return
        user.SetWindowPos(own, self.hwnd, 0, 0, 0, 0, 0x13)

    def pause(self):
        """Milliseconds until the next look at whether Claude is minimised, closed or in front. Moving doesn't wait for this."""
        return 100

    def bring_up(self):
        if self.hwnd:
            if user.IsIconic(self.hwnd):
                user.ShowWindow(self.hwnd, 9)
            user.SetForegroundWindow(self.hwnd)

    def let_go(self):
        """Give Claude its full size back if it had it."""
        self.uncover()
        self.stop()
        self.own = self.held = None
        if self.was_full and self.hwnd and user.IsWindowVisible(self.hwnd) and not user.IsIconic(self.hwnd):
            user.ShowWindow(self.hwnd, 3)
        self.was_full, self.squeezed, self.front = False, None, None
