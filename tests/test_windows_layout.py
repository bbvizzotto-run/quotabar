import unittest

from windows_layout import clamp, default_position, monitor_at, select_monitor


class TestWindowsLayout(unittest.TestCase):
    def setUp(self):
        self.screens = [
            {"device": "DISPLAY1", "primary": True,
             "display": (0, 0, 1920, 1080), "work": (0, 0, 1920, 1040)},
            {"device": "DISPLAY2", "primary": False,
             "display": (-1920, 450, 0, 1530), "work": (-1920, 450, 0, 1470)},
        ]

    def test_secondary_default_stays_above_taskbar(self):
        screen = select_monitor(self.screens, "secondary")
        self.assertEqual(default_position(350, 72, screen["work"]), (-366, 1386))

    def test_saved_position_clamps_to_work_area(self):
        self.assertEqual(clamp(-2000, 1500, 350, 72, self.screens[1]["work"]),
                         (-1920, 1398))

    def test_monitor_selection_and_drag_target(self):
        self.assertEqual(select_monitor(self.screens, "2")["device"], "DISPLAY2")
        self.assertEqual(monitor_at(self.screens, -500, 900)["device"], "DISPLAY2")
        self.assertEqual(monitor_at(self.screens, 500, 900)["device"], "DISPLAY1")


if __name__ == "__main__":
    unittest.main()
