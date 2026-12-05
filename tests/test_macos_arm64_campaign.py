#!/usr/bin/env python3
"""
tests/test_macos_arm64_campaign.py - Unit tests for dedicated macOS ARM64 (Apple Silicon)
Protocol V2 stack (LlamaServer --skip-chat-parsing, native picoclaw_orch_darwin_arm64 binary,
CLI --dry-run / --session-id / --output-dir / --invert-blocks / --resume,
fail-safe macOS hardware inventory, platform/Rosetta guards, and explicit-None energy telemetry).
"""
from __future__ import annotations

import os
import platform
import subprocess
import sys

import pytest

from scripts import run_macos_arm64_master_campaign as mac_runner

REPO_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RUNNER_PATH = os.path.join(REPO_DIR, "scripts", "run_macos_arm64_master_campaign.py")


def test_macos_llama_server_sets_skip_chat_parsing():
    """Ensures macOS ARM64 LlamaServer passes --skip-chat-parsing, --temp 0.0, --seed 42, and -ngl 99."""
    srv = mac_runner.LlamaServer(
        model="models/Llama-3.2-3B-Instruct-Q4_K_M.gguf",
        base_flags="-c 32768 -np 1 -t 4 --temp 0.0 --seed 42 -ngl 99",
        ngl=99,
        threads=4,
        log_path="llama_server.log",
    )
    cmd = srv.build_command()
    assert "--skip-chat-parsing" in srv.flag_tokens
    assert "--skip-chat-parsing" in cmd
    assert "--skip-chat-parsing" in srv.server_flags
    assert "-ngl" in cmd
    assert cmd[cmd.index("-ngl") + 1] == "99"
    assert "--temp" in cmd and cmd[cmd.index("--temp") + 1] == "0.0"
    assert "--seed" in cmd and cmd[cmd.index("--seed") + 1] == "42"


def test_macos_native_picoclaw_binary_resolution():
    """Verifies dedicated benchmark/picoclaw_orch_darwin_arm64 exists, is not Linux ELF, and is selected on Darwin arm64."""
    bin_path = mac_runner.resolve_picoclaw_binary(REPO_DIR)
    assert os.path.isfile(bin_path)
    assert os.path.basename(bin_path) == "picoclaw_orch_darwin_arm64"

    with open(bin_path, "rb") as bf:
        magic = bf.read(4)
    assert magic != b"\x7fELF", "picoclaw_orch_darwin_arm64 must be Mach-O arm64, not Linux ELF"

    if sys.platform == "darwin" and platform.machine() == "arm64":
        from benchmark.adapters.picoclaw_adapter import PicoClawAdapter

        ad = PicoClawAdapter(REPO_DIR)
        assert os.path.basename(ad.bin_path) == "picoclaw_orch_darwin_arm64"
        res = subprocess.run([bin_path, "--version"], capture_output=True, text=True, timeout=10.0)
        assert res.returncode == 0
        assert "picoclaw_orch" in res.stdout


def test_macos_runner_cli_flags_and_invert_blocks(tmp_path):
    """Validates --full, --session-id, --output-dir, --invert-blocks, --resume, and >=60s inter-session cooldown."""
    ap = mac_runner.build_arg_parser()

    out_s1 = str(tmp_path / "macos_arm64_test_S1")
    args_s1 = ap.parse_args(["--full", "--session-id", "run_mac_S1", "--output-dir", out_s1])
    assert args_s1.ngl == 99
    assert args_s1.session_id == "run_mac_S1"
    assert args_s1.output_dir == out_s1
    assert args_s1.invert_blocks is False
    assert args_s1.resume is False

    plan_s1 = mac_runner.resolve_execution_plan(args_s1)
    assert plan_s1["arch_tag"] == "macos_arm64"
    assert plan_s1["ngl"] == 99
    assert plan_s1["session_id"] == "run_mac_S1"
    assert plan_s1["exec_stages"] == ["A", "B", "TOOLRAG", "KV", "MCP"]
    assert plan_s1["analyze_enabled"] is True
    assert plan_s1["workload_seq"] == ["W1", "W2", "W3", "W4", "W5"]
    assert plan_s1["arms_seq"] == mac_runner.MAIN_ARMS
    assert "bun_minimal" in plan_s1["arms_seq"]
    assert plan_s1["tool_rag_regimes"][0][0] == "regime_b_warm"
    assert plan_s1["inter_session_cooldown_s"] >= 60.0
    assert os.path.abspath(plan_s1["output_dir"]) == os.path.abspath(out_s1)

    out_s2 = str(tmp_path / "macos_arm64_test_S2")
    args_s2 = ap.parse_args(
        [
            "--full",
            "--invert-blocks",
            "--resume",
            "--inter-session-cooldown-s",
            "10",
            "--session-id",
            "run_mac_S2",
            "--output-dir",
            out_s2,
        ]
    )
    plan_s2 = mac_runner.resolve_execution_plan(args_s2)
    assert plan_s2["invert_blocks"] is True
    assert plan_s2["resume"] is True
    assert plan_s2["session_id"] == "run_mac_S2"
    assert plan_s2["exec_stages"][:2] == ["B", "A"]
    assert plan_s2["workload_seq"] == ["W5", "W4", "W3", "W2", "W1"]
    assert plan_s2["arms_seq"] == list(reversed(mac_runner.MAIN_ARMS))
    assert plan_s2["tool_rag_regimes"][0][0] == "regime_a_cold"
    assert plan_s2["inter_session_cooldown_s"] == 60.0, "Inter-session cooldown must enforce >= 60s floor"


