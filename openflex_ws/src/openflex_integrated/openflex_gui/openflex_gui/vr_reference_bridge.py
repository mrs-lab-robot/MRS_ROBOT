"""Nonblocking ROS service bridge for VR reference capture."""

import queue
import threading
import time

from PySide6.QtCore import QObject, Signal

from .utils import initialize_rclpy_context


class VRReferenceBridge(QObject):
    result = Signal(bool, str)
    error = Signal(str)

    def __init__(self):
        super().__init__()
        self._thread = None
        self._stop = threading.Event()
        self._commands = queue.Queue()

    def request_capture(self, domain_id):
        if not self._thread or not self._thread.is_alive():
            self._stop = threading.Event()
            self._commands = queue.Queue()
            self._thread = threading.Thread(
                target=self._run,
                args=(domain_id, self._stop),
                daemon=True,
            )
            self._thread.start()
        self._commands.put('capture')

    def stop(self):
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=4.0)
        self._thread = None

    def _run(self, domain_id, stop):
        import rclpy
        from rclpy.context import Context
        from rclpy.executors import SingleThreadedExecutor
        from rclpy.node import Node
        from std_srvs.srv import Trigger

        context = Context()
        node = executor = None
        try:
            initialize_rclpy_context(rclpy, context, domain_id)
            node = Node('openflex_gui_vr_reference', context=context)
            executor = SingleThreadedExecutor(context=context)
            executor.add_node(node)
            client = node.create_client(
                Trigger,
                '/openarmx_teleop_vr_node/capture_reference',
            )
            while not stop.is_set() and context.ok():
                executor.spin_once(timeout_sec=0.05)
                try:
                    command = self._commands.get_nowait()
                except queue.Empty:
                    continue
                if command != 'capture':
                    continue
                if not client.wait_for_service(timeout_sec=2.0):
                    self.result.emit(False, 'VR遥操作节点未提供参考标定服务')
                    continue
                future = client.call_async(Trigger.Request())
                deadline = time.monotonic() + 4.0
                while (
                    not future.done()
                    and not stop.is_set()
                    and time.monotonic() < deadline
                ):
                    executor.spin_once(timeout_sec=0.05)
                if stop.is_set():
                    future.cancel()
                    break
                if future.done():
                    try:
                        response = future.result()
                        self.result.emit(bool(response.success), response.message)
                    except Exception as exc:  # noqa: BLE001
                        self.result.emit(False, str(exc))
                else:
                    future.cancel()
                    self.result.emit(False, 'VR参考标定服务请求超时')
        except Exception as exc:  # noqa: BLE001
            if not stop.is_set():
                self.error.emit(f'VR参考标定接口：{exc}')
        finally:
            if executor:
                executor.shutdown()
            if node:
                node.destroy_node()
            if context.ok():
                context.shutdown()
