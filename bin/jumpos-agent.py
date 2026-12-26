#!/usr/bin/env python3
"""
jumpos-agent.py: Ultra-lightweight safe AI Technician CLI for JumpOS.

- Uses ONLY Python 3 standard library (no pip installs, zero external deps).
- Speaks standard OpenAI Chat Completions API with Function/Tool Calling
  (compatible with DeepSeek, OpenRouter, NVIDIA NIM, OpenAI, Ollama, vLLM, etc.).
- Automatically loads PROMPT.md as the system prompt.
- Strictly restricts the AI to ONLY `jumpos-ctl` subcommands:
    sysinfo, list-disks, plan, apply
  (NO generic bash/shell/file-write tool is ever exposed to the model.)
- Enforces an out-of-band human confirmation [SAFETY GATE] in Python before
  executing a real (non-dry-run) `jumpos-ctl apply`.
- Inherits terminal stdio during `jumpos-ctl apply` so user passwords are
  entered directly via getpass and never pass through the LLM context.
"""

from __future__ import annotations

import argparse
import getpass
import json
import os
import shutil
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

VERSION = "0.2.0"
MAX_TOOL_ROUNDS = 12
DEFAULT_PROMPT_CANDIDATES = (
    Path("/opt/jumpos/PROMPT.md"),
    Path(__file__).resolve().parents[1] / "PROMPT.md",
    Path.cwd() / "PROMPT.md",
)

PROVIDERS: Dict[str, Dict[str, str]] = {
    "openrouter": {
        "label": "OpenRouter (supports free models)",
        "base_url": "https://openrouter.ai/api/v1",
        "model": "deepseek/deepseek-chat-v3-0324:free",
        "env_key": "OPENROUTER_API_KEY",
    },
    "deepseek": {
        "label": "DeepSeek API",
        "base_url": "https://api.deepseek.com/v1",
        "model": "deepseek-chat",
        "env_key": "DEEPSEEK_API_KEY",
    },
    "nvidia": {
        "label": "NVIDIA NIM API",
        "base_url": "https://integrate.api.nvidia.com/v1",
        "model": "nvidia/nemotron-3.5-lightning-30b-a3b",
        "env_key": "NVIDIA_API_KEY",
    },
    "openai": {
        "label": "OpenAI API",
        "base_url": "https://api.openai.com/v1",
        "model": "gpt-4.1-mini",
        "env_key": "OPENAI_API_KEY",
    },
    "gemini": {
        "label": "Google AI Studio (Gemini OpenAI-compatible, free tier)",
        "base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
        "model": "gemini-2.5-flash",
        "env_key": "GEMINI_API_KEY",
    },
    "custom": {
        "label": "Custom / Local (Ollama, vLLM, OpenAI-compatible gateway)",
        "base_url": "http://127.0.0.1:11434/v1",
        "model": "qwen2.5:7b",
        "env_key": "JUMPOS_API_KEY",
    },
}

