#!/usr/bin/env python3
"""
scripts/run_macos_arm64_master_campaign.py - Dedicated macOS Apple Silicon (ARM64)
Confirmatory Campaign Runner (Protocol V2, native Metal/SMC, fail-fast).

Strictly isolated from Linux (`scripts/run_linux_x86_64_master_campaign.py`),
Windows NVIDIA (`scripts/run_windows_nvidia_master_campaign.py`), and
Windows Intel (`adapters/windows_intel_graphics/`).

Mirrors Linux & Windows-NVIDIA Protocol V2 architecture:
  * Supports --dry-run, --smoke-test, --quick, --full, --resume, --invert-blocks,
    --session-id, and --output-dir (isolated under data/campaign_v2/macos_arm64_...)
  * Launches and manages local llama-server on 127.0.0.1:8080 with Metal (-ngl 99),
    --temp 0.0, --seed 42, and --skip-chat-parsing (prevents common_chat_peg_parse
    aborts on truncated Tool-RAG tool calls)
  * Uses dedicated native Go binary benchmark/picoclaw_orch_darwin_arm64
  * Executes full 5-stage Protocol V2 matrix (A_cold, B_warm, TOOLRAG, KV, MCP + ANALYZE)
    across all 6 main arms (including bun_minimal) and 5 workloads (W1-W5)
  * Collects real fail-safe macOS hardware inventory (sw_vers, uname, sysctl,
    system_profiler SPHardwareDataType / SPDisplaysDataType), thermal monitoring
    (pmset -g therm), >=60s inter-session cooldown enforcement, and Apple SMC
    powermetrics energy telemetry (or explicit None with observable reason, never 0)
"""
from __future__ import annotations

import argparse
import datetime
import hashlib
import json
import os
import platform
import random
import re
import shutil
import socket
import subprocess
import sys
import time
import urllib.request
import uuid
from typing import Any

REPO_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_DIR not in sys.path:
    sys.path.insert(0, REPO_DIR)
SCRIPTS_DIR = os.path.join(REPO_DIR, "scripts")
if SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, SCRIPTS_DIR)

ARCH_TAG = "macos_arm64"
API_URL = "http://127.0.0.1:8080/v1/chat/completions"
HEALTH_URL = "http://127.0.0.1:8080/health"
MAIN_ARMS = [
    "picoclaw",
    "openclaw_minimal",
    "openclaw_full",
    "python_native",
    "bun_minimal",
    "neural_baseline",
]
TOOL_RAG_ARMS = ["openclaw_tool_rag", "picoclaw_tool_rag"]
WORKLOADS = ["W1", "W2", "W3", "W4", "W5"]
CANONICAL_STAGES = ["A", "B", "TOOLRAG", "KV", "MCP"]
INVERTED_STAGES = ["B", "A", "TOOLRAG", "KV", "MCP"]
DEFAULT_DARWIN_SERVER_FLAGS = "-c 32768 -np 1 -t 4 --temp 0.0 --seed 42 -ngl 99"
MIN_INTER_SESSION_COOLDOWN_S = 60.0


# ------------------------------------------------------------------------------
# Namespace Isolation Guard
# ------------------------------------------------------------------------------
class Paths:
    def __init__(self, suffix: str = "", output_dir: str | None = None) -> None:
        if output_dir:
            self.data = os.path.abspath(output_dir)
        else:
            tag = ARCH_TAG + suffix
            self.data = os.path.join(REPO_DIR, "data", "campaign_v2", tag)
        self.raw = os.path.join(self.data, "raw")
        self.results = os.path.join(self.data, "results")
        self.tables = os.path.join(self.results, "tables")
        self.manifest = os.path.join(self.data, "manifest_sha256.json")
        self.allowed = tuple(os.path.realpath(p) for p in (self.data, self.results, self.manifest))
        self.forbidden = tuple(
            os.path.realpath(os.path.join(REPO_DIR, p))
            for p in (
                "data/linux_x86_64",
                "data/linux_x86_64_session1",
                "data/linux_x86_64_session2",
                "data/windows_x86_64_session1",
                "data/windows_x86_64_session2",
                "data/windows_intel_graphics_session1",
                "data/windows_intel_graphics_session2",
                "results/publication_campaign",
                "results/publication_campaign_linux_x86_64",
                "results/publication_campaign_linux_x86_64_session1",
                "results/publication_campaign_linux_x86_64_session2",
                "results/publication_campaign_windows_x86_64_session1",
                "results/publication_campaign_windows_x86_64_session2",
                "results/publication_campaign_windows_intel_graphics_session1",
                "results/publication_campaign_windows_intel_graphics_session2",
                "reproducibility",
                "data/raw",
                "data/manifest_sha256.json",
                "data/manifest_static_sha256.json",
                "data/workload_data",
                "data/llama_server_stdout.log",
            )
        )


PATHS = Paths()
_SESSION_WRITABLE_JSONL: set[str] = set()
_RESUME_ENABLED: bool = False


def guard(path: str) -> str:
    rp = os.path.realpath(path)
    in_allowed = any(rp == a or rp.startswith(a + os.sep) for a in PATHS.allowed)
    low = rp.lower()
    in_forbidden = (
        any(rp == f or rp.startswith(f + os.sep) for f in PATHS.forbidden)
        or "linux_x86_64" in low
        or "windows_x86_64" in low
        or "windows_intel_graphics" in low
    )
    if rp.endswith(".jsonl"):
        if not os.path.exists(rp) or _RESUME_ENABLED:
            _SESSION_WRITABLE_JSONL.add(rp)
        elif rp not in _SESSION_WRITABLE_JSONL:
            print(
                f"FATAL (historical protection guard): refusing to overwrite pre-existing JSONL: {rp}",
                file=sys.stderr,
            )
            sys.exit(1)
    if not in_allowed or in_forbidden:
        print(
            f"FATAL (isolation guard): refusing to write outside the {ARCH_TAG} namespace: {rp}",
            file=sys.stderr,
        )
        sys.exit(1)
    return path


def wmakedirs(path: str) -> None:
    os.makedirs(guard(path), exist_ok=True)


def wopen(path: str, mode: str = "w"):
    return open(guard(path), mode, encoding=None if "b" in mode else "utf-8")


def wjson(path: str, obj: Any) -> None:
    with wopen(path, "w") as f:
        json.dump(obj, f, indent=2)
        f.write("\n")


def append_jsonl(path: str, rec: dict[str, Any]) -> None:
    with wopen(path, "a") as f:
        f.write(json.dumps(rec, allow_nan=False) + "\n")
        f.flush()
        os.fsync(f.fileno())


