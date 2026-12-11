#!/usr/bin/env python3
"""Unit tests for skills/njust-campus-automation/scripts."""

import http.server
import json
import os
import py_compile
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import unittest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SKILL_DIR = os.path.join(REPO_ROOT, "skills", "njust-campus-automation")
SCRIPTS_DIR = os.path.join(SKILL_DIR, "scripts")

sys.path.insert(0, SCRIPTS_DIR)
import njust_config as cfg  # noqa: E402


class TestNjustConfigAndDataDir(unittest.TestCase):
    def test_symlink_and_layout(self):
        root_scripts = os.path.join(REPO_ROOT, "scripts")
        self.assertTrue(os.path.islink(root_scripts))
        self.assertEqual(os.readlink(root_scripts), "skills/njust-campus-automation/scripts")
        self.assertTrue(os.path.isdir(SCRIPTS_DIR))
        for ex in ("extra_courses.json.example", "study_hall.json.example", "exclusions.json.example"):
            self.assertTrue(os.path.isfile(os.path.join(SKILL_DIR, "data", ex)), ex)

    def test_config_file_and_env_override(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = os.path.join(tmp, "config.json")
            cfg.atomic_write_json(
                cfg_path,
                {
                    "termStart": "2027-02-22",
                    "calendar": "CourseCal",
                    "egoSpace": "SpaceA",
                    "launchdPrefix": "com.example.u1",
                },
                mode=0o600,
            )
            self.assertEqual(os.stat(cfg_path).st_mode & 0o777, 0o600)

            old = os.environ.copy()
            try:
                os.environ["NJUST_CONFIG_FILE"] = cfg_path
                for k in ("NJUST_TERM_START", "NJUST_CALENDAR", "NJUST_SYNC_CALENDAR",
                          "NJUST_EGO_SPACE", "NJUST_SYNC_SPACE", "NJUST_LAUNCHD_PREFIX"):
                    os.environ.pop(k, None)
                self.assertEqual(cfg.get_term_start(), "2027-02-22")
                self.assertEqual(cfg.get_calendar(), "CourseCal")
                self.assertEqual(cfg.get_ego_space(), "SpaceA")
                self.assertEqual(cfg.get_launchd_prefix(), "com.example.u1")

                os.environ["NJUST_CALENDAR"] = "EnvCal"
                os.environ["NJUST_TERM_START"] = "2027-03-01"
                self.assertEqual(cfg.get_calendar(), "EnvCal")
                self.assertEqual(cfg.get_term_start(), "2027-03-01")
            finally:
                os.environ.clear()
                os.environ.update(old)

    def test_resolve_data_dir_fallback_order(self):
        with tempfile.TemporaryDirectory() as tmp:
            fake_repo = os.path.join(tmp, "repo")
            fake_skill = os.path.join(fake_repo, "skills", "njust-campus-automation")
            os.makedirs(os.path.join(fake_skill, "scripts"))
            os.makedirs(os.path.join(fake_skill, "data"))
            os.makedirs(os.path.join(fake_repo, "data"))

            # Only .json.example in skill/data -> should NOT match step 2
            with open(os.path.join(fake_skill, "data", "extra_courses.json.example"), "w") as f:
                f.write("[]")
            with open(os.path.join(fake_repo, "data", "extra_courses.json"), "w") as f:
                f.write("[]")

            old = os.environ.copy()
            try:
                os.environ["NJUST_CONFIG_FILE"] = os.path.join(tmp, "none.json")
                os.environ.pop("NJUST_DATA_DIR", None)

                # Step 3: repo/data when skill/data has only .example.json
                self.assertEqual(cfg.resolve_data_dir(fake_skill), os.path.join(fake_repo, "data"))

                # Step 2: skill/data wins once populated with a real .json
                with open(os.path.join(fake_skill, "data", "study_hall.json"), "w") as f:
                    f.write("[]")
                self.assertEqual(cfg.resolve_data_dir(fake_skill), os.path.join(fake_skill, "data"))

                # Step 1: NJUST_DATA_DIR overrides everything
                custom = os.path.join(tmp, "custom_data")
                os.environ["NJUST_DATA_DIR"] = custom
                self.assertEqual(cfg.resolve_data_dir(fake_skill), custom)

                # Step 4: standalone skill (outside skills/) falls back to ~/.config/njust/data
                os.environ.pop("NJUST_DATA_DIR", None)
                standalone = os.path.join(tmp, "standalone")
                os.makedirs(os.path.join(standalone, "data"))
                with open(os.path.join(standalone, "data", "exclusions.json.example"), "w") as f:
                    f.write("[]")
                self.assertEqual(
                    cfg.resolve_data_dir(standalone),
                    os.path.expanduser("~/.config/njust/data"),
                )
            finally:
                os.environ.clear()
                os.environ.update(old)


class _MockHandler(http.server.BaseHTTPRequestHandler):
    routes = {}

    def log_message(self, format, *args):
        pass

    def _handle(self):
        spec = self.routes.get(self.path, (200, "application/json", '{"code":0,"data":[]}'))
        code, ctype, body = spec
        data = body.encode("utf-8") if isinstance(body, str) else body
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        self._handle()

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        if length:
            self.rfile.read(length)
        self._handle()


class TestMaintenanceAndHttpClassification(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _MockHandler)
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def test_maint_pat_and_no_room_false_positive(self):
        nginx_503 = (
            "<html><head><title>Error</title></head><body>"
            "<h1>An error occurred.</h1>"
            "<p>Sorry, the page you are looking for is currently unavailable.</p>"
            "</body></html>"
        )
        self.assertIsNotNone(cfg.match_maintenance(nginx_503))
        self.assertIsNotNone(cfg.match_maintenance("<title>503 Service Temporarily Unavailable</title>"))
        self.assertIsNotNone(cfg.match_maintenance("502 Bad Gateway"))
        self.assertIsNotNone(cfg.match_maintenance("504 Gateway Time-out"))
        self.assertIsNotNone(cfg.match_maintenance("系统维护中，请稍后再试"))
        # Classroom numbers must NOT trigger maintenance
        self.assertIsNone(cfg.match_maintenance("<td>四工B503</td><td>教室502</td><td>504室</td>"))
        self.assertEqual(cfg.classify_http_response(503, ""), "maintenance")
        self.assertEqual(cfg.classify_http_response(502, ""), "maintenance")
        self.assertEqual(cfg.classify_http_response(504, ""), "maintenance")
        self.assertEqual(cfg.classify_http_response(401, ""), "auth")

    def test_probe_xg_gateway_states(self):
        _MockHandler.routes["/maint503"] = (
            503,
            "text/html",
            "<h1>An error occurred.</h1><p>currently unavailable</p>",
        )
        _MockHandler.routes["/maint200"] = (
            200,
            "text/html",
            "<html><title>503 Service Temporarily Unavailable</title></html>",
        )
        _MockHandler.routes["/ok"] = (200, "application/json", '{"code":400,"msg":"missing ticket"}')

        base = "http://127.0.0.1:%d" % self.port
        kind, code, _ = cfg.probe_xg_gateway(base + "/maint503", timeout=3)
        self.assertEqual((kind, code), ("maintenance", 503))

        kind, code, _ = cfg.probe_xg_gateway(base + "/maint200", timeout=3)
        self.assertEqual((kind, code), ("maintenance", 200))

        kind, code, _ = cfg.probe_xg_gateway(base + "/ok", timeout=3)
        self.assertEqual((kind, code), ("ok", 200))

        kind, code, _ = cfg.probe_xg_gateway("http://127.0.0.1:1/closed", timeout=2)
        self.assertEqual(kind, "network")

    def test_fetch_schedule_http_exit_codes(self):
        script = os.path.join(SCRIPTS_DIR, "fetch-schedule-http.py")
        base = "http://127.0.0.1:%d" % self.port
        _MockHandler.routes["/sched503"] = (503, "text/html", "An error occurred. currently unavailable")
        _MockHandler.routes["/sched200maint"] = (200, "text/html", "<html>Service Temporarily Unavailable</html>")
        _MockHandler.routes["/schedempty"] = (200, "application/json", '{"code":0,"data":[]}')
        _MockHandler.routes["/sched401"] = (401, "application/json", '{"code":401,"msg":"unauthorized"}')

        with tempfile.TemporaryDirectory() as tmp:
            def run_case(route):
                cache = os.path.join(tmp, "cache.json")
                with open(cache, "w", encoding="utf-8") as f:
                    json.dump({
                        "url": base + route,
                        "headers": {"H-Zove-Token": "dummy"},
                        "postData": '{"classWeek":1}',
                    }, f)
                return subprocess.run(
                    [sys.executable, script, "--weeks", "1", "--cache", cache],
                    capture_output=True, text=True, timeout=10,
                )

            self.assertEqual(run_case("/sched503").returncode, 4)
            self.assertEqual(run_case("/sched200maint").returncode, 4)
            self.assertEqual(run_case("/schedempty").returncode, 4)
            self.assertEqual(run_case("/sched401").returncode, 2)

            # Closed port -> exit code 5 (network error)
            net_cache = os.path.join(tmp, "net.json")
            with open(net_cache, "w", encoding="utf-8") as f:
                json.dump({
                    "url": "http://127.0.0.1:1/closed",
                    "headers": {"H-Zove-Token": "dummy"},
                    "postData": '{"classWeek":1}',
                }, f)
            r_net = subprocess.run(
                [sys.executable, script, "--weeks", "1", "--cache", net_cache],
                capture_output=True, text=True, timeout=10,
            )
            self.assertEqual(r_net.returncode, 5)


class TestSyntaxAndStaticChecks(unittest.TestCase):
    def test_zsh_syntax_all_sh(self):
        sh_files = sorted(f for f in os.listdir(SCRIPTS_DIR) if f.endswith(".sh"))
        self.assertGreater(len(sh_files), 10)
        for name in sh_files:
            path = os.path.join(SCRIPTS_DIR, name)
            r = subprocess.run(["/bin/zsh", "-n", path], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, "%s: %s" % (name, r.stderr))
            if name != "_common.sh":
                self.assertTrue(os.access(path, os.X_OK), "%s should be executable" % name)

        # _common.sh must source cleanly under both zsh and bash -euo pipefail
        common = os.path.join(SCRIPTS_DIR, "_common.sh")
        rz = subprocess.run(["/bin/zsh", "-c", 'source "%s" && echo "$NJUST_TERM_START"' % common],
                            capture_output=True, text=True)
        self.assertEqual(rz.returncode, 0, rz.stderr)
        rb = subprocess.run(["/bin/bash", "-euo", "pipefail", "-c", 'source "%s" && echo "$NJUST_TERM_START"' % common],
                            capture_output=True, text=True)
        self.assertEqual(rb.returncode, 0, rb.stderr)

    def test_python_compile_all(self):
        py_files = [
            os.path.join(SCRIPTS_DIR, f)
            for f in sorted(os.listdir(SCRIPTS_DIR))
            if f.endswith(".py")
        ]
        py_files.append(os.path.abspath(__file__))
        for path in py_files:
            py_compile.compile(path, doraise=True)

    def test_js_node_check_and_no_tabs0_bug(self):
        node = shutil.which("node")
        self.assertIsNotNone(node, "node must be installed")
        js_files = sorted(f for f in os.listdir(SCRIPTS_DIR) if f.endswith(".js"))
        self.assertGreaterEqual(len(js_files), 6)
        for name in js_files:
            path = os.path.join(SCRIPTS_DIR, name)
            r = subprocess.run([node, "--check", path], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, "%s: %s" % (name, r.stderr))
            with open(path, encoding="utf-8") as f:
                content = f.read()
            self.assertNotIn("tabs[0].label", content, "%s still uses tabs[0].label!" % name)


class TestCliScripts(unittest.TestCase):
    def test_launchd_dry_run_prefix(self):
        env = os.environ.copy()
        env["NJUST_LAUNCHD_PREFIX"] = "com.example.ci"
        env["HOME"] = "/tmp/njust-ci-user"
        for script_name, suffix in (
            ("install-launchd.sh", "njust-schedule-sync"),
            ("install-grades-launchd.sh", "njust-grades-sync"),
        ):
            r = subprocess.run(
                ["/bin/zsh", os.path.join(SCRIPTS_DIR, script_name), "--dry-run"],
                capture_output=True, text=True, env=env, timeout=10,
            )
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("com.example.ci.%s" % suffix, r.stdout)
            self.assertNotIn("com.drivinggodj", r.stdout)

    def test_uninstall_help_and_unknown_flag_safe(self):
        with tempfile.TemporaryDirectory() as tmp:
            la = os.path.join(tmp, "Library", "LaunchAgents")
            os.makedirs(la)
            plist = os.path.join(la, "com.example.ci.njust-schedule-sync.plist")
            with open(plist, "w") as f:
                f.write("<plist/>")
            env = os.environ.copy()
            env["HOME"] = tmp
            env["NJUST_LAUNCHD_PREFIX"] = "com.example.ci"

            r_help = subprocess.run(
                ["/bin/zsh", os.path.join(SCRIPTS_DIR, "uninstall-launchd.sh"), "--help"],
                capture_output=True, text=True, env=env, timeout=10,
            )
            self.assertEqual(r_help.returncode, 0, r_help.stderr)
            self.assertTrue(os.path.exists(plist))

            r_bad = subprocess.run(
                ["/bin/zsh", os.path.join(SCRIPTS_DIR, "uninstall-launchd.sh"), "--bogus"],
                capture_output=True, text=True, env=env, timeout=10,
            )
            self.assertEqual(r_bad.returncode, 2)
            self.assertTrue(os.path.exists(plist))

    def test_doctor_offline_json(self):
        r = subprocess.run(
            ["/bin/zsh", os.path.join(SCRIPTS_DIR, "doctor.sh"), "--offline", "--json"],
            capture_output=True, text=True, timeout=15,
        )
        self.assertEqual(r.returncode, 0, r.stderr)
        data = json.loads(r.stdout)
        self.assertEqual(data["mode"], "offline")
        self.assertIn(data["overall"], ("ok", "warn", "maintenance"))
        self.assertTrue(data["connectivity"]["skipped"])
        for k in ("paths", "dependencies", "configFiles", "launchd", "logs", "dataFiles"):
            self.assertIn(k, data)

    def test_setup_non_interactive_and_check(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = os.environ.copy()
            env["HOME"] = tmp
            env["NJUST_CONFIG_FILE"] = os.path.join(tmp, ".config", "njust", "config.json")
            env["NJUST_DATA_DIR"] = os.path.join(tmp, "data")
            env["NJUST_STUDENT_NO"] = "999900001111"
            env["NJUST_PASSWORD"] = "super_secret_pw"

            setup_sh = os.path.join(SCRIPTS_DIR, "setup.sh")
            r = subprocess.run(
                [
                    "/bin/zsh", setup_sh, "--non-interactive",
                    "--term-start", "2026-09-07",
                    "--calendar", "MyCal",
                    "--ego-space", "MySpace",
                    "--skip-launchd",
                ],
                capture_output=True, text=True, env=env, timeout=15,
            )
            self.assertEqual(r.returncode, 0, r.stderr)
            combined = r.stdout + r.stderr
            self.assertNotIn("super_secret_pw", combined)
            self.assertNotIn("999900001111", combined)

            cred = os.path.join(tmp, ".config", "njust", "credential.json")
            self.assertEqual(stat.S_IMODE(os.stat(cred).st_mode), 0o600)
            with open(cred, encoding="utf-8") as f:
                self.assertEqual(json.load(f)["studentNo"], "999900001111")

            cfg_file = env["NJUST_CONFIG_FILE"]
            self.assertEqual(stat.S_IMODE(os.stat(cfg_file).st_mode), 0o600)
            with open(cfg_file, encoding="utf-8") as f:
                cfg_data = json.load(f)
            self.assertEqual(cfg_data["termStart"], "2026-09-07")
            self.assertEqual(cfg_data["calendar"], "MyCal")

            for fn in ("extra_courses.json", "study_hall.json", "exclusions.json"):
                self.assertTrue(os.path.isfile(os.path.join(env["NJUST_DATA_DIR"], fn)), fn)

            r_chk = subprocess.run(
                ["/bin/zsh", setup_sh, "--check"],
                capture_output=True, text=True, env=env, timeout=10,
            )
            self.assertEqual(r_chk.returncode, 0, r_chk.stdout + r_chk.stderr)


class TestPublicRepoHygiene(unittest.TestCase):
    def test_no_pii_or_secrets_in_repo_files(self):
        r = subprocess.run(
            ["git", "ls-files", "-z"],
            cwd=REPO_ROOT, capture_output=True, timeout=10,
        )
        self.assertEqual(r.returncode, 0)
        tracked = [p for p in r.stdout.decode("utf-8", "replace").split("\0") if p]
        extra_dirs = ("skills/njust-campus-automation", "tests")
        candidates = set(tracked)
        for d in extra_dirs:
            full = os.path.join(REPO_ROOT, d)
            if os.path.isdir(full):
                for root, dirs, files in os.walk(full):
                    dirs[:] = [x for x in dirs if x != "__pycache__"]
                    for f in files:
                        rel = os.path.relpath(os.path.join(root, f), REPO_ROOT)
                        if not rel.endswith(".pyc"):
                            candidates.add(rel)

        bad_patterns = [
            re.compile(r"com\.drivinggodj"),
            re.compile(r"/Users/drivinggodj"),
            re.compile(r"CASTGC-[A-Za-z0-9_-]{10,}"),
            re.compile(r"H-Zove-Token[\"']?\s*[:=]\s*[\"'][A-Za-z0-9+/=_-]{30,}"),
        ]
        for rel in sorted(candidates):
            if rel == "tests/test_scripts.py":
                continue
            path = os.path.join(REPO_ROOT, rel)
            if not os.path.isfile(path) or os.path.islink(path):
                continue
            with open(path, encoding="utf-8", errors="replace") as f:
                text = f.read()
            for pat in bad_patterns:
                m = pat.search(text)
                self.assertIsNone(m, "PII/secret match %r in %s" % (m.group(0) if m else "", rel))


if __name__ == "__main__":
    unittest.main()
