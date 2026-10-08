import importlib.util
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch


SCRIPT = Path(__file__).parents[1] / "scripts" / "vr_lift_control_node.py"
SPEC = importlib.util.spec_from_file_location("vr_lift_control_node", SCRIPT)
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)
TELEOP_SCRIPT = Path(__file__).parents[1] / "scripts" / "vr_teleop_node.py"
TELEOP_SPEC = importlib.util.spec_from_file_location("vr_teleop_node", TELEOP_SCRIPT)
TELEOP_MODULE = importlib.util.module_from_spec(TELEOP_SPEC)
TELEOP_SPEC.loader.exec_module(TELEOP_MODULE)


class FakeClock:
    def __init__(self):
        self.seconds = 0.0

    def now(self):
        return FakeStamp(int(self.seconds * 1e9))


class FakeStamp:
    def __init__(self, nanoseconds):
        self.nanoseconds = nanoseconds

    def __sub__(self, other):
        return SimpleNamespace(nanoseconds=self.nanoseconds - other.nanoseconds)


def make_lift_node_stub():
    node = object.__new__(MODULE.VRLiftControlNode)
    clock = FakeClock()
    node.get_clock = lambda: clock
    node.get_logger = lambda: Mock()
    node.vr_timeout = 0.5
    node.lift_speed = 0.05
    node.profile_speed = 0.05
    node.button_x_pressed = False
    node.button_y_pressed = False
    node.estop_active = False
    node.active_direction = 0
    node.last_vr_data_time = clock.now()
    node.last_timeout_warning = clock.now()
    node.jog_pub = Mock()
    return node, clock


class FakeNode:
    active_direction = 0

    def __init__(self):
        self.destroyed = False
        self.logger = Mock()

    def destroy_node(self):
        self.destroyed = True

    def get_logger(self):
        return self.logger


def test_main_tolerates_rclpy_context_shutdown_by_signal_handler():
    node = FakeNode()
    with (
        patch.object(MODULE, "VRLiftControlNode", return_value=node),
        patch.object(MODULE.rclpy, "spin", side_effect=lambda _node: MODULE.rclpy.shutdown()),
    ):
        MODULE.main()

    assert node.destroyed
    assert not MODULE.rclpy.ok()


def test_lift_shutdown_does_not_log_through_closed_ros_context():
    node = FakeNode()
    with (
        patch.object(MODULE.rclpy, "init"),
        patch.object(MODULE, "VRLiftControlNode", return_value=node),
        patch.object(MODULE.rclpy, "spin", side_effect=KeyboardInterrupt),
        patch.object(MODULE.rclpy, "try_shutdown"),
    ):
        MODULE.main()

    node.logger.info.assert_not_called()


def test_chassis_shutdown_does_not_log_through_closed_ros_context():
    node = FakeNode()
    with (
        patch.object(TELEOP_MODULE.rclpy, "init"),
        patch.object(TELEOP_MODULE, "VRTeleopNode", return_value=node),
        patch.object(TELEOP_MODULE.rclpy, "spin", side_effect=KeyboardInterrupt),
        patch.object(TELEOP_MODULE.rclpy, "ok", return_value=False),
        patch.object(TELEOP_MODULE.rclpy, "shutdown"),
    ):
        TELEOP_MODULE.main()

    node.logger.info.assert_not_called()


def test_held_lift_button_stays_active_while_controller_pose_stream_is_fresh():
    node, clock = make_lift_node_stub()

    node.button_y_callback(SimpleNamespace(data=True))
    assert node.active_direction == 1
    assert node.jog_pub.publish.call_args_list[-1].args[0].data == 0.05

    clock.seconds = 0.4
    node._left_controller_pose_callback(SimpleNamespace())
    clock.seconds = 0.8
    node.check_vr_timeout()

    assert node.button_y_pressed is True
    assert node.active_direction == 1
    assert len(node.jog_pub.publish.call_args_list) == 1

    node.button_y_callback(SimpleNamespace(data=False))
    assert node.active_direction == 0
    assert node.jog_pub.publish.call_args_list[-1].args[0].data == 0.0


def test_lift_stops_if_controller_pose_heartbeat_is_lost_while_button_is_held():
    node, clock = make_lift_node_stub()
    node.button_y_callback(SimpleNamespace(data=True))

    clock.seconds = 0.6
    node.check_vr_timeout()

    assert node.button_y_pressed is False
    assert node.active_direction == 0
    assert node.jog_pub.publish.call_args_list[-1].args[0].data == 0.0