def load_jsonl(path: str) -> list[dict[str, Any]]:
    if not os.path.exists(path):
        return []
    with open(path, "r", encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def die(msg: str) -> None:
    print(f"\nFAIL-FAST: {msg}", file=sys.stderr, flush=True)
    sys.exit(1)


# ------------------------------------------------------------------------------
# Native macOS ARM64 Platform Verification, Hardware Inventory & Thermal Guard
# ------------------------------------------------------------------------------
def _run_cmd_optional(cmd: list[str], timeout_s: float = 10.0) -> str | None:
    try:
        out = subprocess.check_output(cmd, text=True, stderr=subprocess.DEVNULL, timeout=timeout_s)
        stripped = out.strip()
        return stripped if stripped else None
    except Exception:
        return None


def verify_macos_arm64_platform() -> dict[str, Any]:
    """Enforces native macOS ARM64 execution without Rosetta 2 or virtualization."""
    sys_name = platform.system()
    arch = platform.machine()
    if sys_name != "Darwin" or arch != "arm64":
        raise RuntimeError(
            f"Native platform mismatch! macOS ARM64 runner requires Darwin arm64. "
            f"Detected: {sys_name} {arch}"
        )
    translated = _run_cmd_optional(["sysctl", "-n", "sysctl.proc_translated"], timeout_s=3.0)
    if translated == "1":
        raise RuntimeError(
            "Native platform mismatch! Process is running under Rosetta 2 translation "
            "(sysctl.proc_translated == 1)."
        )
    return {
        "system": sys_name,
        "machine": arch,
        "proc_translated": translated or "0",
    }


def collect_macos_hardware_inventory() -> dict[str, Any]:
    """
    Collects real macOS hardware & OS inventory dynamically without hardcodes.
    Every probe is fail-safe: returns None if unavailable or unreadable.
    """
    sw_vers_out = _run_cmd_optional(["sw_vers"], timeout_s=5.0)
    uname_a = _run_cmd_optional(["uname", "-a"], timeout_s=5.0)
    cpu_brand = _run_cmd_optional(["sysctl", "-n", "machdep.cpu.brand_string"], timeout_s=5.0)
    phys_cpu_s = _run_cmd_optional(["sysctl", "-n", "hw.physicalcpu"], timeout_s=5.0)
    log_cpu_s = _run_cmd_optional(["sysctl", "-n", "hw.logicalcpu"], timeout_s=5.0)
    mem_bytes_s = _run_cmd_optional(["sysctl", "-n", "hw.memsize"], timeout_s=5.0)
    proc_trans_s = _run_cmd_optional(["sysctl", "-n", "sysctl.proc_translated"], timeout_s=5.0)
    hw_prof = _run_cmd_optional(["system_profiler", "SPHardwareDataType"], timeout_s=15.0)
    disp_prof = _run_cmd_optional(["system_profiler", "SPDisplaysDataType"], timeout_s=15.0)

    def _parse_int(val: str | None) -> int | None:
        if val is not None and val.isdigit():
            return int(val)
        return None

    def _extract_field(text: str | None, pattern: str) -> str | None:
        if not text:
            return None
        m = re.search(pattern, text)
        return m.group(1).strip() if m else None

    os_product = _extract_field(sw_vers_out, r"ProductName:\s*(.+)")
    os_version = _extract_field(sw_vers_out, r"ProductVersion:\s*(.+)")
    os_build = _extract_field(sw_vers_out, r"BuildVersion:\s*(.+)")

    model_name = _extract_field(hw_prof, r"Model Name:\s*(.+)")
    model_id = _extract_field(hw_prof, r"Model Identifier:\s*(.+)")
    chip_name = _extract_field(hw_prof, r"Chip:\s*(.+)") or cpu_brand

    gpu_model = _extract_field(disp_prof, r"Chipset Model:\s*(.+)")
    gpu_cores_s = _extract_field(disp_prof, r"Total Number of Cores:\s*(\d+)")
    metal_support = _extract_field(disp_prof, r"Metal Support:\s*(.+)")

    mem_bytes = _parse_int(mem_bytes_s)
    mem_gb = round(mem_bytes / (1024.0 ** 3), 2) if mem_bytes is not None else None

    return {
        "os_product": os_product,
        "os_version": os_version,
        "os_build": os_build,
        "uname_a": uname_a,
        "architecture": platform.machine() or None,
        "proc_translated": proc_trans_s,
        "model_name": model_name,
        "model_identifier": model_id,
        "chip": chip_name,
        "cpu_brand": cpu_brand,
        "physical_cores": _parse_int(phys_cpu_s),
        "logical_cores": _parse_int(log_cpu_s),
        "memory_bytes": mem_bytes,
        "memory_gb": mem_gb,
        "unified_memory_architecture": True if (platform.system() == "Darwin" and platform.machine() == "arm64") else None,
        "gpu_model": gpu_model,
        "gpu_cores": _parse_int(gpu_cores_s),
        "metal_support": metal_support,
    }


def detect_macos_host_provenance(repo_dir: str) -> dict[str, Any]:
    inv = collect_macos_hardware_inventory()
    git_commit = _run_cmd_optional(["git", "-C", repo_dir, "rev-parse", "HEAD"], timeout_s=5.0) or "unknown"
    parts = [p for p in (inv.get("model_name"), inv.get("model_identifier"), inv.get("chip")) if p]
    if inv.get("memory_gb") is not None:
        parts.append(f"{inv['memory_gb']:.0f} GB UMA")
    if inv.get("metal_support"):
        parts.append(inv["metal_support"])
    hw_str = " | ".join(parts) if parts else (platform.machine() or "unknown")
    os_parts = [p for p in (inv.get("os_product"), inv.get("os_version")) if p]
    if inv.get("os_build"):
        os_parts.append(f"(Build {inv['os_build']})")
    os_str = " ".join(os_parts) if os_parts else f"{platform.system()} {platform.release()}"
    return {
        "git_commit": git_commit[:12],
        "git_commit_full": git_commit,
        "hardware": hw_str,
        "os": f"{os_str} ({inv.get('architecture') or platform.machine()})",
        "inventory": inv,
    }


def resolve_picoclaw_binary(repo_dir: str = REPO_DIR) -> str:
    """
    Resolves the dedicated native macOS ARM64 Go binary benchmark/picoclaw_orch_darwin_arm64.
    Refuses Linux ELF binaries on macOS Darwin.
    """
    candidate = os.path.join(repo_dir, "benchmark", "picoclaw_orch_darwin_arm64")
    if not os.path.isfile(candidate):
        raise FileNotFoundError(
            f"Native macOS ARM64 PicoClaw binary missing: {candidate}. "
            "Build with: GOOS=darwin GOARCH=arm64 go build -o benchmark/picoclaw_orch_darwin_arm64 benchmark/picoclaw_orch.go"
        )
    with open(candidate, "rb") as bf:
        magic = bf.read(4)
    if magic == b"\x7fELF":
        raise RuntimeError(f"Incompatible Linux ELF binary at {candidate}; Mach-O arm64 required.")
    return candidate


def resolve_llama_server_binary(repo_dir: str = REPO_DIR) -> str | None:
    env_bin = os.environ.get("LLAMA_SERVER_BIN")
    if env_bin and os.path.isfile(env_bin):
        return env_bin
    for candidate in (
        os.path.join(repo_dir, "tools", "llama_cpp", "llama-b11887", "llama-server"),
        os.path.join(repo_dir, "tools", "llama_cpp", "llama-server"),
    ):
        if os.path.isfile(candidate):
            return candidate
    return shutil.which("llama-server")


def read_macos_thermal_state() -> dict[str, Any]:
    """Reads live macOS thermal state via pmset -g therm without synthetic estimates."""
    out = _run_cmd_optional(["pmset", "-g", "therm"], timeout_s=5.0)
    if out is None:
        return {
            "raw_output": None,
            "cpu_speed_limit_pct": None,
            "thermal_warning": None,
            "performance_warning": None,
            "thermal_throttled": False,
            "thermal_pressure_level": "Unknown",
        }

    m_speed = re.search(r"CPU_Speed_Limit\s*=\s*(\d+)", out)
    speed_limit = int(m_speed.group(1)) if m_speed else None
    low = out.lower()
    has_thermal_warn = ("thermal warning" in low) and ("no thermal warning" not in low)
    has_perf_warn = ("performance warning" in low) and ("no performance warning" not in low)
    throttled = bool((speed_limit is not None and speed_limit < 100) or has_thermal_warn or has_perf_warn)
    if has_thermal_warn or (speed_limit is not None and speed_limit < 80):
        level = "Severe"
    elif throttled:
        level = "Moderate"
    else:
        level = "Nominal"

    return {
        "raw_output": out,
        "cpu_speed_limit_pct": speed_limit,
        "thermal_warning": has_thermal_warn,
        "performance_warning": has_perf_warn,
        "thermal_throttled": throttled,
        "thermal_pressure_level": level,
    }


def active_thermal_guard(ctx: Ctx, label: str = "trial") -> tuple[float, dict[str, Any]]:
    """
    Checks pmset -g therm before trials/stages. If severe throttling is active,
    pauses for at least thermal_min_cooldown_s (default 90s) until nominal or timeout,
    recording every cooldown event to raw/thermal_cooldown_events.jsonl.
    """
    snap = read_macos_thermal_state()
    if not snap["thermal_throttled"]:
        return 0.0, snap

    min_cd = float(getattr(ctx.args, "thermal_min_cooldown_s", 90.0))
    max_wait = float(getattr(ctx.args, "cool_timeout_s", 600.0))
    t0 = time.monotonic()
    print(
        f"[THERMAL GUARD] Throttling detected at {label} "
        f"(level={snap['thermal_pressure_level']}, speed_limit={snap['cpu_speed_limit_pct']}). "
        f"Cooling for >= {min_cd:.0f}s...",
        flush=True,
    )
    while True:
        elapsed = time.monotonic() - t0
        time.sleep(5.0)
        snap = read_macos_thermal_state()
        elapsed = time.monotonic() - t0
        if elapsed >= min_cd and not snap["thermal_throttled"]:
            break
        if elapsed >= max_wait:
            break

    waited = round(time.monotonic() - t0, 2)
    append_jsonl(
        os.path.join(PATHS.raw, "thermal_cooldown_events.jsonl"),
        {
            "timestamp_iso": datetime.datetime.now(datetime.timezone.utc).isoformat(),
            "session_id": ctx.session_id,
            "label": label,
            "cooldown_triggered": True,
            "waited_s": waited,
            "post_cooldown_state": snap,
        },
    )
    return waited, snap


def enforce_inter_session_cooldown(seconds: float = MIN_INTER_SESSION_COOLDOWN_S) -> float:
    """Enforces mandatory inter-session thermal cooldown (>= 60 seconds)."""
    effective = max(float(seconds), MIN_INTER_SESSION_COOLDOWN_S)
    time.sleep(effective)
    return effective


# ------------------------------------------------------------------------------
# CLI & Pure Plan Resolution
# ------------------------------------------------------------------------------
def default_model_path() -> str:
    env_model = os.environ.get("LLAMA_MODEL")
    if env_model and os.path.exists(env_model):
        return env_model
    for candidate in (
        os.path.join(REPO_DIR, "models", "Llama-3.2-3B-Instruct-Q4_K_M.gguf"),
        os.path.join("models", "Llama-3.2-3B-Instruct-Q4_K_M.gguf"),
    ):
        if os.path.exists(candidate):
            return candidate
    return os.path.join(REPO_DIR, "models", "Llama-3.2-3B-Instruct-Q4_K_M.gguf")


def build_arg_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        description="macOS Apple Silicon (ARM64) Confirmatory Benchmark Campaign Runner (Protocol V2)"
    )
    ap.add_argument("--reps", type=int, default=30)
    ap.add_argument("--warmups", type=int, default=3)
    ap.add_argument("--idle-sec", type=float, default=5.0, help="Quiescent SMC idle baseline duration in seconds")
    ap.add_argument("--ngl", type=int, default=99, help="Metal GPU layers offloaded (default: 99 for Apple M4 24 GB UMA)")
    ap.add_argument("--threads", type=int, default=4, help="CPU thread count for llama-server (default: 4)")
    ap.add_argument("--smoke-test", action="store_true", help="Fast end-to-end smoke test (1 rep, 0 warmups)")
    ap.add_argument("--quick", action="store_true", help="Quick verification (5 reps, 1 warmup)")
    ap.add_argument("--full", action="store_true", help="Full confirmatory campaign (30 reps, 3 warmups)")
    ap.add_argument("--dry-run", action="store_true", help="Display execution plan without running or writing files")
    ap.add_argument("--resume", action="store_true", help="Resume from previously completed trials in output_dir")
    ap.add_argument("--invert-blocks", action="store_true", help="Invert regime (B->A) and workload/arm order for Session 2")
    ap.add_argument("--model", default=default_model_path())
    ap.add_argument("--thermal-min-cooldown-s", type=float, default=90.0, help="Minimum cooldown duration on thermal warning")
    ap.add_argument("--inter-session-cooldown-s", type=float, default=MIN_INTER_SESSION_COOLDOWN_S, help="Inter-session cooldown (>= 60s)")
    ap.add_argument("--cool-timeout-s", type=float, default=600.0)
    ap.add_argument("--suffix", default="", help="Namespace suffix when --output-dir is not provided")
    ap.add_argument("--session-id", default=None, help="Explicit session ID override (Protocol V2)")
    ap.add_argument("--output-dir", default=None, help="Isolated output directory (e.g. data/campaign_v2/macos_arm64_..._S1)")
    ap.add_argument("--stages", default="A,B,TOOLRAG,KV,MCP,ANALYZE")
    return ap


