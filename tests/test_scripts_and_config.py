"""Offline integration tests. Never run a real worker or system launchctl."""

from importlib import util
import json
from pathlib import Path
import plistlib
import re
import shlex
import shutil
import stat
import subprocess
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
LABEL = "local.openclaw.sub2api-refresh"
PLIST = LABEL + ".plist"
INSTALL = "install-refresh-launch-agent.sh"
UNINSTALL = "uninstall-refresh-launch-agent.sh"

# The markers in the temporary working directory specify one-shot failures.
FAKE_CTL = """#!/bin/sh
set -eu
printf '%s\\n' "$1" >> calls
if [ -f "fail.$1" ]; then
    rm "fail.$1"
    exit 5
fi
case "$1" in
    bootout)
        if [ -f ambiguous ]; then
            echo "Boot-out failed: 3: Unknown domain" >&2
            exit 3
        fi
        if [ -f absent113 ]; then
            echo "Boot-out failed: 113: Could not find specified service" >&2
            exit 113
        fi
        if [ ! -f loaded ]; then
            echo "Boot-out failed: 3: No such process" >&2
            exit 3
        fi
        rm loaded ;;
    bootstrap)
        test ! -f reject_all
        test ! -f loaded
        cp "$3" loaded ;;
    enable|kickstart|print) test -f loaded ;;
    *) exit 64 ;;
esac
"""


def execute(args, cwd):
    return subprocess.run(args, cwd=cwd, env={}, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, timeout=15)


def mode(path):
    return stat.S_IMODE(path.stat().st_mode)


