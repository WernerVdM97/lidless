import os
import time
import unittest
from unittest import mock

from lidless.term import ENTER, LEAVE, Decoder, Terminal


class Input(unittest.TestCase):
  def feed(self, *parts):
    d = Decoder()
    return [e for p in parts for e in d.feed(p)] + d.flush()

  def test_keys(self):
    self.assertEqual(self.feed(b"a\r\t\x12\x1b[A\x1b[Z\x1b[6~\x1bOB"),
                     [("key", k) for k in ("a", "enter", "tab", "ctrl-r", "up", "btab", "pgdn", "down")])
    self.assertEqual(self.feed(b"\x1b"), [("key", "esc")])

  def test_ctrl_g_is_decoded(self):
    self.assertEqual(self.feed(b"\x07"), [("key", "ctrl-g")])

  def test_a_sequence_in_pieces(self):
    self.assertEqual(self.feed(b"\x1b", b"[", b"B"), [("key", "down")])

  def test_the_mouse(self):
    self.assertEqual(self.feed(b"\x1b[<0;5;3M\x1b[<0;5;3m\x1b[<35;6;3M\x1b[<65;1;1M\x1b[<2;1;1M"), [("click", 4, 2), ("hover", 5, 2), ("wheel", 1)])

  def test_a_split_report_never_turns_into_keys(self):
    t = Terminal()
    t.fd_in, w = os.pipe()
    t._pipe = os.pipe()
    got = []
    for part in (b"\x1b[<35;1", b"0;5M\x1b[<35;1", b"1;5M"):
      os.write(w, part)
      got += t.wait(0)
      time.sleep(.1)
    self.assertEqual(got, [("hover", 9, 4), ("hover", 10, 4)])


class OldMouse(unittest.TestCase):
  """Reports of a terminal that does not know mode 1006: three bytes after `ESC [ M`, each 32 more than it says."""
  feed = Input.feed

  def report(self, button, x, y):
    return b"\x1b[M" + bytes((32 + button, 32 + x, 32 + y))

  def test_a_press_is_a_click_and_the_wheel_a_wheel(self):
    self.assertEqual(self.feed(self.report(0, 81, 3) + self.report(64, 1, 1) + self.report(65, 1, 1) + b"q"),
                     [("click", 80, 2), ("wheel", -1), ("wheel", 1), ("key", "q")])
    self.assertEqual(self.feed(self.report(4, 5, 3)), [("click", 4, 2)])  # with shift

  def test_bytes_over_127_survive(self):
    for x, y in ((96, 1), (163, 137), (223, 223)):  # the second pair would be one letter in UTF-8
      self.assertEqual(self.feed(self.report(0, x, y)), [("click", x - 1, y - 1)])

  def test_everything_else_is_dropped(self):
    for button in (1, 2, 3, 32, 35, 66, 67, 128):
      self.assertEqual(self.feed(self.report(button, 81, 65) + b"j"), [("key", "j")], button)
    for x, y in ((0, 5), (5, 0), (-32, 5), (5, -32)):  # past column 223 a terminal sends any of these
      self.assertEqual(self.feed(self.report(0, x, y) + b"j"), [("key", "j")], (x, y))

  def test_in_pieces(self):
    for whole in (self.report(0, 81, 65), self.report(0, 163, 137), self.report(35, 81, 65)):
      want = self.feed(whole)
      for i in range(1, len(whole)):
        self.assertEqual(self.feed(whole[:i], whole[i:]), want, (whole, i))
      self.assertEqual(self.feed(*(whole[i:i + 1] for i in range(len(whole)))), want, whole)
      for i in range(3, len(whole)):
        self.assertEqual(self.feed(whole[:i]), [], (whole, i))  # the rest never came

  def test_letters_of_more_than_one_byte_in_pieces(self):
    for whole, want in (("\u00e9".encode(), "\u00e9"), (b"\x1b" + "\u00e9".encode(), "alt-\u00e9"), ("\u6f22".encode(), "\u6f22")):
      for i in range(1, len(whole)):
        self.assertEqual(self.feed(whole[:i], whole[i:]), [("key", want)], (whole, i))


class Modes(unittest.TestCase):
  def test_clicks_are_asked_for_before_motion(self):  # who does not know the second still has the first
    self.assertLess(ENTER.index("\x1b[?1000h"), ENTER.index("\x1b[?1003h"))
    for mode in ("1000", "1003", "1006"):
      self.assertIn("\x1b[?%sl" % mode, LEAVE)


class Aside(unittest.TestCase):
  def ends(self, group):
    """What is done to the terminal when lidless is ended while another program has it."""
    t, done = Terminal(), []
    t.leave, t.write, t._saved = lambda: None, lambda *a: done.append("write"), None
    with mock.patch("os.tcgetpgrp", **group), mock.patch("termios.tcsetattr", lambda *a: done.append("mode")):
      with self.assertRaises(SystemExit):
        t.aside(mock.Mock(side_effect=SystemExit(143)))
    return done

  def test_in_the_background_the_terminal_is_the_shells(self):  # touching it would stop lidless for good
    self.assertEqual(self.ends({"return_value": os.getpgrp() + 1}), [])
    self.assertEqual(self.ends({"return_value": os.getpgrp()}), ["mode", "write"])
    self.assertEqual(self.ends({"side_effect": OSError}), ["mode", "write"])


if __name__ == "__main__":
  unittest.main()