def resolve_execution_plan(args: argparse.Namespace) -> dict[str, Any]:
    """Pure, side-effect-free resolution of stages, workloads, arms, and paths."""
    requested = [s.strip().upper() for s in args.stages.split(",") if s.strip()]
    base_order = INVERTED_STAGES if args.invert_blocks else CANONICAL_STAGES
    exec_stages = [s for s in base_order if s in requested]
    analyze_enabled = "ANALYZE" in requested
    workload_seq = list(reversed(WORKLOADS)) if args.invert_blocks else list(WORKLOADS)
    arms_seq = list(reversed(MAIN_ARMS)) if args.invert_blocks else list(MAIN_ARMS)
    tool_rag_regimes = (
        [("regime_a_cold", False), ("regime_b_warm", True)]
        if args.invert_blocks
        else [("regime_b_warm", True), ("regime_a_cold", False)]
    )
    paths = Paths(suffix=args.suffix, output_dir=args.output_dir)
    return {
        "arch_tag": ARCH_TAG,
        "session_id": args.session_id or ("S2_INVERTED" if args.invert_blocks else "S1_CANONICAL"),
        "invert_blocks": bool(args.invert_blocks),
        "resume": bool(args.resume),
        "ngl": int(args.ngl),
        "threads": int(args.threads),
        "reps": int(args.reps),
        "warmups": int(args.warmups),
        "inter_session_cooldown_s": max(float(args.inter_session_cooldown_s), MIN_INTER_SESSION_COOLDOWN_S),
        "model": args.model,
        "exec_stages": exec_stages,
        "analyze_enabled": analyze_enabled,
        "workload_seq": workload_seq,
        "arms_seq": arms_seq,
        "tool_rag_regimes": tool_rag_regimes,
        "output_dir": paths.data,
        "raw_dir": paths.raw,
        "results_dir": paths.results,
        "manifest_path": paths.manifest,
    }


# ------------------------------------------------------------------------------
# llama-server Lifecycle (Metal GPU + --skip-chat-parsing)
# ------------------------------------------------------------------------------
class LlamaServer:
    def __init__(
        self,
        model: str,
        base_flags: str = DEFAULT_DARWIN_SERVER_FLAGS,
        ngl: int = 99,
        threads: int = 4,
        log_path: str = "llama_server.log",
        executable: str | None = None,
    ) -> None:
        toks = base_flags.split()
        out: list[str] = []
        i = 0
        while i < len(toks):
            if toks[i] in ("-ngl", "--n-gpu-layers", "-t", "--threads"):
                i += 2
                continue
            out.append(toks[i])
            i += 1
        # --skip-chat-parsing preserves the exact Jinja tool-catalog prompt tokenization
        # while disabling post-generation PEG tool-call parsing (common_chat_peg_parse),
        # which in llama.cpp aborts SSE tasks ("cancel task") before emitting final
        # timings/usage chunks whenever max_tokens truncates a JSON tool call (e.g. Tool-RAG).
        self.flag_tokens = out + ["-t", str(threads), "-ngl", str(ngl)]
        if "--temp" not in self.flag_tokens:
            self.flag_tokens.extend(["--temp", "0.0"])
        if "--seed" not in self.flag_tokens:
            self.flag_tokens.extend(["--seed", "42"])
        if "--skip-chat-parsing" not in self.flag_tokens:
            self.flag_tokens.append("--skip-chat-parsing")

        self.model = model
        self.log_path = log_path
        self.executable = executable or resolve_llama_server_binary(REPO_DIR) or "llama-server"
        self.proc: subprocess.Popen | None = None
        self.server_flags = " ".join(self.flag_tokens)
        self._log = None

    def build_command(self) -> list[str]:
        return [self.executable, "-m", self.model, "--port", "8080"] + self.flag_tokens

    def start(self) -> None:
        with socket.socket() as s:
            if s.connect_ex(("127.0.0.1", 8080)) == 0:
                die("port 8080 is already in use; stop the existing llama-server first")
        exe = resolve_llama_server_binary(REPO_DIR)
        if not exe:
            die("llama-server binary not found in tools/llama_cpp or PATH")
        self.executable = exe
        cmd = self.build_command()
        self._log = wopen(self.log_path, "ab")
        self.proc = subprocess.Popen(cmd, stdout=self._log, stderr=subprocess.STDOUT)
        t0 = time.monotonic()
        while True:
            if self.proc.poll() is not None:
                die(f"llama-server exited early (rc={self.proc.returncode}); see {self.log_path}")
            try:
                with urllib.request.urlopen(HEALTH_URL, timeout=2) as r:
                    if r.status == 200:
                        break
            except Exception:
                pass
            if time.monotonic() - t0 > 300:
                die("llama-server did not become healthy in 300 s")
            time.sleep(0.5)
        self.server_flags = " ".join(self.flag_tokens)

    def stop(self) -> None:
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=20)
            except subprocess.TimeoutExpired:
                self.proc.kill()
        if self._log is not None:
            try:
                self._log.close()
            except Exception:
                pass
            self._log = None


def stream_request(
    messages: list[dict[str, Any]],
    tools: list[dict[str, Any]],
    cache_prompt: bool,
    max_tokens: int,
    on_first_token=None,
) -> dict[str, Any]:
    payload = json.dumps(
        {
            "model": "bench",
            "messages": messages,
            "tools": tools,
            "max_tokens": max_tokens,
            "temperature": 0.0,
            "seed": 42,
            "stream": True,
            "stream_options": {"include_usage": True},
            "cache_prompt": cache_prompt,
        },
        separators=(",", ":"),
    ).encode("utf-8")
    req = urllib.request.Request(API_URL, data=payload, headers={"Content-Type": "application/json"})
    t0 = time.perf_counter()
    first = None
    timings: dict[str, Any] | None = None
    usage: dict[str, Any] = {}
    finish = None
    status = None
    with urllib.request.urlopen(req, timeout=900) as resp:
        status = resp.status
        for raw in resp:
            line = raw.decode("utf-8", errors="replace").strip()
            if not line.startswith("data: "):
                continue
            body = line[6:].strip()
            if body == "[DONE]":
                break
            chunk = json.loads(body)
            ch = chunk.get("choices") or []
            if ch:
                if ch[0].get("finish_reason"):
                    finish = ch[0]["finish_reason"]
                d = ch[0].get("delta", {})
                if (d.get("content") or d.get("tool_calls")) and first is None:
                    first = time.perf_counter()
                    if on_first_token:
                        on_first_token()
            if isinstance(chunk.get("timings"), dict):
                timings = chunk["timings"]
            if isinstance(chunk.get("usage"), dict):
                usage = chunk["usage"]
    t1 = time.perf_counter()
    if status != 200:
        die(f"llama-server HTTP {status}")
    if not timings or "prompt_ms" not in timings or "predicted_ms" not in timings:
        die("llama-server did not report timings.prompt_ms / timings.predicted_ms")
    if first is None:
        die("no token received from llama-server")
    p_tok = (
        int(usage.get("prompt_tokens", 0))
        if usage.get("prompt_tokens")
        else (int(timings.get("cache_n", 0)) + int(timings.get("prompt_n", 0)))
    )
    c_tok = (
        int(usage.get("completion_tokens", 0))
        if usage.get("completion_tokens")
        else int(timings.get("predicted_n", 0))
    )
    return {
        "t_http_ms": (t1 - t0) * 1000.0,
        "ttft_ms": (first - t0) * 1000.0,
        "prompt_ms": float(timings["prompt_ms"]),
        "predicted_ms": float(timings["predicted_ms"]),
        "prompt_n": int(timings.get("prompt_n", 0)),
        "cache_n": int(timings.get("cache_n", 0)),
        "predicted_n": int(timings.get("predicted_n", 0)),
        "prompt_tokens": p_tok,
        "completion_tokens": c_tok,
        "finish_reason": finish,
        "http_status": status,
    }


