"""Тести розблокування телефону з ПК: зберігання PIN, розбір стану, сценарії. Без телефону.

Запуск з кореня репо:  python -m unittest discover -s tests/python -v
"""
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))

from scrcpy_wifi import ui_backend, unlock  # noqa: E402


class _TempPins(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        d = Path(self._tmp.name)
        self._patches = [mock.patch.object(unlock, "STATE_DIR", d),
                         mock.patch.object(unlock, "PIN_FILE", d / "unlock.json")]
        for p in self._patches:
            p.start()
        self.file = d / "unlock.json"

    def tearDown(self):
        for p in self._patches:
            p.stop()
        self._tmp.cleanup()


class PinStoreTest(_TempPins):
    def test_roundtrip_and_not_plaintext(self):
        unlock.save_pin("10.0.0.5", "48291")
        self.assertEqual(unlock.load_pin("10.0.0.5"), "48291")
        self.assertTrue(unlock.has_pin("10.0.0.5"))
        self.assertNotIn("48291", self.file.read_text(encoding="utf-8"))

    def test_forget(self):
        unlock.save_pin("10.0.0.5", "1111")
        unlock.forget_pin("10.0.0.5")
        self.assertEqual(unlock.load_pin("10.0.0.5"), "")
        self.assertFalse(unlock.has_pin("10.0.0.5"))

    def test_corrupt_entry_gives_empty(self):
        self.file.write_text('{"10.0.0.5": {"v": "!!", "dpapi": true}}', encoding="utf-8")
        self.assertEqual(unlock.load_pin("10.0.0.5"), "")


class ParseTest(unittest.TestCase):
    def test_locked_states(self):
        self.assertTrue(unlock.parse_locked("  mShowingLockscreen=true mShowingDream=false"))
        self.assertTrue(unlock.parse_locked("", "mScreenOn=true\n  mScreenLocked=true"))
        self.assertFalse(unlock.parse_locked("isKeyguardShowing=false"))
        self.assertIsNone(unlock.parse_locked("nothing here"))

    def test_screen_size_prefers_override(self):
        self.assertEqual(unlock.parse_screen_size("Physical size: 1080x2400"), (1080, 2400))
        self.assertEqual(unlock.parse_screen_size(
            "Physical size: 1440x3200\nOverride size: 1080x2400"), (1080, 2400))
        self.assertEqual(unlock.parse_screen_size(""), (1080, 2340))

    def test_escape(self):
        self.assertEqual(unlock.escape_for_input("1234"), "'1234'")
        self.assertEqual(unlock.escape_for_input("a b"), "'a%sb'")
        self.assertEqual(unlock.escape_for_input("it's"), "'it'\\''s'")
        # '%' Android не екранує: '\\%' набрало б зворотну скісну
        self.assertEqual(unlock.escape_for_input("100%"), "'100%'")

    def test_input_text_chunks_keep_literal_percent_s(self):
        self.assertEqual(unlock.input_text_chunks("1234"), ["'1234'"])
        self.assertEqual(unlock.input_text_chunks("a%sb"), ["'a%'", "'sb'"])
        self.assertEqual(unlock.input_text_chunks("%s%s"), ["'%'", "'s%'", "'s'"])
        for pin in ("a%sb", "%s", "%s%s", "x% y", "100%", "ab%"):
            # жодна частина не містить '%s', крім закодованих пробілів
            typed = "".join(c[1:-1].replace("%s", " ") for c in unlock.input_text_chunks(pin))
            self.assertEqual(typed, pin, pin)


class PatternTest(_TempPins):
    def test_valid(self):
        self.assertTrue(unlock.valid_pattern("14789"))
        for bad in ("123", "1123", "1230", "12a4", "1234567891"):
            self.assertFalse(unlock.valid_pattern(bad), bad)

    def test_bounds_from_uiautomator(self):
        xml = ('<node index="0" resource-id="com.android.systemui:id/lockPatternView" '
               'class="android.view.View" bounds="[90,1200][990,2100]" />')
        self.assertEqual(unlock.parse_pattern_bounds(xml), (90, 1200, 990, 2100))
        self.assertIsNone(unlock.parse_pattern_bounds('<node resource-id="x" bounds="[0,0][9,9]" />'))

    def test_points_and_script(self):
        pts = unlock.pattern_points("159", (0, 0, 600, 600))
        self.assertEqual(pts, [(100, 100), (300, 300), (500, 500)])
        # не квадратний view: сітка по центру
        self.assertEqual(unlock.pattern_points("1", (0, 0, 600, 800))[0], (100, 200))
        script = unlock.pattern_script([(0, 0), (30, 0)], steps=3)
        self.assertEqual(script.split(";"), [
            "input motionevent DOWN 0 0", "input motionevent MOVE 10 0",
            "input motionevent MOVE 20 0", "input motionevent MOVE 30 0",
            "input motionevent UP 30 0"])

    def test_kind_is_stored(self):
        unlock.save_pin("10.0.0.5", "14789", "pattern")
        self.assertEqual(unlock.load_secret("10.0.0.5"), ("14789", "pattern"))


def _ev(lines):
    out = []
    for kind, *rest in lines:
        if kind == "down":
            out.append("/dev/input/event3: EV_KEY       BTN_TOUCH            DOWN")
        elif kind == "up":
            out.append("/dev/input/event3: EV_KEY       BTN_TOUCH            UP")
        else:
            x, y = rest
            out.append(f"/dev/input/event3: EV_ABS       ABS_MT_POSITION_X    {x:08x}")
            out.append(f"/dev/input/event3: EV_ABS       ABS_MT_POSITION_Y    {y:08x}")
    return out


class CalibrationTest(_TempPins):
    LP = """add device 6: /dev/input/event3
  name:     "sec_touchscreen"
                ABS_MT_POSITION_X     : value 0, min 0, max 1079, fuzz 0, flat 0, resolution 0
                ABS_MT_POSITION_Y     : value 0, min 0, max 2339, fuzz 0, flat 0, resolution 0
add device 8: /dev/input/event0
  name:     "mtk-pmic-keys"
"""

    def test_ranges(self):
        self.assertEqual(unlock.parse_touch_ranges(self.LP), {"/dev/input/event3": (1079, 2339)})

    def test_taps_skip_swipe(self):
        # як на Galaxy A34: свайп вгору, потім дотики до точок 1 і 9
        lines = _ev([("down",), ("p", 690, 1535), ("p", 680, 1200), ("p", 618, 806), ("up",),
                     ("down",), ("p", 265, 1113), ("p", 268, 1110), ("up",),
                     ("down",), ("p", 831, 1676), ("p", 822, 1672), ("up",)])
        taps = unlock.taps_from_getevent(lines, {"/dev/input/event3": (1079, 2339)}, 1080, 2340)
        self.assertEqual(len(taps), 2)
        self.assertLess(abs(taps[0][0] - 266), 3)
        self.assertLess(abs(taps[1][1] - 1673), 4)

    def test_grid_matches_taps(self):
        bounds = unlock.grid_from_corner_taps((260, 1150), (820, 1660))
        pts = unlock.pattern_points("19", bounds)
        for (x, y), (ex, ey) in zip(pts, [(260, 1150), (820, 1660)]):
            self.assertLess(abs(x - ex), 20)
            self.assertLess(abs(y - ey), 20)
        self.assertIsNone(unlock.grid_from_corner_taps((500, 1000), (510, 1010)))

    def test_default_grid_near_samsung(self):
        pts = unlock.pattern_points("19", unlock.default_pattern_bounds(1080, 2340))
        self.assertLess(abs(pts[0][1] - 1150), 40)
        self.assertLess(abs(pts[1][1] - 1660), 40)

    def test_saved_grid_wins(self):
        unlock.save_grid("10.0.0.5", (1, 2, 3, 4))
        self.assertEqual(unlock.find_pattern_bounds("s", 1080, 2340, "10.0.0.5"), (1, 2, 3, 4))
        unlock.save_pin("10.0.0.5", "1234")
        self.assertTrue(unlock.has_pin("10.0.0.5"))
        unlock.forget_grid("10.0.0.5")
        self.assertIsNone(unlock.load_grid("10.0.0.5"))


class UnlockFlowTest(unittest.TestCase):
    def test_swipe_kind_types_nothing(self):
        calls = []
        states = iter([True, False])
        with mock.patch.object(unlock, "_sh", side_effect=lambda s, a, timeout=8: (
                calls.append(a) or (True, "Physical size: 1000x2000"))), \
                mock.patch.object(unlock, "is_locked", side_effect=lambda s: next(states)), \
                mock.patch.object(unlock.time, "sleep"):
            self.assertEqual(unlock.unlock("s", "", "swipe"), "unlocked")
        self.assertFalse(any(a[:2] == ["input", "text"] or "KEYCODE_ENTER" in a for a in calls))

    def test_grid_test_taps_center_dot(self):
        calls = []
        with mock.patch.object(unlock, "_sh", side_effect=lambda s, a, timeout=8: (
                calls.append(a) or (True, "Physical size: 1080x2340"))), \
                mock.patch.object(unlock, "is_locked", return_value=True), \
                mock.patch.object(unlock, "load_grid", return_value=None), \
                mock.patch.object(unlock.time, "sleep"):
            state, source = unlock.test_grid("s", "10.0.0.5")
        self.assertEqual((state, source), ("tapped", "default"))
        self.assertTrue(any(len(a) == 1 and a[0].startswith("input motionevent DOWN 540 ")
                            for a in calls))

    def _run(self, locked_states):
        calls = []
        states = iter(locked_states)
        with mock.patch.object(unlock, "_sh", side_effect=lambda s, a, timeout=8: (
                calls.append(a) or (True, "Physical size: 1000x2000"))), \
                mock.patch.object(unlock, "is_locked", side_effect=lambda s: next(states)), \
                mock.patch.object(unlock.time, "sleep"):
            return unlock.unlock("10.0.0.5:5555", "4829"), calls

    def test_already_unlocked_sends_no_pin(self):
        state, calls = self._run([False])
        self.assertEqual(state, "already")
        self.assertFalse(any("text" in a for a in calls))

    def test_unlocks(self):
        state, calls = self._run([True, False])
        self.assertEqual(state, "unlocked")
        self.assertIn(["input", "swipe", "500", "1700", "500", "600", "250"], calls)
        self.assertIn(["input", "text", "'4829'"], calls)

    def test_wrong_pin(self):
        self.assertEqual(self._run([True, True])[0], "still_locked")

    def test_pattern_draws_motion(self):
        calls = []
        states = iter([True, False])
        with mock.patch.object(unlock, "_sh", side_effect=lambda s, a, timeout=8: (
                calls.append(a) or (True, "Physical size: 1000x2000"))), \
                mock.patch.object(unlock, "is_locked", side_effect=lambda s: next(states)), \
                mock.patch.object(unlock.time, "sleep"):
            self.assertEqual(unlock.unlock("s", "1235", "pattern"), "unlocked")
        motion = [a[0] for a in calls if len(a) == 1 and "motionevent" in a[0]]
        self.assertEqual(len(motion), 1)
        self.assertTrue(motion[0].startswith("input motionevent DOWN"))
        self.assertFalse(any("text" in a for a in calls))


class SessionUnlockTest(_TempPins):
    def _session(self):
        self.events = []
        return ui_backend.UiSession(lambda e, d: self.events.append((e, d)))

    def _result(self):
        return [d for e, d in self.events if e == "unlock-result"][-1]

    def test_asks_for_pin_when_none_saved(self):
        self._session().unlock("10.0.0.5")
        self.assertEqual(self._result()["state"], "need_pin")

    def test_good_pin_is_saved(self):
        s = self._session()
        with mock.patch.object(s, "_serial_for", return_value="10.0.0.5:5555"), \
                mock.patch.object(unlock, "unlock", return_value="unlocked"):
            s.unlock("10.0.0.5", "4829")
        self.assertEqual(self._result()["state"], "unlocked")
        self.assertEqual(unlock.load_pin("10.0.0.5"), "4829")

    def test_unverified_pin_is_not_saved(self):
        for state in ("already", "unknown"):
            s = self._session()
            with mock.patch.object(s, "_serial_for", return_value="s"), \
                    mock.patch.object(unlock, "phone_serial", return_value="AAA"), \
                    mock.patch.object(unlock, "unlock", return_value=state):
                s.unlock("10.0.0.5", "4829")
            self.assertTrue(self._result()["not_saved"])
            self.assertFalse(unlock.has_pin("10.0.0.5"))

    def _saved_unlock(self, ip, phone):
        s = self._session()
        with mock.patch.object(s, "_serial_for", return_value="s"), \
                mock.patch.object(unlock, "phone_serial", return_value=phone), \
                mock.patch.object(unlock, "unlock", return_value="unlocked") as u:
            s.unlock(ip)
        return u

    def test_other_phone_at_same_ip_does_not_get_the_pin(self):
        unlock.save_pin("10.0.0.5", "4829", "pin", "AAA")
        self._saved_unlock("10.0.0.5", "BBB").assert_not_called()
        self.assertEqual(self._result()["state"], "need_pin")
        # номер не прочитався — теж не вгадуємо
        unlock.save_pin("10.0.0.6", "1111", "pin", "CCC")
        self._saved_unlock("10.0.0.6", "").assert_not_called()
        self.assertEqual(self._result()["state"], "error")
        # перший телефон отримав нову адресу — його PIN знайшовся
        u = self._saved_unlock("10.0.0.9", "AAA")
        u.assert_called_once_with("s", "4829", "pin", "10.0.0.9")

    def test_old_record_is_bound_on_first_unlock(self):
        unlock.save_pin("10.0.0.5", "4829")
        self._saved_unlock("10.0.0.5", "AAA").assert_called_once()
        self.assertEqual(unlock.bound_phone("10.0.0.5"), "AAA")

    def test_wrong_pin_is_forgotten(self):
        unlock.save_pin("10.0.0.5", "0000")
        s = self._session()
        with mock.patch.object(s, "_serial_for", return_value="10.0.0.5:5555"), \
                mock.patch.object(unlock, "unlock", return_value="still_locked"):
            s.unlock("10.0.0.5")
        self.assertEqual(self._result()["state"], "need_pin")
        self.assertFalse(unlock.has_pin("10.0.0.5"))

    def test_saved_pattern_is_used(self):
        unlock.save_pin("10.0.0.5", "14789", "pattern")
        s = self._session()
        with mock.patch.object(s, "_serial_for", return_value="s"), \
                mock.patch.object(unlock, "unlock", return_value="unlocked") as u:
            s.unlock("10.0.0.5")
        u.assert_called_once_with("s", "14789", "pattern", "10.0.0.5")

    def test_bad_pattern_rejected(self):
        self._session().unlock("10.0.0.5", "12", "pattern")
        self.assertEqual(self._result()["state"], "need_pin")

    def test_swipe_needs_no_secret_and_is_saved(self):
        s = self._session()
        with mock.patch.object(s, "_serial_for", return_value="s"), \
                mock.patch.object(unlock, "unlock", return_value="unlocked") as u:
            s.unlock("10.0.0.5", "", "swipe")
        u.assert_called_once_with("s", "", "swipe", "10.0.0.5")
        self.assertEqual(unlock.stored_kind("10.0.0.5"), "swipe")
        # повторний клік без даних — знову свайп, без запиту PIN
        with mock.patch.object(s, "_serial_for", return_value="s"), \
                mock.patch.object(unlock, "unlock", return_value="unlocked") as u:
            s.unlock("10.0.0.5")
        u.assert_called_once_with("s", "", "swipe", "10.0.0.5")

    def test_pin_must_be_digits_password_any(self):
        s = self._session()
        s.unlock("10.0.0.5", "abc12", "pin")
        self.assertEqual(self._result()["state"], "need_pin")
        with mock.patch.object(s, "_serial_for", return_value="s"), \
                mock.patch.object(unlock, "unlock", return_value="unlocked") as u:
            s.unlock("10.0.0.5", "abc 12!", "password")
        u.assert_called_once_with("s", "abc 12!", "password", "10.0.0.5")
        self.assertEqual(unlock.load_secret("10.0.0.5"), ("abc 12!", "password"))

    def test_wrong_flag_on_still_locked(self):
        s = self._session()
        with mock.patch.object(s, "_serial_for", return_value="s"), \
                mock.patch.object(unlock, "unlock", return_value="still_locked"):
            s.unlock("10.0.0.5", "", "swipe")
        r = self._result()
        self.assertEqual((r["state"], r["kind"], r["wrong"]), ("need_pin", "swipe", True))

    def test_history_reports_kind_and_grid(self):
        unlock.save_pin("10.0.0.5", "14789", "pattern")
        unlock.save_grid("10.0.0.5", (1, 2, 300, 400))
        with mock.patch.object(ui_backend, "list_recent",
                               return_value=[{"ip": "10.0.0.5", "port": 5555}]):
            self._session().send_history()
        h = [d for e, d in self.events if e == "history"][-1][0]
        self.assertEqual((h["has_pin"], h["lock_kind"], h["has_grid"]), (True, "pattern", True))

    def test_unreachable(self):
        s = self._session()
        with mock.patch.object(s, "_serial_for", return_value=""):
            s.unlock("10.0.0.5", "4829")
        self.assertEqual(self._result()["state"], "error")
        self.assertFalse(unlock.has_pin("10.0.0.5"))


if __name__ == "__main__":
    unittest.main()
