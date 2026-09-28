"""Isaac Sim ROS 2 command construction and process lifecycle."""

from dataclasses import dataclass
import ipaddress
import json
import os
from pathlib import PurePosixPath
import re
import shlex
import signal

from PySide6.QtCore import QObject, QProcess, QProcessEnvironment, QTimer, Signal


SIMULATION_TARGETS = {
    "local": {"name": "本机", "local": True, "host": "", "user": ""},
    "workstation-4090": {
        "name": "4090 工作站", "local": False,
        "host": "100.100.2.20", "user": "1024201092WYH",
    },
    "workstation-6000ada": {
        "name": "6000 Ada 工作站", "local": False,
        "host": "100.100.2.30", "user": "1024201092WYH",
        "underlay_setup": "/home/1024201092WYH/Robot/openflex_ws/install/setup.bash",
        "repo_root": "/home/1024201092WYH/Robot/isaacsim_robot",
        "vla_workspace": "/home/1024201092WYH/openflex_all/openflex_ws",
        "lerobot_python": "/home/1024201092WYH/.conda/envs/lerobot/bin/python",
        "dataset_root": "/home/1024201092WYH/openflex_all/datasets/lerobot",
    },
}
VALID_SENSOR_PROFILES = frozenset({"none"})
FORCE_STOP_TIMEOUT_MS = 8000
_VULKAN_NVIDIA_PROBE = r'''import ctypes
import sys

u32 = ctypes.c_uint32
ptr = ctypes.c_void_p
application_info = type("VkApplicationInfo", (ctypes.Structure,), {
    "_fields_": [("sType", u32), ("pNext", ptr),
                  ("pApplicationName", ctypes.c_char_p), ("applicationVersion", u32),
                  ("pEngineName", ctypes.c_char_p), ("engineVersion", u32),
                  ("apiVersion", u32)]})
instance_info = type("VkInstanceCreateInfo", (ctypes.Structure,), {
    "_fields_": [("sType", u32), ("pNext", ptr), ("flags", u32),
                  ("pApplicationInfo", ctypes.POINTER(application_info)),
                  ("enabledLayerCount", u32), ("ppEnabledLayerNames", ptr),
                  ("enabledExtensionCount", u32), ("ppEnabledExtensionNames", ptr)]})
instance = ptr()
try:
    loader = ctypes.CDLL(sys.argv[1])
    app = application_info(0, None, b"OpenFleX GPU preflight", 1,
                           b"OpenFleX", 1, 1 << 22)
    create_info = instance_info(1, None, 0, ctypes.pointer(app), 0, None, 0, None)
    create_instance = loader.vkCreateInstance
    create_instance.argtypes = [ctypes.POINTER(instance_info), ptr, ctypes.POINTER(ptr)]
    create_instance.restype = ctypes.c_int32
    result = create_instance(ctypes.byref(create_info), None, ctypes.byref(instance))
    if result != 0:
        raise RuntimeError(f"vkCreateInstance returned {result}")
    count = u32()
    enumerate_devices = loader.vkEnumeratePhysicalDevices
    enumerate_devices.argtypes = [ptr, ctypes.POINTER(u32), ptr]
    enumerate_devices.restype = ctypes.c_int32
    result = enumerate_devices(instance, ctypes.byref(count), None)
    if result != 0:
        raise RuntimeError(f"vkEnumeratePhysicalDevices returned {result}")
    devices = (ptr * count.value)()
    if count.value:
        result = enumerate_devices(instance, ctypes.byref(count), devices)
        if result != 0:
            raise RuntimeError(f"vkEnumeratePhysicalDevices returned {result}")
    get_properties = loader.vkGetPhysicalDeviceProperties
    get_properties.argtypes = [ptr, ptr]
    nvidia_gpus = []
    found = []
    for device in devices:
        properties = ctypes.create_string_buffer(4096)
        get_properties(device, properties)
        vendor_id = (u32 * 5).from_buffer(properties)[2]
        name = ctypes.string_at(ctypes.addressof(properties) + 20, 256).split(b"\0", 1)[0].decode(errors="replace")
        found.append(name or f"vendor=0x{vendor_id:04x}")
        print(f"VULKAN_DEVICE vendor=0x{vendor_id:04x} name={name}", flush=True)
        if vendor_id == 0x10DE:
            nvidia_gpus.append(name)
    if not nvidia_gpus:
        raise RuntimeError("VULKAN_NO_NVIDIA_DEVICE found=" + (", ".join(found) or "none"))
    print("VULKAN_NVIDIA_GPU " + ", ".join(nvidia_gpus), flush=True)
except Exception as error:
    print(str(error), file=sys.stderr, flush=True)
    sys.exit(5)
finally:
    if instance.value:
        destroy = loader.vkDestroyInstance
        destroy.argtypes = [ptr, ptr]
        destroy(instance, None)
'''