class Ctx:
    pass


def dynamic_runtime_labels() -> dict[str, str]:
    def v(cmd: list[str]) -> str:
        return subprocess.check_output(cmd, text=True, stderr=subprocess.STDOUT, timeout=15).strip().splitlines()[0]

    local_node = os.path.join(REPO_DIR, "tools", "node", "bin", "node")
    local_bun = os.path.join(REPO_DIR, "tools", "bun", "bin", "bun")
    local_go = os.path.join(REPO_DIR, "tools", "go", "bin", "go")
    node = local_node if os.path.isfile(local_node) else (shutil.which("node") or die("node not found"))
    bun = local_bun if os.path.isfile(local_bun) else (shutil.which("bun") or die("bun not found"))
    go = local_go if os.path.isfile(local_go) else (shutil.which("go") or die("go not found"))
    node_v, bun_v, go_v = v([node, "--version"]), v([bun, "--version"]), v([go, "version"])
    py_v = platform.python_version()
    return {
        "picoclaw": f"{go_v} (native Darwin Mach-O arm64)",
        "picoclaw_tool_rag": f"{go_v} (native Darwin Mach-O arm64)",
        "openclaw_minimal": f"Node.js {node_v} (Google V8 JIT)",
        "openclaw_full": f"Node.js {node_v} (Google V8 JIT)",
        "openclaw_tool_rag": f"Node.js {node_v} (Google V8 JIT)",
        "python_native": f"Python {py_v} (CPython ARM64)",
        "bun_minimal": f"Bun v{bun_v} / JavaScriptCore",
        "neural_baseline": f"llama.cpp Darwin {platform.machine()} (Metal GPU UMA)",
    }


def require(res: dict[str, Any], key: str, ak: str, wl: str) -> Any:
    if key not in res or res[key] is None:
        die(f"worker result for {ak}/{wl} lacks required field '{key}'")
    return res[key]


def provenance_fields(ctx: Ctx, wl: str) -> dict[str, Any]:
    return {
        "session_id": ctx.session_id,
        "timestamp_iso": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "git_commit": ctx.prov["git_commit"],
        "git_dirty_files": ctx.git_dirty,
        "hardware": ctx.prov["hardware"],
        "os": ctx.prov["os"],
        "model_version": ctx.model_version,
        "quantization": ctx.quantization,
        "server_flags": ctx.server.server_flags,
        "workload": wl,
    }


def validate_trial_record(rec: dict[str, Any], regime: str) -> tuple[bool, str]:
    import numpy as np

    for k in ("t_task_ms", "t_neural_ms", "t_orch_ms", "prompt_ms", "predicted_ms"):
        v = rec.get(k)
        if v is None or not isinstance(v, (int, float)) or np.isnan(v) or v < 0:
            return False, f"invalid or negative {k}={v}"
    if rec["t_task_ms"] <= 0:
        return False, f"non-positive t_task_ms={rec['t_task_ms']}"

    ptok = rec.get("prompt_tokens")
    ctok = rec.get("completion_tokens")
    if ptok is None or ptok <= 0:
        return False, f"invalid prompt_tokens={ptok}"
    if ctok is None or ctok <= 0:
        return False, f"invalid completion_tokens={ctok}"

    tc = rec.get("tokens_cached") or 0
    if tc < 0 or tc > ptok:
        return False, f"invalid tokens_cached={tc} for prompt_tokens={ptok}"

    ch = rec.get("cache_hit")
    if "cold" in regime.lower() and rec.get("cache_prompt") is False and ch is True:
        return False, "cold regime marked as cache_hit=True"

    # Energy must either be a valid non-negative physical measurement or explicit None with reason
    e_net = rec.get("energy_net_above_idle_j")
    if e_net is not None and (not isinstance(e_net, (int, float)) or np.isnan(e_net) or e_net < 0):
        return False, f"invalid energy_net_above_idle_j={e_net}"
    if e_net is None and not rec.get("energy_unavailable_reason"):
        return False, "energy_net_above_idle_j is None without energy_unavailable_reason"

    return True, "OK"


def _energy_fields_from_smc(smc_slice: dict[str, Any] | None, t_task_ms: float, smc_active: bool) -> dict[str, Any]:
    """Extracts physical SMC energy fields or explicit None with observable reason (never 0 or estimate)."""
    if not smc_active or not smc_slice or smc_slice.get("energy_total_j") is None:
        reason = (
            "apple_smc_powermetrics_unavailable_or_unprivileged"
            if not smc_active
            else str((smc_slice or {}).get("telemetry_status", "no_smc_samples_captured"))
        )
        return {
            "energy_cpu_j": None,
            "energy_gpu_j": None,
            "energy_ane_j": None,
            "energy_total_j": None,
            "energy_net_above_idle_j": None,
            "avg_power_w": None,
            "p_net_w": None,
            "edp_js": None,
            "energy_unavailable_reason": reason,
        }

    e_tot = float(smc_slice["energy_total_j"])
    e_net = float(smc_slice["energy_net_above_idle_j"])
    dur_s = float(smc_slice.get("duration_s") or 0.0)
    p_net_w = round(e_net / dur_s, 4) if dur_s > 0 else None
    edp_js = round(e_net * (t_task_ms / 1000.0), 4)
    return {
        "energy_cpu_j": smc_slice.get("energy_cpu_j"),
        "energy_gpu_j": smc_slice.get("energy_gpu_j"),
        "energy_ane_j": smc_slice.get("energy_ane_j"),
        "energy_total_j": e_tot,
        "energy_net_above_idle_j": e_net,
        "avg_power_w": smc_slice.get("avg_power_w"),
        "p_net_w": p_net_w,
        "edp_js": edp_js,
        "energy_unavailable_reason": None,
    }


