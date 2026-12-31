"""Transactional per-user LaunchAgent management for the two shell entry points."""

import argparse
import fcntl
import os
from pathlib import Path
import plistlib
import stat
import subprocess
import sys
import tempfile
from contextlib import contextmanager
from xml.parsers.expat import ExpatError

LABEL = "local.openclaw.sub2api-refresh"
TEMPLATE = Path(__file__).resolve().parent.parent / "launchd" / (LABEL + ".plist")
LAUNCHCTL = "/bin/launchctl"
LOGS = {
    "StandardOutPath": "sub2api-refresh-launchd.out.log",
    "StandardErrorPath": "sub2api-refresh-launchd.err.log",
}


class AgentError(Exception):
    pass


def absolute_path(value):
    if not value.startswith("/") or any(ord(c) < 32 for c in value):
        raise AgentError("Expected an absolute path without control characters")
    return Path(value)


def render(app, template):
    worker = app / "Contents/Helpers/Sub2APIRefreshWorker"
    if not worker.is_file() or not os.access(worker, os.X_OK):
        raise AgentError("Embedded worker is missing or not executable")
    probe = subprocess.run([worker, "--print-data-directory"], stdout=subprocess.PIPE,
                           stderr=subprocess.DEVNULL, check=True, timeout=30)
    raw = os.fsdecode(probe.stdout)
    runtime = absolute_path(raw[:-1] if raw.endswith("\n") else raw)
    if runtime == Path("/") or runtime.is_symlink() or ".." in runtime.parts:
        raise AgentError("Invalid worker data directory")

    with template.open("rb") as stream:
        spec = plistlib.load(stream, fmt=plistlib.FMT_XML)
    if not isinstance(spec, dict) or (
        spec.get("Label") != LABEL
        or spec.get("ProgramArguments") != ["__WORKER_PATH__", "--run-once"]
        or spec.get("Umask") != 0o077
        or spec.get("StartInterval") != 60
        or spec.get("RunAtLoad") is not True
        or any(spec.get(k) != "__RUNTIME_DIR__/" + name for k, name in LOGS.items())
    ):
        raise AgentError("Unexpected LaunchAgent template")
    spec["ProgramArguments"][0] = str(worker)
    for key, name in LOGS.items():
        spec[key] = str(runtime / name)
    return spec, runtime


@contextmanager
def staged(destination, data):
    """Keep the temporary file on the destination filesystem for os.replace."""
    fd, name = tempfile.mkstemp(dir=destination.parent, prefix="." + LABEL + ".")
    path = Path(name)
    try:
        with os.fdopen(fd, "wb") as stream:
            os.fchmod(fd, 0o600)
            stream.write(data)
            stream.flush()
            os.fsync(fd)
        yield path
    finally:
        path.unlink(missing_ok=True)


@contextmanager
def private_file(path):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND |
                 os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise AgentError("Expected a regular file")
        os.fchmod(fd, 0o600)
        yield fd
    finally:
        os.close(fd)


def launch(*args):
    # Do not forward launchctl diagnostics or dump the job's environment.
    result = subprocess.run([LAUNCHCTL, *args], stdout=subprocess.DEVNULL,
                            stderr=subprocess.PIPE if args[0] == "bootout" else subprocess.DEVNULL)
    if result.returncode == 0:
        return True
    if args[0] == "bootout":
        # Ambiguous I/O, permissions, missing domains and unknown diagnostics are fatal.
        missing = {
            (3, b"Boot-out failed: 3: No such process"),
            (113, b"Boot-out failed: 113: Could not find specified service"),
        }
        if (result.returncode, result.stderr.strip()) in missing:
            return False
    raise AgentError(f"launchctl {args[0]} failed (exit {result.returncode})")


def install(target, domain, service, app, template):
    spec, runtime = render(app, template)
    xml = plistlib.dumps(spec, fmt=plistlib.FMT_XML, sort_keys=False)
    with staged(target, xml) as candidate:
        with candidate.open("rb") as stream:
            if plistlib.load(stream, fmt=plistlib.FMT_XML) != spec:
                raise AgentError("Rendered LaunchAgent differs from requested job")

        runtime.mkdir(mode=0o700, parents=True, exist_ok=True)
        runtime.chmod(0o700)
        for name in LOGS.values():
            with private_file(runtime / name):
                pass

        previous = target.read_bytes() if target.exists() else None
        if previous is not None:
            backup = target.with_suffix(".plist.bak")
            with staged(backup, previous) as copy:
                os.replace(copy, backup)

        # Do not unload a job we have no file to restore on first install.
        was_loaded = previous is not None and launch("bootout", service)
        published = registered = False
        try:
            os.replace(candidate, target)
            published = True
            launch("bootstrap", domain, str(target))
            registered = True
            launch("enable", service)
            launch("kickstart", service)
            launch("print", service)
        except (Exception, KeyboardInterrupt) as failure:
            rollback_errors = []
            if registered:
                try:
                    launch("bootout", service)
                except (OSError, AgentError):
                    rollback_errors.append("unload new job")
            try:
                if published:
                    if previous is None:
                        target.unlink(missing_ok=True)
                    else:
                        with staged(target, previous) as copy:
                            os.replace(copy, target)
                if was_loaded:
                    launch("bootstrap", domain, str(target))
            except (OSError, AgentError):
                rollback_errors.append("restore prior file or registration")
            if rollback_errors:
                raise AgentError("Installation and rollback failed: " +
                                 ", ".join(rollback_errors)) from failure
            raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("install", "uninstall"))
    parser.add_argument("directory")
    parser.add_argument("app", nargs="?")
    args = parser.parse_args()
    if (args.action == "install") != (args.app is not None):
        parser.error("provide the app path only for install")

    directory = absolute_path(args.directory)
    directory.mkdir(parents=True, mode=0o700, exist_ok=True)
    target = directory / (LABEL + ".plist")
    domain = f"gui/{os.getuid()}"
    service = domain + "/" + LABEL
    # A stable lock inode coordinates both entry points across plist replacements.
    with private_file(directory / ("." + LABEL + ".lock")) as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if target.is_symlink() or (target.exists() and not target.is_file()):
            raise AgentError("Expected a regular LaunchAgent plist")
        if args.action == "install":
            install(target, domain, service, absolute_path(args.app), TEMPLATE)
        else:
            launch("bootout", service)
            target.unlink(missing_ok=True)


if __name__ == "__main__":
    try:
        main()
    except AgentError as exc:
        sys.exit(str(exc))
    except (OSError, ValueError, ExpatError, subprocess.SubprocessError,
            plistlib.InvalidFileException) as exc:
        sys.exit(f"LaunchAgent operation failed ({type(exc).__name__})")