TOOLS: List[Dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "jumpos_sysinfo",
            "description": "Inspect CPU, RAM, UEFI/BIOS boot mode, kernel, power/battery status, and root privilege via `jumpos-ctl sysinfo`.",
            "parameters": {
                "type": "object",
                "properties": {},
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "jumpos_list_disks",
            "description": "List all block devices and show which disks are protected (live/boot/root/too small) via `jumpos-ctl list-disks`.",
            "parameters": {
                "type": "object",
                "properties": {},
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "jumpos_plan",
            "description": "Generate a safe dry-run GPT + EFI + ext4 install plan JSON (zero disk writes) via `jumpos-ctl plan`. Supports alpine, ubuntu (24.04 LTS noble), and arch (Arch Linux).",
            "parameters": {
                "type": "object",
                "properties": {
                    "disk": {
                        "type": "string",
                        "description": "Exact target disk path from jumpos_list_disks, e.g. /dev/sda or /dev/vda.",
                    },
                    "distro": {
                        "type": "string",
                        "enum": ["alpine", "ubuntu", "arch"],
                        "description": "Operating system to install: 'alpine' (default, ultra-light), 'ubuntu' (Ubuntu 24.04 LTS noble), or 'arch' (Arch Linux rolling).",
                    },
                    "release": {
                        "type": "string",
                        "description": "Optional distro release (e.g. 'noble' for Ubuntu).",
                    },
                    "hostname": {
                        "type": "string",
                        "description": "Hostname for the installed system (default: jumpos-box).",
                    },
                    "username": {
                        "type": "string",
                        "description": "Non-root username for the installed system (default: user).",
                    },
                    "timezone": {
                        "type": "string",
                        "description": "IANA timezone name (default: UTC).",
                    },
                    "efi_mb": {
                        "type": "integer",
                        "description": "EFI partition size in MiB (256-2048, default: 512).",
                    },
                    "out": {
                        "type": "string",
                        "description": "Output JSON plan path (default: /tmp/jumpos-plan.json).",
                    },
                    "mode": {
                        "type": "string",
                        "enum": ["full-disk", "keep-partitions"],
                        "description": "Install mode: 'full-disk' (default, erases entire disk) or 'keep-partitions' (preserves existing EFI/Windows/D: partitions and formats only root_part).",
                    },
                    "efi_part": {
                        "type": "string",
                        "description": "Existing FAT32 EFI partition path (required when mode='keep-partitions'), e.g. /dev/sda1.",
                    },
                    "root_part": {
                        "type": "string",
                        "description": "Existing target Linux root partition path to format (required when mode='keep-partitions'), e.g. /dev/sda5.",
                    },
                },
                "required": ["disk"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "jumpos_apply",
            "description": (
                "Execute a previously generated install plan via `jumpos-ctl apply`. "
                "When dry_run is false, this ERASES ALL DATA on the target disk! "
                "NEVER call with dry_run=false until the user has explicitly confirmed the exact disk name in chat."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "plan_path": {
                        "type": "string",
                        "description": "Path to saved plan JSON (default: /tmp/jumpos-plan.json).",
                    },
                    "confirm": {
                        "type": "string",
                        "description": "Exact target disk name (e.g. 'vda', NOT '/dev/vda').",
                    },
                    "dry_run": {
                        "type": "boolean",
                        "description": "If true, simulate apply with zero disk writes.",
                    },
                },
                "required": ["confirm"],
                "additionalProperties": False,
            },
        },
    },
]

ALLOWED_TOOLS = {t["function"]["name"] for t in TOOLS}


def find_jumpos_ctl() -> str:
    found = shutil.which("jumpos-ctl")
    if found:
        return found
    for candidate in (
        Path("/opt/jumpos/bin/jumpos-ctl"),
        Path(__file__).resolve().parent / "jumpos-ctl",
    ):
        if candidate.exists():
            return str(candidate)
    raise RuntimeError("jumpos-ctl not found in PATH or /opt/jumpos/bin/jumpos-ctl.")


def load_system_prompt(prompt_path: Optional[str]) -> str:
    if prompt_path:
        p = Path(prompt_path)
        if not p.exists():
            raise FileNotFoundError(f"Prompt file not found: {p}")
        base = p.read_text(encoding="utf-8")
    else:
        base = ""
        for p in DEFAULT_PROMPT_CANDIDATES:
            if p.exists():
                base = p.read_text(encoding="utf-8")
                break
        if not base:
            raise FileNotFoundError("Could not find PROMPT.md. Pass --prompt /path/to/PROMPT.md.")
    extra = (
        "\n\n## Runtime Tool Interface\n"
        "- You do NOT have raw shell access. Use ONLY the provided functions: "
        "`jumpos_sysinfo`, `jumpos_list_disks`, `jumpos_plan`, `jumpos_apply`.\n"
        "- Before calling `jumpos_apply` with `dry_run=false`, always present the exact plan "
        "and wait for the user to reply confirming the exact disk name (e.g. `CONFIRM vda`).\n"
        "- Passwords are collected interactively by `jumpos-ctl apply` directly in the terminal; "
        "never ask the user to type passwords into this chat.\n"
    )
    return base.strip() + extra


def chat_completions(
    base_url: str,
    api_key: str,
    model: str,
    messages: List[Dict[str, Any]],
    tools: List[Dict[str, Any]],
    timeout: int = 60,
) -> Dict[str, Any]:
    url = base_url.rstrip("/") + "/chat/completions"
    payload = {
        "model": model,
        "messages": messages,
        "tools": tools,
        "tool_choice": "auto",
        "temperature": 0.1,
    }
    data = json.dumps(payload).encode("utf-8")
    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json",
        "User-Agent": f"jumpos-agent/{VERSION}",
    }
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    if "openrouter.ai" in base_url:
        headers.setdefault("HTTP-Referer", "https://github.com/jumpos/jumpos")
        headers.setdefault("X-Title", "JumpOS Technician")

    req = urllib.request.Request(url, data=data, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")[:800]
        raise RuntimeError(f"LLM API HTTP {exc.code}: {body}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"LLM API connection error: {exc.reason}") from exc
    except TimeoutError as exc:
        raise RuntimeError(f"LLM API timed out after {timeout}s.") from exc


def build_ctl_argv(ctl_bin: str, tool_name: str, args: Dict[str, Any]) -> Tuple[List[str], bool]:
    """Validate tool call & map strictly to a `jumpos-ctl` argv list.

    Returns (argv, is_real_apply).
    """
    if tool_name not in ALLOWED_TOOLS:
        raise ValueError(f"Forbidden tool: {tool_name!r}")
    if not isinstance(args, dict):
        raise ValueError("Tool arguments must be a JSON object.")

    # Use python3 explicitly if ctl_bin is not directly executable (e.g. Windows tests)
    prefix = [sys.executable, ctl_bin] if os.name == "nt" else [ctl_bin]

    if tool_name == "jumpos_sysinfo":
        return prefix + ["sysinfo"], False

    if tool_name == "jumpos_list_disks":
        return prefix + ["list-disks"], False

    if tool_name == "jumpos_plan":
        disk = str(args.get("disk") or "").strip()
        if not disk:
            raise ValueError("jumpos_plan requires 'disk'.")
        argv = prefix + ["plan", "--disk", disk]
        if args.get("distro"):
            argv += ["--distro", str(args["distro"]).strip().lower()]
        if args.get("release"):
            argv += ["--release", str(args["release"]).strip()]
        if args.get("hostname"):
            argv += ["--hostname", str(args["hostname"]).strip()]
        if args.get("username"):
            argv += ["--username", str(args["username"]).strip()]
        if args.get("timezone"):
            argv += ["--timezone", str(args["timezone"]).strip()]
        if args.get("efi_mb") is not None:
            argv += ["--efi-mb", str(int(args["efi_mb"]))]
        if args.get("out"):
            argv += ["--out", str(args["out"]).strip()]
        if args.get("mode"):
            argv += ["--mode", str(args["mode"]).strip().lower()]
        if args.get("efi_part"):
            argv += ["--efi-part", str(args["efi_part"]).strip()]
        if args.get("root_part"):
            argv += ["--root-part", str(args["root_part"]).strip()]
        return argv, False

    if tool_name == "jumpos_apply":
        confirm = str(args.get("confirm") or "").strip()
        if not confirm:
            raise ValueError("jumpos_apply requires 'confirm' (exact disk name).")
        plan_path = str(args.get("plan_path") or "/tmp/jumpos-plan.json").strip()
        dry_run_raw = args.get("dry_run", False)
        dry_run = dry_run_raw is True or str(dry_run_raw).strip().lower() == "true"
        argv = prefix + ["apply", "--plan", plan_path, "--confirm", confirm]
        if dry_run:
            argv.append("--dry-run")
        return argv, (not dry_run)

    raise ValueError(f"Unhandled tool: {tool_name!r}")


def human_safety_gate(plan_path: str, confirm: str, input_fn: Callable[[str], str] = input) -> Tuple[bool, str]:
    """Deterministic out-of-band confirmation before erasing a disk."""
    try:
        plan = json.loads(Path(plan_path).read_text(encoding="utf-8"))
    except Exception as exc:
        return False, f"Cannot read plan file {plan_path}: {exc}"

    expected = str(plan.get("confirm_token") or plan.get("target_disk_name") or "")
    disk_path = str(plan.get("target_disk") or f"/dev/{expected}")
    size_human = str(plan.get("target_disk_size_human") or "unknown")
    model = str(plan.get("target_disk_model") or "unknown")

    if not expected or confirm != expected:
        return False, (
            f"Confirmation token mismatch: model sent {confirm!r}, "
            f"plan expects {expected!r}. Refusing to apply."
        )

    mode = str(plan.get("mode") or "full-disk")
    expected_phrase = f"CONFIRM {expected}"
    print("\n" + "!" * 56)
    if mode == "keep-partitions":
        print("  [SAFETY GATE] CONFIRM PARTITION FORMAT (KEEP-PARTITIONS)")
        print(f"  Target part : {plan['partitions'][1]['path']} (disk {disk_path}, {size_human}, {model})")
        print(f"  Preserved   : EFI {plan['partitions'][0]['path']} + all other partitions untouched")
        print("  WARNING     : ALL DATA ON THE TARGET ROOT PARTITION WILL BE ERASED!")
    else:
        print("  [SAFETY GATE] CONFIRM FULL DISK ERASE")
        print(f"  Target disk : {disk_path} ({size_human}, {model})")
        print("  WARNING     : ALL DATA ON THIS DISK WILL BE PERMANENTLY ERASED!")
    print(f"  Plan file   : {plan_path}")
    print(f"  Hostname    : {plan.get('hostname')} | User: {plan.get('username')}")
    print("!" * 56)
    try:
        typed = input_fn(f"Type '{expected_phrase}' to proceed (Enter to cancel): ").strip()
    except (EOFError, KeyboardInterrupt):
        return False, "Cancelled by user at safety gate."
    if typed != expected_phrase:
        return False, f"Cancelled at safety gate (got {typed!r}, expected {expected_phrase!r})."
    return True, "Confirmed by user."


def execute_tool(
    ctl_bin: str,
    tool_name: str,
    raw_args: str,
    input_fn: Callable[[str], str] = input,
    dry_run_only: bool = False,
) -> Dict[str, Any]:
    try:
        parsed_args = json.loads(raw_args) if raw_args else {}
    except json.JSONDecodeError as exc:
        return {"ok": False, "error": f"Invalid JSON arguments: {exc}"}

    try:
        argv, is_real_apply = build_ctl_argv(ctl_bin, tool_name, parsed_args)
    except Exception as exc:
        return {"ok": False, "error": str(exc)}

    print(f"\n[tool] {tool_name}({json.dumps(parsed_args, ensure_ascii=False)})", flush=True)

    if is_real_apply:
        if dry_run_only:
            return {"ok": False, "error": "Real apply blocked (--dry-run-only mode is active)."}
        plan_path = str(parsed_args.get("plan_path") or "/tmp/jumpos-plan.json").strip()
        confirm = str(parsed_args.get("confirm") or "").strip()
        approved, reason = human_safety_gate(plan_path, confirm, input_fn=input_fn)
        if not approved:
            print(f"[safety-gate] BLOCKED: {reason}")
            return {"ok": False, "cancelled_by_user": True, "error": reason}
        # Inherit stdio so `getpass.getpass()` prompts the human directly without exposing passwords to the AI.
        print("[tool] Running jumpos-ctl apply (interactive stdio)...", flush=True)
        proc = subprocess.run(argv, shell=False)
        log_tail = ""
        log_file = Path("/tmp/jumpos-apply.log")
        if proc.returncode != 0 and log_file.exists():
            try:
                log_tail = log_file.read_text(encoding="utf-8", errors="replace").strip()[-1500:]
            except OSError:
                log_tail = ""
        result: Dict[str, Any] = {
            "ok": proc.returncode == 0,
            "returncode": proc.returncode,
            "note": (
                "Install completed successfully. Output was shown directly to the user."
                if proc.returncode == 0
                else "Install failed. Report the exact error below truthfully — do NOT invent causes or auto-retry."
            ),
        }
        if log_tail:
            result["error_log_tail"] = log_tail
        return result

    proc = subprocess.run(argv, shell=False, capture_output=True, text=True)
    return {
        "ok": proc.returncode == 0,
        "returncode": proc.returncode,
        "stdout": proc.stdout[:12000],
        "stderr": proc.stderr[:4000],
    }


def run_turn(
    messages: List[Dict[str, Any]],
    base_url: str,
    api_key: str,
    model: str,
    ctl_bin: str,
    timeout: int = 60,
    dry_run_only: bool = False,
    input_fn: Callable[[str], str] = input,
    llm_fn: Callable[..., Dict[str, Any]] = chat_completions,
) -> Tuple[str, List[Dict[str, Any]]]:
    """Send current conversation to LLM, executing allowed `jumpos-ctl` tool calls until final reply."""
    executed_tools: List[Dict[str, Any]] = []
    for _ in range(MAX_TOOL_ROUNDS):
        resp = llm_fn(
            base_url=base_url,
            api_key=api_key,
            model=model,
            messages=messages,
            tools=TOOLS,
            timeout=timeout,
        )
        choices = resp.get("choices") or []
        if not choices:
            raise RuntimeError(f"Empty choices in LLM response: {resp}")
        msg = choices[0].get("message") or {}
        tool_calls = msg.get("tool_calls") or []

        assistant_entry: Dict[str, Any] = {"role": "assistant", "content": msg.get("content") or ""}
        if tool_calls:
            assistant_entry["tool_calls"] = tool_calls
        messages.append(assistant_entry)

        if not tool_calls:
            reply = str(msg.get("content") or "").strip()
            return reply, executed_tools

        for tc in tool_calls:
            tc_id = tc.get("id") or "call_0"
            fn = tc.get("function") or {}
            name = str(fn.get("name") or "")
            raw_args = str(fn.get("arguments") or "{}")
            result = execute_tool(
                ctl_bin=ctl_bin,
                tool_name=name,
                raw_args=raw_args,
                input_fn=input_fn,
                dry_run_only=dry_run_only,
            )
            executed_tools.append({"name": name, "arguments": raw_args, "result": result})
            messages.append(
                {
                    "role": "tool",
                    "tool_call_id": tc_id,
                    "content": json.dumps(result, ensure_ascii=False),
                }
            )

    raise RuntimeError(f"Exceeded max tool-calling rounds ({MAX_TOOL_ROUNDS}).")


def interactive_setup() -> Tuple[str, str, str]:
    """Prompt user to choose an OpenAI-compatible provider, model, and API key."""
    print("\n=== JumpOS AI Technician Setup ===")
    keys = list(PROVIDERS.keys())
    for i, k in enumerate(keys, start=1):
        print(f"  [{i}] {PROVIDERS[k]['label']} ({PROVIDERS[k]['model']})")
    choice = input(f"Select provider [1-{len(keys)}] (default 1): ").strip() or "1"
    try:
        provider_key = keys[int(choice) - 1]
    except (ValueError, IndexError):
        provider_key = keys[0]
    preset = PROVIDERS[provider_key]

    base_url = preset["base_url"]
    if provider_key == "custom":
        base_url = input(f"Base URL [{base_url}]: ").strip() or base_url

    model = input(f"Model [{preset['model']}]: ").strip() or preset["model"]

    env_key_name = preset["env_key"]
    api_key = os.environ.get(env_key_name) or os.environ.get("JUMPOS_API_KEY") or os.environ.get("OPENAI_API_KEY") or ""
    if not api_key:
        prompt_label = f"Enter API key ({env_key_name}" + (", press Enter if local endpoint requires none): " if provider_key == "custom" else "): ")
        api_key = getpass.getpass(prompt_label).strip()
        if not api_key and provider_key != "custom":
            raise RuntimeError("API key cannot be empty for this provider.")
    return base_url, model, api_key


def resolve_config(args: argparse.Namespace) -> Tuple[str, str, str]:
    if args.provider:
        preset = PROVIDERS[args.provider]
        base_url = args.base_url or preset["base_url"]
        model = args.model or preset["model"]
        api_key = (
            os.environ.get("JUMPOS_API_KEY")
            or os.environ.get(preset["env_key"])
            or os.environ.get("OPENAI_API_KEY")
            or ""
        )
        if not api_key and args.provider != "custom":
            api_key = getpass.getpass(f"Enter API key ({preset['env_key']}): ").strip()
        return base_url, model, api_key

    base_url = args.base_url or os.environ.get("JUMPOS_BASE_URL") or ""
    model = args.model or os.environ.get("JUMPOS_MODEL") or ""
    api_key = (
        os.environ.get("JUMPOS_API_KEY")
        or os.environ.get("OPENROUTER_API_KEY")
        or os.environ.get("DEEPSEEK_API_KEY")
        or os.environ.get("NVIDIA_API_KEY")
        or os.environ.get("GEMINI_API_KEY")
        or os.environ.get("OPENAI_API_KEY")
        or ""
    )
    if base_url and model:
        return base_url, model, api_key

    # Auto-detect from known env vars if present
    for key_name, preset in (
        ("OPENROUTER_API_KEY", PROVIDERS["openrouter"]),
        ("DEEPSEEK_API_KEY", PROVIDERS["deepseek"]),
        ("NVIDIA_API_KEY", PROVIDERS["nvidia"]),
        ("GEMINI_API_KEY", PROVIDERS["gemini"]),
        ("OPENAI_API_KEY", PROVIDERS["openai"]),
    ):
        if os.environ.get(key_name):
            return (
                base_url or preset["base_url"],
                model or preset["model"],
                os.environ[key_name],
            )

    return interactive_setup()


def handle_slash_command(
    user_input: str,
    state: Dict[str, str],
    input_fn: Callable[[str], str] = input,
    getpass_fn: Callable[[str], str] = getpass.getpass,
    setup_fn: Callable[[], Tuple[str, str, str]] = interactive_setup,
) -> bool:
    """Handle in-chat slash commands (/key, /model, /provider, /help).

    Returns True if handled (caller should continue loop without calling LLM).
    """
    parts = user_input.strip().split(None, 1)
    if not parts or not parts[0].startswith("/"):
        return False
    cmd = parts[0].lower()
    arg = parts[1].strip() if len(parts) > 1 else ""

    if cmd == "/help":
        print(
            "Commands:\n"
            "  /key               Update API key without leaving chat (hidden input)\n"
            "  /model [name]      Switch model name on the fly\n"
            "  /provider          Re-run provider / endpoint / model / key setup\n"
            "  exit / quit        Return to JumpOS menu\n"
            f"Current endpoint: {state['base_url']} | Model: {state['model']} "
            f"| API key: {'set' if state['api_key'] else 'none'}"
        )
        return True

    if cmd == "/key":
        new_key = getpass_fn("Enter new API key (leave empty to cancel): ").strip()
        if new_key:
            state["api_key"] = new_key
            print("[config] API key updated.")
        else:
            print("[config] API key unchanged.")
        return True

    if cmd == "/model":
        new_model = arg or input_fn(f"New model [{state['model']}]: ").strip()
        if new_model:
            state["model"] = new_model
            print(f"[config] Model switched to: {state['model']}")
        else:
            print("[config] Model unchanged.")
        return True

    if cmd == "/provider":
        try:
            new_base, new_model, new_key = setup_fn()
        except Exception as exc:
            print(f"[config] Provider switch cancelled/failed: {exc}")
            return True
        state["base_url"] = new_base
        state["model"] = new_model
        state["api_key"] = new_key
        print(f"[config] Switched to {state['base_url']} | Model: {state['model']}")
        return True

    return False


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="jumpos-agent",
        description="Lightweight Python stdlib AI technician for JumpOS (strictly limited to jumpos-ctl).",
    )
    parser.add_argument("--provider", choices=list(PROVIDERS.keys()), help="Provider preset")
    parser.add_argument("--base-url", help="OpenAI-compatible API base URL (ending with /v1)")
    parser.add_argument("--model", help="Model name")
    parser.add_argument("--prompt", help="Path to PROMPT.md system prompt")
    parser.add_argument("--timeout", type=int, default=60, help="HTTP timeout per LLM call (seconds)")
    parser.add_argument("--dry-run-only", action="store_true", help="Hard-block non-dry-run jumpos-ctl apply")
    parser.add_argument("-m", "--message", help="Send a single user message and exit")
    parser.add_argument("--version", action="version", version=f"jumpos-agent {VERSION}")
    args = parser.parse_args(argv)

    try:
        system_prompt = load_system_prompt(args.prompt)
        ctl_bin = find_jumpos_ctl()
        base_url, model, api_key = resolve_config(args)
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    state: Dict[str, str] = {"base_url": base_url, "model": model, "api_key": api_key}
    messages: List[Dict[str, Any]] = [{"role": "system", "content": system_prompt}]

    print("==============================================")
    print(f"  JumpOS AI Technician v{VERSION} (Python stdlib)")
    print(f"  Endpoint : {state['base_url']}")
    print(f"  Model    : {state['model']}")
    print(f"  Tools    : {', '.join(sorted(ALLOWED_TOOLS))}")
    print("  Commands : /key | /model | /provider | /help | exit")
    print("==============================================")

    if args.message:
        messages.append({"role": "user", "content": args.message})
        try:
            reply, _ = run_turn(
                messages=messages,
                base_url=state["base_url"],
                api_key=state["api_key"],
                model=state["model"],
                ctl_bin=ctl_bin,
                timeout=args.timeout,
                dry_run_only=args.dry_run_only,
            )
            print(f"\nAI> {reply}\n")
            return 0
        except Exception as exc:
            print(f"\nERROR: {exc}", file=sys.stderr)
            return 1

    while True:
        try:
            user_input = input("\nYou> ").strip()
        except (EOFError, KeyboardInterrupt):
            print("\nGoodbye!")
            return 0
        if not user_input:
            continue
        if user_input.lower() in ("exit", "quit", "/exit", "/quit"):
            print("Goodbye!")
            return 0
        if handle_slash_command(user_input, state):
            continue
        prev_len = len(messages)
        messages.append({"role": "user", "content": user_input})
        try:
            reply, _ = run_turn(
                messages=messages,
                base_url=state["base_url"],
                api_key=state["api_key"],
                model=state["model"],
                ctl_bin=ctl_bin,
                timeout=args.timeout,
                dry_run_only=args.dry_run_only,
            )
            print(f"\nAI> {reply}")
        except Exception as exc:
            print(f"\nERROR: {exc}", file=sys.stderr)
            print("Tip: type /key, /model, or /provider to switch without restarting.", file=sys.stderr)
            # Roll back the entire failed turn (including any partial tool entries)
            del messages[prev_len:]


if __name__ == "__main__":
    raise SystemExit(main())