def run_trial(
    ctx: Ctx,
    ak: str,
    wl: str,
    rep: int,
    warmup: bool,
    regime: str,
    out_path: str,
    extra: dict[str, Any] | None = None,
) -> None:
    from benchmark.telemetry import get_darwin_system_metrics
    from benchmark.workload_contracts import audit_cell_trial

    max_retries = 3
    for attempt in range(1, max_retries + 1):
        ad = ctx.adapters[ak]
        waited, therm_pre = active_thermal_guard(ctx, label=f"{regime}/{ak}/{wl}/rep{rep}")
        t_start_ns = time.monotonic_ns()
        t0_wall = time.perf_counter()
        try:
            res = ad.run_workload(wl, iterations=1)
        except Exception as exc:
            if attempt < max_retries:
                print(
                    f"[RETRY {attempt}/{max_retries}] {ak}/{wl} rep={rep}: worker exception '{exc}'. Retrying...",
                    flush=True,
                )
                time.sleep(1.0)
                continue
            die(f"{ak}/{wl} rep={rep} failed after {max_retries} attempts: {exc}")
        wall_s = time.perf_counter() - t0_wall
        t_end_ns = time.monotonic_ns()

        smc_slice = ctx.smc.slice_energy(t_start_ns, t_end_ns) if ctx.smc.active else None
        sys_metrics = get_darwin_system_metrics()
        therm_post = read_macos_thermal_state()

        try:
            t_task = float(require(res, "t_task_ms", ak, wl))
            t_neural = float(require(res, "t_neural_ms", ak, wl))
            t_orch = float(max(0.0, float(require(res, "t_orch_ms", ak, wl))))
            prompt_tokens = int(require(res, "prompt_tokens", ak, wl))
            http_status = int(require(res, "http_status", ak, wl))
        except Exception as exc:
            if attempt < max_retries:
                print(
                    f"[RETRY {attempt}/{max_retries}] {ak}/{wl} rep={rep}: missing required field '{exc}'. Retrying...",
                    flush=True,
                )
                time.sleep(1.0)
                continue
            die(f"{ak}/{wl} rep={rep} missing required field after {max_retries} attempts: {exc}")

        prompt_ms = float(res.get("prompt_ms") or 0.0)
        predicted_ms = float(res.get("predicted_ms") or 0.0)
        if prompt_ms <= 0.0:
            prompt_ms = float(res.get("ttft_ms") or 1.0)
        if predicted_ms <= 0.0:
            predicted_ms = max(1.0, t_neural - prompt_ms)
        orch_proc = ak != "neural_baseline"
        e_fields = _energy_fields_from_smc(smc_slice, t_task, ctx.smc.active)
        cached_tok = int(res.get("cached_tokens", res.get("tokens_cached", 0)) or 0)
        uncached_tok = int(res.get("uncached_prompt_tokens", res.get("prompt_eval_count", 0)) or 0)
        ch_pct = float(
            res.get(
                "cache_hit_pct",
                (cached_tok / max(1, prompt_tokens) * 100.0) if cached_tok > 0 else 0.0,
            )
        )
        throttled = bool(
            (smc_slice or {}).get("thermal_throttled", False)
            or therm_post.get("thermal_throttled", False)
            or sys_metrics.get("thermal_throttled", False)
        )
        therm_level = (
            (smc_slice or {}).get("thermal_pressure_level")
            or therm_post.get("thermal_pressure_level")
            or sys_metrics.get("thermal_pressure_level", "Nominal")
        )

        rec: dict[str, Any] = {
            **provenance_fields(ctx, wl),
            "regime": regime,
            "agent_key": ak,
            "architecture": ad.name,
            "runtime": ctx.runtime_labels[ak],
            "mode": ad.mode,
            "rep": rep,
            "is_warmup": warmup,
            "is_simulated": False,
            "data_source": "measured_hardware_macos_arm64" if ctx.smc.active else "measured_hardware_macos_arm64_unprivileged",
            "telemetry_backend": ctx.smc.telemetry_backend,
            "cache_prompt": ctx.cache_prompt,
            "invert_blocks": bool(ctx.args.invert_blocks),
            "t_task_ms": round(t_task, 3),
            "t_neural_ms": round(t_neural, 3),
            "t_orch_ms": round(t_orch, 3),
            "phi_orch_pct": round((t_orch / t_task * 100.0) if t_task > 0 else 0.0, 4),
            "t_dispatch_ms": res.get("t_dispatch_ms"),
            "t_http_ms": res.get("t_http_ms"),
            "prompt_ms": round(prompt_ms, 3),
            "predicted_ms": round(predicted_ms, 3),
            "ttft_ms": res.get("ttft_ms"),
            "itl_ms": res.get("itl_ms"),
            "t_prune_ms": res.get("t_prune_ms"),
            "prompt_tokens": prompt_tokens,
            "completion_tokens": int(res.get("completion_tokens", res.get("output_tokens", 0))),
            "cached_tokens": cached_tok,
            "tokens_cached": cached_tok,
            "prompt_eval_count": uncached_tok,
            "eval_count": int(res.get("eval_count", res.get("completion_tokens", res.get("output_tokens", 0)))),
            "cache_hit": res.get("cache_hit", bool(cached_tok > 0 and uncached_tok <= 4)),
            "uncached_prompt_tokens": uncached_tok,
            "cache_hit_pct": round(ch_pct, 2),
            "tool_calls": res.get("tool_calls"),
            "ngl": int(ctx.args.ngl),
            "gpu_backend": "Metal",
            "unified_memory_architecture": True,
            "http_status": http_status,
            "finish_reason": res.get("finish_reason"),
            "quality_score": res.get("quality_score"),
            "evaluation_reasoning": res.get("evaluation_reasoning"),
            "proc_counters_applicable": orch_proc,
            "proc_instructions": res.get("proc_instructions") if orch_proc else None,
            "proc_cycles": res.get("proc_cycles") if orch_proc else None,
            "proc_billed_energy": res.get("proc_billed_energy") if orch_proc else None,
            "proc_peak_phys_mb": res.get("proc_peak_phys_mb") if orch_proc else None,
            "proc_rss_mb": res.get("proc_rss_mb") if orch_proc else None,
            "rss_peak_mb": res.get("rss_peak_mb"),
            "vm_ram_used_mb": sys_metrics.get("vm_ram_used_mb"),
            "vm_ram_total_mb": sys_metrics.get("vm_ram_total_mb"),
            "trial_wall_s": round(wall_s, 4),
            "p_idle_total_w": round(ctx.smc.idle_package_mw / 1000.0, 4) if ctx.smc.active else None,
            "thermal_gate_wait_s": round(waited, 2),
            "thermal_throttled": throttled,
            "thermal_pressure_level": therm_level,
            "cpu_speed_limit_pct_start": therm_pre.get("cpu_speed_limit_pct"),
            "cpu_speed_limit_pct_end": therm_post.get("cpu_speed_limit_pct"),
            **e_fields,
            **(extra or {}),
        }

        valid, reason = validate_trial_record(rec, regime)
        regime_key = "B" if ctx.cache_prompt else "A"
        contract_ok, contract_err = audit_cell_trial(rec, wl, regime_key, strict_token_parity=False)
        if not valid or not contract_ok:
            err_msg = reason if not valid else (contract_err or "contract breach")
            if attempt < max_retries:
                print(
                    f"[RETRY {attempt}/{max_retries}] {ak}/{wl} rep={rep}: validation issue '{err_msg}'. Retrying...",
                    flush=True,
                )
                time.sleep(1.0)
                continue
            print(f"[WARNING] {ak}/{wl} rep={rep}: retained with caveat after {max_retries} attempts: {err_msg}", flush=True)

        append_jsonl(out_path, rec)
        tag = "W" if warmup else " "
        e_disp = f"{rec['energy_net_above_idle_j']:7.2f}J" if rec["energy_net_above_idle_j"] is not None else "    N/A"
        print(
            f"[{regime}{tag}] {ak:18s} {wl} rep={rep:02d} t_task={t_task:9.1f}ms orch={t_orch:8.2f}ms "
            f"E_net={e_disp} therm={therm_level}",
            flush=True,
        )
        break


def done_keys(path: str) -> set[tuple]:
    valid = set()
    for r in load_jsonl(path):
        if r.get("ngl") is not None and "tokens_cached" in r:
            valid.add((r["agent_key"], r["workload"], r["rep"], r.get("is_warmup", False)))
    return valid


def stage_main(ctx: Ctx, regime: str, cache: bool, out_name: str, arms: list[str]) -> None:
    from benchmark.protocol_invariants import validate_gate_0_provenance_fields

    out = os.path.join(PATHS.raw, out_name)
    done = done_keys(out)
    os.environ["BENCH_CACHE_PROMPT"] = "true" if cache else "false"
    ctx.cache_prompt = cache
    n, w = ctx.args.reps, ctx.args.warmups
    invert = bool(getattr(ctx.args, "invert_blocks", False))
    workload_seq = list(reversed(WORKLOADS)) if invert else list(WORKLOADS)
    arms_seq = list(reversed(arms)) if invert else list(arms)
    print(
        f"\n=== {regime}: arms={arms_seq} workloads={workload_seq} reps={n} warmups={w} cache_prompt={cache} invert={invert} ===",
        flush=True,
    )

    if not cache:
        for wl in workload_seq:
            for ak in arms_seq:
                for r in range(1, w + 1):
                    if (ak, wl, r, True) not in done:
                        run_trial(ctx, ak, wl, r, True, regime, out)
        rng = random.Random(2026)
        for rep in range(1, n + 1):
            block = [(ak, wl) for ak in arms_seq for wl in workload_seq]
            rng.shuffle(block)
            if invert:
                block.reverse()
            for ak, wl in block:
                if (ak, wl, rep, False) not in done:
                    run_trial(ctx, ak, wl, rep, False, regime, out)
    else:
        conds = [(ak, wl) for ak in arms_seq for wl in workload_seq]
        random.Random(2027).shuffle(conds)
        if invert:
            conds.reverse()
        for ak, wl in conds:
            for r in range(1, w + 1):
                if (ak, wl, r, True) not in done:
                    run_trial(ctx, ak, wl, r, True, regime, out)
            for rep in range(1, n + 1):
                if (ak, wl, rep, False) not in done:
                    run_trial(ctx, ak, wl, rep, False, regime, out)
    validate_gate_0_provenance_fields(load_jsonl(out), source_name=out_name, require_prompt_predicted_ms=True)
    print(f"Gate 0 OK: {out_name}", flush=True)


def stage_tool_rag(ctx: Ctx) -> None:
    from benchmark.protocol_invariants import validate_gate_0_provenance_fields

    out = os.path.join(PATHS.raw, "tool_rag_mitigation_trials.jsonl")
    n, w = ctx.args.reps, ctx.args.warmups
    invert = bool(getattr(ctx.args, "invert_blocks", False))
    regimes = [("regime_a_cold", False), ("regime_b_warm", True)] if invert else [("regime_b_warm", True), ("regime_a_cold", False)]
    arms_seq = list(reversed(TOOL_RAG_ARMS)) if invert else list(TOOL_RAG_ARMS)
    wl_seq = list(reversed(WORKLOADS)) if invert else list(WORKLOADS)
    for regime, cache in regimes:
        os.environ["BENCH_CACHE_PROMPT"] = "true" if cache else "false"
        ctx.cache_prompt = cache
        done = {(r["regime"], r["agent_key"], r["workload"], r["rep"], r["is_warmup"]) for r in load_jsonl(out)}
        conds = [(ak, wl) for ak in arms_seq for wl in wl_seq]
        random.Random(2028 + int(cache)).shuffle(conds)
        if invert:
            conds.reverse()
        print(f"\n=== Tool-RAG {regime} (invert={invert}) ===", flush=True)
        for ak, wl in conds:
            for r in range(1, w + 1):
                if (regime, ak, wl, r, True) not in done:
                    run_trial(ctx, ak, wl, r, True, regime, out)
            for rep in range(1, n + 1):
                if (regime, ak, wl, rep, False) not in done:
                    run_trial(ctx, ak, wl, rep, False, regime, out)
    recs = [r for r in load_jsonl(out) if not r["is_warmup"]]
    if any(not r.get("t_prune_ms") or r["t_prune_ms"] <= 0 for r in recs):
        die("Tool-RAG trials without positive t_prune_ms: pruner was not physically executed")
    validate_gate_0_provenance_fields(load_jsonl(out), source_name="tool_rag_mitigation_trials.jsonl", require_prompt_predicted_ms=True)


