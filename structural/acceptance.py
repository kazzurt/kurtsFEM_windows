"""Conservative checks when a user supplies an external assessment."""
import json
from pathlib import Path


def assess_retained_report(path, *, displayed_sources=None, convergence=None):
    """An external report cannot confer acceptance without an application-specific review."""
    failures = []
    try:
        report = json.loads(Path(path).read_text(encoding="utf-8-sig"))
        gates = report.get("assessment", {}).get("gates", [])
        if any(g.get("status") == "failed" for g in gates):
            failures.append("External report includes failed checks")
    except (ValueError, OSError, AttributeError, TypeError) as exc:
        failures.append(f"Cannot read external assessment: {exc}")
    if convergence and (convergence.get("errors") or convergence.get("converged") is False):
        failures.append("Native solver evidence contradicts acceptance")
    return {"accepted": False, "status": "failed" if failures else "insufficient",
            "failures": failures or ["This viewer does not certify external assessments"]}


def file_signature(path):
    """Cheap invalidation check for open files."""
    try:
        stat = Path(path).stat()
        return (stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns)
    except OSError:
        return None