def test_macos_runner_help_and_dry_run_side_effect_free(tmp_path):
    """Validates --help and --dry-run exit 0, expose all flags, and leave filesystem untouched."""
    r_help = subprocess.run([sys.executable, RUNNER_PATH, "--help"], capture_output=True, text=True, check=False)
    assert r_help.returncode == 0
    for flag in ("--dry-run", "--full", "--resume", "--invert-blocks", "--session-id", "--output-dir", "--ngl"):
        assert flag in r_help.stdout

    dry_out = tmp_path / "macos_arm64_dry_s2"
    r_dry = subprocess.run(
        [
            sys.executable,
            RUNNER_PATH,
            "--dry-run",
            "--full",
            "--invert-blocks",
            "--resume",
            "--session-id",
            "test_mac_s2_dry",
            "--output-dir",
            str(dry_out),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert r_dry.returncode == 0, r_dry.stderr
    assert "[DRY-RUN]" in r_dry.stdout
    assert "NGL / Metal:  99" in r_dry.stdout
    assert "--skip-chat-parsing" in r_dry.stdout
    assert "Session ID:   test_mac_s2_dry" in r_dry.stdout
    assert "Invert Order: True" in r_dry.stdout
    assert "Resume:       True" in r_dry.stdout
    assert "['B', 'A'" in r_dry.stdout
    assert not dry_out.exists(), "--dry-run must not create directories or modify the working tree"


def test_macos_hardware_inventory_real_and_fail_safe(monkeypatch):
    """Verifies real dynamic macOS hardware reading on Darwin arm64 and fail-safe None fallback when probes fail."""
    if sys.platform == "darwin" and platform.machine() == "arm64":
        inv = mac_runner.collect_macos_hardware_inventory()
        assert inv["os_product"] == "macOS"
        assert inv["os_version"] is not None
        assert inv["architecture"] == "arm64"
        assert inv["chip"] is not None
        assert inv["physical_cores"] is not None and inv["physical_cores"] >= 1
        assert inv["memory_bytes"] is not None and inv["memory_bytes"] > 0
        assert inv["memory_gb"] is not None and inv["memory_gb"] > 0
        assert inv["metal_support"] is not None

    # Fail-safe: when every shell probe returns None, must return None rather than hardcoded Apple M4 / 24 GB
    monkeypatch.setattr(mac_runner, "_run_cmd_optional", lambda cmd, timeout_s=10.0: None)
    inv_fail = mac_runner.collect_macos_hardware_inventory()
    assert inv_fail["os_product"] is None
    assert inv_fail["os_version"] is None
    assert inv_fail["os_build"] is None
    assert inv_fail["model_name"] is None
    assert inv_fail["chip"] is None
    assert inv_fail["cpu_brand"] is None
    assert inv_fail["physical_cores"] is None
    assert inv_fail["memory_bytes"] is None
    assert inv_fail["memory_gb"] is None
    assert inv_fail["gpu_model"] is None
    assert inv_fail["metal_support"] is None


def test_macos_platform_and_rosetta_guards(monkeypatch):
    """Ensures non-Darwin, non-arm64, and Rosetta 2 environments are rejected."""
    monkeypatch.setattr(mac_runner.platform, "system", lambda: "Linux")
    monkeypatch.setattr(mac_runner.platform, "machine", lambda: "x86_64")
    with pytest.raises(RuntimeError, match="Native platform mismatch"):
        mac_runner.verify_macos_arm64_platform()

    monkeypatch.setattr(mac_runner.platform, "system", lambda: "Darwin")
    monkeypatch.setattr(mac_runner.platform, "machine", lambda: "x86_64")
    with pytest.raises(RuntimeError, match="Native platform mismatch"):
        mac_runner.verify_macos_arm64_platform()

    monkeypatch.setattr(mac_runner.platform, "system", lambda: "Darwin")
    monkeypatch.setattr(mac_runner.platform, "machine", lambda: "arm64")
    monkeypatch.setattr(mac_runner, "_run_cmd_optional", lambda cmd, timeout_s=3.0: "1")
    with pytest.raises(RuntimeError, match="Rosetta 2"):
        mac_runner.verify_macos_arm64_platform()


def test_macos_energy_fields_never_fabricate_zero_when_unavailable():
    """When SMC powermetrics is inactive or empty, energy must be None with explicit observable reason."""
    e_unpriv = mac_runner._energy_fields_from_smc(None, 1200.0, smc_active=False)
    assert e_unpriv["energy_total_j"] is None
    assert e_unpriv["energy_net_above_idle_j"] is None
    assert e_unpriv["avg_power_w"] is None
    assert e_unpriv["edp_js"] is None
    assert e_unpriv["energy_unavailable_reason"] == "apple_smc_powermetrics_unavailable_or_unprivileged"