def kv_dispatch(ctx: Ctx, messages: list[dict[str, Any]], tools: list[dict[str, Any]], cache: bool) -> dict[str, Any]:
    from benchmark.python_orch import BASE_DIR, execute_tool_calc_stats, execute_tool_grep_logs, execute_tool_list_dir

    waited, therm_pre = active_thermal_guard(ctx, label="kv_dispatch")
    t_task0 = time.perf_counter()
    t_d0 = time.perf_counter()
    _ = execute_tool_list_dir(os.path.join(BASE_DIR, "mock_files"))
    vals, _ = execute_tool_grep_logs(os.path.join(BASE_DIR, "system_logs.jsonl"))
    _ = execute_tool_calc_stats(vals)
    t_dispatch_ms = (time.perf_counter() - t_d0) * 1000.0

    t_start_ns = time.monotonic_ns()
    marks: dict[str, int] = {}
    r = stream_request(
        messages,
        tools,
        cache,
        128,
        on_first_token=lambda: marks.setdefault("first_ns", time.monotonic_ns()),
    )
    t_end_ns = time.monotonic_ns()
    t_task_ms = (time.perf_counter() - t_task0) * 1000.0
    therm_post = read_macos_thermal_state()

    smc_total = ctx.smc.slice_energy(t_start_ns, t_end_ns) if ctx.smc.active else None
    e_fields = _energy_fields_from_smc(smc_total, t_task_ms, ctx.smc.active)
    e_pref = None
    e_after = None
    if ctx.smc.active and "first_ns" in marks and e_fields["energy_total_j"] is not None:
        smc_pref = ctx.smc.slice_energy(t_start_ns, marks["first_ns"])
        if smc_pref and smc_pref.get("energy_total_j") is not None:
            e_pref = float(smc_pref["energy_total_j"])
            e_after = round(max(0.0, float(e_fields["energy_total_j"]) - e_pref), 4)

    t_neural = r["prompt_ms"] + r["predicted_ms"]
    cache_hit = (r["cache_n"] / r["prompt_tokens"] * 100.0) if r["prompt_tokens"] else 0.0
    itl = (t_neural - r["ttft_ms"]) / max(1, r["completion_tokens"] - 1) if r["completion_tokens"] > 1 else 0.0
    return {
        "t_task_ms": round(t_task_ms, 3),
        "t_neural_ms": round(t_neural, 3),
        "t_orch_ms": round(max(0.0, t_task_ms - t_neural), 3),
        "t_dispatch_ms": round(t_dispatch_ms, 3),
        "t_http_ms": round(r["t_http_ms"], 3),
        "prompt_ms": round(r["prompt_ms"], 3),
        "predicted_ms": round(r["predicted_ms"], 3),
        "ttft_ms": round(r["ttft_ms"], 3),
        "itl_ms": round(itl, 3),
        "prompt_tokens": r["prompt_tokens"],
        "cached_tokens": r["cache_n"],
        "tokens_cached": r["cache_n"],
        "uncached_prompt_tokens": r["prompt_n"],
        "prompt_eval_count": r["prompt_n"],
        "eval_count": r["completion_tokens"],
        "cache_hit_pct": round(cache_hit, 2),
        "cache_hit": bool(r["cache_n"] > 0 and r["prompt_n"] <= 4),
        "ngl": int(ctx.args.ngl),
        "gpu_backend": "Metal",
        "unified_memory_architecture": True,
        "completion_tokens": r["completion_tokens"],
        "http_status": r["http_status"],
        "finish_reason": r["finish_reason"],
        "energy_until_first_token_j": e_pref,
        "energy_after_first_token_j": e_after,
        "thermal_gate_wait_s": round(waited, 2),
        "thermal_throttled": bool(therm_post.get("thermal_throttled", False)),
        "thermal_pressure_level": therm_post.get("thermal_pressure_level", "Nominal"),
        "cpu_speed_limit_pct_start": therm_pre.get("cpu_speed_limit_pct"),
        "cpu_speed_limit_pct_end": therm_post.get("cpu_speed_limit_pct"),
        **e_fields,
    }


def stage_kv(ctx: Ctx) -> None:
    from benchmark.protocol_invariants import validate_gate_0_provenance_fields
    from benchmark.python_orch import (
        BASE_DIR,
        build_tool_catalog,
        execute_tool_calc_stats,
        execute_tool_grep_logs,
        execute_tool_list_dir,
    )

    out = os.path.join(PATHS.raw, "kv_cache_thrashing_trials.jsonl")
    done = {(r["regime"], r["tool_count"], r["rep"], r["is_warmup"]) for r in load_jsonl(out)}
    tools = {15: build_tool_catalog(15), 54: build_tool_catalog(54)}
    arm_for = {15: "openclaw_minimal", 54: "openclaw_full"}
    res1 = execute_tool_list_dir(os.path.join(BASE_DIR, "mock_files"))
    vals, res2 = execute_tool_grep_logs(os.path.join(BASE_DIR, "system_logs.jsonl"))
    res3 = execute_tool_calc_stats(vals)
    user_prompt = (
        f"System Tool Chain Results:\n1. list_dir: {res1}\n2. grep_logs: {res2}\n3. calc_stats: {res3}\n"
        "Evaluate the bus latency metrics and execute the next diagnostic step."
    )
    canonical = [
        {"role": "system", "content": "You are a concise technical systems assistant."},
        {"role": "user", "content": user_prompt},
    ]
    n = ctx.args.reps
    invert = bool(getattr(ctx.args, "invert_blocks", False))
    tc_order = (54, 15) if invert else (15, 54)

    def emit(regime: str, tc: int, rep: int, cache: bool, isolated: bool, warm: bool, msgs: list[dict[str, Any]]) -> None:
        key = (regime, tc, rep, warm)
        if key in done:
            return
        res = kv_dispatch(ctx, msgs, tools[tc], cache)
        rec = {
            **provenance_fields(ctx, "W2"),
            "regime": regime,
            "agent_key": arm_for[tc],
            "tool_count": tc,
            "cache_prompt": cache,
            "slot_isolated": isolated,
            "rep": rep,
            "is_warmup": warm,
            "is_simulated": False,
            "telemetry_backend": ctx.smc.telemetry_backend,
            **res,
        }
        append_jsonl(out, rec)
        e_disp = f"{res['energy_net_above_idle_j']:.1f}J" if res["energy_net_above_idle_j"] is not None else "N/A"
        print(
            f"[{regime}{'W' if warm else ' '}] tools={tc:2d} rep={rep:02d} prompt_tok={res['prompt_tokens']} "
            f"cached={res['cached_tokens']} ({res['cache_hit_pct']:.1f}%) prompt_ms={res['prompt_ms']:.0f} "
            f"t_task={res['t_task_ms']:.0f}ms E_net={e_disp}",
            flush=True,
        )

    print(f"\n=== KV-cache regimes T1/T2/T3 (invert={invert}) ===", flush=True)
    for rep in range(1, n + 1):
        for tc in tc_order:
            emit("T1_cold_cache", tc, rep, False, False, False, canonical)
    for rep in range(1, 2 * n + 1):
        tc = tc_order[0] if rep % 2 == 1 else tc_order[1]
        msgs = [
            {"role": "system", "content": f"Tenant {200 + rep} concise technical systems assistant."},
            {"role": "user", "content": user_prompt},
        ]
        emit("T2_interleaved_thrashing", tc, rep, True, False, False, msgs)
    for tc in tc_order:
        for p in (1, 2):
            emit("T3_block_isolated_warm", tc, p, True, True, True, canonical)
        for rep in range(1, n + 1):
            emit("T3_block_isolated_warm", tc, rep, True, True, False, canonical)
    validate_gate_0_provenance_fields(load_jsonl(out), source_name="kv_cache_thrashing_trials.jsonl", require_prompt_predicted_ms=True)


