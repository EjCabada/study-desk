"""Terminal setup, input decoding, navigation, and drawing primitives."""

from __future__ import annotations

from contextlib import contextmanager
import curses
import os
import sys
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from .theme import attr, init_theme, special

# Set this before curses.initscr() reads the environment.
os.environ.setdefault("ESCDELAY", "25")


def sanitize_curses_term() -> str:
    """Switch macOS system ncurses 6.0 off terminfo entries that advertise `rep`.

    Apple's system ncurses 6.0 (2015) has a `repeat_char` bug that casts
    repeated non-ASCII code points to 8-bit char when `$TERM` (such as
    `xterm-ghostty`) defines `rep`, corrupting box borders and block art.
    `xterm-256color` supports 256 colors, mouse, and UTF-8 without `rep`.
    """
    term = os.environ.get("TERM", "")
    nc_ver = getattr(curses, "ncurses_version", None)
    if (
        sys.platform == "darwin"
        and nc_ver is not None
        and tuple(nc_ver[:2]) < (6, 2)
        and term
        and term not in ("xterm-256color", "dumb", "vt100")
    ):
        os.environ["TERM"] = "xterm-256color"
        return "xterm-256color"
    return term


def set_escdelay(ms: int = 25) -> None:
    """Best-effort immediate-Esc setup (curses may ignore this after initscr)."""
    os.environ.setdefault("ESCDELAY", str(ms))
    try:
        if hasattr(curses, "set_escdelay"):
            curses.set_escdelay(ms)
    except Exception:
        pass


def safe_addnstr(
    stdscr: Any,
    y: int,
    x: int,
    text: str,
    max_len: int,
    attr_value: int = 0,
) -> None:
    """addnstr() clipped to the window, never raising at the bottom-right corner."""
    h, w = stdscr.getmaxyx()
    if y < 0 or y >= h or x < 0 or x >= w or max_len <= 0:
        return
    limit = min(max_len, w - x - (1 if y == h - 1 and x + max_len >= w else 0))
    if limit <= 0:
        return
    try:
        stdscr.addnstr(y, x, text, limit, attr_value)
    except curses.error:
        pass


BUTTON1_PRESSED = getattr(curses, "BUTTON1_PRESSED", 0x2)
BUTTON1_RELEASED = getattr(curses, "BUTTON1_RELEASED", 0x1)
BUTTON1_CLICKED = getattr(curses, "BUTTON1_CLICKED", 0x4)
BUTTON1_DOUBLE_CLICKED = getattr(curses, "BUTTON1_DOUBLE_CLICKED", 0x8)
BUTTON4_PRESSED = getattr(curses, "BUTTON4_PRESSED", 0x10000)
BUTTON5_PRESSED = getattr(curses, "BUTTON5_PRESSED", 0x200000)


def enable_mouse() -> bool:
    """Safely enable ncurses click and scroll wheel events."""
    try:
        mask = getattr(curses, "ALL_MOUSE_EVENTS", 0xFFFFFFFF) | getattr(curses, "REPORT_MOUSE_POSITION", 0)
        curses.mousemask(mask)
        if hasattr(curses, "mouseinterval"):
            curses.mouseinterval(180)
        return True
    except Exception:
        return False


def is_double_click(bstate: int) -> bool:
    return bool(bstate & BUTTON1_DOUBLE_CLICKED)


def is_left_click(bstate: int) -> bool:
    return bool(bstate & (BUTTON1_CLICKED | BUTTON1_PRESSED | BUTTON1_DOUBLE_CLICKED))


def is_wheel_up(bstate: int) -> bool:
    return bool(bstate & BUTTON4_PRESSED)


def is_wheel_down(bstate: int) -> bool:
    return bool(bstate & BUTTON5_PRESSED)


def _unread(stdscr: Any, ch: Any) -> None:
    """Best-effort push-back of one character read while disambiguating Esc."""
    try:
        if hasattr(curses, "unget_wch") and isinstance(ch, str):
            curses.unget_wch(ch)
            return
    except Exception:
        pass
    try:
        if isinstance(ch, str) and hasattr(stdscr, "ungetch"):
            stdscr.ungetch(ch)
    except Exception:
        pass