class Sandbox(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.scripts = self.root / "scripts"
        self.scripts.mkdir()

    def shell(self, program):
        return execute(["/bin/sh", "-eu", "-c", program], self.root)


class AgentTests(Sandbox):
    def setUp(self):
        super().setUp()
        self.folder = self.root / "Launch Agents"
        self.folder.mkdir()
        self.target = self.folder / PLIST
        self.backup = self.folder / (PLIST + ".bak")
        self.loaded = self.root / "loaded"
        self.calls = self.root / "calls"
        self.template = self.root / "launchd" / PLIST
        self.template.parent.mkdir()
        shutil.copyfile(ROOT / "launchd" / PLIST, self.template)

        ctl = self.root / "mock-launchctl"
        ctl.write_text(FAKE_CTL)
        ctl.chmod(0o700)
        # Only replace the fixed service executable in a disposable copy.
        source = (SCRIPTS / "refresh_launch_agent.py").read_text()
        marker = 'LAUNCHCTL = "/bin/launchctl"'
        self.assertEqual(source.count(marker), 1)
        source = source.replace(marker, f"LAUNCHCTL = {str(ctl)!r}")
        self.assertNotIn("/bin/launchctl", source)
        (self.scripts / "refresh_launch_agent.py").write_text(source)
        self.paths("App", "Data")

    def paths(self, app, data):
        self.app = self.root / (app + ".app")
        self.runtime = self.root / data
        self.worker = self.app / "Contents/Helpers/Sub2APIRefreshWorker"
        self.worker.parent.mkdir(parents=True, exist_ok=True)
        self.worker.write_text('#!/bin/sh\ntest "$1" = --print-data-directory || exit 64\ncat runtime\n')
        self.worker.chmod(0o700)
        (self.root / "runtime").write_text(str(self.runtime) + "\n")
        for entry in (INSTALL, UNINSTALL):
            # Substitute only path assignments, without using a real home or app.
            text = (SCRIPTS / entry).read_text()
            for name, path in [("target_dir", self.folder), ("app_path", self.app)]:
                if entry == UNINSTALL and name == "app_path":
                    continue
                text, count = re.subn("^" + name + "=.*$",
                                      lambda _: name + "=" + shlex.quote(str(path)),
                                      text, flags=re.MULTILINE)
                self.assertEqual(count, 1)
            (self.scripts / entry).write_text(text)

    def run_entry(self, entry=INSTALL, success=True):
        result = execute(["/bin/sh", self.scripts / entry], self.root)
        self.assertEqual(result.returncode == 0, success, result.stderr)
        self.assertEqual(result.stdout, b"")
        self.assertFalse([p.name for p in self.folder.glob("." + LABEL + ".*")
                          if p.name != "." + LABEL + ".lock"])
        return result

    def prior(self, loaded=True):
        self.old = plistlib.dumps({"Label": LABEL, "old": True}, fmt=plistlib.FMT_BINARY)
        self.target.write_bytes(self.old)
        if loaded:
            self.loaded.write_bytes(self.old)

    def test_render_round_trip(self):
        for app, data in [("Plain", "Run"), ("App 文件", "数据 目录"),
                          ("A|B", "A\\B"), ("A & B", "Run"), ("App", "A&B"),
                          ("A<B", "Run"), ("A'B", 'A"B'), ("App", "__WORKER_PATH__")]:
            with self.subTest(app=app, data=data):
                self.paths(app, data)
                self.run_entry()
                raw = self.target.read_bytes()
                p = plistlib.loads(raw, fmt=plistlib.FMT_XML)
                self.assertEqual(p["Label"], LABEL)
                self.assertEqual(p["ProgramArguments"], [str(self.worker), "--run-once"])
                self.assertEqual(p["StartInterval"], 60)
                self.assertIs(p["RunAtLoad"], True)
                self.assertEqual(p["Umask"], 0o077)
                self.assertEqual(self.loaded.read_bytes(), raw)
                self.assertEqual(mode(self.target), 0o600)
                self.assertEqual(mode(self.runtime), 0o700)
                for key, suffix in [("StandardOutPath", "out"), ("StandardErrorPath", "err")]:
                    log = self.runtime / f"sub2api-refresh-launchd.{suffix}.log"
                    self.assertEqual(p[key], str(log))
                    self.assertEqual(mode(log), 0o600)

    def test_upgrade_keeps_exact_private_backup(self):
        self.prior()
        self.run_entry()
        self.assertEqual(self.backup.read_bytes(), self.old)
        self.assertEqual(mode(self.backup), 0o600)
        self.assertNotEqual(self.target.read_bytes(), self.old)
        self.assertEqual(self.calls.read_text().splitlines(),
                         ["bootout", "bootstrap", "enable", "kickstart", "print"])

    def test_preflight_failures_do_not_unload_or_truncate(self):
        self.prior()
        for raw in [b"<bad", plistlib.dumps({"Label": LABEL})]:
            self.template.write_bytes(raw)
            self.run_entry(success=False)
            self.assertEqual(self.target.read_bytes(), self.old)
            self.assertFalse(self.calls.exists())
        shutil.copyfile(ROOT / "launchd" / PLIST, self.template)
        for raw in ["relative", f"{self.root}/a\n/b\n", f"{self.root}/a\r\nb"]:
            (self.root / "runtime").write_text(raw)
            self.run_entry(success=False)
            self.assertEqual(self.target.read_bytes(), self.old)
            self.assertFalse(self.calls.exists())

    def load_agent(self):
        spec = util.spec_from_file_location("agent", self.scripts / "refresh_launch_agent.py")
        agent = util.module_from_spec(spec)
        spec.loader.exec_module(agent)
        return agent

    def test_final_xml_mismatch_stops_before_bootout(self):
        self.prior()
        agent = self.load_agent()
        damaged = plistlib.dumps({"Label": "bad"})
        with mock.patch.object(agent, "render", return_value=({"Label": LABEL}, self.runtime)), \
                mock.patch.object(agent.plistlib, "dumps", return_value=damaged), \
                mock.patch.object(agent, "launch") as launch:
            with self.assertRaises(agent.AgentError):
                agent.install(self.target, "d", "s", self.app, self.template)
        launch.assert_not_called()
        self.assertEqual(self.target.read_bytes(), self.old)
        self.assertFalse(self.backup.exists())

    def test_failed_atomic_replace_reloads_untouched_file(self):
        self.prior()
        agent = self.load_agent()
        real_replace = agent.os.replace

        def fail_publish(source, destination):
            if destination == self.target:
                raise PermissionError()
            real_replace(source, destination)

        with mock.patch.object(agent, "render", return_value=({"Label": LABEL}, self.runtime)), \
                mock.patch.object(agent.os, "replace", side_effect=fail_publish), \
                mock.patch.object(agent, "launch", return_value=True) as launch:
            with self.assertRaises(PermissionError):
                agent.install(self.target, "d", "s", self.app, self.template)
        self.assertEqual(launch.call_args_list, [mock.call("bootout", "s"),
                                                 mock.call("bootstrap", "d", str(self.target))])
        self.assertEqual(self.target.read_bytes(), self.old)
        self.assertEqual(self.backup.read_bytes(), self.old)

    def test_rollback_failure_is_reported_and_backup_survives(self):
        self.prior()
        (self.root / "reject_all").touch()
        result = self.run_entry(success=False)
        self.assertIn(b"rollback failed", result.stderr)
        self.assertEqual(self.target.read_bytes(), self.old)
        self.assertEqual(self.backup.read_bytes(), self.old)
        self.assertFalse(self.loaded.exists())

    def test_failed_install_bootout_keeps_active_job(self):
        self.prior()
        (self.root / "fail.bootout").touch()
        self.run_entry(success=False)
        self.assertEqual(self.calls.read_text().splitlines(), ["bootout"])
        self.assertEqual(self.target.read_bytes(), self.old)
        self.assertEqual(self.loaded.read_bytes(), self.old)

    def test_upgrade_rolls_back_file_and_registration(self):
        self.prior()
        for step in ("bootstrap", "enable", "kickstart", "print"):
            with self.subTest(step=step):
                (self.root / ("fail." + step)).touch()
                self.run_entry(success=False)
                self.assertEqual(self.target.read_bytes(), self.old)
                self.assertEqual(mode(self.target), 0o600)
                self.assertEqual(self.backup.read_bytes(), self.old)
                self.assertEqual(self.loaded.read_bytes(), self.old)

    def test_unloaded_prior_job_stays_unloaded_on_failure(self):
        self.prior(loaded=False)
        (self.root / "fail.kickstart").touch()
        self.run_entry(success=False)
        self.assertEqual(self.target.read_bytes(), self.old)
        self.assertFalse(self.loaded.exists())

    def test_first_install_rolls_back_without_previous_file(self):
        for step in ("bootstrap", "enable", "kickstart", "print"):
            with self.subTest(step=step):
                (self.root / ("fail." + step)).touch()
                self.run_entry(success=False)
                self.assertFalse(self.target.exists())
                self.assertFalse(self.loaded.exists())

    def test_uninstall_preserves_file_on_error_or_ambiguous_absence(self):
        self.prior()
        for marker in ("fail.bootout", "ambiguous"):
            (self.root / marker).touch()
            self.run_entry(UNINSTALL, success=False)
            self.assertEqual(self.target.read_bytes(), self.old)
            self.assertEqual(self.loaded.read_bytes(), self.old)

    def test_uninstall_success_and_explicit_absence(self):
        self.prior()
        self.run_entry(UNINSTALL)
        self.assertFalse(self.loaded.exists())
        self.assertFalse(self.target.exists())
        for marker in ("absent3", "absent113"):
            self.prior(loaded=False)
            (self.root / marker).touch()
            self.run_entry(UNINSTALL)
            self.assertFalse(self.target.exists())
        self.run_entry(UNINSTALL)


class ValidationTests(Sandbox):
    def setUp(self):
        super().setUp()
        self.check = self.scripts / "validate-config.sh"
        shutil.copyfile(SCRIPTS / self.check.name, self.check)
        for rel in ("OpenClawRefreshWorker/main.swift", "OpenClawWidgetKitPrototype/ContentView.swift"):
            path = self.root / rel
            path.parent.mkdir()
            path.write_text("// ok\n")

    def check_source(self):
        return execute(["/bin/sh", self.check, "--source-only"], self.root).returncode

    def test_source_only_clean_match_and_read_error(self):
        self.assertEqual(self.check_source(), 0)
        path = self.root / "OpenClawRefreshWorker/main.swift"
        for forbidden in ("defaultAdminBaseURL", "alternateAdminBaseURL", "installedWorkerFallbackURL"):
            path.write_text(forbidden)
            self.assertEqual(self.check_source(), 1)
        path.unlink()
        self.assertGreater(self.check_source(), 1)

    def test_scan_errors_propagate(self):
        original = self.check.read_text()
        for code in (2, 127):
            self.check.write_text("grep() { return %d; }\n" % code + original)
            self.assertEqual(self.check_source(), code)

    def test_bad_cli_usage(self):
        self.assertEqual(execute(["/bin/sh", self.check, "--bad"], self.root).returncode, 64)

    def test_full_probe_propagates_compiler_failure(self):
        (self.root / "OpenClawWidgetConfiguration.swift").touch()
        (self.scripts / "config-probe.swift").touch()
        self.check.write_text("swiftc() { return 42; }\n" + self.check.read_text())
        self.assertEqual(execute(["/bin/sh", self.check], self.root).returncode, 42)

    def test_readme_private_first_creation_and_no_overwrite(self):
        doc = (ROOT / "README.md").read_text()
        block = doc.split("### First-time setup", 1)[1].split("```sh\n", 1)[1].split("```", 1)[0]
        worker = self.root / "dummy worker"
        data = self.root / "private data"
        worker.write_text("#!/bin/sh\nprintf '%s\\n' " + shlex.quote(str(data)) + "\n")
        worker.chmod(0o700)
        block, count = re.subn(r"^    worker=.*$", "    worker=" + shlex.quote(str(worker)),
                               block, flags=re.MULTILINE)
        self.assertEqual(count, 1)
        self.assertIn("umask 077", block)
        self.assertNotIn("/Applications/", block)
        sample = self.root / "config.example.json"
        sample.write_text("{}\n")
        program = "umask 022\n" + block
        self.assertEqual(self.shell(program).returncode, 0)
        config = data / "openclaw-widget.json"
        self.assertEqual(mode(data), 0o700)
        self.assertEqual(mode(config), 0o600)
        self.assertEqual(config.read_bytes(), sample.read_bytes())
        config.write_text('{"schemaVersion":1}\n')
        self.assertNotEqual(self.shell(program).returncode, 0)
        self.assertEqual(config.read_text(), '{"schemaVersion":1}\n')


class RepositoryTests(unittest.TestCase):
    def test_scripts_parse_and_source_guard_passes(self):
        for path in SCRIPTS.glob("*.sh"):
            self.assertEqual(execute(["/bin/sh", "-n", path], ROOT).returncode, 0)
        self.assertEqual(execute([SCRIPTS / "validate-config.sh", "--source-only"], ROOT).returncode, 0)

    def test_git_diff_check(self):
        for opts in ([], ["--cached"]):
            result = execute(["git", "diff", "--check", *opts], ROOT)
            self.assertEqual(result.returncode, 0, "git diff --check failed")

    def test_local_state_ignored_and_shareable_json_tracked(self):
        names = [
            "openclaw-widget.json", "sub2api-balance.json", "sub2api-widget-data.json",
            "sub2api-refresh-status.json", "sub2api-refresh-worker.lock",
            "sub2api-refresh-worker.log", "sub2api-refresh-worker.log.1",
            "sub2api-refresh-launchd.out.log", "sub2api-refresh-launchd.err.log",
            "sub2api-clickup-outbox.json", "sub2api-clickup-receipts.json",
            "sub2api-clickup-test-result.json",
        ]
        result = execute(["git", "check-ignore", "--no-index", "--", *names,
                          "config.example.json", "config.schema.json", "other.json"], ROOT)
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stdout.decode().splitlines(), names)


