"""Is a music player or browser making sound right now? Asks Windows' own volume mixer, with no recording."""
import ctypes
import os
from ctypes import wintypes

PLAYERS = {
    "headplayer", "wacup",
    "spotify", "applemusic", "itunes", "microsoft.media.player", "music.ui", "wmplayer", "vlc", "foobar2000",
    "musicbee", "winamp", "aimp", "tidal", "deezer", "amazon music", "youtube music", "qobuz", "plexamp", "cider",
    "youtube music desktop app", "youtube-music", "ytmdesktop", "soundcloud", "pandora", "strawberry", "clementine", "mediamonkey",
}
BROWSERS = {  # YouTube Music, Spotify and so on in a tab; Windows can't say which tab a sound is from
    "chrome", "msedge", "firefox", "brave", "opera", "opera_gx", "vivaldi", "zen", "arc",
}


class GUID(ctypes.Structure):
    _fields_ = [("a", wintypes.DWORD), ("b", wintypes.WORD), ("c", wintypes.WORD), ("d", ctypes.c_ubyte * 8)]

    def __init__(self, text):
        super().__init__()
        ctypes.oledll.ole32.CLSIDFromString("{" + text + "}", ctypes.byref(self))


ENUMERATOR = GUID("BCDE0395-E52F-467C-8E3D-C4579291692E")
I_ENUMERATOR = GUID("A95664D2-9614-4F35-A746-DE8DB63617E6")
I_MANAGER = GUID("77AA99A0-1BD6-484F-8BC7-2C654C9A9B6F")
I_CONTROL = GUID("BFB7FF88-7239-4FC9-8FA2-07C950BE9C6D")
I_METER = GUID("C02216F6-8C67-4B5B-9D00-D008E73E0064")


