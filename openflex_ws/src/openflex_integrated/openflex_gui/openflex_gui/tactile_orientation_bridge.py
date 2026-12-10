"""Read tactile orientation state and send nonblocking GUI control requests."""
import queue
import threading
import time

from PySide6.QtCore import QObject, Signal

from .utils import initialize_rclpy_context


class TactileOrientationBridge(QObject):
    states = Signal(dict)
    result = Signal(str, str, bool, str)
    error = Signal(str)

    def __init__(self):
        super().__init__()
        self._thread = None
        self._stop = threading.Event()
        self._commands = queue.Queue()

    def start(self, topics, domain_id, localhost_only=None):
        if self._thread and self._thread.is_alive():
            return
        self._stop = threading.Event()
        self._commands = queue.Queue()
        self._thread = threading.Thread(target=self._run, args=(dict(topics), domain_id, localhost_only, self._stop), daemon=True)
        self._thread.start()

    def stop(self):
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=4.0)
        self._thread = None

    def request(self, operation, key='', flip_ud=False, flip_lr=False):
        self._commands.put((operation, key, bool(flip_ud), bool(flip_lr)))

    def _run(self, topics, domain_id, localhost_only, stop):
        import rclpy
        from rclpy.context import Context
        from rclpy.node import Node
        from rclpy.executors import SingleThreadedExecutor
        from rclpy.qos import qos_profile_sensor_data
        from openflex_tactile_msgs.msg import TactileFrame
        from openflex_tactile_msgs.srv import TactileControl
        context = Context()
        node = executor = None
        try:
            initialize_rclpy_context(rclpy, context, domain_id, localhost_only=localhost_only)
            node = Node('openflex_gui_tactile_orientation', context=context)
            executor = SingleThreadedExecutor(context=context)
            executor.add_node(node)
            latest = {}
            def receive(msg, key):
                latest[key] = {
                    'flip_ud': bool(msg.flip_ud), 'flip_lr': bool(msg.flip_lr),
                    'confirmed': bool(msg.orientation_confirmed), 'confirming': bool(msg.orientation_confirming),
                    'locked': bool(msg.orientation_locked), 'valid': bool(msg.valid),
                    'status': int(msg.status), 'message': msg.status_message,
                    'received': time.monotonic(), 'stream_id': msg.stream_id,
                }
            subscriptions = [node.create_subscription(TactileFrame, topic, lambda msg, key=key: receive(msg, key), qos_profile_sensor_data)
                             for key, topic in topics.items()]
            client = node.create_client(TactileControl, '/tactile/control')
            next_emit = 0.0
            while not stop.is_set() and context.ok():
                executor.spin_once(timeout_sec=0.05)
                if stop.is_set():
                    break
                if time.monotonic() >= next_emit:
                    now = time.monotonic()
                    self.states.emit({key: dict(value, fresh=now-value['received'] < 1.0) for key, value in latest.items()})
                    next_emit = now + 0.1
                try:
                    operation, key, ud, lr = self._commands.get_nowait()
                except queue.Empty:
                    continue
                if not client.wait_for_service(timeout_sec=0.2):
                    self.result.emit(operation, key, False, '触觉方向服务不可用')
                    continue
                request = TactileControl.Request()
                request.operation = operation
                if key:
                    request.sensor_ids = [key]
                    request.flip_ud = [ud]
                    request.flip_lr = [lr]
                future = client.call_async(request)
                deadline = time.monotonic() + 3.0
                while not future.done() and not stop.is_set() and time.monotonic() < deadline:
                    executor.spin_once(timeout_sec=0.05)
                if stop.is_set():
                    future.cancel()
                    break
                if future.done():
                    try:
                        response = future.result()
                        self.result.emit(operation, key, response.accepted, response.message)
                    except Exception as exc:
                        self.result.emit(operation, key, False, str(exc))
                else:
                    future.cancel()
                    self.result.emit(operation, key, False, '触觉方向请求超时')
        except Exception as exc:
            if not stop.is_set():
                self.error.emit(f'触觉方向接口：{exc}')
        finally:
            if executor:
                executor.shutdown()
            if node:
                node.destroy_node()
            if context.ok():
                context.shutdown()