class SchemaTests(unittest.TestCase):
    """Exercise only the schema vocabulary used here, without a network resolver."""

    def setUp(self):
        def unique(pairs):
            self.assertEqual(len(pairs), len(dict(pairs)), "duplicate JSON member")
            return dict(pairs)

        self.schema = json.loads((ROOT / "config.schema.json").read_text(), object_pairs_hook=unique)
        self.example = json.loads((ROOT / "config.example.json").read_text(), object_pairs_hook=unique)

    def matches(self, value, rule):
        # This fixture checker is deliberately limited to the local v1 schema.
        if "$ref" in rule:
            self.assertTrue(rule["$ref"].startswith("#/$defs/"))
            rule = self.schema["$defs"][rule["$ref"].split("/")[-1]]
        if "type" in rule:
            types = {"object": dict, "array": list, "string": str, "integer": int}
            if type(value) is not types[rule["type"]]:
                return False
        if "const" in rule and value != rule["const"]:
            return False
        if "not" in rule and self.matches(value, rule["not"]):
            return False
        if "if" in rule and self.matches(value, rule["if"]) and not self.matches(value, rule["then"]):
            return False
        if isinstance(value, dict):
            fields = rule.get("properties", {})
            if not set(rule.get("required", ())).issubset(value):
                return False
            if rule.get("additionalProperties") is False and value.keys() - fields.keys():
                return False
            for name, keys in rule.get("dependentRequired", {}).items():
                if name in value and not set(keys).issubset(value):
                    return False
            return all(self.matches(value[k], fields[k]) for k in fields.keys() & value.keys())
        if isinstance(value, list):
            if len(value) < rule.get("minItems", 0):
                return False
            if "contains" in rule and not any(self.matches(v, rule["contains"]) for v in value):
                return False
            return all(self.matches(v, rule["items"]) for v in value) if "items" in rule else True
        if isinstance(value, str):
            return "pattern" not in rule or re.search(rule["pattern"], value) is not None
        if type(value) is int:
            return rule.get("minimum", value) <= value <= rule.get("maximum", value)
        return False

    def test_example_and_schema_agree(self):
        self.assertTrue(self.schema["$schema"].endswith("/draft/2020-12/schema"))
        self.assertTrue(self.matches(self.example, self.schema))
        self.assertEqual(self.example["schemaVersion"], 1)
        behavior = self.schema["properties"]["behavior"]["properties"]
        self.assertEqual({k: v["default"] for k, v in behavior.items()}, self.example["behavior"])
        self.assertEqual(self.example["accounts"][0]["name"], "primary")

    def test_v1_bounds_and_shape(self):
        for change in (
            {"schemaVersion": 2}, {"schemaVersion": True}, {"unknown": 1},
            {"accounts": []}, {"accounts": [{"name": " "}]},
            {"accounts": [{"name": "a", "accountID": 0}]},
            {"behavior": {"maxAccounts": 0}}, {"behavior": {"maxAccounts": 9}},
            {"behavior": {"refreshIntervalSeconds": 59}}, {"clickup": {}},
            {"bridge": {"baseURL": "bad"}}, {"widget": {"url": "bad"}},
        ):
            self.assertFalse(self.matches(dict(self.example, **change), self.schema))
        for count in (1, 8):
            data = dict(self.example, behavior={"maxAccounts": count})
            self.assertTrue(self.matches(data, self.schema))

    def test_admin_and_direct_usage_requirements(self):
        data = {"schemaVersion": 1, "accounts": [{"name": "a"}]}
        self.assertFalse(self.matches(data, self.schema))
        account = data["accounts"][0]
        account["baseURL"] = "https://x/"
        self.assertFalse(self.matches(data, self.schema))
        account["apiKey"] = "x"
        self.assertTrue(self.matches(data, self.schema))
        account["accountID"] = 1
        self.assertFalse(self.matches(data, self.schema))
        data["backend"] = self.example["backend"]
        self.assertFalse(self.matches(data, self.schema))
        del account["accountID"]
        data["accounts"].append({"name": "b", "accountID": 2})
        self.assertTrue(self.matches(data, self.schema))
        del data["backend"]
        self.assertFalse(self.matches(data, self.schema))


if __name__ == "__main__":
    unittest.main()