def read_key(stdscr: Any, restore_timeout: Optional[Callable[[], None]] = None) -> Any:
    """Read one key/mouse event, swallowing focus sequences and never stalling on Esc.

    A terminal escape sequence always starts with `ESC [` or `ESC O`.  Anything
    else after a lone `ESC` is ordinary typing that merely arrived while the app
    was busy (e.g. while a search subprocess ran), so it is pushed back instead
    of being swallowed as a bogus sequence.
    """
    ch = stdscr.get_wch()
    if ch == curses.KEY_MOUSE:
        try:
            _id, mx, my, _z, bstate = curses.getmouse()
            return ("MOUSE", (mx, my, bstate))
        except curses.error:
            return "__ESC_SEQ__"
    if ch == "\x1b":
        stdscr.nodelay(True)
        seq: List[str] = []
        try:
            first = stdscr.get_wch()
        except curses.error:
            first = None
        finally:
            if restore_timeout is not None:
                try:
                    restore_timeout()
                except Exception:
                    stdscr.nodelay(False)
            else:
                stdscr.nodelay(False)
        if first is None:
            return "\x1b"
        if str(first) not in ("[", "O"):
            _unread(stdscr, first)
            return "\x1b"
        seq.append(str(first))
        stdscr.nodelay(True)
        try:
            seq.append(str(stdscr.get_wch()))
        except curses.error:
            pass
        finally:
            if restore_timeout is not None:
                try:
                    restore_timeout()
                except Exception:
                    stdscr.nodelay(False)
            else:
                stdscr.nodelay(False)
        joined = "".join(seq)
        if joined == "[O":
            return "__FOCUS_OUT__"
        if joined == "[I":
            return "__FOCUS_IN__"
        if joined == "[Z":
            return "SHIFT_TAB"
        return "__ESC_SEQ__"
    return ch


