"""Prompt history and editing for the persistent chat composer."""

import curses


class ChatComposer:
    def _focus_composer(self) -> None:
        self.pane = 1
        self.composing = True
        self.composer_cursor = len(self.composer_text)
        self.auto_follow = True

    def _history_move(self, delta: int) -> None:
        if not self.prompt_history:
            return
        self.hist_idx = max(0, min(len(self.prompt_history), self.hist_idx + delta))
        self.composer_text = ("" if self.hist_idx >= len(self.prompt_history)
                              else self.prompt_history[self.hist_idx])
        self.composer_cursor = len(self.composer_text)

    def _submit_composer(self) -> None:
        text = self.composer_text.strip()
        if not text:
            self.composing = False
            return
        self.prompt_history.append(self.composer_text)
        self.hist_idx = len(self.prompt_history)
        self.composer_text = ""
        self.composer_cursor = 0
        self.composing = False
        self._handle_submitted_text(text)

    def _compose_and_send(self) -> None:
        """Focus the persistent composer (i/a); Enter sends when text is buffered."""
        self._focus_composer()

    def _edit_composer(self, ch) -> None:
        if ch in ("\n", "\r", curses.KEY_ENTER):
            self._submit_composer()
            return
        if ch == "\x1b":
            self.composing = False
            self.status_msg = "Composer closed."
            return
        if ch in ("\b", "\x7f", curses.KEY_BACKSPACE):
            if self.composer_cursor > 0:
                self.composer_text = (self.composer_text[:self.composer_cursor - 1]
                                      + self.composer_text[self.composer_cursor:])
                self.composer_cursor -= 1
        elif ch == curses.KEY_DC:
            self.composer_text = (self.composer_text[:self.composer_cursor]
                                  + self.composer_text[self.composer_cursor + 1:])
        elif ch == curses.KEY_LEFT:
            self.composer_cursor = max(0, self.composer_cursor - 1)
        elif ch == curses.KEY_RIGHT:
            self.composer_cursor = min(len(self.composer_text), self.composer_cursor + 1)
        elif ch in (curses.KEY_HOME, "\x01"):
            self.composer_cursor = 0
        elif ch in (curses.KEY_END, "\x05"):
            self.composer_cursor = len(self.composer_text)
        elif ch == "\x15":  # Ctrl-U
            self.composer_text = ""
            self.composer_cursor = 0
        elif ch == "\x17":  # Ctrl-W
            while self.composer_cursor > 0 and self.composer_text[self.composer_cursor - 1].isspace():
                self.composer_text = (self.composer_text[:self.composer_cursor - 1]
                                      + self.composer_text[self.composer_cursor:])
                self.composer_cursor -= 1
            while self.composer_cursor > 0 and not self.composer_text[self.composer_cursor - 1].isspace():
                self.composer_text = (self.composer_text[:self.composer_cursor - 1]
                                      + self.composer_text[self.composer_cursor:])
                self.composer_cursor -= 1
        elif ch == curses.KEY_UP:
            self._history_move(-1)
        elif ch == curses.KEY_DOWN:
            self._history_move(1)
        elif isinstance(ch, str) and ch.isprintable():
            self.composer_text = (self.composer_text[:self.composer_cursor] + ch
                                  + self.composer_text[self.composer_cursor:])
            self.composer_cursor += 1