@dataclass(frozen=True)
class IsaacSimConfig:
    target_id: str
    host: str
    user: str
    port: int
    key_path: str
    ros_setup: str
    underlay_setup: str
    repo_root: str
    isaac_path: str
    ros_domain_id: int = 49
    sensor_profile: str = "none"
    headless: bool = True
    render_hz: int = 30
    physics_hz: int = 120
    display: str = ":0"
    sensor_control_port: int = 8086

    @property
    def local(self) -> bool:
        return self.target_id == "local"


@dataclass(frozen=True)
class IsaacSimCommand:
    program: str
    arguments: list[str]


class IsaacSimCommandBuilder:
    """Validate editable target settings and build safe local/SSH commands."""

    @classmethod
    def build_preflight(cls, config: IsaacSimConfig) -> IsaacSimCommand:
        cls._validate(config)
        script = cls._runtime_script(config) + "\n" + "\n".join((
            'test -d "$ISAACSIM_ROBOT_ROOT/isaac_sim_core" || { echo "Isaac Sim 资产目录不存在" >&2; exit 2; }',
            'test -x "$ISAACSIM_PATH/python.sh" || { echo "Isaac Sim python.sh 不存在或不可执行" >&2; exit 2; }',
            'VULKAN_LOADER=""; for candidate in "$ISAACSIM_PATH"/extscache/omni.gpu_foundation-*/bin/deps/libvulkan.so.1; do if [ -f "$candidate" ]; then VULKAN_LOADER="$candidate"; break; fi; done; test -n "$VULKAN_LOADER" || { echo "找不到 Isaac Sim 自带的 Vulkan loader，无法验证 RTX 渲染设备" >&2; exit 5; }',
            f'"$ISAACSIM_PATH/python.sh" -c {shlex.quote(_VULKAN_NVIDIA_PROBE)} "$VULKAN_LOADER" || {{ echo "Isaac Sim Vulkan 未枚举到 NVIDIA GPU；相机和 RTX 雷达无法输出数据，请检查 NVIDIA 驱动/Vulkan ICD" >&2; exit 5; }}',
            'PACKAGE_SHARE="$(ros2 pkg prefix --share openflex_isaac_bringup)" || { echo "找不到 openflex_isaac_bringup；请先构建并 source 仿真工作空间" >&2; exit 3; }',
            'test -f "$PACKAGE_SHARE/launch/sim.launch.py" || { echo "openflex_isaac_bringup 安装中缺少 sim.launch.py" >&2; exit 3; }',
            'echo "ISAACSIM_PREFLIGHT_OK $PACKAGE_SHARE"',
        ))
        return cls._command(config, script, tty=False)

    @classmethod
    def build_launch(cls, config: IsaacSimConfig) -> IsaacSimCommand:
        cls._validate(config)
        launch_arguments = [
            "ros2", "launch", "openflex_isaac_bringup", "sim.launch.py",
            f"headless:={'true' if config.headless else 'false'}",
            f"render_hz:={config.render_hz}",
            f"physics_hz:={config.physics_hz}",
            f"sensor_profile:={config.sensor_profile}",
            "lidar_transport:=helper",
            "lidar_mount_mode:=parented",
            "lidar_object_id_map:=false",
            "start_upper_body:=true",
            f"isaac_path:={config.isaac_path}",
            f"ros_domain_id:={config.ros_domain_id}",
            f"sensor_control_port:={config.sensor_control_port}",
        ]
        script = cls._runtime_script(config) + "\n" + " ".join(
            shlex.quote(argument) for argument in launch_arguments
        )
        return cls._command(config, script, tty=not config.local)

    @classmethod
    def build_sensor_status(cls, config: IsaacSimConfig) -> IsaacSimCommand:
        cls._validate_sensor_api(config)
        script = (
            "curl --fail --silent --show-error --max-time 15 "
            f"{shlex.quote(cls._sensor_url(config))}"
        )
        return cls._command(config, script, tty=False)

    @classmethod
    def build_sensor_lifecycle(
        cls, config: IsaacSimConfig, sensor_id: str, action: str
    ) -> IsaacSimCommand:
        cls._validate_sensor_api(config)
        if not re.fullmatch(r"[a-z][a-z0-9_]{0,63}", sensor_id):
            raise ValueError("sensor ID 格式无效")
        if action not in {"create", "destroy"}:
            raise ValueError("action 必须是 create 或 destroy")
        payload = json.dumps({"action": action}, separators=(",", ":"))
        url = cls._sensor_url(config, sensor_id)
        script = " ".join((
            "curl --fail --silent --show-error --max-time 100 -X POST",
            "-H 'Content-Type: application/json'",
            f"--data {shlex.quote(payload)}",
            shlex.quote(url),
        ))
        return cls._command(config, script, tty=False)

    @staticmethod
    def _sensor_url(config: IsaacSimConfig, sensor_id: str | None = None) -> str:
        suffix = "/v1/sensors"
        if sensor_id is not None:
            suffix += "/" + sensor_id
        return f"http://127.0.0.1:{config.sensor_control_port}{suffix}"

    @classmethod
    def _validate_sensor_api(cls, config: IsaacSimConfig) -> None:
        if config.target_id not in SIMULATION_TARGETS:
            raise ValueError("请选择本机、4090 工作站或 6000 Ada 工作站")
        if not 1 <= config.port <= 65535 or not 1 <= config.sensor_control_port <= 65535:
            raise ValueError("SSH 与传感器控制端口必须在 1 到 65535 之间")
        if config.local:
            if config.host or config.user:
                raise ValueError("本机目标不应填写 SSH 主机或用户名")
            return
        if not cls._valid_host(config.host):
            raise ValueError("主机地址格式无效")
        if not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]*\$?", config.user.strip()):
            raise ValueError("SSH 用户名格式无效")
        key_path = os.path.expanduser(config.key_path.strip())
        if key_path and not os.path.isfile(key_path):
            raise ValueError("SSH 私钥文件不存在；也可以留空使用 ssh-agent")

    @classmethod
    def _runtime_script(cls, config: IsaacSimConfig) -> str:
        ros_setup = shlex.quote(config.ros_setup)
        underlay_setup = shlex.quote(config.underlay_setup)
        repo_root = shlex.quote(config.repo_root)
        isaac_path = shlex.quote(config.isaac_path)
        lines = [
            "set -e",
            f'test -f {ros_setup} || {{ echo "ROS setup.bash 不存在" >&2; exit 2; }}',
            f"source {ros_setup}",
            f'test -f {underlay_setup} || {{ echo "OpenFleX underlay setup.bash 不存在" >&2; exit 2; }}',
            f"source {underlay_setup}",
            f'if [ -d {shlex.quote(config.repo_root + "/install")} ]; then test -f {shlex.quote(config.repo_root + "/install/setup.bash")} || {{ echo "Isaac 仿真 install 目录缺少 setup.bash" >&2; exit 2; }}; source {shlex.quote(config.repo_root + "/install/setup.bash")}; fi',
            'for device in /dev/dri/renderD*; do [ -e "$device" ] || continue; if [ ! -r "$device" ] || [ ! -w "$device" ]; then echo "Isaac RTX 渲染设备无读写权限：$device；请将运行账号加入 render 组并重新登录" >&2; exit 4; fi; done',
            f"export ISAACSIM_ROBOT_ROOT={repo_root}",
            f"export ISAACSIM_PATH={isaac_path}",
            f"export ROS_DOMAIN_ID={config.ros_domain_id}",
            "export ROS_LOCALHOST_ONLY=1",
            "export RMW_IMPLEMENTATION=rmw_fastrtps_cpp",
            "unset ROS_DISCOVERY_SERVER",
            f"cd {repo_root}",
            'export ISAACSIM_ROBOT_GENERATED_DIR="${ISAACSIM_ROBOT_GENERATED_DIR:-${XDG_CACHE_HOME:-$HOME/.cache}/mrs_robot/isaacsim_generated}"',
        ]
        if not config.local:
            if config.headless:
                lines.append("unset DISPLAY XAUTHORITY")
            else:
                lines.extend((
                    f"export DISPLAY={shlex.quote(config.display)}",
                    'export XAUTHORITY="$HOME/.Xauthority"',
                ))
        elif not config.headless:
            lines.append(f"export DISPLAY={shlex.quote(config.display)}")
        return "\n".join(lines)

    @classmethod
    def _command(cls, config: IsaacSimConfig, script: str, *, tty: bool) -> IsaacSimCommand:
        if config.local:
            return IsaacSimCommand(
                "/usr/bin/setsid", ["/bin/bash", "-c", script]
            )

        arguments = ["-p", str(config.port), "-o", "BatchMode=yes", "-o",
                     "ConnectTimeout=8", "-o", "ServerAliveInterval=15", "-o",
                     "ServerAliveCountMax=3"]
        if tty:
            arguments.append("-tt")
        else:
            arguments.append("-T")
        key_path = os.path.expanduser(config.key_path.strip())
        if key_path:
            arguments.extend(("-i", key_path))
        arguments.extend((f"{config.user}@{config.host}", f"bash -c {shlex.quote(script)}"))
        return IsaacSimCommand("ssh", arguments)

    @classmethod
    def _validate(cls, config: IsaacSimConfig) -> None:
        if config.target_id not in SIMULATION_TARGETS:
            raise ValueError("请选择本机、4090 工作站或 6000 Ada 工作站")
        if not 1 <= config.port <= 65535:
            raise ValueError("SSH 端口必须在 1 到 65535 之间")
        if not 1 <= config.sensor_control_port <= 65535:
            raise ValueError("传感器控制端口必须在 1 到 65535 之间")
        for name, value in (
            ("ROS setup", config.ros_setup),
            ("OpenFleX underlay", config.underlay_setup),
            ("Isaac 仿真仓库", config.repo_root),
            ("Isaac Sim 安装目录", config.isaac_path),
        ):
            if not value.strip() or not PurePosixPath(value.strip()).is_absolute():
                raise ValueError(f"{name}必须填写绝对路径")
        if config.local:
            if config.host or config.user:
                raise ValueError("本机目标不应填写 SSH 主机或用户名")
        else:
            if not cls._valid_host(config.host):
                raise ValueError("主机地址格式无效")
            if not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]*\$?", config.user.strip()):
                raise ValueError("SSH 用户名格式无效")
            key_path = os.path.expanduser(config.key_path.strip())
            if key_path and not os.path.isfile(key_path):
                raise ValueError("SSH 私钥文件不存在；也可以留空使用 ssh-agent")
        if not 0 <= config.ros_domain_id <= 232:
            raise ValueError("ROS Domain ID 必须在 0 到 232 之间")
        if config.sensor_profile not in VALID_SENSOR_PROFILES:
            raise ValueError(
                "sensor_profile 必须为 none；传感器在传感器页动态创建"
            )
        if not 1 <= config.render_hz <= 120:
            raise ValueError("渲染频率必须在 1 到 120 Hz 之间")
        if not 1 <= config.physics_hz <= 500:
            raise ValueError("物理频率必须在 1 到 500 Hz 之间")
        if (not config.local or not config.headless) and not re.fullmatch(
            r"[A-Za-z0-9_.:-]+", config.display
        ):
            raise ValueError("DISPLAY 格式无效，例如 :0")

    @staticmethod
    def _valid_host(host: str) -> bool:
        value = host.strip()
        try:
            ipaddress.ip_address(value)
            return True
        except ValueError:
            if len(value) > 253:
                return False
            labels = value.split(".")
            return all(
                label and len(label) <= 63
                and re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?", label)
                for label in labels
            )


