"""Tests for the modes version, cron and setup against a mock Nextcloud on localhost."""
import json
import os
import subprocess
import sys
import threading
import unittest
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
PLUGIN = os.path.join(os.path.dirname(HERE), "check_nextcloud")


def release(tag, days_ago, prerelease=False):
    when = datetime.now(timezone.utc) - timedelta(days=days_ago)
    return {"tag_name": tag, "prerelease": prerelease, "draft": False,
            "published_at": when.strftime("%Y-%m-%dT%H:%M:%SZ")}


def setup_answer(**overrides):
    cron = "OCA\\Settings\\SetupChecks\\CronInfo"
    errors = "OCA\\Settings\\SetupChecks\\CronErrors"
    answer = {
        "system": {
            cron: {"severity": "success", "description": "Last background job execution ran 2 minutes ago."},
            errors: {"severity": "success", "description": "The last cron job ran without errors."},
        },
        "network": {
            "OCA\\Settings\\SetupChecks\\WellKnownUrls": {"severity": "warning", "description": "no"},
            "OCA\\DAV\\SetupChecks\\WebdavEndpoint": {"severity": "error", "description": "no"},
            "OCA\\Settings\\SetupChecks\\Woff2Loading": {"severity": "info", "description": "?"},
        },
    }
    for name, severity in overrides.items():
        for group in answer.values():
            for key in group:
                if key.endswith(name):
                    group[key]["severity"] = severity
    return answer


class Handler(BaseHTTPRequestHandler):
    state = {}

    def log_message(self, *args):
        pass

    def do_GET(self):
        routes = {"/status.php": self.state["status"], "/index.php/settings/setupcheck": self.state["setup"],
                  "/releases": self.state["releases"]}
        body = routes.get(self.path.split("?")[0])
        if body is None:
            self.send_response(404)
            self.end_headers()
            return
        data = json.dumps(body).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


class ModeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = HTTPServer(("127.0.0.1", 0), Handler)
        cls.port = cls.server.server_address[1]
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()

    def run_plugin(self, *args, status="34.0.5", releases=None, setup=None):
        Handler.state = {
            "status": {"installed": True, "versionstring": status, "version": status + ".1"},
            "releases": releases if releases is not None else [],
            "setup": setup if setup is not None else setup_answer(),
        }
        mode = args[0]
        extra = list(args[1:])
        if mode == "version":
            extra += ["--releases-url", "http://127.0.0.1:%d/releases" % self.port]
        result = subprocess.run([sys.executable, PLUGIN, mode, "-H", "127.0.0.1", "-p", str(self.port), "--no-ssl",
                                 "-P", "secret"] + extra, capture_output=True, text=True)
        return result.returncode, result.stdout.strip()

    def test_version_current_notes_new_major(self):
        code, out = self.run_plugin("version", releases=[release("v35.0.3", 5), release("v34.0.5", 40)])
        self.assertEqual(code, 0)
        self.assertIn("latest 34.x release; a new major version is available: 35", out)

    def test_version_warning_and_ignores_rc(self):
        code, out = self.run_plugin("version", releases=[
            release("v34.0.7rc1", 1, True), release("v34.0.6", 9), release("v34.0.5", 40)])
        self.assertEqual(code, 1)
        self.assertIn("34.0.6 is available (released 9 days ago)", out)
        self.assertIn("releases_behind=1;0;;0 days_behind=9;;;0", out)

    def test_version_critical_after_days(self):
        code, out = self.run_plugin("version", "-d", "14", releases=[release("v34.0.6", 20)])
        self.assertEqual(code, 2)
        self.assertIn("waiting for 20 days", out)

    def test_version_ignores_other_major_updates(self):
        code, out = self.run_plugin("version", releases=[release("v33.0.11", 3), release("v34.0.5", 40)])
        self.assertEqual(code, 0)

    def test_cron_ok_and_error(self):
        code, out = self.run_plugin("cron")
        self.assertEqual(code, 0)
        self.assertIn("ran 2 minutes ago", out)
        code, out = self.run_plugin("cron", setup=setup_answer(CronInfo="error"))
        self.assertEqual(code, 2)
        code, out = self.run_plugin("cron", setup=setup_answer(CronErrors="warning"))
        self.assertEqual(code, 1)

    def test_setup_counts_and_ignore(self):
        code, out = self.run_plugin("setup")
        self.assertEqual(code, 2)
        self.assertIn("1 error: WebdavEndpoint; 1 warning: WellKnownUrls", out)
        self.assertIn("errors=1;;0;0 warnings=1;0;;0 infos=1;;;0", out)
        code, out = self.run_plugin("setup", "--ignore", "Webdav", "--ignore", "WellKnown")
        self.assertEqual(code, 0)
        self.assertIn("(2 ignored)", out)

    def test_setup_warning_only(self):
        code, out = self.run_plugin("setup", "--ignore", "Webdav")
        self.assertEqual(code, 1)


if __name__ == "__main__":
    unittest.main()
