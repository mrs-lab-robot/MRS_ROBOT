import unittest

from openflex_gui.simulated_vr_input import (
    sample_virtual_vr_inputs,
    spin_until_shutdown,
)


class SimulatedVRInputTest(unittest.TestCase):
    def test_virtual_input_warms_up_then_emits_bounded_repeatable_motion(self):
        startup = sample_virtual_vr_inputs(0.0)
        moving = sample_virtual_vr_inputs(3.0)

        self.assertEqual(startup["left_grip"], 0.0)
        self.assertEqual(startup["right_grip"], 0.0)
        self.assertFalse(startup["button_b"])
        self.assertEqual(moving["left_grip"], 0.8)
        self.assertEqual(moving["right_grip"], 0.8)
        self.assertNotEqual(moving["left_position"], startup["left_position"])
        self.assertNotEqual(moving["right_position"], startup["right_position"])
        self.assertLessEqual(abs(moving["left_joystick_y"]), 0.25)
        self.assertLessEqual(abs(moving["right_joystick_x"]), 0.25)
        self.assertGreaterEqual(moving["left_trigger"], 0.0)
        self.assertLessEqual(moving["left_trigger"], 1.0)
        self.assertGreaterEqual(moving["right_trigger"], 0.0)
        self.assertLessEqual(moving["right_trigger"], 1.0)

    def test_virtual_input_pulses_the_head_enable_and_small_lift_jogs(self):
        head_enable = sample_virtual_vr_inputs(1.05)
        lift_up = sample_virtual_vr_inputs(2.3)
        lift_down = sample_virtual_vr_inputs(5.3)

        self.assertTrue(head_enable["button_b"])
        self.assertTrue(lift_up["button_y"])
        self.assertFalse(lift_up["button_x"])
        self.assertTrue(lift_down["button_x"])
        self.assertFalse(lift_down["button_y"])

    def test_ros_shutdown_signal_is_a_clean_exit(self):
        class RosShutdown(Exception):
            pass

        def stopped_spin():
            raise RosShutdown()

        self.assertIsNone(spin_until_shutdown(stopped_spin, (RosShutdown,)))

    def test_unexpected_ros_node_error_is_not_hidden_as_a_clean_exit(self):
        def failed_spin():
            raise RuntimeError("unexpected DDS failure")

        with self.assertRaisesRegex(RuntimeError, "unexpected DDS failure"):
            spin_until_shutdown(failed_spin, (KeyboardInterrupt,))


if __name__ == "__main__":
    unittest.main()
