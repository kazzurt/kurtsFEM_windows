"""Verify the local host and account before starting a solve."""
from __future__ import annotations

import getpass
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import socket

ROOT = Path(__file__).resolve().parents[1]
_PROBE_CACHE: dict[tuple[str, float], bool] = {}


class ExecutionPolicyError(RuntimeError):
    """An actionable refusal to start a solver on an unauthorized host."""


def execution_identity():
    account = getpass.getuser()
    if os.name == "nt":
        import ctypes
        size = ctypes.c_ulong(512)
        value = ctypes.create_unicode_buffer(size.value)
        if ctypes.windll.secur32.GetUserNameExW(2, value, ctypes.byref(size)):
            account = value.value
    return {"host": platform.node(), "account": account, "python": os.path.realpath(os.sys.executable)}


def _primary_answers(endpoint: str, timeout_s: float) -> bool:
    """One TCP connect to the compute PC, remembered for the life of the process."""
    key = (endpoint, float(timeout_s))
    if key not in _PROBE_CACHE:
        host, _, port = endpoint.rpartition(":")
        try:
            with socket.create_connection((host, int(port)), timeout=timeout_s):
                _PROBE_CACHE[key] = True
        except OSError:
            _PROBE_CACHE[key] = False
    return _PROBE_CACHE[key]


def _fallback_role(policy, identity, allowed):
    """Admit the named fallback host when the compute PC is not available; refuse every other host."""
    fallback = policy.get("fallback_host")
    if not isinstance(fallback, str) or not fallback.strip() or identity["host"].casefold() != fallback.casefold():
        raise ValueError(f"current host {identity['host']} is not authorized host {allowed}")
    account = policy.get("fallback_account")
    if account is not None and (not isinstance(account, str) or account.casefold() != identity["account"].casefold()):
        raise ValueError("current account is not the authorized fallback account")
    endpoint = policy.get("primary_probe")
    if not isinstance(endpoint, str) or not re.fullmatch(r"[^:\s]+:\d{1,5}", endpoint):
        raise ValueError("primary_probe must be host:port so the compute PC can be checked before a fallback solve")
    timeout = policy.get("probe_timeout_s", 3)
    if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or not 0 < timeout <= 30:
        raise ValueError("probe_timeout_s must be a number of seconds, more than 0 and at most 30")
    if not _primary_answers(endpoint, timeout):
        return {"role": "fallback", "reason": "primary unreachable", "primary_probe": endpoint, "primary_answered": False}
    reason = os.environ.get("KURTSFEM_FALLBACK_REASON", "").strip()
    if reason:
        return {"role": "fallback", "reason": reason, "primary_probe": endpoint, "primary_answered": True}
    raise ValueError(f"authorized host {allowed} answers at {endpoint}, so the solve belongs there. If it is busy or cannot run "
                     "this job, set KURTSFEM_FALLBACK_REASON to say why (for example 'busy: <job name>')")


def require_compute_host():
    """Return the execution identity when this host may solve, and raise otherwise.

    The compute PC (``allowed_host``) may always solve. The ``fallback_host`` may solve
    when the compute PC does not answer at ``primary_probe``, or when
    ``KURTSFEM_FALLBACK_REASON`` states why the compute PC is not available. The role and
    the reason go into the returned record. A missing or malformed policy, a wrong
    account and any other host are errors; no environment variable admits them.
    """
    policy_path = Path(os.environ.get("KURTSFEM_EXECUTION_POLICY", ROOT / "execution-policy.local.json")).resolve()
    identity = execution_identity()
    try:
        payload = policy_path.read_bytes()
        policy = json.loads(payload)
        allowed = policy["allowed_host"]
        if not isinstance(allowed, str) or not allowed.strip():
            raise ValueError("allowed_host must be a nonempty hostname")
        if identity["host"].casefold() == allowed.casefold():
            account = policy.get("allowed_account")
            if account is not None and (not isinstance(account, str) or account.casefold() != identity["account"].casefold()):
                raise ValueError("current account is not the authorized compute account")
            role = {"role": "primary"}
        else:
            role = _fallback_role(policy, identity, allowed)
    except (OSError, ValueError, TypeError, KeyError) as exc:
        raise ExecutionPolicyError(f"FEA execution blocked: {exc}. Run on the authorized compute PC, or on the fallback host named in the execution policy when the compute PC is not available; preparation and postprocessing remain available.") from exc
    return identity | {"policy_path": str(policy_path), "policy_sha256": hashlib.sha256(payload).hexdigest()} | role


def source_revision():
    """Hash executed-source tree; deployment record carries its originating Git revision."""
    sources = {}
    for folder in ("structural", "fempost"):
        for path in sorted((ROOT / folder).rglob("*.py")):
            sources[path.relative_to(ROOT).as_posix()] = hashlib.sha256(path.read_bytes()).hexdigest()
    digest = hashlib.sha256(json.dumps(sources, sort_keys=True).encode()).hexdigest()
    revision = None
    head = ROOT / ".git" / "HEAD"
    try:
        content = head.read_text().strip()
        revision = (ROOT / ".git" / content[5:]).read_text().strip() if content.startswith("ref: ") else content
    except OSError:
        try:
            revision = json.loads((ROOT / "source-revision.local.json").read_text())["git_commit"]
        except (OSError, ValueError, KeyError):
            pass
    return {"git_commit": revision, "source_tree_sha256": digest, "source_files": sources}