class IsaacSimRunner(QObject):
    """Own one preflight or long-running launch process and stop it explicitly."""

    output = Signal(str)
    state_changed = Signal(str)
    preflight_finished = Signal(bool, int)
    launch_finished = Signal(int)

    def __init__(self, process_factory=None):
        super().__init__()
        self._process_factory = process_factory or (lambda: QProcess(self))
        self._process = None
        self._operation = None
        self._remote = False

    @property
    def is_running(self) -> bool:
        return self._process is not None and self._process.state() != QProcess.NotRunning

    @property
    def operation(self) -> str | None:
        return self._operation

    def check(self, config: IsaacSimConfig) -> None:
        self._start("preflight", IsaacSimCommandBuilder.build_preflight(config), config)

    def start(self, config: IsaacSimConfig) -> None:
        self._start("launch", IsaacSimCommandBuilder.build_launch(config), config)

    def _start(self, operation: str, command: IsaacSimCommand, config: IsaacSimConfig) -> None:
        if self.is_running:
            raise RuntimeError("Isaac Sim 任务仍在运行")
        self._operation = operation
        self._remote = not config.local
        self._process = self._process_factory()
        self._process.setProcessChannelMode(QProcess.ProcessChannelMode.MergedChannels)
        self._process.readyReadStandardOutput.connect(self._read_output)
        self._process.started.connect(self._on_started)
        self._process.finished.connect(self._on_finished)
        self._process.errorOccurred.connect(self._on_error)
        if config.local:
            self._process.setWorkingDirectory(config.repo_root)
            environment = QProcessEnvironment.systemEnvironment()
            self._process.setProcessEnvironment(environment)
        self._process.setProgram(command.program)
        self._process.setArguments(command.arguments)
        self.state_changed.emit("checking" if operation == "preflight" else "starting")
        self._process.start()

    def _on_started(self) -> None:
        if self._operation == "launch":
            self.state_changed.emit("running")

    def _read_output(self) -> None:
        if self._process is None:
            return
        data = bytes(self._process.readAllStandardOutput()).decode(errors="replace")
        if data:
            self.output.emit(data)

    def _on_finished(self, code: int, _status) -> None:
        self._read_output()
        operation = self._operation
        self._process = None
        self._operation = None
        self._remote = False
        if operation == "preflight":
            passed = code == 0
            self.state_changed.emit("ready" if passed else "error")
            self.preflight_finished.emit(passed, code)
        else:
            self.state_changed.emit("idle" if code == 0 else "error")
            self.launch_finished.emit(code)

    def _on_error(self, _error) -> None:
        if self._process is None:
            return
        self.output.emit(f"进程启动错误：{self._process.errorString()}\n")
        if self._process.state() == QProcess.NotRunning:
            operation = self._operation
            self._process = None
            self._operation = None
            self._remote = False
            self.state_changed.emit("error")
            if operation == "preflight":
                self.preflight_finished.emit(False, -1)
            elif operation == "launch":
                self.launch_finished.emit(-1)

    def stop(self) -> None:
        process = self._process
        if process is None or process.state() == QProcess.NotRunning:
            return
        self.state_changed.emit("stopping")
        if self._remote and self._operation == "launch":
            process.write(b"\x03")
        else:
            if self._remote:
                process.terminate()
            else:
                pid = int(process.processId())
                if pid:
                    try:
                        os.killpg(os.getpgid(pid), signal.SIGINT)
                    except (ProcessLookupError, PermissionError, OSError):
                        process.terminate()
                else:
                    process.terminate()
        QTimer.singleShot(
            FORCE_STOP_TIMEOUT_MS,
            lambda process=process, remote=self._remote: self._force_stop(process, remote),
        )

    @staticmethod
    def _force_stop(process, remote: bool) -> None:
        if process.state() == QProcess.NotRunning:
            return
        if remote:
            process.terminate()
            QTimer.singleShot(FORCE_STOP_TIMEOUT_MS, process.kill)
            return
        pid = int(process.processId())
        if pid:
            try:
                os.killpg(os.getpgid(pid), signal.SIGKILL)
                return
            except (ProcessLookupError, PermissionError, OSError):
                pass
        process.kill()

    def cancel(self) -> None:
        self.stop()

    def wait_for_finished(self, timeout_ms: int = FORCE_STOP_TIMEOUT_MS) -> bool:
        process = self._process
        if process is None:
            return True
        if process.waitForFinished(timeout_ms):
            return True
        self._force_stop(process, self._remote)
        return process.waitForFinished(2000)
