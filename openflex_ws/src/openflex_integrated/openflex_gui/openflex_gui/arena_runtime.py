"""Local Arena process lifecycle used by the existing MRS Robot desktop GUI."""

import os
from pathlib import Path, PurePosixPath
from types import SimpleNamespace

import yaml

from .simulation_machine_profiles import detect_local_client_address


REPO_ROOT = Path(__file__).resolve().parents[5]
ARENA_START_SCRIPT = REPO_ROOT / "scripts" / "start_sim.sh"
RUN_CONFIG_PATH = Path(__file__).parent / "runtime" / "run.yaml"


class ArenaRuntimeController:
    """Own Arena path validation and Kit/ROS process start-stop orchestration."""

    def __init__(
        self,
        *,
        repo_path_getter,
        python_path_getter,
        settings,
        kit_runner,
        ros_runner,
        openflex_setup_path: str,
        ros_setup_getter,
        ros_domain_id_getter,
        log,
        refresh_buttons,
        task_yaml_path_getter=None,
        scene_yaml_path_getter=None,
        task_id_getter=None,
        scene_id_getter=None,
        random_seed_getter=None,
        episodes_getter=None,
        session_metadata_path_getter=None,
        enable_cameras_getter=None,
        camera_render_profile_getter=None,
        synthetic_vr_getter=None,
        record_image_hz_getter=None,
        machine_profile_getter=None,
        local_repo_path_getter=None,
        yaml_catalog_root_getter=None,
        headless_getter=None,
        webrtc_getter=None,
        render_hz_getter=None,
        physics_hz_getter=None,
        record_dir_getter=None,
        data_mode_getter=None,
        lidar_enabled_getter=None,
        mimic_annotation_getter=None,
        client_address_getter=None,
        reset_randomization_getter=None,
        runtime_state_changed=None,
    ):
        self._repo_path_getter = repo_path_getter
        self._python_path_getter = python_path_getter
        self._settings = settings
        self._kit_runner = kit_runner
        self._ros_runner = ros_runner
        self._openflex_setup_path = openflex_setup_path
        self._ros_setup_getter = ros_setup_getter
        self._ros_domain_id_getter = ros_domain_id_getter
        self._log = log
        self._refresh_buttons = refresh_buttons
        self._task_yaml_path_getter = task_yaml_path_getter
        self._scene_yaml_path_getter = scene_yaml_path_getter
        self._task_id_getter = task_id_getter
        self._scene_id_getter = scene_id_getter
        self._random_seed_getter = random_seed_getter
        self._episodes_getter = episodes_getter
        self._session_metadata_path_getter = session_metadata_path_getter
        self._enable_cameras_getter = enable_cameras_getter
        self._camera_render_profile_getter = camera_render_profile_getter
        self._synthetic_vr_getter = synthetic_vr_getter
        self._record_image_hz_getter = record_image_hz_getter
        self._machine_profile_getter = machine_profile_getter
        self._local_repo_path_getter = local_repo_path_getter
        self._yaml_catalog_root_getter = yaml_catalog_root_getter
        self._headless_getter = headless_getter
        self._webrtc_getter = webrtc_getter
        self._render_hz_getter = render_hz_getter
        self._physics_hz_getter = physics_hz_getter
        self._record_dir_getter = record_dir_getter
        self._data_mode_getter = data_mode_getter
        self._lidar_enabled_getter = lidar_enabled_getter
        self._mimic_annotation_getter = mimic_annotation_getter
        self._client_address_getter = client_address_getter
        self._reset_randomization_getter = reset_randomization_getter
        self._runtime_state_changed = runtime_state_changed
        self._stop_kit_after_ros = False
        self._ros_runner.finished.connect(self._on_ros_runner_finished)

    def repo_root(self) -> str:
        configured = str(self._repo_path_getter()).strip()
        if self._is_remote():
            if configured.startswith("~") or not PurePosixPath(configured).is_absolute():
                raise ValueError(f'远端 Arena 项目目录必须是远端绝对路径：{configured}')
            root = configured
        else:
            root = os.path.abspath(os.path.expanduser(configured))
            if not os.path.isdir(root):
                raise ValueError(f'Arena 项目目录不存在：{root}')
            if not os.path.isfile(os.path.join(root, 'scripts', 'teleop_vr_openflex.py')):
                raise ValueError(f'不是包含 VR 场景运行入口的 Arena 项目目录：{root}')
            self._settings.setValue('arena/repo_root', root)
            self._settings.sync()
        return root

    def _is_remote(self) -> bool:
        if self._machine_profile_getter is None:
            return False
        profile = self._machine_profile_getter() or {}
        return not bool(profile.get('local', True))

    def _machine_profile(self) -> dict:
        return dict(self._machine_profile_getter() or {}) if self._machine_profile_getter else {}

    def start_all(
        self,
        block_reason: str | None = None,
        *,
        enable_vr_udp: bool = False,
        synthetic_vr: bool | None = None,
    ) -> None:
        if block_reason:
            self._log(f'[Arena] {block_reason}')
            return
        if self._kit_runner.is_running or self._ros_runner.is_running:
            self._log('[Arena] 已有 Arena 或 VR ROS 桥在运行。')
            return
        self.start_kit(synthetic_vr=synthetic_vr, script_mode=True)
        if enable_vr_udp and self._kit_runner.is_running:
            self.start_ros()

    def python_path(self) -> str:
        configured = self._python_path_getter().strip()
        if self._is_remote():
            if configured.startswith("~") or not PurePosixPath(configured).is_absolute():
                raise ValueError(f'远端 Arena Python 必须填写远端绝对路径：{configured}')
            path = configured
        else:
            path = os.path.abspath(os.path.expanduser(configured))
            if not os.path.isfile(path) or not os.access(path, os.X_OK):
                raise ValueError(f'Arena Python 环境不存在或不可执行：{path}')
            self._settings.setValue('arena/python_path', path)
            self._settings.sync()
        return path

    def start_kit(
        self, *, synthetic_vr: bool | None = None, script_mode: bool = False
    ) -> None:
        try:
            arena_root = self.repo_root()
            python_path = self.python_path()
            task_yaml_path = (
                self._task_yaml_path_getter()
                if self._task_yaml_path_getter is not None
                else None
            )
            scene_yaml_path = (
                self._scene_yaml_path_getter()
                if self._scene_yaml_path_getter is not None
                else None
            )
            task_id = (
                self._task_id_getter() if self._task_id_getter is not None else None
            )
            scene_id = (
                self._scene_id_getter() if self._scene_id_getter is not None else None
            )
            if task_yaml_path and scene_yaml_path:
                raise ValueError("不能同时选择 Arena 场景 YAML 和任务 YAML")
            random_seed = (
                self._random_seed_getter()
                if self._random_seed_getter is not None else None
            )
            machine_profile = self._machine_profile()
            remote_profile = machine_profile if self._is_remote() else None
            underlay_setup = str(machine_profile.get('underlay_setup') or '').strip()
            openflex_ros2_workspace = (
                str(PurePosixPath(underlay_setup).parent.parent)
                if underlay_setup else ''
            )
            configured_client_address = (
                str(self._client_address_getter()).strip()
                if self._client_address_getter is not None else ""
            )
            arena_client_address = (
                detect_local_client_address(configured_client_address)
                if remote_profile else configured_client_address
            )
            if task_yaml_path or scene_yaml_path:
                selected_yaml = Path(
                    task_yaml_path or scene_yaml_path
                ).expanduser().resolve(strict=True)
                environments_root = (
                    Path(self._yaml_catalog_root_getter()).expanduser().resolve()
                    if self._yaml_catalog_root_getter is not None
                    else Path(arena_root).resolve().parent
                    / "third_party"
                    / "IsaacLab-Arena"
                    / "isaaclab_arena_environments"
                )
                if not selected_yaml.is_relative_to(environments_root.resolve()):
                    raise ValueError("所选 Arena YAML 必须位于 IsaacLab-Arena 环境配置目录内")
                if remote_profile:
                    remote_environments_root = (
                        PurePosixPath(arena_root).parent
                        / "third_party"
                        / "IsaacLab-Arena"
                        / "isaaclab_arena_environments"
                    )
                    relative_yaml = selected_yaml.relative_to(environments_root.resolve()).as_posix()
                    remote_yaml = str(remote_environments_root / relative_yaml)
                    task_yaml_path = remote_yaml if task_yaml_path else None
                    scene_yaml_path = remote_yaml if scene_yaml_path else None
                elif task_yaml_path:
                    task_yaml_path = str(selected_yaml)
                else:
                    scene_yaml_path = str(selected_yaml)
            record_dir = (
                self._record_dir_getter() if self._record_dir_getter is not None else None
            )
            run_config = {
                "arena_root": arena_root,
                "python_path": python_path,
                "task_yaml_path": task_yaml_path,
                "scene_yaml_path": scene_yaml_path,
                "task_id": task_id,
                "scene_id": scene_id,
                "enable_cameras": (
                    bool(self._enable_cameras_getter())
                    if self._enable_cameras_getter is not None else False
                ),
                "camera_render_profile": (
                    str(self._camera_render_profile_getter() or "low").strip().lower()
                    if self._camera_render_profile_getter is not None else "low"
                ),
                "synthetic_vr": (
                    bool(self._synthetic_vr_getter())
                    if synthetic_vr is None and self._synthetic_vr_getter is not None
                    else True if synthetic_vr is None else bool(synthetic_vr)
                ),
                "record_image_hz": (
                    float(self._record_image_hz_getter())
                    if self._record_image_hz_getter is not None else 15.0
                ),
                "headless": (
                    bool(self._headless_getter())
                    if self._headless_getter is not None else False
                ),
                "enable_webrtc": (
                    bool(self._webrtc_getter())
                    if self._webrtc_getter is not None else False
                ),
                "render_hz": (
                    int(self._render_hz_getter())
                    if self._render_hz_getter is not None else 30
                ),
                "physics_hz": (
                    int(self._physics_hz_getter())
                    if self._physics_hz_getter is not None else 120
                ),
                "record_dir": str(record_dir).strip() if record_dir else None,
                "gpu_id": int(machine_profile.get("gpu_id", 0) or 0),
                "openflex_ros2_workspace": openflex_ros2_workspace,
                "data_mode": (
                    str(self._data_mode_getter())
                    if self._data_mode_getter is not None else "ground_truth"
                ),
                "enable_lidar": (
                    bool(self._lidar_enabled_getter())
                    if self._lidar_enabled_getter is not None else False
                ),
                # Mimic 标注录制默认开启（A1）；旧配置缺该键时视为 true。
                "record_mimic_annotation": (
                    bool(self._mimic_annotation_getter())
                    if self._mimic_annotation_getter is not None else True
                ),
                "arena_client_address": arena_client_address,
                "remote_profile": remote_profile,
                "reset_randomization": (
                    self._reset_randomization_getter()
                    if self._reset_randomization_getter is not None else {}
                ),
                "random_seed": int(random_seed) if random_seed is not None else None,
                "episodes": (
                    int(self._episodes_getter())
                    if self._episodes_getter is not None else 1
                ),
                "session_metadata_path": (
                    str(self._session_metadata_path_getter()).strip()
                    if self._session_metadata_path_getter is not None else None
                ),
            }
            if script_mode:
                RUN_CONFIG_PATH.parent.mkdir(exist_ok=True)
                with RUN_CONFIG_PATH.open('w', encoding='utf-8') as stream:
                    yaml.safe_dump(run_config, stream, allow_unicode=True, sort_keys=False)
                command = SimpleNamespace(
                    program="bash",
                    arguments=[str(ARENA_START_SCRIPT), "--config", str(RUN_CONFIG_PATH)],
                )
                self._kit_runner.start_local(command, str(REPO_ROOT))
            else:
                from .arena_teleop import ArenaTeleopCommandBuilder

                command = ArenaTeleopCommandBuilder.build_arena_capture(
                    arena_root,
                    python_path=python_path,
                    **{
                        key: run_config[key]
                        for key in (
                            "task_yaml_path", "scene_yaml_path", "enable_cameras",
                            "camera_render_profile",
                            "synthetic_vr", "record_image_hz", "headless",
                            "enable_webrtc", "render_hz", "physics_hz", "record_dir",
                            "arena_client_address", "remote_profile", "reset_randomization",
                            "task_id", "scene_id", "random_seed", "episodes",
                            "session_metadata_path",
                        )
                    },
                )
                if remote_profile:
                    self._kit_runner.start_remote(command)
                else:
                    self._kit_runner.start_local(command, arena_root)
        except (ValueError, RuntimeError, OSError) as exc:
            if self._runtime_state_changed is not None:
                self._runtime_state_changed("kit", "error")
            self._log(f'[Arena Kit] 启动失败：{exc}')
            self._refresh_buttons()
            return
        self._log(
            '[Arena Kit] 已启动场景/任务与本机采集控制 API；Episode 将由当前数据采集页保存为 HDF5。'
        )
        self._refresh_buttons()

    def start_ros(self) -> None:
        try:
            domain_id = int(self._ros_domain_id_getter())
            profile = self._machine_profile()
            remote = self._is_remote()
            arena_root = self.repo_root()
            if remote:
                openflex_setup = str(profile.get('underlay_setup', '')).strip()
                ros_setup = str(profile.get('ros_setup', '')).strip()
            else:
                openflex_setup = (
                    self._openflex_setup_path()
                    if callable(self._openflex_setup_path)
                    else self._openflex_setup_path
                )
                ros_setup = self._ros_setup_getter().strip()
                if not os.path.isfile(openflex_setup):
                    raise ValueError(f'OpenFleX ROS 工作空间未编译：{openflex_setup}')
                if not os.path.isfile(ros_setup):
                    raise ValueError(f'ROS 2 环境脚本不存在：{ros_setup}')
            from .arena_teleop import ArenaTeleopCommandBuilder

            command = ArenaTeleopCommandBuilder.build_ros_bridge(
                arena_root,
                openflex_setup,
                ros_setup=ros_setup,
                ros_domain_id=domain_id,
                arena_host='127.0.0.1',
                state_bind_host='127.0.0.1',
                camera_bind_host='127.0.0.1',
                remote_profile=profile if remote else None,
            )
            if remote:
                self._ros_runner.start_remote(command)
            else:
                self._ros_runner.start_local(command, arena_root)
        except (ValueError, RuntimeError, OSError) as exc:
            if self._runtime_state_changed is not None:
                self._runtime_state_changed("ros", "error")
            self._log(f'[Arena ROS 桥] 启动失败：{exc}')
            self._refresh_buttons()
            return
        self._log(
            f'[Arena ROS 桥] 正在编译并启动 VR relay（ROS_DOMAIN_ID={domain_id}）；'
            '该 launch 不启动实体机器人 bringup。'
        )
        self._refresh_buttons()

    def stop_all(self) -> None:
        if self._stop_kit_after_ros:
            self._refresh_buttons()
            return

        if self._ros_runner.is_running:
            self._stop_kit_after_ros = self._kit_runner.is_running
            self._log('[Arena ROS 桥] 正在停止…')
            self._ros_runner.stop()
        elif self._kit_runner.is_running:
            self._log('[Arena Kit] 正在停止…')
            self._kit_runner.stop()
        self._refresh_buttons()

    def stop_kit(self) -> None:
        if self._kit_runner.is_running:
            self._log('[Arena Kit] 正在停止…')
            self._kit_runner.stop()
        self._refresh_buttons()

    def stop_ros(self) -> None:
        if self._ros_runner.is_running:
            self._log('[Arena VR 控制] 正在停止…')
            self._ros_runner.stop()
        self._refresh_buttons()

    def _on_ros_runner_finished(self, _exit_code: int) -> None:
        if not self._stop_kit_after_ros:
            return
        self._stop_kit_after_ros = False
        if self._kit_runner.is_running:
            self._log('[Arena Kit] ROS 桥已退出，正在停止…')
            self._kit_runner.stop()
        self._refresh_buttons()
