import json
import shlex
import unittest

from openflex_gui.isaaclab_worker_workflow import IsaacLabWorkerCommandBuilder


class IsaacLabWorkerCommandBuilderTest(unittest.TestCase):
    def setUp(self):
        self.profile = {
            "id": "local",
            "local": True,
            "repo_root": "/workspace/MRS ROBOT_sim",
            "isaac_lab_python": "/opt/isaac lab/python.sh",
            "host": "",
            "user": "",
            "port": 22,
            "key_path": "",
        }
        self.config = {
            "schema_version": 1,
            "session_id": "session-test",
            "simulation_repo_root": self.profile["repo_root"],
            "isaac_lab_python": self.profile["isaac_lab_python"],
            "scene_id": "flat_navigation",
            "task_id": "navigation_to_goal",
        }

    def test_local_command_runs_the_worker_module_with_the_frozen_config(self):
        command = IsaacLabWorkerCommandBuilder.build(
            self.profile, self.config, preflight_only=True
        )

        self.assertEqual(command.program, "env")
        self.assertIn("MRS_ROBOT_SIM_ROOT=/workspace/MRS ROBOT_sim", command.arguments)
        self.assertIn("/opt/isaac lab/python.sh", command.arguments)
        self.assertIn("mrs_robot_lab.worker_cli", command.arguments)
        self.assertIn("--preflight-only", command.arguments)
        config_json = command.arguments[command.arguments.index("--config-json") + 1]
        self.assertEqual(json.loads(config_json), self.config)
        pythonpath = command.arguments[
            next(i for i, value in enumerate(command.arguments) if value.startswith("PYTHONPATH="))
        ]
        self.assertIn("isaaclab_ext/src", pythonpath)
        self.assertIn("openflex_isaac_contract", pythonpath)
        self.assertIn("sim_runtime/teleoperation/src", pythonpath)

    def test_remote_command_uses_ssh_tunnel_and_quoted_paths(self):
        profile = dict(
            self.profile,
            id="remote",
            local=False,
            host="100.100.2.30",
            user="robot",
            repo_root="/home/robot/MRS ROBOT_sim",
            isaac_lab_python="/home/robot/Isaac Lab/python.sh",
        )
        config = dict(
            self.config,
            simulation_repo_root=profile["repo_root"],
            isaac_lab_python=profile["isaac_lab_python"],
        )
        command = IsaacLabWorkerCommandBuilder.build(
            profile, config, api_port=24105
        )

        self.assertEqual(command.program, "ssh")
        self.assertIn("-L", command.arguments)
        self.assertIn("127.0.0.1:24105:127.0.0.1:24105", command.arguments)
        self.assertIn("robot@100.100.2.30", command.arguments)
        remote_command = shlex.split(command.arguments[-1])
        remote_script = remote_command[-1]
        self.assertIn("cd '/home/robot/MRS ROBOT_sim'", remote_script)
        self.assertIn("mrs_robot_lab.worker_cli", remote_script)
        self.assertIn("--api-port 24105", remote_script)
        self.assertNotIn("--preflight-only", remote_script)

    def test_missing_interpreter_or_remote_target_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "Isaac Lab Python"):
            IsaacLabWorkerCommandBuilder.build(
                dict(self.profile, isaac_lab_python=""), self.config
            )
        with self.assertRaisesRegex(ValueError, "SSH 主机"):
            remote_profile = dict(
                self.profile,
                local=False,
                host="",
                user="robot",
            )
            remote_config = dict(
                self.config,
                simulation_repo_root=remote_profile["repo_root"],
                isaac_lab_python=remote_profile["isaac_lab_python"],
            )
            IsaacLabWorkerCommandBuilder.build(
                remote_profile, remote_config
            )


if __name__ == "__main__":
    unittest.main()