class Com:
    """A COM object whose methods are called by their place in its table; released when done with."""

    def __init__(self, pointer):
        self.pointer = pointer

    def call(self, slot, *args):
        table = ctypes.cast(self.pointer, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
        kinds = [type(a) if isinstance(a, ctypes._SimpleCData) else ctypes.c_void_p for a in args]
        method = ctypes.WINFUNCTYPE(ctypes.HRESULT, ctypes.c_void_p, *kinds)(table[slot])
        method(self.pointer, *(ctypes.cast(a, ctypes.c_void_p) if k is ctypes.c_void_p and a is not None else a
                               for a, k in zip(args, kinds)))

    def get(self, slot, *args):
        out = ctypes.c_void_p()
        self.call(slot, *args, ctypes.pointer(out))
        return Com(out)

    def number(self, slot, kind):
        out = kind()
        self.call(slot, ctypes.pointer(out))
        return out.value

    def __enter__(self):
        return self

    def __exit__(self, *_):
        table = ctypes.cast(self.pointer, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
        ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)(table[2])(self.pointer)


def program(pid):
    kernel = ctypes.windll.kernel32
    kernel.OpenProcess.restype = wintypes.HANDLE
    handle = kernel.OpenProcess(0x1000, False, pid)
    if not handle:
        return ""
    name, size = ctypes.create_unicode_buffer(1024), wintypes.DWORD(1024)
    kernel.QueryFullProcessImageNameW(wintypes.HANDLE(handle), 0, name, ctypes.byref(size))
    kernel.CloseHandle(wintypes.HANDLE(handle))
    return os.path.splitext(os.path.basename(name.value))[0].lower()


def sounds():
    """(program, loudness from 0 to 1) for everything in the volume mixer, on every output."""
    found = []
    ctypes.windll.ole32.CoInitialize(None)
    raw = ctypes.c_void_p()
    ctypes.oledll.ole32.CoCreateInstance(ctypes.byref(ENUMERATOR), None, 23, ctypes.byref(I_ENUMERATOR), ctypes.byref(raw))
    with Com(raw) as enumerator, enumerator.get(3, ctypes.c_int(0), ctypes.c_ulong(1)) as outputs:
        for i in range(outputs.number(3, ctypes.c_uint)):
            with outputs.get(4, ctypes.c_uint(i)) as output, \
                    output.get(3, ctypes.pointer(I_MANAGER), ctypes.c_ulong(23), None) as manager, \
                    manager.get(5) as sessions:
                for j in range(sessions.number(3, ctypes.c_int)):
                    with sessions.get(4, ctypes.c_int(j)) as session, \
                            session.get(0, ctypes.pointer(I_CONTROL)) as control, \
                            session.get(0, ctypes.pointer(I_METER)) as meter:
                        if control.number(3, ctypes.c_int) == 1:  # playing, not just open
                            found.append((program(control.number(14, wintypes.DWORD)), meter.number(3, ctypes.c_float)))
    return found


class Listener:
    """Keeps hold of the music apps' level meters, so reading them is nearly free."""

    def __init__(self):
        self.meters, self.next_look = [], 0.0
        self.added, self.browsers = set(), True  # apps you added, and whether browser sound counts

    def counts(self, name):
        return name in PLAYERS or name in self.added or self.browsers and name in BROWSERS

    def look(self):
        """Find the music apps that have sound open; an app that closed or stopped is gone at once."""
        self.forget()
        ctypes.windll.ole32.CoInitialize(None)
        raw = ctypes.c_void_p()
        ctypes.oledll.ole32.CoCreateInstance(ctypes.byref(ENUMERATOR), None, 23, ctypes.byref(I_ENUMERATOR), ctypes.byref(raw))
        with Com(raw) as enumerator, enumerator.get(3, ctypes.c_int(0), ctypes.c_ulong(1)) as outputs:
            for i in range(outputs.number(3, ctypes.c_uint)):
                with outputs.get(4, ctypes.c_uint(i)) as output, \
                        output.get(3, ctypes.pointer(I_MANAGER), ctypes.c_ulong(23), None) as manager, \
                        manager.get(5) as sessions:
                    for j in range(sessions.number(3, ctypes.c_int)):
                        with sessions.get(4, ctypes.c_int(j)) as session, session.get(0, ctypes.pointer(I_CONTROL)) as control:
                            if control.number(3, ctypes.c_int) == 1 and self.counts(program(control.number(14, wintypes.DWORD))):
                                self.meters.append(session.get(0, ctypes.pointer(I_METER)))

    def forget(self):
        for meter in self.meters:
            meter.__exit__()
        self.meters = []

    def level(self, now):
        """How loud the music is, 0 to 1; None if no music app has sound open."""
        try:
            if now >= self.next_look:
                self.next_look = now + 0.7
                self.look()
            return max((m.number(3, ctypes.c_float) for m in self.meters), default=None)
        except OSError:  # no sound device, or it changed while we were asking
            self.meters = []
            return None


class Beat:
    """Whether music is on, and a pulse that jumps to 1 on each beat and fades."""

    def __init__(self):
        self.on, self.pulse = False, 0.0
        self.average = self.before = 0.0
        self.beat_at = self.loud_at = self.since = 0.0

    def hear(self, level, now):
        if level is None:  # the app closed or let go of the sound
            self.on, self.pulse, self.since = False, 0.0, 0.0
            return
        if level > 0.0005:
            self.loud_at = now
            self.since = self.since or now
            self.on = self.on or now - self.since >= 0.4  # not for a single blip
        elif now - self.loud_at > 1.5:  # paused; shorter gaps are part of the music
            self.on, self.since = False, 0.0
        self.pulse *= 0.78
        if self.pulse < 0.12:
            self.pulse = 0.0
        gap = now - self.beat_at
        if self.on and level > 0.0005:
            if gap > 0.24 and level > self.average * 1.12 and level > self.before * 1.08:
                self.pulse, self.beat_at = 1.0, now
            elif gap > 1.6:  # smooth music without clear beats: sway gently
                self.pulse, self.beat_at = 0.6, now - 0.8
        self.average += (level - self.average) * 0.06
        self.before = level


if __name__ == "__main__":
    print(sounds())
