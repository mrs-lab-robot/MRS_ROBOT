"""Build validated LeRobot training and transfer commands for the GUI."""

from dataclasses import dataclass, replace
import json
import os
from pathlib import Path, PurePosixPath
import re
import shlex


MODEL_TYPES = {
    "ACT": "act",
    "Diffusion": "diffusion",
    "Pi0": "pi0",
    "Pi0.5": "pi05",
    "XVLA": "xvla",
    "GR00T N1.6": "groot16",
}

# 模型训练所用的独立环境（与训练服务器配置里的 lerobot 环境同级的 conda 环境名）。
_MODEL_ENV_NAME = {
    "Pi0.5": "pi05",
    "GR00T N1.6": "gr00t16",
}


def _home_from_python(python_path: str) -> str:
    for marker in ("/miniforge3/", "/miniconda3/", "/anaconda3/"):
        if marker in python_path:
            return python_path.split(marker, 1)[0]
    return ""


def _model_python_path(server: dict, model: str) -> str:
    """Return the interpreter for a model, switching to its sibling conda env."""
    python_path = str(server.get("python", "")).strip()
    env_name = _MODEL_ENV_NAME.get(model, "")
    if not python_path or not env_name:
        return python_path
    marker = "/envs/"
    if marker in python_path and "/bin/python" in python_path:
        prefix, rest = python_path.split(marker, 1)
        suffix = rest[rest.find("/bin/python"):]
        return f"{prefix}{marker}{env_name}{suffix}"
    return python_path
_REPO_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*/[A-Za-z0-9][A-Za-z0-9._-]*$")

_CHECKPOINT_SOURCE_SCRIPT = """
import hashlib, json, shutil, sys
from pathlib import Path
dataset, output, repo_id = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3]
meta = dataset / 'meta'
info = meta / 'info.json'
if not info.is_file():
    raise SystemExit(f'训练数据集缺少 {info}')
checkpoints = sorted(output.glob('checkpoints/*/pretrained_model'))
if not checkpoints:
    raise SystemExit(f'训练输出中没有 checkpoint：{output}')
digest = hashlib.sha256(info.read_bytes()).hexdigest()
source = {'version': 1, 'dataset_repo_id': repo_id, 'dataset_info_sha256': digest}
for checkpoint in checkpoints:
    target = checkpoint / 'openflex_source_dataset.json'
    if target.is_file() and json.loads(target.read_text(encoding='utf-8')) != source:
        raise SystemExit(f'已有不同的 checkpoint 数据集来源：{target}')
    target.write_text(json.dumps(source, ensure_ascii=False, indent=2), encoding='utf-8')
    shutil.copyfile(info, checkpoint / 'openflex_dataset_info.json')
    for name in ('openflex_effective_schema.yaml', 'openflex_camera_config.yaml', 'openflex_capture_manifest.json'):
        source_path = meta / name
        if source_path.is_file():
            shutil.copyfile(source_path, checkpoint / name)
print(f'已保存 {len(checkpoints)} 个 checkpoint 的数据集来源与字段定义')
"""


@dataclass(frozen=True)
class TrainingConfig:
    dataset_path: str
    dataset_repo_id: str
    model: str
    steps: int
    batch_size: int
    output_dir: str = ""
    pretrained_path: str = ""
    tokenizer_path: str = ""
    dataset_is_remote: bool = False
    action: str = "train"
    server: dict | None = None
    source_server: dict | None = None


@dataclass(frozen=True)
class CommandSpec:
    program: str
    arguments: tuple[str, ...]
    working_directory: str = ""
    remote: bool = False


def validate_dataset(dataset_path: str, dataset_repo_id: str) -> Path:
    dataset = Path(dataset_path).expanduser()
    if not dataset.is_dir():
        raise ValueError("请选择存在的数据集目录。")
    info_path = dataset / "meta" / "info.json"
    if not info_path.is_file():
        raise ValueError("所选目录不是有效的 LeRobot 数据集：缺少 meta/info.json。")
    try:
        with info_path.open("r", encoding="utf-8") as info_file:
            info = json.load(info_file)
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"LeRobot 数据集 meta/info.json 无法读取：{exc}") from exc
    if not isinstance(info, dict):
        raise ValueError("LeRobot 数据集 meta/info.json 必须是 JSON 对象。")
    if not _REPO_ID_RE.fullmatch(dataset_repo_id.strip()):
        raise ValueError("数据集 ID 格式无效，请使用 namespace/dataset_name。")
    return dataset.resolve()