def prompt_input(stdscr: Any, label: str, initial: str = "") -> Optional[str]:
    """Single-line input on the status row with horizontal scrolling."""
    h, w = stdscr.getmaxyx()
    buf: List[str] = list(initial)
    cur = len(buf)
    curses.curs_set(1)
    try:
        while True:
            h, w = stdscr.getmaxyx()
            max_w = max(8, w - 1)
            lbl = label[: max(4, max_w // 2)]
            avail = max(4, max_w - len(lbl) - 1)
            text = "".join(buf)
            if len(text) <= avail:
                vis = text
                cur_off = cur
            else:
                start = max(0, min(cur - avail + 2, len(text) - avail + 1))
                vis = ("…" if start > 0 else "") + text[start:start + avail - (1 if start > 0 else 0)]
                cur_off = (1 if start > 0 else 0) + (cur - start)
            line = (lbl + vis)[:max_w]
            safe_addnstr(stdscr, h - 1, 0, line.ljust(max_w), max_w, special("header", bold=True))
            try:
                stdscr.move(h - 1, min(max_w - 1, len(lbl) + max(0, cur_off)))
            except curses.error:
                pass
            stdscr.refresh()
            try:
                ch = read_key(stdscr)
            except curses.error:
                return None
            if ch in ("__FOCUS_IN__", "__FOCUS_OUT__", "__ESC_SEQ__"):
                continue
            if isinstance(ch, tuple) and ch[0] == "MOUSE":
                continue
            if ch in ("\n", "\r", curses.KEY_ENTER):
                return "".join(buf).strip()
            if ch == "\x1b":
                return None
            if ch in ("\b", "\x7f", curses.KEY_BACKSPACE):
                if cur > 0:
                    buf.pop(cur - 1)
                    cur -= 1
            elif ch == curses.KEY_DC:
                if cur < len(buf):
                    buf.pop(cur)
            elif ch == curses.KEY_LEFT:
                cur = max(0, cur - 1)
            elif ch == curses.KEY_RIGHT:
                cur = min(len(buf), cur + 1)
            elif ch in (curses.KEY_HOME, "\x01"):
                cur = 0
            elif ch in (curses.KEY_END, "\x05"):
                cur = len(buf)
            elif ch == "\x15":  # Ctrl-U
                buf.clear()
                cur = 0
            elif ch == "\x17":  # Ctrl-W
                while cur > 0 and buf[cur - 1].isspace():
                    buf.pop(cur - 1)
                    cur -= 1
                while cur > 0 and not buf[cur - 1].isspace():
                    buf.pop(cur - 1)
                    cur -= 1
            elif isinstance(ch, str) and ch.isprintable():
                buf.insert(cur, ch)
                cur += 1
    finally:
        curses.curs_set(0)


class HitRegistry:
    """Tracks interactive UI rects for deterministic ncurses mouse hit-testing."""

    def __init__(self) -> None:
        self._rects: List[Tuple[int, int, int, int, str, Any]] = []

    def clear(self) -> None:
        self._rects.clear()

    def add(self, y: int, x: int, h: int, w: int, action: str, payload: Any = None) -> None:
        if h > 0 and w > 0:
            self._rects.append((y, x, y + h, x + w, action, payload))

    def hit(self, my: int, mx: int) -> Optional[Tuple[str, Any]]:
        for y0, x0, y1, x1, action, payload in reversed(self._rects):
            if y0 <= my < y1 and x0 <= mx < x1:
                return action, payload
        return None


def ellipsize(text: str, width: int) -> str:
    if width <= 0:
        return ""
    if len(text) <= width:
        return text
    if width <= 1:
        return text[:width]
    return text[: width - 1] + "…"


def draw_box(
    stdscr: Any,
    y0: int,
    x0: int,
    box_h: int,
    box_w: int,
    title: str = "",
    surface: str = "overlay",
    border_role: str = "accent",
) -> None:
    """Fill a rounded box on `surface` and draw its border/title."""
    if box_h < 3 or box_w < 4:
        return
    fill = attr("text", surface)
    for ry in range(y0, y0 + box_h):
        safe_addnstr(stdscr, ry, x0, " " * box_w, box_w, fill)
    border = attr(border_role, surface, bold=True)
    if title:
        head = f" {title} "
        top = "╭─" + head + "─" * max(0, box_w - 3 - len(head)) + "╮"
    else:
        top = "╭" + "─" * (box_w - 2) + "╮"
    safe_addnstr(stdscr, y0, x0, ellipsize(top, box_w), box_w, border)
    for ry in range(y0 + 1, y0 + box_h - 1):
        safe_addnstr(stdscr, ry, x0, "│", 1, border)
        safe_addnstr(stdscr, ry, x0 + box_w - 1, "│", 1, border)
    safe_addnstr(stdscr, y0 + box_h - 1, x0, "╰" + "─" * (box_w - 2) + "╯", box_w, border)


def draw_bottom_bars(
    stdscr: Any,
    hint_items: Sequence[Tuple[str, str]],
    status: str,
    active_input: bool = False,
    right_status: str = "",
) -> None:
    """Row h-2: key hints on the chrome bar. Row h-1: high-contrast status strip.

    Keys are accent+bold, labels are body text (not muted), and the status strip
    uses a second, distinct chrome shade with an accent rail so the two bars read
    as deliberate chrome instead of one washed-out band.
    """
    h, w = stdscr.getmaxyx()
    if h < 2:
        return
    row = h - 2
    safe_addnstr(stdscr, row, 0, " " * max(0, w - 1), max(0, w - 1), special("footer"))
    cx = 0
    sep = "  "
    for idx, (key, label) in enumerate(hint_items):
        piece_key = f"{' ' if idx == 0 else sep}{key}"
        piece_lbl = f" {label}"
        if cx + len(piece_key) + len(piece_lbl) + 1 >= w:
            break
        safe_addnstr(stdscr, row, cx, piece_key, len(piece_key), special("footer_key", bold=True))
        cx += len(piece_key)
        safe_addnstr(stdscr, row, cx, piece_lbl, len(piece_lbl), special("footer"))
        cx += len(piece_lbl)

    if active_input:
        curses.curs_set(1)
        return
    curses.curs_set(0)
    srow = h - 1
    safe_addnstr(stdscr, srow, 0, " " * max(0, w - 1), max(0, w - 1), special("status"))
    safe_addnstr(stdscr, srow, 0, "▌", 1, special("status_accent", bold=True))
    avail = max(0, w - 3)
    right = ellipsize(right_status, max(0, avail // 3))
    left_w = max(0, avail - len(right) - (2 if right else 0))
    safe_addnstr(stdscr, srow, 2, ellipsize(status.lstrip(), left_w), left_w, special("status"))
    if right and len(right) + 2 < w:
        safe_addnstr(stdscr, srow, w - len(right) - 1, right, len(right), special("status_accent"))


class VimNav:
    """Gated list/pane navigation shared by both TUIs.

    Two distinct entry points keep text entry safe:

    * ``feed`` maps only modifier/arrow keys (↑/↓, Home/End, Ctrl-D/U/F/B,
      PgUp/PgDn). It is always safe to call — even while Telescope, a prompt,
      or the chat composer is focused — because printable letters return
      ``None`` and are left for the caller to insert into the buffer.
    * ``feed_vim`` additionally maps the classic motions ``h``/``l`` (pane),
      ``j``/``k`` (row) and ``g``/``G`` (top/bottom). Call it ONLY when no text
      input is focused (idle list/pane navigation), so those letters never get
      swallowed while typing.
    """

    HALF = 5
    VIM_MOTIONS: Dict[str, str] = {
        "h": "left", "l": "right",
        "j": "down", "k": "up",
        "g": "top", "G": "bottom",
    }

    def __init__(self, half: int = HALF) -> None:
        self.half = max(1, half)

    def feed(self, ch: Any) -> Optional[str]:
        if ch == curses.KEY_DOWN:
            return "down"
        if ch == curses.KEY_UP:
            return "up"
        if ch == curses.KEY_HOME:
            return "top"
        if ch == curses.KEY_END:
            return "bottom"
        if ch in ("\x04",):  # Ctrl-D
            return "half_down"
        if ch in ("\x15",):  # Ctrl-U
            return "half_up"
        if ch in (curses.KEY_NPAGE, "\x06"):  # PgDn / Ctrl-F
            return "page_down"
        if ch in (curses.KEY_PPAGE, "\x02"):  # PgUp / Ctrl-B
            return "page_up"
        return None

    def feed_vim(self, ch: Any) -> Optional[str]:
        """Idle-context navigation: arrow/modifier keys plus h/l/j/k/g/G."""
        if isinstance(ch, str) and ch in self.VIM_MOTIONS:
            return self.VIM_MOTIONS[ch]
        return self.feed(ch)


def nav_delta(action: str, half: int = 5, page: int = 10) -> int:
    """Map a VimNav action to a signed list delta (0 for absolute moves)."""
    return {
        "up": -1, "down": 1,
        "half_up": -half, "half_down": half,
        "page_up": -page, "page_down": page,
    }.get(action, 0)


def init_curses(
    stdscr: Any,
    theme_name: str,
    *,
    mouse_setup: Callable[[], bool] = enable_mouse,
    theme_setup: Callable[[str], str] = init_theme,
) -> str:
    curses.curs_set(0)
    stdscr.keypad(True)
    stdscr.timeout(-1)
    mouse_setup()
    return theme_setup(theme_name)


def hovered_pane(
    bounds: Dict[int, Tuple[int, int, int, int]], my: int, mx: int, focused: int,
) -> int:
    for pane, (y, x, height, width) in bounds.items():
        if y <= my < y + height and x <= mx < x + width:
            return pane
    return focused


def set_focus_reporting(enabled: bool) -> None:
    try:
        sys.stdout.write("\x1b[?1004h" if enabled else "\x1b[?1004l")
        sys.stdout.flush()
    except OSError:
        pass


@contextmanager
def suspend_curses(stdscr: Any):
    """Release the terminal for an inline program and restore it on return."""
    set_focus_reporting(False)
    try:
        curses.endwin()
        yield
    finally:
        try:
            stdscr.refresh()
            curses.doupdate()
        finally:
            set_focus_reporting(True)
