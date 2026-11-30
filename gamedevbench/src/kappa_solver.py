#!/usr/bin/env python3
"""Kappa solver: a harness around a vendor agent runtime (Codex CLI, Claude Code or Google's Antigravity CLI).

The model, its tools and its file access are the vendor runtime's. Kappa adds, behind switches:
  guide    a working method aimed at the benchmark's published failure causes
  gdcheck  an engine-backed inspection command on PATH
  visual   render-and-look guidance for visual tasks
  cleanup  scratch space outside the project, and removal of leftover scratch files
  time     a stated time budget and an internal deadline
  verify   a second pass that re-checks the work from disk (resume the session, or a fresh reviewer)
  lean     a compact Codex system prompt and no unused Codex prompt blocks, to cut the prefix re-sent per request
  cachekey a stable provider cache key (Codex), so tasks share the cached prefix instead of each starting cold
  sysguide / guidefirst   the guidance placed before the task text (system part or head of the message), where
           every task shares it

The switch set comes from the KAPPA_PROFILE environment variable so two runs can differ in exactly one
switch. `none` reproduces the vendor solver's behaviour and is the control for every comparison.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
import signal
import subprocess
import time
from pathlib import Path
from typing import Optional

from gamedevbench.kappa import prompts, vertex_adc
from gamedevbench.src.base_solver import BaseSolver
from gamedevbench.src.utils.data_types import SolverResult, TokenUsage
from gamedevbench.src.utils.prompts import create_task_prompt

KAPPA_ROOT = Path(__file__).resolve().parents[1] / "kappa"
SCRATCH = Path("/tmp/kappa")
PROFILES = {
    "none": set(),
    "guide": {"guide", "visual", "cleanup", "time"},
    "v0": {"guide", "gdcheck", "visual", "cleanup", "time"},
    "v1": {"guide", "robust", "gdcheck", "visual", "cleanup", "time"},
    "v2": {"guide", "robust", "gdcheck", "selftest", "visual", "cleanup", "time"},
    "v3": {"guide", "robust", "gdcheck", "craft", "trace", "visual", "cleanup", "time"},
    "v4": {"guide", "robust", "gdcheck", "craft", "trace", "visual", "cleanup", "time"},  # v3 switches, round-2 text and tools
    "v4-lean": {"guide", "robust", "gdcheck", "craft", "trace", "visual", "cleanup", "time", "lean"},
    "v5": {"guide", "robust", "gdcheck", "craft", "trace", "visual", "cleanup", "time"},  # v4 switches, round-3 text and tools
    "v5-lean": {"guide", "robust", "gdcheck", "craft", "trace", "visual", "cleanup", "time", "lean"},
    "v5-claude": {"guide", "robust", "gdcheck", "craft", "trace", "visual", "cleanup", "time", "cnative", "verify-resume"},
    "v6": {"guide", "robust", "gdcheck", "craft", "trace", "visual", "cleanup", "time"},  # v5 + case check, enum line Claude-only
    "v6-lean": {"guide", "robust", "gdcheck", "craft", "trace", "visual", "cleanup", "time", "lean"},
    "v6-claude": {"guide", "robust", "gdcheck", "craft", "trace", "visual", "cleanup", "time", "cnative", "verify-resume"},
    "v7": {"guide", "robust", "gdcheck", "craft", "trace", "visual", "cleanup", "time"},  # v6 + condition-only line
    "v7-lean": {"guide", "robust", "gdcheck", "craft", "trace", "visual", "cleanup", "time", "lean"},
    "v7-claude": {"guide", "robust", "gdcheck", "craft", "trace", "visual", "cleanup", "time", "cnative", "verify-resume"},
    "v8-lean": {"guide", "robust", "gdcheck", "craft", "trace", "visual", "cleanup", "time", "lean"},  # v7 + round-3 text
    "v8-claude": {"guide", "robust", "gdcheck", "craft", "trace", "visual", "cleanup", "time", "cnative", "verify-resume"},
    "v9-lean": {"guide", "robust", "gdcheck", "craft", "trace", "visual", "cleanup", "time", "lean"},  # v8 + batch-steps line (dropped)
    "v10-lean": {"guide", "robust", "gdcheck", "craft", "trace", "visual", "cleanup", "time", "lean", "gate"},  # v8 text, topic-gated
    "v11-lean": {"guide", "robust", "gdcheck", "craft", "trace", "visual", "cleanup", "time", "lean", "gate"},  # v10 + sheet grid fix
    "v11-lean-verify": {"guide", "robust", "gdcheck", "craft", "trace", "visual", "cleanup", "time", "lean", "gate", "verify-resume"},
    "v12-lean": {"guide", "robust", "gdcheck", "craft", "trace", "visual", "cleanup", "time", "lean", "gate", "nochange"},  # v11 + no-change guard + scene warnings
    "v13-lean": {"guide", "robust", "gdcheck", "craft", "trace", "visual", "cleanup", "time", "lean", "gate", "nochange"},  # v12 + half-size extents line (no effect; text removed again)
    # v12 text with a shared provider cache (kappa/cache_proxy.py). v14/v15 forced Codex onto HTTP, which changed
    # its behaviour; v16 keeps its WebSocket transport. -key: the stable key alone. -sys: the guidance (ungated) in
    # the system part, where every task shares it. -first: the guidance at the head of the first message (not
    # cached by the provider). -lt: also without the Codex tool text the agent does not use (web search, goals).
    "v14-key": {"guide", "robust", "gdcheck", "craft", "trace", "visual", "cleanup", "time", "lean", "gate", "nochange", "cachekey", "httponly"},
    "v14-sys": {"guide", "robust", "gdcheck", "craft", "trace", "visual", "cleanup", "time", "lean", "nochange", "cachekey", "httponly", "sysguide"},
    "v14-first": {"guide", "robust", "gdcheck", "craft", "trace", "visual", "cleanup", "time", "lean", "nochange", "cachekey", "httponly", "guidefirst"},
    "v15-sys": {"guide", "robust", "gdcheck", "craft", "trace", "visual", "cleanup", "time", "lean", "nochange", "cachekey", "httponly", "sysguide", "leantools"},
    "v16-key": {"guide", "robust", "gdcheck", "craft", "trace", "visual", "cleanup", "time", "lean", "gate", "nochange", "cachekey"},
    "v16-sys": {"guide", "robust", "gdcheck", "craft", "trace", "visual", "cleanup", "time", "lean", "nochange", "cachekey", "sysguide"},
    "v16-lt": {"guide", "robust", "gdcheck", "craft", "trace", "visual", "cleanup", "time", "lean", "nochange", "cachekey", "sysguide", "leantools"},
    # v16-lt with the test-scene block kept in the first message, after the task text.
    "v17-lt": {"guide", "robust", "gdcheck", "craft", "trace", "visual", "cleanup", "time", "lean", "nochange", "cachekey", "sysguide", "leantools", "robustuser"},
    # The guidance (ungated) at the head of the first message, its end marked as a cache breakpoint by the relay:
    # next to the task text, as in v12, and shared by every task.
    "v18-lt": {"guide", "robust", "gdcheck", "craft", "trace", "visual", "cleanup", "time", "lean", "nochange", "cachekey", "guidefirst", "breakpoint", "leantools"},
    # The bulk of the guidance (ungated) at the head of the first message, cached through a breakpoint; then the task
    # text; then the test-scene block, whose rules are followed only when they come after the task.
    "v19": {"guide", "robust", "gdcheck", "craft", "trace", "visual", "cleanup", "time", "lean", "nochange", "cachekey", "guidefirst", "breakpoint", "robustuser"},
    "v19-lt": {"guide", "robust", "gdcheck", "craft", "trace", "visual", "cleanup", "time", "lean", "nochange", "cachekey", "guidefirst", "breakpoint", "robustuser", "leantools"},
    # One-factor variants of v16-key, to separate the effects of tool text, gating and guidance placement.
    "x-key-lt": {"guide", "robust", "gdcheck", "craft", "trace", "visual", "cleanup", "time", "lean", "gate", "nochange", "cachekey", "leantools"},
    "x-key-ungated": {"guide", "robust", "gdcheck", "craft", "trace", "visual", "cleanup", "time", "lean", "nochange", "cachekey"},
    "x-first-bp": {"guide", "robust", "gdcheck", "craft", "trace", "visual", "cleanup", "time", "lean", "nochange", "cachekey", "guidefirst", "breakpoint"},
    # Gemini through the Antigravity CLI. g1: the v12 text plus a note to keep commands in the foreground (the CLI
    # moves slow ones to background tasks and can then wait on them until the deadline). g1-verify adds the review
    # pass that the Claude profiles use.
    "g1": {"guide", "robust", "gdcheck", "craft", "trace", "visual", "cleanup", "time", "gate", "nochange", "foreground"},
    "g1-verify": {"guide", "robust", "gdcheck", "craft", "trace", "visual", "cleanup", "time", "gate", "nochange", "foreground", "verify-resume"},
    "guide-robust": {"guide", "robust", "visual", "cleanup", "time"},
    "v0-verify": {"guide", "gdcheck", "visual", "cleanup", "time", "verify-resume"},
    "v0-review": {"guide", "gdcheck", "visual", "cleanup", "time", "verify-fresh"},
}
KNOWN_FEATURES = {"guide", "robust", "craft", "trace", "cnative", "gate", "nochange", "selftest", "gdcheck", "visual", "cleanup", "time", "verify-resume", "verify-fresh", "lean",
                  "cachekey", "shard1", "shard8", "sysguide", "guidefirst", "leantools", "httponly", "robustuser", "breakpoint",
                  "foreground"}
RESERVE_SECONDS = 20          # kept back for cleanup and writing the result
MIN_VERIFY_SECONDS = 100      # skip the second pass when less than this remains
VERIFY_SHARE = 0.30           # share of the budget held for the second pass
SCRATCH_PREFIXES = ("tmp", "temp", "scratch", "debug", "verify", "check", "probe", "inspect", "output", "kappa_")
MEDIA_SUFFIXES = {".avi", ".wav", ".mp4", ".webm", ".ogv", ".png", ".jpg", ".jpeg", ".gif"}
CODEX_DISABLED_FEATURES = (
    "apps", "browser_use", "browser_use_external", "browser_use_full_cdp_access", "computer_use",
    "enable_mcp_apps", "image_generation", "in_app_browser", "memories", "plugins", "remote_plugin",
    "standalone_web_search",
)
# `lean` (verified with `codex debug prompt-input` on codex-cli 0.172.0). The instructions file replaces Codex's
# ~5.4k-token base instructions. The catalog is the live gpt-6.2-sol entry with `multi_agent_version` and
# `experimental_supported_tools` cleared, which drops the sub-agent role, mode and tools, the async user-input and
# message tools and the clock tools; it is used only for models it lists. The other settings drop the skills list
# and the collaboration-mode block; disabling multi_agent drops the deferred sub-agent namespace.
LEAN_INSTRUCTIONS = KAPPA_ROOT / "codex_base.md"
LEAN_CATALOG = KAPPA_ROOT / "codex_catalog.json"
LEAN_CODEX_CONFIG = ("skills.include_instructions=false", "include_collaboration_mode_instructions=false")
LEAN_CODEX_DISABLED_FEATURES = ("multi_agent",)
# `leantools` (measured on real requests through kappa/cache_proxy.py, codex-cli 0.172.0): the hosted web-search tool
# is 2,464 tokens of every request and the three goal tools 632; together 42% of the 7,366-token static prefix.
# `codex debug prompt-input` does not show either, so the earlier `lean` measurement missed them. In a full run the
# agent searched the web in 7 of 333 tasks and never used a goal tool.
LEANTOOLS_CODEX_OPTIONS = ("--disable", "goals", "-c", 'web_search="disabled"')


def parse_profile(value: Optional[str]) -> tuple[str, set]:
    name = (value or "v0").strip()
    if name in PROFILES:
        return name, set(PROFILES[name])
    features = {part.strip() for part in name.split("+") if part.strip()}
    unknown = features - KNOWN_FEATURES
    if unknown:
        raise ValueError(f"Unknown KAPPA_PROFILE switches: {sorted(unknown)}")
    return name, features


def _lean_codex_options(model: Optional[str], instructions: Path = LEAN_INSTRUCTIONS) -> list:
    """Global Codex options for the `lean` switch. Paths are inside the package, which the sandbox mounts in place."""
    options = []
    for feature in LEAN_CODEX_DISABLED_FEATURES:
        options.extend(["--disable", feature])
    options.extend(["-c", f"model_instructions_file={json.dumps(str(instructions))}"])
    catalog = json.loads(LEAN_CATALOG.read_text(encoding="utf-8"))
    if model and model in {entry.get("slug") for entry in catalog.get("models", [])}:
        options.extend(["-c", f"model_catalog_json={json.dumps(str(LEAN_CATALOG))}"])
    for setting in LEAN_CODEX_CONFIG:
        options.extend(["-c", setting])
    return options


def _add_usage(total: TokenUsage, part: Optional[TokenUsage]) -> None:
    if not part:
        return
    for field in ("input_tokens", "output_tokens", "total_tokens", "cache_read_tokens", "cache_write_tokens"):
        setattr(total, field, getattr(total, field) + getattr(part, field))


class KappaSolver(BaseSolver):
    SUPPORTS_MCP = False
    SUPPORTS_SYSTEM_PROMPT = True
    SUPPORTS_EFFORT = True

    def __init__(
        self,
        timeout_seconds: Optional[int] = 600,
        debug: bool = False,
        use_mcp: bool = False,
        use_runtime_video: bool = False,
        model: Optional[str] = None,
        effort: Optional[str] = None,
    ):
        super().__init__(timeout_seconds, debug, use_mcp, use_runtime_video)
        self.model = model
        self.effort = effort
        lowered = (model or "").lower()
        self.runtime = "claude" if lowered.startswith("claude") else "agy" if lowered.startswith("gemini") else "codex"
        self._agy_usage: dict = {}
        self.profile_name, self.features = parse_profile(os.environ.get("KAPPA_PROFILE"))
        self._claude_costs = {}
        self._cache_proxy = None
        self._vertex = None
        self._shared_instructions: Optional[Path] = None
        self.confined = os.environ.get("GAMEDEVBENCH_CONFINED") == "1"
        self.log: list[dict] = []

    @staticmethod
    def is_rate_limit_error(error_message: str) -> bool:
        text = error_message.lower()
        keywords = ("overloaded", "rate limit", "rate_limit", "ratelimit", "quota exceeded", "quota_exceeded",
                    "too many requests", "usage limit", "insufficient_quota")
        return bool(re.search(r"\b429\b", text)) or any(k in text for k in keywords)

    # ------------------------------------------------------------------ orchestration
    def solve_task(self) -> SolverResult:
        config = self.load_config()
        if not config or "instruction" not in config:
            return SolverResult(success=False, message="Could not load task configuration", duration_seconds=0.0)
        instruction = config["instruction"]
        started = time.time()
        budget = float(self.timeout_seconds) if self.timeout_seconds else 0.0
        deadline = started + budget - RESERVE_SECONDS if budget else None
        remaining = lambda: (deadline - time.time()) if deadline else None

        try:
            return self._solve(config, instruction, started, budget, remaining)
        finally:
            if self._cache_proxy:
                self._cache_proxy.stop()
                self._cache_proxy = None
            if self._vertex:
                self._vertex.stop()
                self._vertex = None

    def _solve(self, config: dict, instruction: str, started: float, budget: float, remaining) -> SolverResult:
        workspace = Path.cwd()
        before = self._snapshot(workspace)
        digest_before = self._digest(workspace) if "nochange" in self.features else None
        SCRATCH.mkdir(parents=True, exist_ok=True)
        environment = dict(os.environ)
        if "gdcheck" in self.features:
            environment["PATH"] = f"{KAPPA_ROOT / 'bin'}:{environment.get('PATH', '')}"
        environment["KAPPA_SCRATCH"] = str(SCRATCH)

        if "sysguide" in self.features and self.runtime == "codex":
            # Codex sends this file as its first system message, ahead of everything that names the task.
            self._shared_instructions = SCRATCH.parent / "kappa_codex_instructions.md"
            self._shared_instructions.write_text(
                LEAN_INSTRUCTIONS.read_text(encoding="utf-8").rstrip("\n") + prompts.SHARED_SYSTEM_HEAD
                + prompts.shared_guidance(self.features, int(budget // 60)), encoding="utf-8")
        if self.features:
            prompt = prompts.build_task_prompt(instruction, self.features, int(budget // 60))
        else:
            prompt = create_task_prompt(config, self.use_runtime_video, False)  # the vendor solvers' prompt, unchanged

        wants_verify = bool({"verify-resume", "verify-fresh"} & self.features)
        usage, cost, model_used, messages, outputs = TokenUsage(), 0.0, self.model or self.runtime, [], []
        rate_limited = False

        solve_limit = remaining()
        if wants_verify and solve_limit is not None:
            solve_limit = max(60.0, solve_limit - budget * VERIFY_SHARE)
        stage = self._run_stage("solve", prompt, environment, solve_limit, session=None)
        _add_usage(usage, stage["usage"]); cost += stage["cost"]; model_used = stage["model"] or model_used
        messages.append(f"solve: {stage['status']}"); outputs.append(stage["stdout"]); rate_limited |= stage["rate_limited"]

        left = remaining()
        if wants_verify and stage["status"] in ("completed", "deadline") and (left is None or left >= MIN_VERIFY_SECONDS):
            resume = "verify-resume" in self.features and stage["session"]
            template = prompts.VERIFY_RESUME if resume else prompts.VERIFY_FRESH
            text = template.format(instruction=instruction)
            if not resume:
                text += prompts.BASE + (prompts.GDCHECK if "gdcheck" in self.features else "") + prompts.CLEAN
            verify = self._run_stage("verify", text, environment, left, session=stage["session"] if resume else None)
            _add_usage(usage, verify["usage"]); cost += verify["cost"]
            messages.append(f"verify({'resume' if resume else 'fresh'}): {verify['status']}"); outputs.append(verify["stdout"])
            rate_limited |= verify["rate_limited"]
        elif wants_verify:
            messages.append("verify: skipped")

        if "nochange" in self.features and stage.get("session") and stage["status"] == "completed" \
                and self._digest(workspace) == digest_before:
            left = remaining()
            if left is None or left >= MIN_VERIFY_SECONDS:
                nudge = self._run_stage("nochange", prompts.NOCHANGE_RESUME.format(instruction=instruction), environment,
                                        left, session=stage["session"])
                _add_usage(usage, nudge["usage"]); cost += nudge["cost"]
                messages.append(f"nochange(resume): {nudge['status']}"); outputs.append(nudge["stdout"])
                rate_limited |= nudge["rate_limited"]

        removed = self._cleanup(workspace, before) if "cleanup" in self.features else []
        if removed:
            messages.append(f"removed scratch: {', '.join(removed[:12])}")

        header = {"kappa_profile": self.profile_name, "features": sorted(self.features), "runtime": self.runtime,
                  "stages": self.log, "removed": removed}
        failed = stage["status"] == "error"
        return SolverResult(
            success=not failed,
            message=f"[kappa {self.profile_name}] " + "; ".join(messages) + (f"; {stage['error']}" if failed else ""),
            duration_seconds=time.time() - started,
            stdout="KAPPA_HEADER " + json.dumps(header) + "\n" + "\n".join(outputs),
            stderr=stage["error"] if failed else "",
            token_usage=usage if (usage.total_tokens or usage.cache_read_tokens) else None,
            model=model_used,
            cost_usd=cost,
            is_rate_limited=rate_limited and failed,
        )

    def _run_stage(self, name: str, prompt: str, environment: dict, limit: Optional[float], session: Optional[str]) -> dict:
        started = time.time()
        try:
            if self.runtime == "claude":
                result = asyncio.run(self._claude(prompt, environment, limit, session))
            elif self.runtime == "agy":
                result = self._agy(prompt, environment, limit, session)
            else:
                result = self._codex(prompt, environment, limit, session)
        except Exception as error:  # the workspace is still graded, so report and carry on
            result = {"status": "error", "error": str(error), "stdout": "", "usage": None, "cost": 0.0, "model": None, "session": None}
        result.setdefault("error", "")
        result["rate_limited"] = result["status"] == "error" and self.is_rate_limit_error(result["error"])
        entry = {"stage": name, "status": result["status"], "seconds": round(time.time() - started, 1),
                 "resumed": bool(session)}
        if self._cache_proxy:
            # [input, cached] per model request, to show where the uncached input went.
            entry["requests"] = self._cache_proxy.take_usage()
            if name == "solve":
                entry["first_request"] = self._cache_proxy.first_shape
            entry["transports"] = dict(self._cache_proxy.transports)
        if result["usage"]:
            entry.update(input=result["usage"].input_tokens, cached=result["usage"].cache_read_tokens,
                         output=result["usage"].output_tokens, cost=round(result["cost"], 4))
        self.log.append(entry)
        return result

    # ------------------------------------------------------------------ Codex runtime
    def _codex(self, prompt: str, environment: dict, limit: Optional[float], session: Optional[str]) -> dict:
        from gamedevbench.src.codex_solver import CodexSolver

        parser = CodexSolver(model=self.model, effort=self.effort)
        command = ["codex"]
        if self.confined:
            for feature in CODEX_DISABLED_FEATURES:
                command.extend(["--disable", feature])
        if "lean" in self.features:
            command.extend(_lean_codex_options(self.model, self._shared_instructions or LEAN_INSTRUCTIONS))
        if "leantools" in self.features:
            command.extend(LEANTOOLS_CODEX_OPTIONS)
        if "cachekey" in self.features:
            command.extend(self._cache_key_options(environment))
        command.extend(["-a", "never", "exec"])
        if session:
            command.append("resume")
        command.extend(["--skip-git-repo-check", "--json"])
        if self.model:
            command.extend(["-m", self.model])
        if self.effort:
            command.extend(["-c", f'model_reasoning_effort="{self.effort}"'])
        # Inside the benchmark's own Bubblewrap boundary Codex cannot nest a second sandbox.
        sandbox = "danger-full-access" if self.confined else "workspace-write"
        command.extend(["-c", f'sandbox_mode="{sandbox}"'])
        if session:
            command.extend([session, prompt])
        else:
            command.extend(["-C", str(Path.cwd()), prompt])

        status, stdout, stderr, code = self._run(command, environment, limit)
        usage = parser._parse_token_usage(stdout)
        model = parser._parse_model_name(stdout) or self.model
        found = re.search(r'"type":"thread\.started","thread_id":"([^"]+)"', stdout)
        if status == "completed" and code != 0:
            status = "error"
        return {"status": status, "error": f"codex exit {code}: {stderr.strip()[-600:]}" if status == "error" else "",
                "stdout": stdout, "usage": usage, "cost": usage.calculate_cost(model or "codex") if usage else 0.0,
                "model": model, "session": found.group(1) if found else session}

    def _cache_key_options(self, environment: dict) -> list:
        """Starts the loopback relay once per task and points Codex at it (see kappa/cache_proxy.py).

        Codex keys the provider's prompt cache to the conversation, so every task pays full price for a prefix that
        is identical across tasks. The relay sends one key per (profile, model, shard) instead. A conversation
        always maps to the same shard, which keeps its own requests on one cache while spreading the request rate.
        """
        from gamedevbench.kappa.cache_proxy import CacheKeyProxy

        if not self._cache_proxy:
            shards = 1 if "shard1" in self.features else 8 if "shard8" in self.features else 4
            shared = "breakpoint" in self.features and "guidefirst" in self.features
            self._cache_proxy = CacheKeyProxy(cache_key=f"kappa-{self.profile_name}-{self.model}-{self.effort}",
                                              shards=shards, shared_head="# Working on this Godot project" if shared else None,
                                              shared_end=prompts.TASK_HEADING if shared else None).start()
        for name in ("NO_PROXY", "no_proxy"):  # the relay is local; only its upstream leg uses the provider proxy
            environment[name] = "127.0.0.1,localhost"
        if "httponly" in self.features:
            # A provider entry without WebSocket support: Codex posts every request over HTTP. Kept to reproduce
            # the v14/v15 runs; with identical prompts it ran 18% fewer commands per task and scored lower.
            provider = {"name": "OpenAI", "base_url": self._cache_proxy.base_url, "wire_api": "responses",
                        "requires_openai_auth": True, "supports_websockets": False}
            table = "{" + ", ".join(f"{key}={json.dumps(value)}" for key, value in provider.items()) + "}"
            return ["-c", f"model_providers.kappa={table}", "-c", 'model_provider="kappa"']
        # The built-in provider with another base URL keeps Codex's own transport (WebSocket) and request shape.
        return ["-c", f"openai_base_url={json.dumps(self._cache_proxy.base_url)}"]

    # ------------------------------------------------------------------ Antigravity CLI runtime (Gemini models)
    def _agy(self, prompt: str, environment: dict, limit: Optional[float], session: Optional[str]) -> dict:
        """Runs Google's Antigravity CLI (`agy`) headless, on Vertex AI or with a Gemini API key.

        `agy` is the CLI Google tunes for Gemini 4; gemini-cli states it is not. Settings are passed for this
        session only (`--settings`), so nothing is written to the user's own configuration. A model is named by a
        slug that carries the effort (`gemini-4-hydrogen-low`). When the benchmark staged a Vertex AI token
        (see `kappa/vertex_adc.py`) the CLI signs in with it; otherwise it uses GEMINI_API_KEY.
        """
        settings = {"toolPermission": "always-proceed"}
        if self._vertex is None and (record := vertex_adc.load()):
            if vertex_adc.seconds_left(record) < (limit or 0) + 60:
                return {"status": "error", "error": "Vertex AI token expires before this stage could finish; "
                        "run kappa/vertex_token_push.sh", "stdout": "", "usage": None, "cost": 0.0,
                        "model": self.model or "gemini", "session": session}
            self._vertex = vertex_adc.MetadataStandIn(record).start()
        if self._vertex is None:
            settings["modelProvider"] = "gemini"
        if self.confined:
            # Provider-mediated web reads and the browser are invisible to the network boundary, so deny them here,
            # as the benchmark's gemini-cli policy does for its web tools.
            settings["permissions"] = {"deny": ["read_url(*)", "execute_url(*)", "mcp(*)"]}
        slug = self.model or "gemini-4-hydrogen"
        if not re.search(r"-(low|medium|high|xhigh|max)$", slug):
            slug = f"{slug}-{self.effort or 'medium'}"
        command = ["agy", "--print", prompt, "--output-format", "stream-json", "--dangerously-skip-permissions",
                   "--model", slug, "--settings", json.dumps(settings)]
        if session:
            command.extend(["--conversation", session])
        environment = dict(environment, AGY_CLI_DISABLE_AUTO_UPDATE="true")
        if self._vertex:
            environment.update(self._vertex.environment())

        status, stdout, stderr, code = self._run(command, environment, limit, stdin=subprocess.DEVNULL)
        conversation, final, last_usage = session, None, None
        for line in stdout.splitlines():
            if not line.startswith("{"):
                continue
            try:
                event = json.loads(line)
            except ValueError:
                continue
            body = event.get(event.get("event") or "") or {}
            if not isinstance(body, dict):
                continue
            conversation = body.get("conversation_id") or event.get("conversation_id") or conversation
            if isinstance(body.get("usage"), dict):
                last_usage = body["usage"]
            if event.get("event") == "result":
                final = body
        usage = None
        if last_usage:
            # A resumed conversation reports session totals; keep only what this stage added.
            seen = self._agy_usage.get(conversation, {}) if session else {}
            part = {key: max(0, int(last_usage.get(key) or 0) - int(seen.get(key) or 0)) for key in
                    ("input_tokens", "output_tokens", "thinking_tokens", "cache_read_tokens")}
            if session and any(int(last_usage.get(key) or 0) < int(seen.get(key) or 0) for key in part):
                part = {key: int(last_usage.get(key) or 0) for key in part}  # the CLI reported this stage alone
            self._agy_usage[conversation] = dict(last_usage)
            # The CLI reports uncached input and cache reads separately, and counts thinking inside output
            # (total = input + output). This module's convention is that input includes the cache reads.
            sent = part["input_tokens"] + part["cache_read_tokens"]
            usage = TokenUsage(input_tokens=sent, output_tokens=part["output_tokens"],
                               cache_read_tokens=part["cache_read_tokens"], total_tokens=sent + part["output_tokens"])
        failed = final is not None and str(final.get("status", "")).upper() == "ERROR"
        if status == "completed" and (code != 0 or failed or final is None):
            status = "error"
        detail = (final or {}).get("error") or stderr.strip()[-600:]
        return {"status": status, "error": f"agy exit {code}: {detail}" if status == "error" else "",
                "stdout": stdout, "usage": usage, "cost": usage.calculate_cost(self.model or slug) if usage else 0.0,
                "model": self.model or slug, "session": conversation}

    @staticmethod
    def _run(command: list, environment: dict, limit: Optional[float], stdin=None) -> tuple[str, str, str, int]:
        """Runs a command in its own process group so a deadline also stops the engines it started."""
        process = subprocess.Popen(command, stdin=stdin, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                   env=environment, cwd=os.getcwd(), start_new_session=True)
        try:
            stdout, stderr = process.communicate(timeout=limit if limit and limit > 0 else None)
            return "completed", stdout, stderr, process.returncode
        except subprocess.TimeoutExpired:
            for sig in (signal.SIGTERM, signal.SIGKILL):
                try:
                    os.killpg(process.pid, sig)
                except ProcessLookupError:
                    break
                try:
                    process.wait(timeout=5)
                    break
                except subprocess.TimeoutExpired:
                    continue
            stdout, stderr = process.communicate()
            return "deadline", stdout or "", stderr or "", -1

    # ------------------------------------------------------------------ Claude Code runtime
    async def _claude(self, prompt: str, environment: dict, limit: Optional[float], session: Optional[str]) -> dict:
        import gamedevbench.src.claude_code_solver  # noqa: F401  (installs the tolerant message parser)
        from claude_agent_sdk import ClaudeAgentOptions, query

        options = dict(system_prompt="You are a Godot game development expert.", permission_mode="bypassPermissions",
                       cwd=os.getcwd(), env={k: environment[k] for k in ("PATH", "KAPPA_SCRATCH")})
        if "cnative" in self.features:
            # Keep Claude Code's own system prompt (tool policy, Read/Edit habits), as Codex keeps its own, and offer only
            # the tools a coding task uses.
            options.update(system_prompt={"type": "preset", "preset": "claude_code",
                                          "append": "You are a Godot game development expert."},
                           tools=["Bash", "Read", "Edit", "Write", "Glob", "Grep"], strict_mcp_config=True, mcp_servers={})
        if self.confined:
            options.update(
                disallowed_tools=["WebFetch", "WebSearch"], setting_sources=[], skills=[],
                sandbox={"enabled": True, "autoAllowBashIfSandboxed": True, "excludedCommands": [],
                         "allowUnsandboxedCommands": False,
                         "network": {"allowedDomains": [], "deniedDomains": ["*"], "allowAllUnixSockets": False},
                         "enableWeakerNestedSandbox": True},
            )
        if self.model:
            options["model"] = self.model
        if self.effort:
            options["effort"] = self.effort
        if session:
            options["resume"] = session
        # The SDK aborts a session when one message exceeds its 1 MB default, which a single image read can do.
        options["max_buffer_size"] = 64 * 1024 * 1024

        state = {"text": [], "usage": TokenUsage(), "cost": 0.0, "model": self.model, "session": session}

        async def consume():
            async for message in query(prompt=prompt, options=ClaudeAgentOptions(**options)):
                if message is None:
                    continue
                state["text"].append(str(message))
                if getattr(message, "session_id", None):
                    state["session"] = message.session_id
                usage = getattr(message, "usage", None)
                if usage and type(message).__name__ == "ResultMessage":
                    total = state["usage"]
                    total.cache_read_tokens += usage.get("cache_read_input_tokens", 0)
                    total.cache_write_tokens += usage.get("cache_creation_input_tokens", 0)
                    # Count every input class so runs on different runtimes can be compared.
                    total.input_tokens += usage.get("input_tokens", 0) + usage.get("cache_read_input_tokens", 0) + usage.get("cache_creation_input_tokens", 0)
                    total.output_tokens += usage.get("output_tokens", 0)
                    total.total_tokens = total.input_tokens + total.output_tokens
                if getattr(message, "total_cost_usd", None):
                    # A resumed session reports its cumulative cost; count only this stage's share.
                    sid = state["session"] or session
                    seen = self._claude_costs.get(sid, 0.0) if session else 0.0
                    state["cost"] += max(0.0, message.total_cost_usd - seen)
                    self._claude_costs[sid] = message.total_cost_usd

        status = "completed"
        try:
            await asyncio.wait_for(consume(), timeout=limit if limit and limit > 0 else None)
        except asyncio.TimeoutError:
            status = "deadline"
        return {"status": status, "stdout": "\n".join(state["text"]), "usage": state["usage"], "cost": state["cost"],
                "model": state["model"], "session": state["session"]}

    # ------------------------------------------------------------------ workspace hygiene
    @staticmethod
    def _digest(workspace: Path) -> dict:
        """Content hashes of the project's files, outside .godot."""
        import hashlib
        out = {}
        for p in workspace.rglob("*"):
            if p.is_file() and ".godot" not in p.parts:
                try:
                    out[str(p.relative_to(workspace))] = hashlib.sha1(p.read_bytes()).hexdigest()
                except OSError:
                    pass
        return out

    @staticmethod
    def _snapshot(workspace: Path) -> set:
        return {str(p.relative_to(workspace)) for p in workspace.rglob("*") if p.is_file() and ".godot" not in p.parts}

    @staticmethod
    def _cleanup(workspace: Path, before: set) -> list:
        """Removes files the run added that are scratch by name or type and that nothing in the project refers to."""
        added = [p for p in workspace.rglob("*") if p.is_file() and ".godot" not in p.parts
                 and str(p.relative_to(workspace)) not in before]
        text_suffixes = {".tscn", ".tres", ".gd", ".gdshader", ".godot", ".cfg", ".json", ".import"}
        corpus = ""
        for path in workspace.rglob("*"):
            if path.is_file() and path.suffix in text_suffixes and ".godot" not in path.parts:
                try:
                    corpus += path.read_text(errors="ignore")
                except OSError:
                    pass
        removed = []
        for path in added:
            name, suffix = path.name.lower(), path.suffix.lower()
            base = name.removesuffix(".import").removesuffix(".uid")
            scratch_named = base.startswith(SCRATCH_PREFIXES)
            always = suffix in {".log", ".pyc", ".tmp"} or "__pycache__" in path.parts
            media = Path(base).suffix in MEDIA_SUFFIXES
            helper = Path(base).suffix in {".py", ".sh"}
            referenced = base in corpus and not always
            if always or ((media or helper or scratch_named) and not referenced and (scratch_named or helper or media and scratch_named)):
                try:
                    path.unlink()
                    removed.append(str(path.relative_to(workspace)))
                except OSError:
                    pass
        for directory in sorted((p for p in workspace.rglob("*") if p.is_dir() and ".godot" not in p.parts), reverse=True):
            if directory.name == "__pycache__" or (not any(directory.iterdir()) and str(directory.relative_to(workspace)) not in {str(Path(b).parent) for b in before}):
                shutil.rmtree(directory, ignore_errors=True)
        return removed