def build_training_arguments(
    config: TrainingConfig,
    *,
    dataset_root: str | None = None,
    output_dir: str | None = None,
) -> list[str]:
    if not _REPO_ID_RE.fullmatch(config.dataset_repo_id.strip()):
        raise ValueError("数据集 ID 格式无效，请使用 namespace/dataset_name。")
    if config.dataset_is_remote:
        dataset_path = _validate_remote_dataset_path(config.dataset_path)
    else:
        dataset_path = validate_dataset(config.dataset_path, config.dataset_repo_id)
    if config.model not in MODEL_TYPES:
        raise ValueError(f"不支持的模型类型：{config.model}")
    if isinstance(config.steps, bool) or not 1 <= int(config.steps) <= 10_000_000:
        raise ValueError("训练步数必须在 1 到 10000000 之间。")
    if isinstance(config.batch_size, bool) or not 1 <= int(config.batch_size) <= 4096:
        raise ValueError("Batch size 必须在 1 到 4096 之间。")

    model = config.model
    pretrained_path = config.pretrained_path.strip()
    tokenizer_path = config.tokenizer_path.strip()
    if model in {"Pi0", "Pi0.5", "XVLA"} and not pretrained_path:
        raise ValueError(f"{model} 需要填写预训练模型路径。")
    if model == "XVLA" and not tokenizer_path:
        raise ValueError("XVLA 需要填写 tokenizer 路径。")

    root = (
        str(PurePosixPath(dataset_root)) if dataset_root else str(dataset_path)
    )
    resolved_output = output_dir or config.output_dir
    if not resolved_output:
        dataset_name = config.dataset_repo_id.rsplit("/", 1)[-1]
        resolved_output = str(Path.home() / "outputs" / f"{dataset_name}_{MODEL_TYPES[model]}")
    steps = int(config.steps)

    args = [
        f"--dataset.repo_id={config.dataset_repo_id.strip()}",
        f"--dataset.root={root}",
        "--dataset.video_backend=pyav",
        f"--output_dir={resolved_output}",
        f"--batch_size={int(config.batch_size)}",
        f"--steps={steps}",
        "--policy.push_to_hub=false",
        "--wandb.enable=false",
        "--log_freq=20",
        f"--save_freq={min(5000, steps)}",
    ]

    if model == "ACT":
        args.append("--policy.type=act")
    elif model == "Diffusion":
        args.append("--policy.type=diffusion")
    elif model == "GR00T N1.6":
        raise ValueError("GR00T N1.6 使用 Isaac-GR00T 训练器，请通过远程训练服务器运行。")
    elif model == "Pi0":
        args.extend((
            "--policy.type=pi0",
            f"--policy.pretrained_path={pretrained_path}",
            "--policy.dtype=bfloat16",
            "--policy.gradient_checkpointing=false",
            "--policy.max_state_dim=26",
            "--policy.max_action_dim=22",
        ))
    elif model == "Pi0.5":
        args.extend((
            "--policy.type=pi05",
            f"--policy.pretrained_path={pretrained_path}",
            "--policy.dtype=bfloat16",
            "--policy.gradient_checkpointing=true",
            "--policy.train_expert_only=true",
            "--policy.device=cuda",
        ))
    else:
        rename_map = json.dumps({
            "observation.images.head": "observation.images.image",
            "observation.images.left_wrist": "observation.images.image2",
            "observation.images.right_wrist": "observation.images.image3",
        }, separators=(",", ":"))
        args.extend((
            "--job_name=xvla_openarmx",
            f"--policy.path={pretrained_path}",
            f"--policy.tokenizer_name={tokenizer_path}",
            "--policy.dtype=bfloat16",
            "--policy.action_mode=auto",
            "--policy.device=cuda",
            "--policy.max_state_dim=26",
            "--policy.max_action_dim=22",
            "--policy.freeze_vision_encoder=false",
            "--policy.freeze_language_encoder=false",
            "--policy.train_policy_transformer=true",
            "--policy.train_soft_prompts=true",
            "--policy.empty_cameras=0",
            f"--rename_map={rename_map}",
        ))
    return args


