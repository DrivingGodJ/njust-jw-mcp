#!/usr/bin/env python3
"""Unit tests for skills/njust-campus-automation/scripts."""

import http.server
import importlib.machinery
import importlib.util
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
from datetime import datetime, timedelta, timezone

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

    def test_mint_xg_token_three_step_handshake(self):
        script = os.path.join(SCRIPTS_DIR, "mint-xg-token.py")
        recorded = []

        class _MintHandler(http.server.BaseHTTPRequestHandler):
            def log_message(self, format, *args):
                pass

            def do_GET(self):
                if self.path.startswith("/authserver/login"):
                    self.send_response(302)
                    self.send_header("Location", "https://xg.njust.edu.cn/sso?ticket=ST-mock-12345")
                    self.end_headers()
                    return
                self.send_response(404)
                self.end_headers()

            def do_POST(self):
                length = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(length).decode("utf-8") if length else "{}"
                recorded.append((self.path, {k.lower(): v for k, v in self.headers.items()}, json.loads(body)))
                if self.path.startswith("/gw/cas/login"):
                    resp = {"code": "0", "data": {"token": "tok-608-mock"}}
                elif self.path == "/gw/user/checkUserAndGetUserLevel":
                    resp = {
                        "code": "0",
                        "data": {
                            "loginLevels": [{
                                "levelNo": "XS",
                                "units": [{"unitNo": "U01", "unitType": "STU"}],
                            }]
                        },
                    }
                elif self.path == "/gw/user/enterHall":
                    resp = {"code": "0", "message": "操作成功"}
                else:
                    self.send_response(404)
                    self.end_headers()
                    return
                raw = json.dumps(resp).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _MintHandler)
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        base = "http://127.0.0.1:%d" % srv.server_address[1]
        try:
            with tempfile.TemporaryDirectory() as tmp:
                jar = os.path.join(tmp, "cas-jar.txt")
                with open(jar, "w", encoding="utf-8") as f:
                    f.write("# Netscape HTTP Cookie File\n")
                    f.write(".ids.njust.edu.cn\tTRUE\t/\tTRUE\t2147483647\tCASTGC\tCASTGC-mock\n")
                # Also test exact host match on 127.0.0.1
                with open(jar, "a", encoding="utf-8") as f:
                    f.write("127.0.0.1\tFALSE\t/\tFALSE\t2147483647\tCASTGC\tCASTGC-mock\n")
                auth_cache = os.path.join(tmp, "auth-cache.json")
                exam_tpl = os.path.join(tmp, "exam-template.json")
                for p in (auth_cache, exam_tpl):
                    with open(p, "w", encoding="utf-8") as f:
                        json.dump({
                            "url": "https://example.invalid/api",
                            "headers": {"H-Zove-Token": "old", "H-Zove-ClientType": "pc", "H-Zove-AppKey": "old-key"},
                            "postData": '{"studentNo":"000"}',
                            "cookies": [],
                        }, f)

                env = os.environ.copy()
                env["NJUST_CFG_DIR"] = tmp
                env["NJUST_CAS_LOGIN_URL"] = base + "/authserver/login"
                env["NJUST_XG_SERVICE"] = "https://xg.njust.edu.cn/sso"
                env["NJUST_XG_GW_BASE"] = base + "/gw"

                r = subprocess.run(
                    [sys.executable, script, "--json"],
                    capture_output=True, text=True, env=env, timeout=10,
                )
                self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
                out = json.loads(r.stdout)
                self.assertTrue(out["ok"])
                self.assertTrue(out["examTemplateUpdated"])

                self.assertEqual(len(recorded), 3)
                p1, h1, _ = recorded[0]
                self.assertEqual(p1, "/gw/cas/login?ticket=ST-mock-12345")
                self.assertEqual(h1.get("h-zove-clienttype"), "0")
                self.assertEqual(h1.get("h-zove-source"), "20100")
                self.assertEqual(h1.get("h-zove-tenantid"), "XG")

                p2, h2, _ = recorded[1]
                self.assertEqual(p2, "/gw/user/checkUserAndGetUserLevel")
                self.assertEqual(h2.get("h-zove-token"), "tok-608-mock")

                p3, h3, b3 = recorded[2]
                self.assertEqual(p3, "/gw/user/enterHall")
                self.assertEqual(h3.get("h-zove-token"), "tok-608-mock")
                self.assertEqual(b3, {"userStateLevel": "XS", "departNo": "U01", "userType": "STU"})

                for p in (auth_cache, exam_tpl):
                    self.assertEqual(stat.S_IMODE(os.stat(p).st_mode), 0o600)
                    with open(p, encoding="utf-8") as f:
                        data = json.load(f)
                    self.assertEqual(data["headers"]["H-Zove-Token"], "tok-608-mock")
                    self.assertEqual(data["headers"]["H-Zove-AppKey"], "zovecenter-saip-xg-app-course-schedule")
                    self.assertEqual(data["headers"]["H-Zove-Source"], "20000")
                    self.assertEqual(data["headers"]["H-Zove-TenantId"], "XG")
                    self.assertEqual(data["headers"]["H-Zove-UserLevel"], "XS")
                    self.assertNotIn("H-Zove-ClientType", data["headers"])
        finally:
            srv.shutdown()
            srv.server_close()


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
            self.assertIn("/opt/homebrew/bin", r.stdout)
            self.assertNotIn(".workbuddy/binaries", r.stdout)

        # Even if caller inherited a WorkBuddy python path, plist NJUST_PYTHON must not embed it
        wb_env = env.copy()
        wb_env["NJUST_PYTHON"] = "/tmp/user/.workbuddy/binaries/python3.12"
        for script_name in ("install-launchd.sh", "install-grades-launchd.sh"):
            r = subprocess.run(
                ["/bin/zsh", os.path.join(SCRIPTS_DIR, script_name), "--dry-run"],
                capture_output=True, text=True, env=wb_env, timeout=10,
            )
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertNotIn(".workbuddy/binaries", r.stdout)
            self.assertIn("/usr/bin/python3", r.stdout)

    def test_cb_sh_executable_and_default_resolved(self):
        cb_sh = os.path.join(SCRIPTS_DIR, "cb.sh")
        self.assertTrue(os.path.isfile(cb_sh))
        self.assertTrue(os.access(cb_sh, os.X_OK))
        with tempfile.TemporaryDirectory() as tmp:
            old = os.environ.copy()
            try:
                os.environ["NJUST_CONFIG_FILE"] = os.path.join(tmp, "none.json")
                os.environ.pop("NJUST_CB_SH", None)
                os.environ.pop("CB_SH", None)
                self.assertEqual(os.path.realpath(cfg.get_cb_sh()), os.path.realpath(cb_sh))
            finally:
                os.environ.clear()
                os.environ.update(old)

    def test_uninstall_help_status_dry_run_and_unknown_flag_safe(self):
        with tempfile.TemporaryDirectory() as tmp:
            la = os.path.join(tmp, "Library", "LaunchAgents")
            os.makedirs(la)
            plist = os.path.join(la, "com.example.ci.njust-schedule-sync.plist")
            grades_plist = os.path.join(la, "com.example.ci.njust-grades-sync.plist")
            with open(plist, "w") as f:
                f.write("<plist/>")
            with open(grades_plist, "w") as f:
                f.write("<plist/>")
            env = os.environ.copy()
            env["HOME"] = tmp
            env["NJUST_LAUNCHD_PREFIX"] = "com.example.ci"
            uninstall = os.path.join(SCRIPTS_DIR, "uninstall-launchd.sh")

            r_help = subprocess.run(
                ["/bin/zsh", uninstall, "--help"],
                capture_output=True, text=True, env=env, timeout=10,
            )
            self.assertEqual(r_help.returncode, 0, r_help.stderr)
            self.assertTrue(os.path.exists(plist))

            r_status = subprocess.run(
                ["/bin/zsh", uninstall, "--status", "--all"],
                capture_output=True, text=True, env=env, timeout=10,
            )
            self.assertEqual(r_status.returncode, 0, r_status.stderr)
            self.assertIn("com.example.ci.njust-schedule-sync", r_status.stdout)
            self.assertIn("com.example.ci.njust-grades-sync", r_status.stdout)
            self.assertIn("存在", r_status.stdout)
            self.assertTrue(os.path.exists(plist))
            self.assertTrue(os.path.exists(grades_plist))

            r_dry = subprocess.run(
                ["/bin/zsh", uninstall, "--dry-run", "--all"],
                capture_output=True, text=True, env=env, timeout=10,
            )
            self.assertEqual(r_dry.returncode, 0, r_dry.stderr)
            self.assertIn("[dry-run]", r_dry.stdout)
            self.assertTrue(os.path.exists(plist))
            self.assertTrue(os.path.exists(grades_plist))
            self.assertFalse(os.path.exists(plist + ".disabled"))

            r_dry_purge = subprocess.run(
                ["/bin/zsh", uninstall, "--dry-run", "--purge", "--grades"],
                capture_output=True, text=True, env=env, timeout=10,
            )
            self.assertEqual(r_dry_purge.returncode, 0, r_dry_purge.stderr)
            self.assertIn("[dry-run]", r_dry_purge.stdout)
            self.assertTrue(os.path.exists(grades_plist))

            r_bad = subprocess.run(
                ["/bin/zsh", uninstall, "--bogus"],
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


class TestScheduleAndExamSync(unittest.TestCase):
    @staticmethod
    def _load_script_module(name, filename):
        path = os.path.join(SCRIPTS_DIR, filename)
        loader = importlib.machinery.SourceFileLoader(name, path)
        spec = importlib.util.spec_from_loader(name, loader)
        mod = importlib.util.module_from_spec(spec)
        loader.exec_module(mod)
        return mod

    def test_eventkit_load_entries_period_overlap(self):
        mod = self._load_script_module("sync_schedule_eventkit_mod", "sync-schedule-eventkit.py")
        self.assertFalse(mod.periods_overlap("01-02", "08-10"))
        self.assertFalse(mod.periods_overlap("06-07", "08-10"))
        self.assertTrue(mod.periods_overlap("08-09", "08-10"))
        self.assertTrue(mod.periods_overlap("08", "08-10"))
        self.assertTrue(mod.periods_overlap("custom", "08-10"))

        with tempfile.TemporaryDirectory() as tmp:
            main_json = os.path.join(tmp, "main.json")
            extra_json = os.path.join(tmp, "extra.json")
            excl_json = os.path.join(tmp, "excl.json")
            with open(main_json, "w", encoding="utf-8") as f:
                json.dump([
                    {"courseName": "数学实验", "weekday": 1, "week": 5, "classPeriod": "01-02",
                     "teacherName": "A", "classroom": "机房1"},
                    {"courseName": "数学实验", "weekday": 1, "week": 5, "classPeriod": "06-07",
                     "teacherName": "A", "classroom": "机房2"},
                    {"courseName": "数学实验", "weekday": 1, "week": 5, "classPeriod": "08-09",
                     "teacherName": "旧", "classroom": "旧教室"},
                ], f, ensure_ascii=False)
            with open(extra_json, "w", encoding="utf-8") as f:
                json.dump([
                    {"courseName": "数学实验", "weekday": 1, "week": 5, "classPeriod": "08-10",
                     "teacherName": "新", "classroom": "新教室"},
                ], f, ensure_ascii=False)
            with open(excl_json, "w", encoding="utf-8") as f:
                json.dump([], f)

            entries = mod.load_entries(main_json, [extra_json], [excl_json])
            periods = sorted(e["classPeriod"] for e in entries)
            self.assertEqual(periods, ["01-02", "06-07", "08-10"])
            overridden = [e for e in entries if e["classPeriod"] == "08-10"][0]
            self.assertEqual(overridden["classroom"], "新教室")

    def test_sync_exams_lifecycle_and_guards(self):
        mock_cb_code = """#!/usr/bin/env python3
import json, os, sys
from datetime import datetime, timezone

state_path = os.environ["MOCK_CAL_STATE"]
cmd = sys.argv[1]
args = json.loads(sys.argv[2])

def to_utc_z(local_str):
    dt = datetime.strptime(local_str, "%Y-%m-%d %H:%M").astimezone(timezone.utc)
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")

if os.path.exists(state_path):
    with open(state_path, encoding="utf-8") as f:
        db = json.load(f)
else:
    db = {"seq": 0, "events": []}

if cmd == "events":
    lo = to_utc_z(args["start"])
    hi = to_utc_z(args["end"])
    evs = [e for e in db["events"] if lo <= e["start"] <= hi]
    print(json.dumps({"events": evs}, ensure_ascii=False))
elif cmd == "create":
    db["seq"] += 1
    eid = "mock-ev-%d" % db["seq"]
    ev = {
        "id": eid,
        "calendar": args.get("calendar", ""),
        "title": args.get("title", ""),
        "start": to_utc_z(args["start"]),
        "end": to_utc_z(args["end"]),
        "location": args.get("location", ""),
        "notes": args.get("notes", ""),
    }
    db["events"].append(ev)
    with open(state_path, "w", encoding="utf-8") as f:
        json.dump(db, f, ensure_ascii=False)
    print(json.dumps({"event": {"id": eid}}, ensure_ascii=False))
elif cmd == "update":
    for ev in db["events"]:
        if ev["id"] == args["id"]:
            if "location" in args:
                ev["location"] = args["location"]
            if "notes" in args:
                ev["notes"] = args["notes"]
    with open(state_path, "w", encoding="utf-8") as f:
        json.dump(db, f, ensure_ascii=False)
    print(json.dumps({"ok": True}))
elif cmd == "delete":
    db["events"] = [ev for ev in db["events"] if ev["id"] != args["id"]]
    with open(state_path, "w", encoding="utf-8") as f:
        json.dump(db, f, ensure_ascii=False)
    print(json.dumps({"ok": True}))
"""
        with tempfile.TemporaryDirectory() as tmp:
            mock_cb = os.path.join(tmp, "cb.sh")
            state_file = os.path.join(tmp, "cal_state.json")
            exam_map_file = os.path.join(tmp, "exam-event-map.json")
            with open(mock_cb, "w", encoding="utf-8") as f:
                f.write(mock_cb_code)
            os.chmod(mock_cb, 0o755)

            today = datetime.now().date()
            d_past = (today - timedelta(days=1)).strftime("%Y-%m-%d")
            d1 = (today + timedelta(days=10)).strftime("%Y-%m-%d")
            d1_new = (today + timedelta(days=12)).strftime("%Y-%m-%d")
            d2 = (today + timedelta(days=15)).strftime("%Y-%m-%d")
            d3 = (today + timedelta(days=18)).strftime("%Y-%m-%d")

            def to_utc_z(local_str):
                return datetime.strptime(local_str, "%Y-%m-%d %H:%M").astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

            # Seed one user-created event and one past managed event
            with open(state_file, "w", encoding="utf-8") as f:
                json.dump({
                    "seq": 100,
                    "events": [
                        {
                            "id": "user-ev-1",
                            "calendar": "学习",
                            "title": "个人自习安排",
                            "start": to_utc_z(d1 + " 19:00"),
                            "end": to_utc_z(d1 + " 21:00"),
                            "location": "图书馆",
                            "notes": "用户自建日程",
                        },
                        {
                            "id": "past-managed-1",
                            "calendar": "学习",
                            "title": "旧课程 考试",
                            "start": to_utc_z(d_past + " 09:00"),
                            "end": to_utc_z(d_past + " 11:00"),
                            "location": "A101",
                            "notes": "来源：南理工教务",
                        },
                    ],
                }, f, ensure_ascii=False)
            with open(exam_map_file, "w", encoding="utf-8") as f:
                json.dump({
                    "past-managed-1": {
                        "course": "旧课程",
                        "title": "旧课程 考试",
                        "start": d_past + " 09:00",
                        "source": "jw",
                    }
                }, f, ensure_ascii=False)

            old_env = os.environ.copy()
            old_argv = sys.argv[:]
            try:
                os.environ["NJUST_CB_SH"] = mock_cb
                os.environ["NJUST_EXAM_MAP"] = exam_map_file
                os.environ["MOCK_CAL_STATE"] = state_file

                mod = self._load_script_module("sync_exams_mod", "sync-exams.py")
                self.assertEqual(mod.CB, mock_cb)
                self.assertEqual(mod.EXAM_MAP, exam_map_file)
                self.assertTrue(mod.is_same_exam({"title": "任意", "notes": "来源：南理工教务"}, "高数"))
                self.assertTrue(mod.is_same_exam({"title": "任意", "notes": "来源：南理学工+"}, "高数"))

                current_exams = []
                mod.fetch_exams_jw = lambda term=None: list(current_exams)

                def run_sync(*extra_args):
                    import io
                    from contextlib import redirect_stdout, redirect_stderr
                    sys.argv = ["sync-exams.py", "--calendar", "学习", *extra_args]
                    out_buf, err_buf = io.StringIO(), io.StringIO()
                    with redirect_stdout(out_buf), redirect_stderr(err_buf):
                        rc = mod.main()
                    self.assertEqual(rc, 0, err_buf.getvalue())
                    return json.loads(out_buf.getvalue()), err_buf.getvalue()

                def read_cal():
                    with open(state_file, encoding="utf-8") as f:
                        return json.load(f)["events"]

                # 1. Create with 南理工教务 tag, verify 0600 exam_map, past event frozen
                current_exams = [{
                    "examCourseName": "高等数学",
                    "examDate": d1,
                    "examTime": f"{d1} 09:00~11:00",
                    "examRoomName": "致新A101",
                    "seatNo": "12",
                    "courseNo": "MATH101",
                    "examSessionName": "01",
                    "source": "jw",
                }]
                res1, _ = run_sync()
                self.assertEqual((res1["created"], res1["updated"], res1["deleted"]), (1, 0, 0))
                self.assertEqual(stat.S_IMODE(os.stat(exam_map_file).st_mode), 0o600)
                evs = read_cal()
                created_ev = [e for e in evs if e["title"] == "高等数学 考试"][0]
                self.assertIn("来源：南理工教务", created_ev["notes"])
                self.assertTrue(any(e["id"] == "user-ev-1" for e in evs))
                self.assertTrue(any(e["id"] == "past-managed-1" for e in evs))

                # 2. Skip when unchanged
                res2, _ = run_sync()
                self.assertEqual((res2["created"], res2["skipped"], res2["deleted"]), (0, 1, 0))

                # 3. Update room/seat at same time
                current_exams[0]["examRoomName"] = "致新B202"
                current_exams[0]["seatNo"] = "25"
                res3, _ = run_sync()
                self.assertEqual((res3["updated"], res3["deleted"]), (1, 0))
                updated_ev = [e for e in read_cal() if e["id"] == created_ev["id"]][0]
                self.assertEqual(updated_ev["location"], "致新B202")
                self.assertIn("座位号 25", updated_ev["notes"])

                # 4. Reschedule (time moved) -> creates new and deletes old managed event
                current_exams[0]["examDate"] = d1_new
                current_exams[0]["examTime"] = f"{d1_new} 14:00~16:00"
                res4, _ = run_sync()
                self.assertEqual((res4["created"], res4["deleted"]), (1, 1))
                evs4 = read_cal()
                self.assertFalse(any(e["id"] == created_ev["id"] for e in evs4))
                self.assertTrue(any(e["id"] == "user-ev-1" for e in evs4))

                # 5. Cancelled single exam -> deletes managed event; user & past events preserved
                current_exams = []
                res5, _ = run_sync()
                self.assertEqual(res5["deleted"], 1)
                evs5 = read_cal()
                self.assertEqual({e["id"] for e in evs5}, {"user-ev-1", "past-managed-1"})

                # 6. Create 3 future exams, then empty list triggers empty-delete guard (>=3)
                current_exams = [
                    {"examCourseName": "课程甲", "examDate": d1, "examTime": f"{d1} 09:00~11:00",
                     "examRoomName": "R1", "seatNo": "1", "courseNo": "C1", "examSessionName": "01", "source": "jw"},
                    {"examCourseName": "课程乙", "examDate": d2, "examTime": f"{d2} 09:00~11:00",
                     "examRoomName": "R2", "seatNo": "2", "courseNo": "C2", "examSessionName": "01", "source": "jw"},
                    {"examCourseName": "课程丙", "examDate": d3, "examTime": f"{d3} 09:00~11:00",
                     "examRoomName": "R3", "seatNo": "3", "courseNo": "C3", "examSessionName": "01", "source": "jw"},
                ]
                res6, _ = run_sync()
                self.assertEqual(res6["created"], 3)

                current_exams = []
                res_guard, err_guard = run_sync()
                self.assertEqual(res_guard["result"], "no_exam")
                self.assertEqual(res_guard["deleted"], 0)
                self.assertIn("WARN", err_guard)
                self.assertEqual(len([e for e in read_cal() if "来源：南理工教务" in e["notes"]]), 4)

                # 7. --allow-empty-delete deletes the 3 future exams; past-managed-1 still frozen
                res_allow, _ = run_sync("--allow-empty-delete")
                self.assertEqual(res_allow["deleted"], 3)
                self.assertEqual({e["id"] for e in read_cal()}, {"user-ev-1", "past-managed-1"})

                # 8. --include-past deletes the past managed event, user-ev-1 still untouched
                res_past, _ = run_sync("--include-past")
                self.assertEqual(res_past["deleted"], 1)
                self.assertEqual({e["id"] for e in read_cal()}, {"user-ev-1"})
            finally:
                sys.argv = old_argv
                os.environ.clear()
                os.environ.update(old_env)


def _start_mock_xg_gateway():
    """本地假的 CAS + 学工网关（三步握手），返回 (server, base_url)。"""
    class H(http.server.BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            pass

        def do_GET(self):
            if self.path.startswith("/authserver/login"):
                self.send_response(302)
                self.send_header("Location", "https://xg.njust.edu.cn/sso?ticket=ST-mock-1")
                self.end_headers()
            else:
                self.send_response(404)
                self.end_headers()

        def do_POST(self):
            n = int(self.headers.get("Content-Length") or 0)
            if n:
                self.rfile.read(n)
            if self.path.startswith("/gw/cas/login"):
                resp = {"code": "0", "data": {"token": "tok-mock"}}
            elif self.path == "/gw/user/checkUserAndGetUserLevel":
                resp = {"code": "0", "data": {"loginLevels": [
                    {"levelNo": "XS", "units": [{"unitNo": "U1", "unitType": "STU"}]}]}}
            elif self.path == "/gw/user/enterHall":
                resp = {"code": "0"}
            else:
                self.send_response(404)
                self.end_headers()
                return
            raw = json.dumps(resp).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, "http://127.0.0.1:%d" % srv.server_address[1]


def _mock_env(tmp, base):
    env = os.environ.copy()
    env["HOME"] = tmp
    env["NJUST_CFG_DIR"] = os.path.join(tmp, ".config", "njust")
    env["NJUST_CAS_LOGIN_URL"] = base + "/authserver/login"
    env["NJUST_XG_GW_BASE"] = base + "/gw"
    env["NJUST_CONFIG_FILE"] = os.path.join(tmp, "none.json")
    return env


def _write_cas_jar(cfgdir):
    os.makedirs(cfgdir, exist_ok=True)
    with open(os.path.join(cfgdir, "cas-jar.txt"), "w", encoding="utf-8") as f:
        f.write("# Netscape HTTP Cookie File\n")
        f.write("127.0.0.1\tFALSE\t/\tFALSE\t2147483647\tCASTGC\tCASTGC-mock\n")


class TestPureHttpSelfHeal(unittest.TestCase):
    def _load_refresh(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location(
            "refresh_zhtw", os.path.join(SCRIPTS_DIR, "refresh-zhtw-menu.py"))
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod

    def test_zhtw_modules_from_ctx(self):
        import base64
        mod = self._load_refresh()
        ctx = {"anonymous": False, "menus": [
            {"type": "PC", "id": "u-1", "moduleEntityName": "zhtw.zyz-hdzx"},
            {"type": "PC", "id": "u-2", "moduleEntityName": "st-stck"},
            {"type": "M", "id": "u-3", "moduleEntityName": "zhtw.mobile-x"},
            {"type": "PC", "id": "u-4"},
            {"type": "PC", "moduleEntityName": "zhtw.no-id"},
        ]}
        mods = mod.modules_from_ctx(ctx)
        self.assertEqual(set(mods), {"zyz-hdzx", "st-stck"})
        self.assertEqual(mods["zyz-hdzx"], base64.b64encode(b"u-1").decode())
        with self.assertRaises(Exception):
            mod.modules_from_ctx({"anonymous": True, "menus": ctx["menus"]})
        with self.assertRaises(ValueError):
            mod.modules_from_ctx({"anonymous": False, "menus": []})
        enc = base64.b64encode(json.dumps(ctx).encode()).decode().rstrip("=")
        self.assertEqual(mod.decode_ctx_data(enc)["anonymous"], False)

    def test_zhtw_refresh_end_to_end_and_guard(self):
        import base64
        state = {"menus": []}

        class H(http.server.BaseHTTPRequestHandler):
            def log_message(self, format, *args):
                pass

            def do_POST(self):
                n = int(self.headers.get("Content-Length") or 0)
                if n:
                    self.rfile.read(n)
                ctx = {"id": "xs_000000000000_x", "name": "T", "anonymous": False,
                       "menus": state["menus"]}
                data = base64.b64encode(json.dumps(ctx).encode()).decode().rstrip("=")
                raw = json.dumps({"code": 0, "data": data}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            with tempfile.TemporaryDirectory() as tmp:
                cache = os.path.join(tmp, "zhtw-menu.json")
                env = os.environ.copy()
                env["NJUST_ZHTW_CTX_URL"] = "http://127.0.0.1:%d/zhtw/ctx" % srv.server_address[1]
                env["NJUST_ZHTW_SKIP_CAS"] = "1"
                script = os.path.join(SCRIPTS_DIR, "refresh-zhtw-menu.py")

                def run(*extra):
                    return subprocess.run([sys.executable, script, "--cache", cache] + list(extra),
                                          capture_output=True, text=True, env=env, timeout=20)

                state["menus"] = [{"type": "PC", "id": "u%d" % i, "moduleEntityName": "zhtw.m%d" % i}
                                  for i in range(10)]
                r = run("--dry-run")
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertFalse(os.path.exists(cache))
                r = run()
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertEqual(stat.S_IMODE(os.stat(cache).st_mode), 0o600)
                with open(cache, encoding="utf-8") as f:
                    d = json.load(f)
                self.assertEqual(len(d["modules"]), 10)
                self.assertEqual(d["userId"], "xs_000000000000_x")
                # 防覆盖：新结果 <80% 或为空 -> rc 3，旧缓存完好
                state["menus"] = state["menus"][:5]
                self.assertEqual(run().returncode, 3)
                state["menus"] = [{"type": "M", "id": "z", "moduleEntityName": "zhtw.only-mobile"}]
                self.assertEqual(run().returncode, 3)
                with open(cache, encoding="utf-8") as f:
                    self.assertEqual(len(json.load(f)["modules"]), 10)
        finally:
            srv.shutdown()
            srv.server_close()

    def test_fetch_zhtw_invokes_refresh_once_on_missing_cache(self):
        with tempfile.TemporaryDirectory() as tmp:
            marker = os.path.join(tmp, "calls")
            stub = os.path.join(tmp, "stub.py")
            with open(stub, "w", encoding="utf-8") as f:
                f.write("import sys\nopen(%r,'a').write('x')\nsys.exit(1)\n" % marker)
            env = os.environ.copy()
            env["NJUST_ZHTW_CACHE"] = os.path.join(tmp, "missing.json")
            env["NJUST_ZHTW_REFRESH_SCRIPT"] = stub
            r = subprocess.run([sys.executable, os.path.join(SCRIPTS_DIR, "fetch-zhtw.py"), "hours"],
                               capture_output=True, text=True, env=env, timeout=20)
            self.assertEqual(r.returncode, 2, r.stderr)
            self.assertEqual(open(marker).read(), "x")  # 只调用一次
            self.assertIn("已尝试纯 HTTP 自动刷新", r.stderr)

    def test_mint_xg_token_cold_start_and_shell_helper(self):
        srv, base = _start_mock_xg_gateway()
        try:
            with tempfile.TemporaryDirectory() as tmp:
                env = _mock_env(tmp, base)
                cfgdir = env["NJUST_CFG_DIR"]
                _write_cas_jar(cfgdir)
                with open(os.path.join(cfgdir, "credential.json"), "w", encoding="utf-8") as f:
                    json.dump({"studentNo": "000011112222", "password": "x"}, f)
                r = subprocess.run([sys.executable, os.path.join(SCRIPTS_DIR, "mint-xg-token.py"), "--json"],
                                   capture_output=True, text=True, env=env, timeout=20)
                self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
                self.assertNotIn("000011112222", r.stdout + r.stderr)
                self.assertEqual(json.loads(r.stdout)["base"], "default-cold-start")
                for name in ("auth-cache.json", "exam-template.json"):
                    p = os.path.join(cfgdir, name)
                    self.assertEqual(stat.S_IMODE(os.stat(p).st_mode), 0o600, name)
                    with open(p, encoding="utf-8") as f:
                        d = json.load(f)
                    self.assertEqual(d["headers"]["H-Zove-Token"], "tok-mock")
                    self.assertEqual(json.loads(d["postData"])["studentNo"], "000011112222")

                # shell 助手：纯 HTTP 铸 token 并复制到自定义输出，且 NJUST_NO_BROWSER=1 时不允许浏览器
                out = os.path.join(tmp, "custom-out.json")
                env["NJUST_NO_BROWSER"] = "1"
                env["EGO_BROWSER_BIN"] = "/nonexistent"
                cmd = ('source "%s/_common.sh" && njust_mint_http auth-cache.json "%s" && echo MINT_OK; '
                       'njust_browser_allowed && echo BROWSER_ALLOWED || echo BROWSER_BLOCKED'
                       % (SCRIPTS_DIR, out))
                r2 = subprocess.run(["/bin/zsh", "-c", cmd], capture_output=True, text=True, env=env, timeout=30)
                self.assertIn("MINT_OK", r2.stdout, r2.stderr)
                self.assertIn("BROWSER_BLOCKED", r2.stdout)
                self.assertEqual(stat.S_IMODE(os.stat(out).st_mode), 0o600)
        finally:
            srv.shutdown()
            srv.server_close()


class TestCourseSelectionHelpers(unittest.TestCase):
    @staticmethod
    def _load_fetch_jw_data():
        path = os.path.join(SCRIPTS_DIR, "fetch-jw-data.py")
        loader = importlib.machinery.SourceFileLoader("fetch_jw_data_mod", path)
        spec = importlib.util.spec_from_loader("fetch_jw_data_mod", loader)
        mod = importlib.util.module_from_spec(spec)
        loader.exec_module(mod)
        return mod

    def test_parse_xk_center(self):
        mod = self._load_fetch_jw_data()

        # Empty list + empty alert('') ignored
        empty_html = "<script>alert('');</script><table id='tbKxkc'><tr><td>暂无数据</td></tr></table>"
        rounds, notices = mod.parse_xk_center(empty_html)
        self.assertEqual(rounds, [])
        self.assertEqual(notices, [])

        # JS xkkcData[0] = new Array(...) with 9 fields + non-empty alert notice
        html_with_round = """
        <script>
        alert('选课通知：请按时完成选课');
        xkkcData[0] = new Array('2026-2027-2','公共选修','正选','第一阶段','2026-12-28 09:00','2026-12-30 17:00','ZB001','ID002','03');
        </script>
        """
        rounds2, notices2 = mod.parse_xk_center(html_with_round)
        self.assertEqual(len(rounds2), 1)
        r = rounds2[0]
        self.assertEqual(r["semester"], "2026-2027-2")
        self.assertEqual(r["category"], "公共选修")
        self.assertEqual(r["stage"], "正选")
        self.assertEqual(r["stageType"], "第一阶段")
        self.assertEqual(r["startTime"], "2026-12-28 09:00")
        self.assertEqual(r["endTime"], "2026-12-30 17:00")
        self.assertEqual(r["jx0502zbid"], "ZB001")
        self.assertEqual(r["jx0502id"], "ID002")
        self.assertEqual(r["xklb"], "03")
        self.assertEqual(r["entryPath"], "/njlgdx/xk/getXkInfo?jx0502zbid=ZB001&jx0502id=ID002&xklb=03")
        self.assertEqual(notices2, ["选课通知：请按时完成选课"])

    def test_parse_xk_preselect(self):
        mod = self._load_fetch_jw_data()
        html = """
        <script>alert("预选提示：仅限本年级");</script>
        <table>
          <tr><th>序号</th><th>学年学期</th><th>选课类别</th><th>选课阶段</th><th>选课开始时间</th><th>选课结束时间</th><th>操作</th></tr>
          <tr>
            <td>1</td>
            <td>2026-2027-2</td>
            <td>通识课预选</td>
            <td>预选阶段</td>
            <td>2026-12-20 10:00</td>
            <td>2026-12-25 18:00</td>
            <td><a href="javascript:void(0)" onclick="comeInXk('PRE-999')">进入选课</a></td>
          </tr>
        </table>
        """
        rounds, notices = mod.parse_xk_preselect(html)
        self.assertEqual(len(rounds), 1)
        self.assertEqual(rounds[0]["semester"], "2026-2027-2")
        self.assertEqual(rounds[0]["category"], "通识课预选")
        self.assertEqual(rounds[0]["stage"], "预选阶段")
        self.assertEqual(rounds[0]["jx0502id"], "PRE-999")
        self.assertEqual(rounds[0]["entryPath"], "/njlgdx/xkgl/xsyxxk")
        self.assertEqual(notices, ["预选提示：仅限本年级"])

    def test_parse_course_grid_43col_and_week_ranges(self):
        mod = self._load_fetch_jw_data()
        self.assertEqual(
            mod.parse_week_ranges("(4-6,8-15,17-18周)"),
            [4, 5, 6, 8, 9, 10, 11, 12, 13, 14, 15, 17, 18],
        )

        slots = ["010203", "0405", "0607", "080910", "111213", "14"]
        day_headers = "".join(f"<th colspan='6'>星期{w}</th>" for w in "一二三四五六日")
        slot_headers = "".join(f"<td>{s}</td>" for _ in range(7) for s in slots)
        # Put 2 kbcontent1 blocks into weekday 2 (index 1), slot '0607' (index 2) => col offset 1*6+2 = 8
        cells = [""] * 42
        cells[8] = (
            '<div class="kbcontent1">926117D401,926117D402<br>王老师\n(4-6,8-15,17-18周)<br>\nⅣ-A307\n</div>'
            '<div class="kbcontent1">926117D403<br>李老师 (1-3周)<br>致真B201</div>'
        )
        data_tds = "".join(f"<td>{c}</td>" for c in cells)
        html = (
            "<table>"
            f"<tr><th>课程</th>{day_headers}</tr>"
            f"<tr><td>课程\\节次</td>{slot_headers}</tr>"
            f"<tr><td>示例通识课</td>{data_tds}</tr>"
            "</table>"
        )
        items = mod.parse_course_grid(html)
        self.assertEqual(len(items), 2)
        first, second = items
        self.assertEqual(first["courseName"], "示例通识课")
        self.assertEqual((first["weekday"], first["weekdayLabel"]), (2, "周二"))
        self.assertEqual((first["slot"], first["classPeriod"]), ("0607", "06-07"))
        self.assertEqual(first["teacherName"], "王老师")
        self.assertEqual(first["classroom"], "Ⅳ-A307")
        self.assertEqual(first["weeks"], [4, 5, 6, 8, 9, 10, 11, 12, 13, 14, 15, 17, 18])

        self.assertEqual(second["teacherName"], "李老师")
        self.assertEqual(second["weeks"], [1, 2, 3])
        self.assertEqual(second["classroom"], "致真B201")

    def test_annotate_conflicts(self):
        mod = self._load_fetch_jw_data()
        my_courses = [
            {
                "courseName": "高等数学",
                "weekday": 2,
                "classPeriod": "06-07",
                "classroom": "致新A101",
                "classWeek": [4, 5, 6, 7],
            },
        ]
        items = [
            # Same weekday, overlapping periods, overlapping weeks -> conflict
            {"courseName": "选修A", "weekday": 2, "classPeriod": "07-08", "weeks": [6, 8]},
            # Disjoint weeks -> no conflict
            {"courseName": "选修B", "weekday": 2, "classPeriod": "06-07", "weeks": [9, 10]},
            # Disjoint periods -> no conflict
            {"courseName": "选修C", "weekday": 2, "classPeriod": "08-10", "weeks": [4, 5]},
        ]
        mod.annotate_conflicts(items, my_courses)
        self.assertTrue(items[0]["conflict"])
        self.assertEqual(items[0]["conflictsWith"][0]["courseName"], "高等数学")
        self.assertEqual(items[0]["conflictsWith"][0]["overlapWeeks"], [6])
        self.assertFalse(items[1]["conflict"])
        self.assertEqual(items[1]["conflictsWith"], [])
        self.assertFalse(items[2]["conflict"])
        self.assertEqual(items[2]["conflictsWith"], [])

    def test_parse_xk_center_multiline_tmpkc(self):
        mod = self._load_fetch_jw_data()
        html = """
        <script>
        function initData(){
            var tmpKc = Array();
            tmpKc[0] = "2026-2027-2";
            tmpKc[1] = "任选课";
            tmpKc[2] = "一选";
            tmpKc[3] = "通识教育选修课";
            tmpKc[4] = "2026-12-29 06:30";
            tmpKc[5] = "2027-01-04 11:00";
            tmpKc[6] = "507";
            tmpKc[7] = "103";
            tmpKc[8] = "6";
            xkkcData[0] = tmpKc;
        }
        </script>
        """
        rounds, notices = mod.parse_xk_center(html)
        self.assertEqual(len(rounds), 1)
        self.assertEqual(notices, [])
        r = rounds[0]
        self.assertEqual(r["stageType"], "通识教育选修课")
        self.assertEqual((r["jx0502zbid"], r["jx0502id"], r["xklb"]), ("507", "103", "6"))
        self.assertEqual(r["entryPath"], "/njlgdx/xk/getXkInfo?jx0502zbid=507&jx0502id=103&xklb=6")

    def test_parse_xk_info_and_conflicts(self):
        mod = self._load_fetch_jw_data()
        blocked_html = "<script>alert('平均学分绩点未达到限制绩点');window.location.href='AccessToXk';</script>"
        b = mod.parse_xk_info(blocked_html)
        self.assertTrue(b["blocked"])
        self.assertIn("绩点", b["notice"])

        info_html = """
        <input type="hidden" name="jx0502id" id="jx0502id" value="103"/>
        <input type="hidden" name="jx0502zbid" id="jx0502zbid" value="507"/>
        <div class="toolstitle"><b>2026-2027-2 任选课 选课阶段：一选 通识教育选修课</b></div>
        <script>
        var xkkcData = new Array();
        var yxkcData = new Array();
        var ktxtzdid = "E002";
        var tmpKc = Array();
        tmpKc[1] = "示例通识甲";
        tmpKc[2] = "通识部";
        tmpKc[3] = "通选";
        tmpKc[4] = "2.0";
        if("0"=="0"){
            tmpKc[5] = 45;
        }else{
            tmpKc[5] = "0";
        }
        tmpKc[6] = 100;
        tmpKc[7] = "张老师";
        tmpKc[8] = "1-8";
        tmpKc[9] = "星期三(01-03小节)";
        tmpKc[10] = "致真A101";
        tmpKc[11] = "E001";
        tmpKc[12] = "99001122";
        tmpKc[14] = "3";
        tmpKc[15] = "32.0";
        tmpKc[20] = "CAT1";
        tmpKc[21] = ",1,2,3,4,5,6,7,8,";
        tmpKc[22] = ",301,302,303,";
        tmpKc[25] = ""+"";
        tmpKc[28] = "false";
        tmpKc[29] = 55;
        tmpKc[30] = 0;
        xkkcData[0] = tmpKc;

        var tmpKc = Array();
        tmpKc[1] = "示例通识乙";
        tmpKc[4] = "2.0";
        if("1"=="0"){
            tmpKc[5] = 10;
        }else{
            tmpKc[5] = "0";
        }
        tmpKc[6] = 50;
        tmpKc[7] = "李老师";
        tmpKc[8] = "1-8";
        tmpKc[9] = "星期四(06-07小节)";
        tmpKc[11] = "E003";
        tmpKc[12] = "99003344";
        tmpKc[21] = ",1,2,3,4,5,6,7,8,";
        tmpKc[22] = ",406,407,";
        tmpKc[30] = 1;
        xkkcData[1] = tmpKc;

        var tmpKc = Array();
        tmpKc[0] = "Y001";
        tmpKc[1] = "已选必修";
        tmpKc[3] = "预置";
        tmpKc[4] = "2.0";
        tmpKc[5] = "1-11";
        tmpKc[6] = "星期三(01-03小节)";
        tmpKc[7] = "";
        tmpKc[9] = "致理A222";
        tmpKc[10] = "王老师";
        tmpKc[13] = "1";
        tmpKc[22] = "21020503";
        yxkcData[0] = tmpKc;

        var tmpKc = Array();
        tmpKc[0] = "E002";
        tmpKc[1] = "可退选修";
        tmpKc[3] = "一选";
        tmpKc[4] = "1.5";
        tmpKc[5] = "9-16";
        tmpKc[6] = "星期五(04-05小节)";
        tmpKc[7] = "507";
        tmpKc[10] = "赵老师";
        tmpKc[13] = "0";
        tmpKc[22] = "99002233";
        yxkcData[1] = tmpKc;
        </script>
        """
        parsed = mod.parse_xk_info(info_html)
        self.assertFalse(parsed["blocked"])
        self.assertEqual(parsed["meta"]["jx0502id"], "103")
        self.assertEqual(parsed["meta"]["jx0502zbid"], "507")
        self.assertEqual(len(parsed["available"]), 2)
        self.assertEqual(parsed["available"][0]["remaining"], 45)
        self.assertTrue(parsed["available"][0]["selectable"])
        self.assertEqual(parsed["available"][1]["remaining"], 0)
        self.assertFalse(parsed["available"][1]["selectable"])
        self.assertTrue(parsed["selected"][0]["isNoDrop"])
        self.assertFalse(parsed["selected"][0]["canDrop"])
        self.assertTrue(parsed["selected"][1]["canDrop"])
        self.assertTrue(parsed["selected"][1]["inKtxtzd"])

        mod.annotate_xk_conflicts(parsed["available"], parsed["selected"])
        self.assertTrue(parsed["available"][0]["conflict"])
        self.assertEqual(parsed["available"][0]["conflictsWith"][0]["courseName"], "已选必修")
        self.assertFalse(parsed["available"][1]["conflict"])

    def test_parse_xk_multiline_br_segments_and_truncated_kcsjmx(self):
        mod = self._load_fetch_jw_data()
        selected = [
            {
                "jx0404id": "S_HIST",
                "courseName": "工业设计史",
                "weeksText": "9-11<br />1-5<br />9-11<br />1-5",
                "timeText": "星期一(04-05小节)<br />星期二(06-07小节)<br />星期三(04-05小节)<br />星期四(08-09小节)",
            },
            {
                "jx0404id": "S_PRAC",
                "courseName": "工程实践（Ⅰ）",
                "weeksText": "4-5,7<br />4-5,7<br />4-5,7",
                "timeText": "星期四(11-13小节)<br />星期五(11-13小节)<br />星期六(01-13小节)",
            },
            {
                "jx0404id": "S_PE",
                "courseName": "体育（Ⅱ）",
                "weeksText": "1-16",
                "timeText": "星期一(08-09小节)",
            },
        ]
        available = [
            # 1) 1-5周 周四 08-09 -> 与工业设计史第4段冲突
            {
                "jx0404id": "A_HIT_HIST",
                "courseName": "冲突周四课",
                "weeksText": "1-5",
                "timeText": "星期四(08-09小节)",
                "kkzcmx": ",1,2,3,4,5,",
                "kcsjmx": ",408,409,",
            },
            # 2) 9-11周 周四 08-09 -> 工业设计史 9-11周 在周一/周三，不能误报笛卡尔积冲突
            {
                "jx0404id": "A_MISS_HIST",
                "courseName": "不冲突周四课",
                "weeksText": "9-11",
                "timeText": "星期四(08-09小节)",
                "kkzcmx": ",9,10,11,",
                "kcsjmx": ",408,409,",
            },
            # 3) 5-14周 周四 11-13 -> 与工程实践（Ⅰ）冲突（5,7周）
            {
                "jx0404id": "A_HIT_PRAC",
                "courseName": "技术创新管理",
                "weeksText": "5-14",
                "timeText": "星期四(11-13小节)",
                "kkzcmx": ",5,6,7,8,9,10,11,12,13,14,",
                "kcsjmx": ",411,412,413,",
            },
            # 4) 多时段但强智截断 kcsjmx 只留最后一段（周四04-05），仍必须识别周一08-09与体育冲突
            {
                "jx0404id": "A_TRUNC",
                "courseName": "数值分析",
                "weeksText": "1-14<br />1-14",
                "timeText": "星期一(08-09小节)<br />星期四(04-05小节)",
                "kkzcmx": ",1,2,3,4,5,6,7,8,9,10,11,12,13,14,",
                "kcsjmx": ",404,405,",
                "classroom": "",
                "campusExtra": "教室：设计学院实验室",
            },
        ]
        mod.annotate_xk_conflicts(available, selected)
        by_id = {x["jx0404id"]: x for x in available}

        self.assertTrue(by_id["A_HIT_HIST"]["conflict"])
        self.assertEqual(by_id["A_HIT_HIST"]["conflictsWith"][0]["courseName"], "工业设计史")
        self.assertEqual(by_id["A_HIT_HIST"]["conflictsWith"][0]["overlapWeeks"], [1, 2, 3, 4, 5])

        self.assertFalse(by_id["A_MISS_HIST"]["conflict"])

        self.assertTrue(by_id["A_HIT_PRAC"]["conflict"])
        self.assertEqual(by_id["A_HIT_PRAC"]["conflictsWith"][0]["courseName"], "工程实践（Ⅰ）")
        self.assertEqual(by_id["A_HIT_PRAC"]["conflictsWith"][0]["overlapWeeks"], [5, 7])

        self.assertTrue(by_id["A_TRUNC"]["conflict"])
        self.assertEqual(by_id["A_TRUNC"]["conflictsWith"][0]["courseName"], "体育（Ⅱ）")
        self.assertEqual(by_id["A_TRUNC"]["conflictsWith"][0]["overlapSlots"], ["周一第8节", "周一第9节"])

        pub = mod._public_xk_course(by_id["A_TRUNC"])
        self.assertEqual(pub.get("campusExtra"), "教室：设计学院实验室")
        # 兼容直接传入含 <br /> 的 weeksText
        self.assertEqual(mod.parse_week_ranges("4-5,7<br />9-10"), [4, 5, 7, 9, 10])

    def test_xk_courses_enroll_drop_mock_e2e(self):
        recorded_posts = []
        center_html = """
        <script>
        var tmpKc = Array();
        tmpKc[0]="2026-2027-2"; tmpKc[1]="任选课"; tmpKc[2]="一选"; tmpKc[3]="通识教育选修课";
        tmpKc[4]="2026-12-29 06:30"; tmpKc[5]="2027-01-04 11:00";
        tmpKc[6]="507"; tmpKc[7]="103"; tmpKc[8]="6";
        xkkcData[0] = tmpKc;
        </script>
        """
        info_html = """
        <input type="hidden" name="jx0502id" id="jx0502id" value="103"/>
        <input type="hidden" name="jx0502zbid" id="jx0502zbid" value="507"/>
        <script>
        var xkkcData = new Array(); var yxkcData = new Array(); var ktxtzdid = "S002";
        var tmpKc = Array();
        tmpKc[1]="模拟新课"; tmpKc[2]="通识部"; tmpKc[3]="通选"; tmpKc[4]="2.0";
        tmpKc[5]=12; tmpKc[6]=40; tmpKc[7]="孙老师"; tmpKc[8]="1-8";
        tmpKc[9]="星期二(08-10小节)"; tmpKc[10]="致真B101"; tmpKc[11]="A001";
        tmpKc[12]="88001122"; tmpKc[14]="3"; tmpKc[15]="32.0"; tmpKc[20]="C1";
        tmpKc[21]=",1,2,3,4,5,6,7,8,"; tmpKc[22]=",208,209,210,"; tmpKc[29]=28; tmpKc[30]=0;
        xkkcData[0] = tmpKc;

        var tmpKc = Array();
        tmpKc[0]="S001"; tmpKc[1]="锁定必修"; tmpKc[5]="1-8"; tmpKc[6]="星期一(01-03小节)"; tmpKc[13]="1";
        yxkcData[0] = tmpKc;

        var tmpKc = Array();
        tmpKc[0]="S002"; tmpKc[1]="可退选修"; tmpKc[5]="1-8"; tmpKc[6]="星期五(01-03小节)"; tmpKc[13]="0";
        yxkcData[1] = tmpKc;
        </script>
        """
        blocked_gbk = "<script>alert('平均学分绩点未达到限制绩点');</script>".encode("gb18030")

        class _XkHandler(http.server.BaseHTTPRequestHandler):
            def log_message(self, format, *args):
                pass

            def do_GET(self):
                if self.path.startswith("/njlgdx/xk/AccessToXk"):
                    data = center_html.encode("utf-8")
                    ctype = "text/html; charset=utf-8"
                elif "jx0502zbid=493" in self.path:
                    data = blocked_gbk
                    ctype = "text/html; charset=gbk"
                elif self.path.startswith("/njlgdx/xk/getXkInfo"):
                    data = info_html.encode("utf-8")
                    ctype = "text/html; charset=utf-8"
                else:
                    self.send_response(404)
                    self.end_headers()
                    return
                self.send_response(200)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_POST(self):
                length = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(length).decode("utf-8") if length else ""
                form = dict(urllib.parse.parse_qsl(body, keep_blank_values=True))
                recorded_posts.append((self.path, form))
                if self.path == "/njlgdx/xk/processXk":
                    resp = {"xkFlag": True, "msgContent": "选课成功", "flag1": 1, "cacheFlag": False}
                elif self.path == "/njlgdx/xk/processTx":
                    resp = {"txFlag": True, "msgContent": "退选成功", "flag1": 1, "cacheFlag": False}
                else:
                    self.send_response(404)
                    self.end_headers()
                    return
                data = json.dumps(resp, ensure_ascii=False).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        import urllib.parse
        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _XkHandler)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            with tempfile.TemporaryDirectory() as tmp:
                cache = os.path.join(tmp, "jw-cookie.json")
                with open(cache, "w", encoding="utf-8") as f:
                    json.dump({"cookies": [{"domain": "bkjw.njust.edu.cn", "name": "JSESSIONID", "value": "mock"}]}, f)
                env = os.environ.copy()
                env["NJUST_BKJW_BASE"] = "http://127.0.0.1:%d" % srv.server_address[1]
                script = os.path.join(SCRIPTS_DIR, "fetch-jw-data.py")

                def run_cli(*args):
                    r = subprocess.run(
                        [sys.executable, script] + list(args) + ["--cache", cache],
                        capture_output=True, text=True, env=env, timeout=15,
                    )
                    self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
                    return json.loads(r.stdout)

                # 1. xk-courses (normal + GBK blocked)
                c = run_cli("xk-courses", "--round", "通识")
                self.assertFalse(c["blocked"])
                self.assertEqual(c["count"], 1)
                self.assertEqual(c["selectedCount"], 2)
                self.assertEqual(c["available"][0]["jx0404id"], "A001")

                cb = run_cli("xk-courses", "--zbid", "493", "--xkid", "101", "--xklb", "1")
                self.assertTrue(cb["blocked"])
                self.assertIn("绩点", cb["notice"])

                # 2. xk-enroll preview MUST NOT POST
                ep = run_cli("xk-enroll", "--round", "通识", "--jx0404id", "A001")
                self.assertTrue(ep["preview"])
                self.assertFalse(ep["submitted"])
                self.assertTrue(ep["canSubmit"])
                self.assertEqual(recorded_posts, [])

                # 3. xk-enroll confirm posts all 10 fields once
                ec = run_cli("xk-enroll", "--round", "通识", "--jx0404id", "A001", "--confirm")
                self.assertTrue(ec["ok"])
                self.assertTrue(ec["submitted"])
                self.assertEqual(len(recorded_posts), 1)
                path1, form1 = recorded_posts[0]
                self.assertEqual(path1, "/njlgdx/xk/processXk")
                self.assertEqual(form1, {
                    "jx0502id": "103", "jx0404id": "A001", "jx0502zbid": "507",
                    "xf": "2.0", "kch": "88001122", "zxs": "32.0",
                    "kcsx": "3", "szkcfl": "C1", "kkzcmx": ",1,2,3,4,5,6,7,8,", "kcsjmx": ",208,209,210,",
                })

                # 4. xk-drop preview & locked guard MUST NOT POST
                dp = run_cli("xk-drop", "--round", "通识", "--jx0404id", "S002")
                self.assertTrue(dp["preview"])
                self.assertTrue(dp["canDrop"])
                self.assertEqual(len(recorded_posts), 1)

                dl = run_cli("xk-drop", "--round", "通识", "--jx0404id", "S001", "--confirm")
                self.assertFalse(dl["ok"])
                self.assertFalse(dl["submitted"])
                self.assertEqual(len(recorded_posts), 1)

                # 5. xk-drop confirm on droppable course posts 3 fields once
                dc = run_cli("xk-drop", "--round", "通识", "--jx0404id", "S002", "--confirm")
                self.assertTrue(dc["ok"])
                self.assertTrue(dc["submitted"])
                self.assertEqual(len(recorded_posts), 2)
                path2, form2 = recorded_posts[1]
                self.assertEqual(path2, "/njlgdx/xk/processTx")
                self.assertEqual(form2, {"jx0502id": "103", "jx0404id": "S002", "jx0502zbid": "507"})
        finally:
            srv.shutdown()
            srv.server_close()

    def test_xk_readonly_502_retry_and_write_no_retry(self):
        center_html = """
        <script>
        var tmpKc = Array();
        tmpKc[0]="2026-2027-2"; tmpKc[1]="任选课"; tmpKc[2]="一选"; tmpKc[3]="通识教育选修课";
        tmpKc[4]="2026-12-29 06:30"; tmpKc[5]="2027-01-04 11:00";
        tmpKc[6]="507"; tmpKc[7]="103"; tmpKc[8]="6";
        xkkcData[0] = tmpKc;
        </script>
        """.encode("utf-8")
        pre_html = "<html><body>暂无预选</body></html>".encode("utf-8")
        info_html = """
        <input type="hidden" name="jx0502id" id="jx0502id" value="103"/>
        <input type="hidden" name="jx0502zbid" id="jx0502zbid" value="507"/>
        <script>
        var xkkcData = new Array(); var yxkcData = new Array();
        var tmpKc = Array();
        tmpKc[1]="模拟课程"; tmpKc[2]="通识部"; tmpKc[3]="通选"; tmpKc[4]="2.0";
        tmpKc[5]=10; tmpKc[6]=40; tmpKc[7]="王老师"; tmpKc[8]="1-8";
        tmpKc[9]="星期三(08-09小节)"; tmpKc[10]="致远A101"; tmpKc[11]="B001";
        tmpKc[12]="88002233"; tmpKc[14]="3"; tmpKc[15]="32.0"; tmpKc[20]="C1";
        tmpKc[21]=",1,2,3,4,5,6,7,8,"; tmpKc[22]=",308,309,"; tmpKc[29]=30; tmpKc[30]=0;
        xkkcData[0] = tmpKc;
        </script>
        """.encode("utf-8")

        state = {
            "center_fails": 0,
            "pre_fails": 0,
            "center_hits": 0,
            "pre_hits": 0,
            "post_hits": 0,
        }

        class _RetryHandler(http.server.BaseHTTPRequestHandler):
            def log_message(self, format, *args):
                pass

            def do_GET(self):
                if self.path.startswith("/njlgdx/xk/AccessToXk"):
                    state["center_hits"] += 1
                    if state["center_fails"] > 0:
                        state["center_fails"] -= 1
                        self.send_response(502)
                        self.end_headers()
                        self.wfile.write(b"Bad Gateway")
                        return
                    data = center_html
                elif self.path.startswith("/njlgdx/xkgl/xsyxgl"):
                    state["pre_hits"] += 1
                    if state["pre_fails"] > 0:
                        state["pre_fails"] -= 1
                        self.send_response(502)
                        self.end_headers()
                        self.wfile.write(b"Bad Gateway")
                        return
                    data = pre_html
                elif self.path.startswith("/njlgdx/xk/getXkInfo"):
                    data = info_html
                else:
                    self.send_response(404)
                    self.end_headers()
                    return
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_POST(self):
                if self.path == "/njlgdx/xk/processXk":
                    state["post_hits"] += 1
                    self.send_response(502)
                    self.end_headers()
                    self.wfile.write(b"Bad Gateway")
                    return
                self.send_response(404)
                self.end_headers()

        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _RetryHandler)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            with tempfile.TemporaryDirectory() as tmp:
                cache = os.path.join(tmp, "jw-cookie.json")
                with open(cache, "w", encoding="utf-8") as f:
                    json.dump({"cookies": [{"domain": "bkjw.njust.edu.cn", "name": "JSESSIONID", "value": "mock"}]}, f)
                env = os.environ.copy()
                env["NJUST_BKJW_BASE"] = "http://127.0.0.1:%d" % srv.server_address[1]
                script = os.path.join(SCRIPTS_DIR, "fetch-jw-data.py")

                def run_raw(*args):
                    return subprocess.run(
                        [sys.executable, script] + list(args) + ["--cache", cache],
                        capture_output=True, text=True, env=env, timeout=15,
                    )

                # 1. AccessToXk 与 xsyxgl_list 各瞬态 502 一次：xk-rounds 应自动恢复
                state.update({"center_fails": 1, "pre_fails": 1, "center_hits": 0, "pre_hits": 0, "post_hits": 0})
                r1 = run_raw("xk-rounds")
                self.assertEqual(r1.returncode, 0, r1.stderr + r1.stdout)
                self.assertEqual(state["center_hits"], 2)
                self.assertEqual(state["pre_hits"], 2)
                d1 = json.loads(r1.stdout)
                self.assertTrue(d1["hasOpenRound"])
                self.assertEqual(d1["formalCount"], 1)

                # 2. _resolve_xk_round 走 AccessToXk 瞬态 502 一次：xk-courses --round 应自动恢复
                state.update({"center_fails": 1, "pre_fails": 0, "center_hits": 0, "pre_hits": 0, "post_hits": 0})
                r2 = run_raw("xk-courses", "--round", "通识")
                self.assertEqual(r2.returncode, 0, r2.stderr + r2.stdout)
                self.assertEqual(state["center_hits"], 2)
                d2 = json.loads(r2.stdout)
                self.assertEqual(d2["count"], 1)
                self.assertEqual(d2["available"][0]["jx0404id"], "B001")

                # 3. AccessToXk 连续 2 次 502：只重试 1 次（总计 2 次），仍返回退出码 4
                state.update({"center_fails": 5, "pre_fails": 0, "center_hits": 0, "pre_hits": 0, "post_hits": 0})
                r3 = run_raw("xk-rounds")
                self.assertEqual(r3.returncode, 4, r3.stderr + r3.stdout)
                self.assertEqual(state["center_hits"], 2)

                # 4. processXk 写请求遇 502：绝不重试（仅 1 次 POST），返回退出码 4
                state.update({"center_fails": 0, "pre_fails": 0, "center_hits": 0, "pre_hits": 0, "post_hits": 0})
                r4 = run_raw("xk-enroll", "--zbid", "507", "--xkid", "103", "--xklb", "6", "--jx0404id", "B001", "--confirm")
                self.assertEqual(r4.returncode, 4, r4.stderr + r4.stdout)
                self.assertEqual(state["post_hits"], 1)
        finally:
            srv.shutdown()
            srv.server_close()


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