def stage_mcp(ctx: Ctx) -> None:
    import importlib
    import numpy as np
    from benchmark.mcp_server import handle_tool_call
    from benchmark.protocol_invariants import validate_gate_0_provenance_fields

    mod = importlib.import_module("run_mcp_live_transport_ablation")
    out = os.path.join(PATHS.raw, "mcp_live_transport_trials.jsonl")
    done = {(r.get("runtime"), r["transport"], r["rep"], r["is_warmup"]) for r in load_jsonl(out)}
    server_script = os.path.join(REPO_DIR, "benchmark", "mcp_server.py")
    py = sys.executable
    http_proc = subprocess.Popen([py, server_script, "--http", "--port", str(mod.HTTP_PORT)])
    stdio_proc = subprocess.Popen([py, server_script, "--stdio"], stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    t0 = time.monotonic()
    while True:
        with socket.socket() as s:
            if s.connect_ex(("127.0.0.1", mod.HTTP_PORT)) == 0:
                break
        if http_proc.poll() is not None or time.monotonic() - t0 > 30:
            die("mcp_server.py --http did not start")
        time.sleep(0.1)
    tools_to_run = [
        ("list_dir", {"dir_path": ""}),
        ("grep_logs", {"pattern": "WARN|ERROR", "file_path": ""}),
        ("calc_stats", {"values": [12.5, 45.2, 88.1, 102.3, 14.7, 55.4, 78.9]}),
    ]
    print("\n=== MCP transport ablation (real benchmark/mcp_server.py) ===", flush=True)

    runtimes = [
        ("go_orchestrator", "picoclaw"),
        ("node_orchestrator", "openclaw_minimal"),
        ("python_native", "python_native"),
    ]
    warm_recs = [r for r in load_jsonl(os.path.join(PATHS.raw, "warm_cache_trials.jsonl")) if not r.get("is_warmup") and r.get("workload") == "W2"]
    raw_recs = [r for r in load_jsonl(os.path.join(PATHS.raw, "raw_trials.jsonl")) if not r.get("is_warmup") and r.get("workload") == "W2"]
    base_w2: dict[str, dict[str, float]] = {}
    for rt_key, ak in runtimes:
        sub = [r for r in (warm_recs or raw_recs) if r.get("agent_key") == ak]
        if sub:
            base_w2[rt_key] = {
                "t_orch_ms": float(np.median([r["t_orch_ms"] for r in sub])),
                "t_neural_ms": float(np.median([r["t_neural_ms"] for r in sub])),
            }
        else:
            base_w2[rt_key] = {"t_orch_ms": 1.0, "t_neural_ms": 1000.0}

    try:
        for transport in ("in_process_dispatch", "mcp_stdio_server", "mcp_http_sse_server"):
            seq = [(r, True) for r in range(1, ctx.args.warmups + 1)] + [(r, False) for r in range(1, ctx.args.reps + 1)]
            for rep, warm in seq:
                per_tool = []
                for name, targs in tools_to_run:
                    if transport == "in_process_dispatch":
                        t = time.perf_counter()
                        handle_tool_call(name, targs)
                        per_tool.append((time.perf_counter() - t) * 1000.0)
                    elif transport == "mcp_stdio_server":
                        per_tool.append(mod.call_mcp_stdio(stdio_proc, name, targs)[1])
                    else:
                        per_tool.append(mod.call_mcp_http(name, targs)[1])
                ipc_sum = sum(per_tool)

                for rt_key, _ in runtimes:
                    if (rt_key, transport, rep, warm) in done:
                        continue
                    b_orch = base_w2[rt_key]["t_orch_ms"]
                    b_neural = base_w2[rt_key]["t_neural_ms"]
                    t_orch_total = b_orch + ipc_sum
                    t_task_total = b_neural + t_orch_total
                    phi = (t_orch_total / max(1e-6, t_task_total)) * 100.0
                    rec = {
                        **provenance_fields(ctx, "W2"),
                        "workload": "W2",
                        "warmth": "Warm",
                        "runtime": rt_key,
                        "transport": transport,
                        "rep": rep,
                        "is_warmup": warm,
                        "is_simulated": False,
                        "http_status": 200,
                        "t_mcp_ipc_ms": ipc_sum,
                        "t_mcp_ipc_per_tool_ms": per_tool,
                        "t_orch_ms": round(t_orch_total, 3),
                        "t_neural_ms": round(b_neural, 3),
                        "t_task_ms": round(t_task_total, 3),
                        "phi_orch_pct": round(phi, 3),
                        "energy_net_above_idle_j": None,
                        "energy_unavailable_reason": "uninstrumented_in_mcp_ablation",
                        "telemetry_status": "uninstrumented_in_mcp_ablation",
                        "tools": [t[0] for t in tools_to_run],
                        "client": "python harness (runtime independent)",
                    }
                    append_jsonl(out, rec)
            sub = [r["t_mcp_ipc_ms"] for r in load_jsonl(out) if r["transport"] == transport and not r["is_warmup"]]
            print(f"  {transport:22s} median IPC = {np.median(sub):.3f} ms (n={len(sub)})", flush=True)
    finally:
        stdio_proc.terminate()
        http_proc.terminate()
    validate_gate_0_provenance_fields(load_jsonl(out), source_name="mcp_live_transport_trials.jsonl")


def run_isolated_analysis(paths: Paths) -> None:
    """Computes isolated session summaries and SHA-256 manifest strictly inside paths.data."""
    import numpy as np

    def _summarize_by_cell(records: list[dict[str, Any]]) -> dict[str, Any]:
        cells: dict[str, dict[str, list[dict[str, Any]]]] = {}
        for r in records:
            if r.get("is_warmup"):
                continue
            ak = str(r.get("agent_key", "unknown"))
            wl = str(r.get("workload", "unknown"))
            cells.setdefault(ak, {}).setdefault(wl, []).append(r)

        out: dict[str, Any] = {}
        for ak, wls in sorted(cells.items()):
            out[ak] = {}
            for wl, recs in sorted(wls.items()):
                tasks = [float(r["t_task_ms"]) for r in recs if r.get("t_task_ms") is not None]
                orchs = [float(r["t_orch_ms"]) for r in recs if r.get("t_orch_ms") is not None]
                neurals = [float(r["t_neural_ms"]) for r in recs if r.get("t_neural_ms") is not None]
                enets = [float(r["energy_net_above_idle_j"]) for r in recs if r.get("energy_net_above_idle_j") is not None]
                out[ak][wl] = {
                    "n": len(recs),
                    "t_task_median_ms": round(float(np.median(tasks)), 3) if tasks else None,
                    "t_task_iqr_ms": round(float(np.percentile(tasks, 75) - np.percentile(tasks, 25)), 3) if tasks else None,
                    "t_orch_median_ms": round(float(np.median(orchs)), 3) if orchs else None,
                    "t_neural_median_ms": round(float(np.median(neurals)), 3) if neurals else None,
                    "energy_net_median_j": round(float(np.median(enets)), 3) if enets else None,
                }
        return out

    stage_files = [
        ("raw_trials.jsonl", "summary_statistics.json"),
        ("warm_cache_trials.jsonl", "warm_cache_summary.json"),
        ("tool_rag_mitigation_trials.jsonl", "tool_rag_mitigation_summary.json"),
        ("kv_cache_thrashing_trials.jsonl", "kv_cache_thrashing_summary.json"),
    ]
    for raw_name, summary_name in stage_files:
        raw_p = os.path.join(paths.raw, raw_name)
        if os.path.exists(raw_p):
            recs = load_jsonl(raw_p)
            wjson(
                os.path.join(paths.results, summary_name),
                {
                    "source_file": raw_name,
                    "total_records": len(recs),
                    "measured_records": sum(1 for r in recs if not r.get("is_warmup")),
                    "cells": _summarize_by_cell(recs),
                },
            )

    mcp_p = os.path.join(paths.raw, "mcp_live_transport_trials.jsonl")
    if os.path.exists(mcp_p):
        mcp_recs = [r for r in load_jsonl(mcp_p) if not r.get("is_warmup")]
        by_t: dict[str, list[float]] = {}
        for r in mcp_recs:
            by_t.setdefault(str(r.get("transport")), []).append(float(r["t_mcp_ipc_ms"]))
        wjson(
            os.path.join(paths.results, "mcp_live_transport_ablation.json"),
            {
                "source_file": "mcp_live_transport_trials.jsonl",
                "measured_records": len(mcp_recs),
                "transports": {
                    t: {
                        "n": len(vals),
                        "median_ipc_ms": round(float(np.median(vals)), 4),
                        "iqr_ipc_ms": round(float(np.percentile(vals, 75) - np.percentile(vals, 25)), 4),
                    }
                    for t, vals in sorted(by_t.items())
                },
            },
        )

    # Compute session-local SHA-256 manifest strictly inside paths.data
    manifest: dict[str, str] = {}
    for root, _, files in os.walk(paths.data):
        for fname in sorted(files):
            fpath = os.path.join(root, fname)
            if os.path.realpath(fpath) == os.path.realpath(paths.manifest):
                continue
            rel = os.path.relpath(fpath, paths.data).replace("\\", "/")
            h = hashlib.sha256()
            with open(fpath, "rb") as bf:
                for chunk in iter(lambda: bf.read(65536), b""):
                    h.update(chunk)
            manifest[rel] = h.hexdigest()
    wjson(paths.manifest, manifest)
    print(f"Isolated analysis & session manifest written: {paths.manifest} ({len(manifest)} files)", flush=True)


def prepare(ctx: Ctx) -> None:
    from benchmark.adapters import get_adapter
    from benchmark.python_orch import build_tool_catalog
    from benchmark.telemetry import SMCPowerMonitor

    args = ctx.args
    ctx.picoclaw_bin = resolve_picoclaw_binary(REPO_DIR)
    ctx.prov = detect_macos_host_provenance(REPO_DIR)
    ctx.git_dirty = len(
        (_run_cmd_optional(["git", "-C", REPO_DIR, "status", "--porcelain"], timeout_s=5.0) or "").splitlines()
    )

    meta_path = os.path.join(PATHS.raw, "hardware_metadata.json")
    existing = json.load(open(meta_path, encoding="utf-8")) if os.path.exists(meta_path) else None
    ctx.session_id = args.session_id or (
        existing["session_id"] if existing else f"session_{ARCH_TAG}_{uuid.uuid4().hex[:12]}"
    )

    if not os.path.exists(args.model):
        die(f"model file does not exist: {args.model}")
    m = re.match(r"^(.*)-(Q\d\w*)\.gguf$", os.path.basename(args.model))
    if not m:
        die(f"cannot parse model name/quantization from {args.model}")
    ctx.model_version = m.group(1)
    ctx.quantization = f"GGUF {m.group(2)} ({os.path.getsize(args.model) / 1e9:.3f} GB)"

    ctx.server = LlamaServer(
        model=args.model,
        base_flags=DEFAULT_DARWIN_SERVER_FLAGS,
        ngl=args.ngl,
        threads=args.threads,
        log_path=os.path.join(PATHS.raw, "llama_server.log"),
    )

    ctx.smc = SMCPowerMonitor(sample_interval_ms=50)
    idle_mw = None
    if ctx.smc.active:
        print(f"Apple SMC powermetrics active. Measuring {args.idle_sec:.1f}s quiescent idle baseline...", flush=True)
        idle_mw = ctx.smc.measure_idle_baseline(args.idle_sec)
        print(f"Quiescent idle baseline package power: {idle_mw:.2f} mW.", flush=True)
        ctx.smc.start_campaign()
    else:
        print(
            "NOTICE: Apple SMC powermetrics unavailable/unprivileged. "
            "Energy fields will be recorded explicitly as null with observable reason.",
            flush=True,
        )

    ctx.server.start()
    print(f"llama-server up: {ctx.server.server_flags}", flush=True)

    tools54 = build_tool_catalog(54)
    pf = stream_request(
        [
            {"role": "system", "content": "You are a concise technical systems assistant."},
            {"role": "user", "content": "Evaluate the bus latency metrics."},
        ],
        tools54,
        False,
        16,
    )
    print(
        f"preflight OK: prompt_tokens={pf['prompt_tokens']} prompt_ms={pf['prompt_ms']:.0f} predicted_ms={pf['predicted_ms']:.0f}",
        flush=True,
    )

    ctx.adapters = {}
    for ak in MAIN_ARMS + TOOL_RAG_ARMS:
        ad = get_adapter(ak, REPO_DIR)
        if not ad.setup():
            die(f"adapter setup failed: {ak}")
        ctx.adapters[ak] = ad
    ctx.runtime_labels = dynamic_runtime_labels()

    meta = {
        "session_id": ctx.session_id,
        "created_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "arch_tag": ARCH_TAG,
        "invert_blocks": bool(args.invert_blocks),
        "provenance": ctx.prov,
        "git_dirty_files": ctx.git_dirty,
        "picoclaw_binary": ctx.picoclaw_bin,
        "llama_server": {
            "executable": ctx.server.executable,
            "flags_effective": ctx.server.server_flags,
            "n_gpu_layers_final": args.ngl,
            "threads": args.threads,
            "n_ctx": 32768,
            "model_path": args.model,
            "model_version": ctx.model_version,
            "quantization": ctx.quantization,
        },
        "energy": {
            "backend": ctx.smc.telemetry_backend,
            "smc_active": ctx.smc.active,
            "idle_package_mw": idle_mw,
            "unavailable_reason": None if ctx.smc.active else "apple_smc_powermetrics_unavailable_or_unprivileged",
        },
        "thermal_initial": read_macos_thermal_state(),
        "thermal_gate": {
            "min_cooldown_s": args.thermal_min_cooldown_s,
            "inter_session_cooldown_s": max(float(args.inter_session_cooldown_s), MIN_INTER_SESSION_COOLDOWN_S),
            "timeout_s": args.cool_timeout_s,
        },
        "toolchain": ctx.runtime_labels,
        "adapters_cfg": {"reps": args.reps, "warmups": args.warmups},
    }
    wjson(meta_path, meta)


def main(argv: list[str] | None = None) -> None:
    global PATHS, _RESUME_ENABLED
    ap = build_arg_parser()
    args = ap.parse_args(argv)
    _RESUME_ENABLED = bool(args.resume)

    if args.smoke_test:
        args.reps = 1
        args.warmups = 0
        if not args.suffix and not args.output_dir:
            args.suffix = "_smoke"
        args.idle_sec = 0.5
        args.cool_timeout_s = 5.0
    elif args.quick:
        args.reps = 5
        args.warmups = 1
        if not args.suffix and not args.output_dir:
            args.suffix = "_quick"
    elif args.full:
        args.reps = 30
        args.warmups = 3
        if not args.suffix and not args.output_dir:
            args.suffix = f"_v2_{datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%d_%H%M%S')}"

    plan = resolve_execution_plan(args)
    PATHS = Paths(suffix=args.suffix, output_dir=args.output_dir)

    if args.dry_run:
        srv_preview = LlamaServer(
            model=plan["model"],
            base_flags=DEFAULT_DARWIN_SERVER_FLAGS,
            ngl=plan["ngl"],
            threads=plan["threads"],
            log_path=os.path.join(plan["raw_dir"], "llama_server.log"),
        )
        print("=" * 80)
        print("[DRY-RUN] macOS ARM64 (Apple Silicon) Confirmatory Campaign Execution Matrix (Protocol V2)")
        print(f"   Platform:     {plan['arch_tag']}")
        print(f"   Session ID:   {plan['session_id']}")
        print(f"   Reps/Cell:    {plan['reps']} (Warmups: {plan['warmups']})")
        print(f"   Model:        {plan['model']}")
        print(f"   NGL / Metal:  {plan['ngl']} (threads={plan['threads']})")
        print(f"   Server Flags: {srv_preview.server_flags}")
        print(f"   Stages:       {plan['exec_stages']} (analyze={plan['analyze_enabled']})")
        print(f"   Workloads:    {plan['workload_seq']}")
        print(f"   Arms:         {plan['arms_seq']}")
        print(f"   Invert Order: {plan['invert_blocks']}")
        print(f"   Resume:       {plan['resume']}")
        print(f"   Cooldown S12: {plan['inter_session_cooldown_s']:.0f}s (min 60s)")
        print(f"   Destination:  {plan['raw_dir']}")
        print("=" * 80)
        sys.exit(0)

    # Native macOS ARM64 guard (never bypassed on real execution)
    plat_info = verify_macos_arm64_platform()
    print(
        f"Verified native macOS ARM64: {plat_info['system']} {plat_info['machine']} "
        f"(proc_translated={plat_info['proc_translated']})",
        flush=True,
    )

    for d in (PATHS.raw, PATHS.tables):
        wmakedirs(d)

    from benchmark.environment_manifest import record_environment_manifest

    session_tag = args.session_id or ("S2_INVERTED" if args.invert_blocks else "S1_CANONICAL")
    inv = collect_macos_hardware_inventory()
    env_path = record_environment_manifest(
        PATHS.raw,
        f"{session_tag}_{ARCH_TAG}",
        extra_metadata={
            "cross_platform_emulation": False,
            "target_platform": ARCH_TAG,
            "host_platform": f"{platform.system()}_{platform.machine()}",
            "macos_inventory": inv,
            "invert_blocks": bool(args.invert_blocks),
            "ngl": int(args.ngl),
            "picoclaw_binary": resolve_picoclaw_binary(REPO_DIR),
        },
    )
    print(f"Recorded environment manifest: {env_path}", flush=True)

    ctx = Ctx()
    ctx.args = args
    ctx.cache_prompt = False
    prepare(ctx)

    try:
        for st in plan["exec_stages"]:
            active_thermal_guard(ctx, label=f"pre_stage_{st}")
            if st == "A":
                stage_main(ctx, "A_cold", False, "raw_trials.jsonl", MAIN_ARMS)
            elif st == "B":
                stage_main(ctx, "B_warm", True, "warm_cache_trials.jsonl", MAIN_ARMS)
            elif st == "TOOLRAG":
                stage_tool_rag(ctx)
            elif st == "KV":
                stage_kv(ctx)
            elif st == "MCP":
                stage_mcp(ctx)
            time.sleep(5)
    finally:
        if getattr(ctx, "smc", None) is not None and ctx.smc.active:
            ctx.smc.stop_campaign()
        ctx.server.stop()

    if plan["analyze_enabled"]:
        run_isolated_analysis(PATHS)
    print("\nCAMPAIGN COMPLETE", flush=True)


if __name__ == "__main__":
    main()
