import importlib.util
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
AGENT_PATH = ROOT / "bin" / "jumpos-agent.py"

spec = importlib.util.spec_from_file_location("jumpos_agent", str(AGENT_PATH))
jumpos_agent = importlib.util.module_from_spec(spec)
spec.loader.exec_module(jumpos_agent)


class JumpOSAgentTests(unittest.TestCase):
    def test_allowed_tools_strict(self):
        self.assertEqual(
            jumpos_agent.ALLOWED_TOOLS,
            {"jumpos_sysinfo", "jumpos_list_disks", "jumpos_plan", "jumpos_apply"},
        )
        with self.assertRaises(ValueError):
            jumpos_agent.build_ctl_argv("jumpos-ctl", "bash", {"cmd": "rm -rf /"})

    def test_build_ctl_argv_mapping(self):
        argv, real = jumpos_agent.build_ctl_argv("/opt/jumpos/bin/jumpos-ctl", "jumpos_plan", {
            "disk": "/dev/vda",
            "distro": "ubuntu",
            "hostname": "lab-box",
            "username": "tung",
            "efi_mb": 512,
        })
        self.assertFalse(real)
        self.assertIn("plan", argv)
        self.assertIn("--distro", argv)
        self.assertIn("ubuntu", argv)
        self.assertIn("/dev/vda", argv)
        self.assertIn("lab-box", argv)

        argv_dry, real_dry = jumpos_agent.build_ctl_argv("/opt/jumpos/bin/jumpos-ctl", "jumpos_apply", {
            "plan_path": "/tmp/p.json",
            "confirm": "vda",
            "dry_run": True,
        })
        self.assertFalse(real_dry)
        self.assertIn("--dry-run", argv_dry)

        argv_real, real_flag = jumpos_agent.build_ctl_argv("/opt/jumpos/bin/jumpos-ctl", "jumpos_apply", {
            "plan_path": "/tmp/p.json",
            "confirm": "vda",
            "dry_run": False,
        })
        self.assertTrue(real_flag)
        self.assertNotIn("--dry-run", argv_real)

    def test_safety_gate_blocks_wrong_confirmation(self):
        with tempfile.TemporaryDirectory() as tmp:
            plan_path = Path(tmp) / "plan.json"
            plan_path.write_text(json.dumps({
                "target_disk": "/dev/vda",
                "target_disk_name": "vda",
                "target_disk_size_human": "25.0 GiB",
                "target_disk_model": "VirtIO",
                "confirm_token": "vda",
                "hostname": "lab",
                "username": "tung",
            }), encoding="utf-8")

            ok, _ = jumpos_agent.human_safety_gate(str(plan_path), "sda", input_fn=lambda _: "CONFIRM sda")
            self.assertFalse(ok)

            ok, _ = jumpos_agent.human_safety_gate(str(plan_path), "vda", input_fn=lambda _: "yes")
            self.assertFalse(ok)

            ok, _ = jumpos_agent.human_safety_gate(str(plan_path), "vda", input_fn=lambda _: "CONFIRM vda")
            self.assertTrue(ok)

    def test_run_turn_tool_loop_and_gate_cancel(self):
        with tempfile.TemporaryDirectory() as tmp:
            plan_path = Path(tmp) / "plan.json"
            plan_path.write_text(json.dumps({
                "target_disk": "/dev/vda",
                "target_disk_name": "vda",
                "confirm_token": "vda",
                "hostname": "lab",
                "username": "tung",
            }), encoding="utf-8")

            responses = [
                {
                    "choices": [{
                        "message": {
                            "role": "assistant",
                            "content": "",
                            "tool_calls": [{
                                "id": "tc1",
                                "type": "function",
                                "function": {
                                    "name": "jumpos_apply",
                                    "arguments": json.dumps({
                                        "plan_path": str(plan_path),
                                        "confirm": "vda",
                                        "dry_run": False,
                                    }),
                                },
                            }],
                        }
                    }]
                },
                {
                    "choices": [{
                        "message": {
                            "role": "assistant",
                            "content": "Cancelled because you did not confirm.",
                        }
                    }]
                },
            ]
            it = iter(responses)
            messages = [{"role": "system", "content": "rules"}, {"role": "user", "content": "go"}]
            with mock.patch("subprocess.run") as m_run:
                reply, executed = jumpos_agent.run_turn(
                    messages=messages,
                    base_url="http://example.invalid/v1",
                    api_key="test",
                    model="mock",
                    ctl_bin="jumpos-ctl",
                    input_fn=lambda _: "",  # user presses Enter to cancel
                    llm_fn=lambda **_: next(it),
                )
                m_run.assert_not_called()
            self.assertEqual(len(executed), 1)
            self.assertTrue(executed[0]["result"]["cancelled_by_user"])
            self.assertIn("Cancelled", reply)

    def test_load_system_prompt_includes_prompt_md(self):
        prompt = jumpos_agent.load_system_prompt(str(ROOT / "PROMPT.md"))
        self.assertIn("JumpOS Technician", prompt)
        self.assertIn("jumpos_apply", prompt)

    def test_default_timeout_is_60(self):
        import inspect
        self.assertEqual(inspect.signature(jumpos_agent.chat_completions).parameters["timeout"].default, 60)
        self.assertEqual(inspect.signature(jumpos_agent.run_turn).parameters["timeout"].default, 60)

    def test_slash_commands_hot_swap(self):
        state = {"base_url": "https://openrouter.ai/api/v1", "model": "old-model", "api_key": "old-key"}
        self.assertFalse(jumpos_agent.handle_slash_command("hello world", state))
        self.assertTrue(jumpos_agent.handle_slash_command("/help", state))

        self.assertTrue(jumpos_agent.handle_slash_command("/model new-model", state))
        self.assertEqual(state["model"], "new-model")

        self.assertTrue(
            jumpos_agent.handle_slash_command("/key", state, getpass_fn=lambda _: "new-secret")
        )
        self.assertEqual(state["api_key"], "new-secret")

        self.assertTrue(
            jumpos_agent.handle_slash_command(
                "/provider",
                state,
                setup_fn=lambda: ("https://api.deepseek.com/v1", "deepseek-chat", "ds-key"),
            )
        )
        self.assertEqual(state["base_url"], "https://api.deepseek.com/v1")
        self.assertEqual(state["model"], "deepseek-chat")
        self.assertEqual(state["api_key"], "ds-key")

    def test_gemini_preset_and_keep_partitions_args(self):
        self.assertIn("gemini", jumpos_agent.PROVIDERS)
        self.assertIn("generativelanguage.googleapis.com", jumpos_agent.PROVIDERS["gemini"]["base_url"])
        argv, real = jumpos_agent.build_ctl_argv("/opt/jumpos/bin/jumpos-ctl", "jumpos_plan", {
            "disk": "/dev/sda",
            "mode": "keep-partitions",
            "efi_part": "/dev/sda1",
            "root_part": "/dev/sda5",
        })
        self.assertFalse(real)
        self.assertIn("--mode", argv)
        self.assertIn("keep-partitions", argv)
        self.assertIn("--efi-part", argv)
        self.assertIn("/dev/sda1", argv)
        self.assertIn("--root-part", argv)
        self.assertIn("/dev/sda5", argv)


if __name__ == "__main__":
    unittest.main()