class TrainingCommandBuilder:
    """Create argv-based local, SSH and rsync commands without shell interpolation."""

    @staticmethod
    def _remote(server: dict) -> bool:
        return not server.get("local", False)

    @staticmethod
    def _port(server: dict) -> int:
        try:
            port = int(server.get("port", 22))
        except (TypeError, ValueError) as exc:
            raise ValueError("SSH 端口必须是 1 到 65535 的整数。") from exc
        if not 1 <= port <= 65535:
            raise ValueError("SSH 端口必须是 1 到 65535 的整数。")
        return port

    @classmethod
    def _ssh_options(cls, server: dict, *, tty: bool = False) -> list[str]:
        port = cls._port(server)
        key_path = os.path.expanduser(str(server.get("key_path", "")).strip())
        options = ["-tt"] if tty else []
        options.extend(("-p", str(port), "-o", "BatchMode=yes", "-o", "ConnectTimeout=8"))
        if key_path:
            options.extend(("-i", key_path))
        return options

    @staticmethod
    def _target(server: dict) -> str:
        user = str(server.get("user", "")).strip()
        host = str(server.get("host", "")).strip()
        if not user or not host:
            raise ValueError("远程训练服务器需要填写用户名和地址。")
        return f"{user}@{host}"

    @staticmethod
    def _remote_root(server: dict) -> PurePosixPath:
        raw_root = str(server.get("remote_root", "")).strip()
        root = PurePosixPath(raw_root)
        if not root.is_absolute() or ".." in root.parts:
            raise ValueError("远程数据目录必须是绝对路径，且不能包含 ..。")
        return root

    @staticmethod
    def _runtime_command(
        server: dict,
        local_environment: str,
        args: list[str],
        *,
        check_only: bool = False,
        post_command: str = "",
        train_runner: str = "",
        runmon_task_name: str = "",
        gpu_id: str | int = "",
    ) -> str:
        remote = not server.get("local", False)
        environment = str(server.get("environment", "") if remote else local_environment).strip()
        python_path = str(server.get("python", "")).strip() if remote else ""
        if python_path and not PurePosixPath(python_path).is_absolute():
            raise ValueError("远程 Python 路径必须填写绝对路径。")
        if environment and python_path:
            raise ValueError("训练服务器配置请在 Conda 环境名和 Python 路径中二选一。")

        if check_only:
            probe = "import torch, lerobot; print('LeRobot:', lerobot.__file__); print('CUDA:', torch.cuda.is_available())"
            if python_path:
                bin_dir = str(PurePosixPath(python_path).parent)
                inner = (
                    f"test -x {shlex.quote(str(PurePosixPath(bin_dir) / 'torchrun'))} "
                    f"&& test -x {shlex.quote(str(PurePosixPath(bin_dir) / 'lerobot-train'))} "
                    f"&& {shlex.quote(python_path)} -c {shlex.quote(probe)}"
                )
            else:
                inner = (
                    "command -v torchrun >/dev/null && command -v lerobot-train >/dev/null "
                    f"&& python -c {shlex.quote(probe)}"
                )
            if remote:
                inner += " && command -v rsync >/dev/null"
            train_cli = (
                str(PurePosixPath(python_path).parent / "lerobot-train")
                if python_path else "lerobot-train"
            )
            inner = (
                f"{inner} || {{ echo 'LeRobot 基础环境依赖检查失败' >&2; exit 8; }}; "
                f"{shlex.quote(train_cli)} --help >/dev/null 2>&1 "
                "|| { echo 'LeRobot 训练 CLI 初始化失败；请检查 Transformers 等模型依赖版本' >&2; exit 9; }"
            )
        else:
            if python_path:
                bin_dir = PurePosixPath(python_path).parent
                torchrun = str(bin_dir / "torchrun")
                train_entry = str(bin_dir / "lerobot-train")
                command = shlex.join([torchrun, "--nproc_per_node=1", train_entry, *args])
            else:
                command = 'torchrun --nproc_per_node=1 "$TRAIN_BIN" ' + shlex.join(args)
            if train_runner:
                # RunMon exports its Python 3.10 PYTHONPATH; the training env must not inherit it.
                command = shlex.join((
                    "bash", train_runner, runmon_task_name, "env", "-u", "PYTHONPATH",
                )) + " " + command
            gpu_export = ""
            if gpu_id != "":
                gpu_export = f"export CUDA_VISIBLE_DEVICES={shlex.quote(str(gpu_id))}; "
            if python_path:
                inner = gpu_export + ("" if post_command else "exec ") + command
            else:
                inner = (
                    'TRAIN_BIN="$(command -v lerobot-train)" || '
                    '{ echo "lerobot-train not found in the selected environment" >&2; exit 127; }; '
                    + gpu_export
                    + ("" if post_command else "exec ")
                    + command
                )
            if post_command:
                inner += " && " + post_command

        if environment:
            conda_inner = shlex.join((
                "run", "--no-capture-output", "-n", environment,
                "bash", "-c", inner,
            ))
            inner = (
                'CONDA_BIN="$(command -v conda || true)"; '
                'if [ -z "$CONDA_BIN" ]; then '
                'for candidate in "$HOME/miniforge3/bin/conda" '
                '"$HOME/miniconda3/bin/conda" "$HOME/anaconda3/bin/conda" '
                '"$HOME/mambaforge/bin/conda" /opt/conda/bin/conda; do '
                'if [ -x "$candidate" ]; then CONDA_BIN="$candidate"; break; fi; '
                'done; fi; '
                'if [ -z "$CONDA_BIN" ]; then '
                'echo "conda not found in PATH or common installation locations" >&2; exit 127; '
                'fi; '
                f'exec "$CONDA_BIN" {conda_inner}'
            )
        return inner

    @classmethod
    def _resolve_model_assets(cls, server: dict, config: TrainingConfig):
        remote = cls._remote(server)
        needs_pretrained = config.model in {"Pi0", "Pi0.5", "XVLA"}
        needs_tokenizer = config.model == "XVLA"
        values = {
            "pretrained_path": config.pretrained_path.strip(),
            "tokenizer_path": config.tokenizer_path.strip(),
        }
        if config.model == "Pi0.5" and not values["pretrained_path"] and remote:
            home_dir = _home_from_python(str(server.get("python", "")))
            if home_dir:
                values["pretrained_path"] = f"{home_dir}/models/pi05_base"
        remote_checks = []
        for field, label, needed in (
            ("pretrained_path", "预训练模型", needs_pretrained),
            ("tokenizer_path", "tokenizer", needs_tokenizer),
        ):
            value = values[field]
            if not needed or not value:
                continue
            if remote:
                path = PurePosixPath(value)
                if not path.is_absolute() or ".." in path.parts:
                    raise ValueError(f"远程{label}路径必须是绝对路径，且不能包含 ..。")
                values[field] = str(path)
                remote_checks.append(
                    f"if [ ! -e {shlex.quote(str(path))} ]; then "
                    f"echo {shlex.quote(f'{label}路径不存在：{path}')} >&2; exit 2; fi; "
                )
            else:
                path = Path(value).expanduser()
                if not path.exists():
                    raise ValueError(f"{label}路径不存在：{path}")
                values[field] = str(path.resolve())
        return replace(config, **values), remote_checks

    @classmethod
    def build_environment_check(cls, server: dict, local_environment: str = "") -> CommandSpec:
        inner = cls._runtime_command(server, local_environment, [], check_only=True)
        if cls._remote(server):
            remote_command = "bash -lc " + shlex.quote(inner)
            return CommandSpec(
                "/usr/bin/setsid",
                tuple(("ssh", *cls._ssh_options(server), cls._target(server), remote_command)),
                remote=True,
            )
        return CommandSpec("/usr/bin/setsid", ("/bin/bash", "-lc", inner))

    @classmethod
    def _build_groot_training(
        cls,
        server: dict,
        config: TrainingConfig,
        *,
        dataset_root: str | None,
        output_dir: str,
        gpu_id: str | int = "",
        machine_profile: dict | None = None,
    ) -> CommandSpec:
        """Build the Isaac-GR00T N1.6 fine-tune command (remote gr00t16 env)."""
        if not cls._remote(server):
            raise ValueError("GR00T N1.6 训练目前仅支持远程训练服务器（需要 gr00t16 环境）。")
        python_path = _model_python_path(server, config.model)
        home_dir = _home_from_python(python_path) or _home_from_python(str(server.get("python", "")))
        if not home_dir:
            raise ValueError("无法从训练服务器的 Python 路径推断用户主目录，无法定位 GR00T 资源。")
        repo = str(PurePosixPath(home_dir) / "Isaac-GR00T")
        base_model = str(PurePosixPath(home_dir) / "models" / "GR00T-N1.6-3B")
        modality_config = str(PurePosixPath(repo) / "examples" / "JSD" / "openflex_config.py")
        launcher = str(PurePosixPath(repo) / "gr00t" / "experiment" / "launch_finetune.py")
        dataset = str(dataset_root or "")
        output = str(output_dir)
        steps = int(config.steps)
        batch = int(config.batch_size)
        save_steps = min(1000, steps)
        gpu = "" if gpu_id == "" else str(gpu_id)
        lines = [
            "set -e",
            f"DS={shlex.quote(dataset)}",
            'if [ ! -f "$DS/meta/modality.json" ] && [ -f "${DS}_gr00t/meta/modality.json" ]; then DS="${DS}_gr00t"; fi',
            'if [ ! -f "$DS/meta/modality.json" ]; then '
            'echo "GR00T N1.6 需要 LeRobot v2 数据集（含 meta/modality.json）；'
            '可用 Isaac-GR00T/scripts/lerobot_conversion/convert_v3_to_v2.py 转换。" >&2; exit 2; fi',
            f"test -f {shlex.quote(launcher)} || {{ echo 'Isaac-GR00T 仓库不存在：{repo}' >&2; exit 2; }}",
            f"test -d {shlex.quote(base_model)} || {{ echo 'GR00T 基础模型不存在：{base_model}' >&2; exit 2; }}",
            f"test -f {shlex.quote(modality_config)} || {{ echo 'GR00T 模态配置不存在：{modality_config}' >&2; exit 2; }}",
        ]
        if gpu:
            lines.append(f"export CUDA_VISIBLE_DEVICES={shlex.quote(gpu)}")
        lines.append(f"cd {shlex.quote(repo)}")
        lines.append(
            f"exec {shlex.quote(python_path)} gr00t/experiment/launch_finetune.py "
            f"--base-model-path {shlex.quote(base_model)} "
            f'--dataset-path "$DS" '
            f"--modality-config-path {shlex.quote(modality_config)} "
            "--embodiment-tag NEW_EMBODIMENT "
            f"--output-dir {shlex.quote(output)} "
            f"--max-steps {steps} --save-steps {save_steps} --save-total-limit 5 "
            f"--global-batch-size {batch} --num-gpus 1 --dataloader-num-workers 4"
        )
        inner = "\n".join(lines)
        remote_command = "bash -lc " + shlex.quote(inner)
        return CommandSpec(
            "/usr/bin/setsid",
            tuple(("ssh", *cls._ssh_options(server, tty=True), cls._target(server), remote_command)),
            remote=True,
        )

    @classmethod
    def build_training(
        cls,
        server: dict,
        local_environment: str,
        config: TrainingConfig,
        *,
        machine_profile: dict | None = None,
        runmon_task_name: str = "",
        gpu_id: str | int = "",
    ) -> CommandSpec:
        remote = cls._remote(server)
        if config.dataset_is_remote and not remote:
            raise ValueError("训练服务器上的数据集只能用于远程训练环境。")
        config, asset_checks = cls._resolve_model_assets(server, config)
        dataset_root = None
        output_dir = config.output_dir.strip()
        if remote:
            root = cls._remote_root(server)
            dataset_root = (
                str(_validate_remote_dataset_path(config.dataset_path))
                if config.dataset_is_remote
                else str(root / config.dataset_repo_id.strip())
            )
            if not output_dir:
                dataset_name = config.dataset_repo_id.rsplit("/", 1)[-1]
                output_dir = str(root / "outputs" / f"{dataset_name}_{MODEL_TYPES.get(config.model, 'model')}")
        if config.model == "GR00T N1.6":
            return cls._build_groot_training(
                server,
                config,
                dataset_root=dataset_root,
                output_dir=output_dir,
                gpu_id=gpu_id,
                machine_profile=machine_profile,
            )
        server_for_model = dict(server)
        server_for_model["python"] = _model_python_path(server, config.model)
        args = build_training_arguments(config, dataset_root=dataset_root, output_dir=output_dir)
        profile = machine_profile or server.get("machine_profile", server)
        train_runner = str(profile.get("train_runner", "")).strip()
        runmon_task_name = runmon_task_name or PurePosixPath(output_dir).name
        if gpu_id == "":
            gpu_id = profile.get("gpu_id", "")
        source_command = shlex.join((
            "python3", "-c", _CHECKPOINT_SOURCE_SCRIPT,
            dataset_root or str(validate_dataset(config.dataset_path, config.dataset_repo_id)),
            output_dir or config.output_dir or str(Path.home() / "outputs" / f"{config.dataset_repo_id.rsplit('/', 1)[-1]}_{MODEL_TYPES[config.model]}"),
            config.dataset_repo_id,
        ))
        inner = cls._runtime_command(
            server_for_model,
            local_environment,
            args,
            post_command=source_command,
            train_runner=train_runner,
            runmon_task_name=runmon_task_name,
            gpu_id=gpu_id,
        )
        if remote:
            dataset_info = shlex.quote(str(PurePosixPath(dataset_root) / "meta" / "info.json"))
            missing_dataset_message = (
                "训练服务器上找不到所选数据集目录或 meta/info.json。"
                if config.dataset_is_remote
                else "远端没有找到数据集，请先点击“上传数据”。"
            )
            uniformity_check = ""
            if config.model == "Diffusion":
                check_script = (
                    "import json,sys;"
                    "info=json.load(open(sys.argv[1],encoding='utf-8'));"
                    "shapes=[tuple(v.get('shape') or []) for k,v in info.get('features',{}).items() "
                    "if str(k).startswith('observation.images')];"
                    "sys.exit(0 if len(set(shapes)) <= 1 else 3)"
                )
                uniformity_check = (
                    f"python3 -c {shlex.quote(check_script)} {dataset_info} || "
                    "{ echo 'Diffusion 需要所有相机图像分辨率一致；请选择同分辨率派生数据集（例如 *_uniform）。' >&2; exit 3; }; "
                )
            inner = (
                f"if [ ! -f {dataset_info} ]; then "
                f"echo {shlex.quote(missing_dataset_message)} >&2; exit 2; fi; "
                + uniformity_check
                + "".join(asset_checks)
                + inner
            )
            remote_command = "bash -lc " + shlex.quote(inner)
            return CommandSpec(
                "/usr/bin/setsid",
                tuple(("ssh", *cls._ssh_options(server, tty=True), cls._target(server), remote_command)),
                remote=True,
            )
        return CommandSpec("/usr/bin/setsid", ("/bin/bash", "-lc", inner))

    @classmethod
    def build_upload(
        cls,
        server: dict,
        dataset_path: str,
        repo_id: str,
        *,
        dataset_is_remote: bool = False,
    ) -> CommandSpec:
        if not cls._remote(server):
            raise ValueError("本机训练不需要上传数据集。")
        if dataset_is_remote:
            raise ValueError("数据集已经位于训练服务器，无需上传。")
        dataset = validate_dataset(dataset_path, repo_id)
        remote_path = str(cls._remote_root(server) / repo_id.strip()) + "/"
        ssh_options = ["ssh", *cls._ssh_options(server)]
        return CommandSpec(
            "/usr/bin/setsid",
            (
                "rsync",
                "-a", "--mkpath", "--info=progress2", "-s", "-e", shlex.join(ssh_options),
                str(dataset) + "/", f"{cls._target(server)}:{remote_path}",
            ),
            remote=True,
        )

    @classmethod
    def build_remote_transfer(
        cls,
        source_server: dict,
        destination_server: dict,
        source_dataset_path: str,
        repo_id: str,
        *,
        destination_dataset_path: str = "",
    ) -> CommandSpec:
        """Stream an existing remote dataset to another host without local staging."""
        if not cls._remote(source_server) or not cls._remote(destination_server):
            raise ValueError("仿真数据跨机复制要求源和目标均为远程服务器。")
        source = _validate_remote_dataset_path(source_dataset_path)
        if not _REPO_ID_RE.fullmatch(repo_id.strip()):
            raise ValueError("数据集 ID 格式无效，请使用 namespace/dataset_name。")
        source_host = str(source_server.get("host", "")).strip().lower()
        target_host = str(destination_server.get("host", "")).strip().lower()
        if (
            source_host == target_host
            and cls._port(source_server) == cls._port(destination_server)
        ):
            raise ValueError("源和目标是同一服务器，请直接使用远程数据集。")

        if destination_dataset_path:
            raw_destination = destination_dataset_path.strip()
            if raw_destination == "~":
                destination_expression = '"$HOME"'
            elif raw_destination.startswith("~/"):
                relative = _validate_remote_dataset_path("/" + raw_destination[2:])
                destination_expression = '"$HOME"' + shlex.quote(str(relative))
            else:
                destination = _validate_remote_dataset_path(raw_destination)
                destination_expression = shlex.quote(str(destination))
        else:
            destination = cls._remote_root(destination_server) / repo_id.strip()
            destination_expression = shlex.quote(str(destination))
        source_script = (
            f"test -f {shlex.quote(str(source / 'meta' / 'info.json'))} "
            "|| { echo '仿真源数据不是有效的 LeRobot 数据集' >&2; exit 2; }; "
            f"exec tar -C {shlex.quote(str(source))} -cf - ."
        )
        destination_script = (
            f"destination={destination_expression}; "
            'test ! -e "$destination" '
            "|| { echo '训练端目标已存在；为保护已有数据，拒绝覆盖，请换目标路径' >&2; exit 7; }; "
            'mkdir -p "$destination" && '
            'exec tar -C "$destination" -xf -'
        )
        source_ssh = shlex.join((
            "ssh", *cls._ssh_options(source_server), cls._target(source_server),
            shlex.join(("bash", "-lc", source_script)),
        ))
        destination_ssh = shlex.join((
            "ssh", *cls._ssh_options(destination_server), cls._target(destination_server),
            shlex.join(("bash", "-lc", destination_script)),
        ))
        pipeline = f"set -o pipefail\n{source_ssh} | {destination_ssh}"
        return CommandSpec(
            "/usr/bin/setsid",
            ("/bin/bash", "-lc", pipeline),
            remote=True,
        )

    @classmethod
    def build_download(
        cls,
        server: dict,
        remote_path: str,
        local_destination: str,
    ) -> CommandSpec:
        if not cls._remote(server):
            raise ValueError("本机训练产物已经位于本地，无需下载。")
        remote = PurePosixPath(remote_path.strip())
        destination = Path(local_destination).expanduser()
        if not remote.is_absolute() or ".." in remote.parts:
            raise ValueError("远程模型目录必须是安全的绝对路径。")
        if not destination.is_dir():
            raise ValueError("请选择已存在的本地模型保存目录。")
        ssh_options = ["ssh", *cls._ssh_options(server)]
        return CommandSpec(
            "/usr/bin/setsid",
            (
                "rsync",
                "-a", "--info=progress2", "-s", "-e", shlex.join(ssh_options),
                f"{cls._target(server)}:{str(remote).rstrip('/')}/",
                str(destination.resolve()) + "/",
            ),
            remote=True,
        )


def _validate_remote_dataset_path(dataset_path: str) -> PurePosixPath:
    path = PurePosixPath(dataset_path.strip())
    if not path.is_absolute() or ".." in path.parts:
        raise ValueError("远程数据集路径必须是安全的绝对路径，且不能包含 ..。")
    return path
