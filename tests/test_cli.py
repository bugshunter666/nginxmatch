import io
import json
import os
import unittest
from contextlib import redirect_stderr, redirect_stdout

from nginxmatch.cli import main

FIXTURES = os.path.join(os.path.dirname(__file__), "fixtures")
DUMP = os.path.join(FIXTURES, "nginx-T.txt")


def run(*args, stdin=None):
    out, err = io.StringIO(), io.StringIO()
    old_stdin = None
    if stdin is not None:
        import sys
        old_stdin = sys.stdin
        sys.stdin = io.StringIO(stdin)
    try:
        with redirect_stdout(out), redirect_stderr(err):
            try:
                code = main(list(args))
            except SystemExit as exc:
                code = exc.code
    finally:
        if old_stdin is not None:
            import sys
            sys.stdin = old_stdin
    return code, out.getvalue(), err.getvalue()


class CliTests(unittest.TestCase):
    def test_matched_server_exits_0(self):
        code, out, _ = run("--config", DUMP, "--host", "example.com", "--port", "443",
                           "--uri", "/health")
        self.assertEqual(code, 0)
        self.assertIn("location = /health", out)
        self.assertIn("return 200", out)

    def test_default_server_fallback_exits_1(self):
        code, out, _ = run("--config", DUMP, "--host", "nothing.example.net", "--port", "443",
                           "--uri", "/")
        self.assertEqual(code, 1)
        self.assertIn("WARNING", out)

    def test_no_server_on_port_exits_1(self):
        code, _out, err = run("--config", DUMP, "--host", "example.com", "--port", "8443",
                              "--uri", "/")
        self.assertEqual(code, 1)
        self.assertIn("no server block listens on port 8443", err)

    def test_bad_config_exits_2(self):
        code, _out, err = run("--config", os.path.join(FIXTURES, "broken.conf"),
                              "--host", "a", "--uri", "/")
        self.assertEqual(code, 2)
        self.assertIn("cannot read this as nginx configuration", err)

    def test_missing_file_exits_2(self):
        code, _out, err = run("--config", "/nonexistent/dump.txt", "--host", "a", "--uri", "/")
        self.assertEqual(code, 2)
        self.assertIn("cannot read", err)

    def test_missing_host_exits_3(self):
        code, _out, err = run("--config", DUMP, "--uri", "/")
        self.assertEqual(code, 3)
        self.assertIn("--host is required", err)

    def test_bad_uri_exits_3(self):
        code, _out, err = run("--config", DUMP, "--host", "a", "--uri", "nope")
        self.assertEqual(code, 3)
        self.assertIn("must start with /", err)

    def test_unknown_flag_exits_3(self):
        code, _out, err = run("--nope")
        self.assertEqual(code, 3)
        self.assertIn("usage:", err)

    def test_json_output(self):
        code, out, _ = run("--config", DUMP, "--host", "api.example.com", "--port", "443",
                           "--uri", "/api/v1/users", "--json")
        self.assertEqual(code, 0)
        doc = json.loads(out)
        self.assertEqual(doc["server"]["matched_by_name"], True)
        self.assertEqual(doc["location"]["modifier"], "^~")
        self.assertEqual(doc["location"]["pattern"], "/api/")
        self.assertIn("proxy_pass", doc["result"][0])

    def test_query_string_does_not_change_location_matching(self):
        code, out, _ = run("--config", DUMP, "--host", "example.com", "--port", "443",
                           "--uri", "/admin/x.php?id=1")
        self.assertEqual(code, 0)
        self.assertIn("location ~ \\.php$", out)
        self.assertIn("return 403", out)

    def test_stdin_dump(self):
        with open(DUMP, encoding="utf-8") as handle:
            text = handle.read()
        code, out, _ = run("--config", "-", "--host", "example.com", "--port", "443",
                           "--uri", "/admin/x.php", stdin=text)
        self.assertEqual(code, 0)
        self.assertIn("return 403", out)


if __name__ == "__main__":
    unittest.main()
