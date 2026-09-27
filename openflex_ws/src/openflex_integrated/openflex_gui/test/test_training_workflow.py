import json
from pathlib import Path
import shlex
import subprocess
import tempfile
import unittest

from openflex_gui.training_workflow import (
    TrainingCommandBuilder,
    TrainingConfig,
    build_training_arguments,
)


class TrainingWorkflowTest(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.dataset = Path(self.temp_dir.name) / "pick cube"
        (self.dataset / "meta").mkdir(parents=True)
        (self.dataset / "meta" / "info.json").write_text(
            json.dumps({"codebase_version": "v2.1"}), encoding="utf-8"
        )

    def tearDown(self):
        self.temp_dir.cleanup()

    def _config(self, **overrides):
        values = {
            "dataset_path": str(self.dataset),
            "dataset_repo_id": "openflex/pick_cube",
            "model": "ACT",
            "steps": 1200,
            "batch_size": 8,
            "output_dir": str(Path(self.temp_dir.name) / "trained model"),
            "pretrained_path": "",
            "tokenizer_path": "",
        }
        values.update(overrides)
        return TrainingConfig(**values)

    def test_act_arguments_include_dataset_and_user_selected_training_values(self):
        args = build_training_arguments(self._config())

        self.assertIn(f"--dataset.root={self.dataset}", args)
        self.assertIn("--dataset.repo_id=openflex/pick_cube", args)
        self.assertIn("--policy.type=act", args)
        self.assertIn("--steps=1200", args)
        self.assertIn("--batch_size=8", args)
        self.assertIn(f"--output_dir={Path(self.temp_dir.name) / 'trained model'}", args)
        self.assertIn("--wandb.enable=false", args)

    def test_pi05_and_xvla_require_their_model_assets(self):
        with self.assertRaisesRegex(ValueError, "预训练模型"):
            build_training_arguments(self._config(model="Pi0.5"))
        with self.assertRaisesRegex(ValueError, "tokenizer"):
            build_training_arguments(
                self._config(model="XVLA", pretrained_path="/models/xvla")
            )

        xvla_args = build_training_arguments(
            self._config(
                model="XVLA",
                pretrained_path="/models/xvla",
                tokenizer_path="/models/bart",
            )
        )
        self.assertIn("--policy.path=/models/xvla", xvla_args)
        self.assertIn("--policy.tokenizer_name=/models/bart", xvla_args)

    def test_pi0_and_pi05_arguments_match_project_training_profiles(self):
        pi0_args = build_training_arguments(
            self._config(model="Pi0", pretrained_path="/models/pi0")
        )
        self.assertIn("--policy.type=pi0", pi0_args)
        self.assertIn("--policy.pretrained_path=/models/pi0", pi0_args)
        self.assertIn("--policy.max_state_dim=26", pi0_args)

        pi05_args = build_training_arguments(
            self._config(model="Pi0.5", pretrained_path="/models/pi05")
        )
        self.assertIn("--policy.type=pi05", pi05_args)
        self.assertIn("--policy.device=cuda", pi05_args)
        self.assertIn("--policy.scheduler_warmup_steps=2000", pi05_args)

    def test_training_builder_rejects_missing_local_model_assets(self):
        with self.assertRaisesRegex(ValueError, "预训练模型路径不存在"):
            TrainingCommandBuilder.build_training(
                {"name": "本机", "local": True}, "",
                self._config(model="Pi0", pretrained_path="~/missing-pi0-checkpoint"),
            )

    def test_remote_training_checks_model_assets_on_remote_host(self):
        server = {
            "name": "gpu", "host": "10.0.0.8", "user": "trainer",
            "port": 22, "remote_root": "/data/lerobot", "environment": "lerobot-xvla",
        }
        config = self._config(
            model="XVLA", pretrained_path="/models/xvla base", tokenizer_path="/models/bart",
        )

        command = TrainingCommandBuilder.build_training(server, "", config)

        self.assertIn("[ ! -e", command.arguments[-1])
        self.assertIn("/models/xvla base", command.arguments[-1])
        self.assertIn("/models/bart", command.arguments[-1])
        with self.assertRaisesRegex(ValueError, "远程预训练模型路径必须是绝对路径"):
            TrainingCommandBuilder.build_training(
                server, "", self._config(model="Pi0", pretrained_path="models/pi0")
            )

    def test_rejects_invalid_repo_id_and_non_lerobot_directory(self):
        with self.assertRaisesRegex(ValueError, "数据集 ID"):
            build_training_arguments(self._config(dataset_repo_id="../bad"))

        (self.dataset / "meta" / "info.json").unlink()
        with self.assertRaisesRegex(ValueError, "LeRobot"):
            build_training_arguments(self._config())

    def test_training_command_uses_user_values_and_quotes_paths(self):
        config = self._config()
        command = TrainingCommandBuilder.build_training(
            {"name": "本机", "local": True}, "", config
        )

        self.assertEqual(command.program, "/usr/bin/setsid")
        shell_args = shlex.split(command.arguments[-1])
        self.assertEqual(shell_args[0], "TRAIN_BIN=$(command -v lerobot-train)")
        self.assertIn(f"--dataset.root={self.dataset}", shell_args)
        self.assertIn(f"--output_dir={config.output_dir}", shell_args)
        self.assertIn("--policy.type=act", shell_args)

    def test_remote_upload_uses_configured_destination_and_validates_port(self):
        server = {
            "name": "gpu",
            "host": "10.0.0.8",
            "user": "trainer",
            "port": 2222,
            "remote_root": "/data/lerobot",
        }
        command = TrainingCommandBuilder.build_upload(
            server, str(self.dataset), "openflex/pick_cube"
        )

        self.assertEqual(command.program, "/usr/bin/setsid")
        self.assertEqual(command.arguments[0], "rsync")
        self.assertIn("trainer@10.0.0.8:/data/lerobot/openflex/pick_cube/", command.arguments)
        self.assertIn("-s", command.arguments)
        with self.assertRaisesRegex(ValueError, "SSH 端口"):
            TrainingCommandBuilder.build_upload(
                {**server, "port": 70000}, str(self.dataset), "openflex/pick_cube"
            )

    def test_remote_simulation_dataset_streams_to_a_different_training_server_safely(self):
        simulation_server = {
            "name": "6000 Ada", "host": "100.100.2.30", "user": "simuser",
            "port": 22, "key_path": "/keys/sim", "remote_root": "/sim/lerobot",
        }
        training_server = {
            "name": "A100", "host": "172.28.62.17", "user": "trainer",
            "port": 22, "key_path": "/keys/a100",
            "remote_root": "/nvme3/data_wyh/datasets/lerobot",
        }

        command = TrainingCommandBuilder.build_remote_transfer(
            simulation_server,
            training_server,
            "/sim/lerobot/pick cube",
            "openflex/pick_cube",
        )

        self.assertEqual(command.program, "/usr/bin/setsid")
        self.assertEqual(command.arguments[:2], ("/bin/bash", "-lc"))
        script = command.arguments[2]
        self.assertIn("simuser@100.100.2.30", script)
        self.assertIn("trainer@172.28.62.17", script)
        self.assertIn("/keys/sim", script)
        self.assertIn("/keys/a100", script)
        self.assertIn("/sim/lerobot/pick cube/meta/info.json", script)
        self.assertIn("/nvme3/data_wyh/datasets/lerobot/openflex/pick_cube", script)
        self.assertIn("tar -C", script)
        self.assertIn("set -o pipefail", script)
        self.assertNotIn("rm -rf", script)
        syntax = subprocess.run(
            ["bash", "-n", "-c", script], text=True, capture_output=True, check=False
        )
        self.assertEqual(syntax.returncode, 0, syntax.stderr)

    def test_remote_transfer_rejects_unsafe_path_and_same_host_copy(self):
        source = {
            "name": "sim", "host": "100.100.2.30", "user": "simuser",
            "port": 22, "remote_root": "/sim/lerobot",
        }
        target = {
            "name": "train", "host": "172.28.62.17", "user": "trainer",
            "port": 22, "remote_root": "/data/lerobot",
        }

        with self.assertRaisesRegex(ValueError, "绝对路径"):
            TrainingCommandBuilder.build_remote_transfer(
                source, target, "../dataset", "openflex/pick_cube"
            )
        with self.assertRaisesRegex(ValueError, "同一服务器"):
            TrainingCommandBuilder.build_remote_transfer(
                source, {**source, "name": "same host"}, "/sim/lerobot/pick_cube",
                "openflex/pick_cube",
            )

    def test_remote_training_can_use_dataset_already_on_the_training_host(self):
        server = {
            "name": "sim-gpu", "host": "100.100.2.30", "user": "trainer",
            "port": 22, "remote_root": "/home/trainer/datasets",
            "python": "/home/trainer/.conda/envs/lerobot/bin/python",
        }
        remote_dataset = "/home/trainer/openflex_all/datasets/lerobot/pick_cube"
        config = self._config(dataset_path=remote_dataset, dataset_is_remote=True)

        command = TrainingCommandBuilder.build_training(server, "", config)
        script = command.arguments[-1]

        self.assertIn("/home/trainer/openflex_all/datasets/lerobot/pick_cube/meta/info.json", script)
        self.assertIn("--dataset.root=/home/trainer/openflex_all/datasets/lerobot/pick_cube", script)
        self.assertNotIn("远端没有找到数据集，请先点击", script)

    def test_remote_dataset_paths_must_be_absolute_safe_and_cannot_be_uploaded(self):
        server = {
            "name": "sim-gpu", "host": "100.100.2.30", "user": "trainer",
            "port": 22, "remote_root": "/home/trainer/datasets",
        }
        with self.assertRaisesRegex(ValueError, "远程数据集路径"):
            TrainingCommandBuilder.build_training(
                server, "", self._config(dataset_path="../dataset", dataset_is_remote=True)
            )
        with self.assertRaisesRegex(ValueError, "已经位于训练服务器"):
            TrainingCommandBuilder.build_upload(
                server, str(self.dataset), "openflex/pick_cube", dataset_is_remote=True
            )

    def test_remote_training_uses_profile_environment_and_uploaded_dataset_path(self):
        server = {
            "name": "gpu",
            "host": "10.0.0.8",
            "user": "trainer",
            "port": 2222,
            "remote_root": "/data/lerobot",
            "environment": "lerobot-act",
        }
        command = TrainingCommandBuilder.build_training(server, "", self._config())

        self.assertEqual(command.program, "/usr/bin/setsid")
        self.assertEqual(command.arguments[0], "ssh")
        remote_command = command.arguments[-1]
        self.assertIn("/data/lerobot/openflex/pick_cube/meta/info.json", remote_command)
        self.assertIn('exec "$CONDA_BIN" run --no-capture-output -n lerobot-act', remote_command)
        self.assertIn("--policy.type=act", remote_command)

    def test_environment_check_validates_lerobot_runtime_and_remote_rsync(self):
        local = TrainingCommandBuilder.build_environment_check(
            {"name": "本机", "local": True}, "lerobot-act"
        )
        self.assertEqual(local.program, "/usr/bin/setsid")
        self.assertIn('exec "$CONDA_BIN" run --no-capture-output -n lerobot-act', local.arguments[-1])
        self.assertIn("torchrun", local.arguments[-1])
        self.assertIn("lerobot-train", local.arguments[-1])
        self.assertIn("lerobot-train --help", local.arguments[-1])
        self.assertIn("LeRobot 训练 CLI 初始化失败", local.arguments[-1])

        remote = TrainingCommandBuilder.build_environment_check({
            "name": "gpu", "host": "10.0.0.8", "user": "trainer",
            "port": 22, "environment": "lerobot-act",
        })
        self.assertEqual(remote.arguments[0], "ssh")
        self.assertIn("command -v rsync", remote.arguments[-1])
        self.assertIn("lerobot-train --help", remote.arguments[-1])
        remote_shell = shlex.split(remote.arguments[-1])[-1]
        syntax = subprocess.run(
            ["bash", "-n"], input=remote_shell, text=True, capture_output=True, check=False
        )
        self.assertEqual(syntax.returncode, 0, syntax.stderr)

    def test_remote_conda_environment_finds_miniforge_when_login_path_omits_conda(self):
        remote = TrainingCommandBuilder.build_environment_check({
            "name": "a100", "host": "172.28.62.17", "user": "trainer",
            "port": 22, "environment": "lerobot",
        })
        script = remote.arguments[-1]

        self.assertIn('"$HOME/miniforge3/bin/conda"', script)
        self.assertIn('command -v conda', script)
        self.assertIn('CONDA_BIN', script)
        self.assertIn('exec "$CONDA_BIN" run --no-capture-output -n lerobot', script)


if __name__ == "__main__":
    unittest.main()
