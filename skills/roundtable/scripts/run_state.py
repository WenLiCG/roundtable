"""Read-only terminal state checks shared by route and Lite."""
import fcntl
import os
import subprocess


def lite_alive(run, data):
    unit = data.get("unit")
    if unit:
        # A foreground resume holds the worker lock even after the original unit exits.
        if data.get("status") == "running":
            try:
                with (run / "worker.lock").open("rb") as lock:
                    fcntl.flock(lock, fcntl.LOCK_SH | fcntl.LOCK_NB)
            except FileNotFoundError:
                pass  # Legacy runs have no lock file.
            except OSError:
                return True  # Held by a worker, or unable to rule that out.
        if not isinstance(unit, str) or "\x00" in unit:
            return True
        try:
            rc = subprocess.run(["systemctl", "--user", "is-active", "--quiet", "--", unit],
                                capture_output=True, timeout=5).returncode
        except (OSError, subprocess.TimeoutExpired):
            return True  # No access to the user bus is not proof of exit.
        return rc not in (3, 4)  # inactive / no such unit
    try:
        pid = int(data.get("runner_pid") or data.get("pid") or (run / "pid").read_text(encoding="utf-8"))
        if pid <= 1:
            return False
        os.kill(pid, 0)
    except PermissionError:
        return True
    except (OSError, ValueError, OverflowError, TypeError):
        return False
    return True


def finished(mode, run, data):
    status = data.get("status")
    if data.get("finished_at") or status in ("done", "failed", "cancelled"):
        return True
    if mode == "lite" and status == "running":
        return not lite_alive(run, data)
    return mode == "pro" and (run / "final.md").is_file()
