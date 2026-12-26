# Copyright (c) 2026 CHWMQ
# GitHub: https://github.com/chwmq
# Website: https://chwmq.github.io

from __future__ import annotations

import io
import json
import re
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import github_service
from errors import ServiceError
from github_service import (
    DownloadManager,
    GitHubService,
    build_archive_filename,
    build_installer_filename,
    build_source_asset,
    normalize_repo_input,
    pick_installers,
    sanitize_filename,
    system_downloads_dir,
)

def wait_until(predicate, timeout: float = 6.0, interval: float = 0.03):
    deadline = time.time() + timeout
    while time.time() < deadline:
        value = predicate()
        if value:
            return value
        time.sleep(interval)
    raise AssertionError("condition not met before timeout")

class RepoInputTests(unittest.TestCase):
    def test_accepts_common_formats(self):
        self.assertEqual(normalize_repo_input("AlLHHH/ALH-Pro-Mobile"), ("AlLHHH", "ALH-Pro-Mobile"))
        self.assertEqual(normalize_repo_input("  AlLHHH / ALH-Pro-Mobile  "), ("AlLHHH", "ALH-Pro-Mobile"))
        self.assertEqual(normalize_repo_input("AlLHHH／ALH-Pro-Mobile"), ("AlLHHH", "ALH-Pro-Mobile"))
        self.assertEqual(
            normalize_repo_input("https://github.com/AlLHHH/ALH-Pro-Mobile"),
            ("AlLHHH", "ALH-Pro-Mobile"),
        )
        self.assertEqual(
            normalize_repo_input("github.com/AlLHHH/ALH-Pro-Mobile/tree/main"),
            ("AlLHHH", "ALH-Pro-Mobile"),
        )
        self.assertEqual(
            normalize_repo_input("https://www.github.com/AlLHHH/ALH-Pro-Mobile.git"),
            ("AlLHHH", "ALH-Pro-Mobile"),
        )
        self.assertEqual(
            normalize_repo_input("git@github.com:AlLHHH/ALH-Pro-Mobile.git"),
            ("AlLHHH", "ALH-Pro-Mobile"),
        )

    def test_rejects_bad_inputs_with_friendly_error(self):
        cases = ["", "   ", "hello", "/", "bad name/repo", "https://gitlab.com/a/b"]
        for raw in cases:
            with self.subTest(raw=raw):
                with self.assertRaises(ServiceError) as ctx:
                    normalize_repo_input(raw)
                exc = ctx.exception
                self.assertEqual(exc.code, "invalid_repo")
                self.assertTrue(exc.title and exc.title != "不对")
                self.assertTrue(exc.message)
                self.assertNotIn("不对", exc.title)
                self.assertNotIn("例如", f"{exc.title}{exc.message}{exc.hint}")

    def test_rejects_unsafe_repo_names(self):
        for raw in ["-owner/repo", "owner/-", "owner/..", "owner/.", "owner/repo with space", "own_er/repo"]:
            with self.subTest(raw=raw):
                with self.assertRaises(ServiceError):
                    normalize_repo_input(raw)

class FilenameTests(unittest.TestCase):
    def test_sanitize_removes_path_and_reserved_chars(self):
        self.assertEqual(sanitize_filename("release/v1.0:beta?"), "release_v1.0_beta_")
        self.assertEqual(sanitize_filename("..\\..\\evil"), "_.._evil")
        name = sanitize_filename("a/b/c")
        self.assertNotIn("/", name)
        self.assertNotIn("\\", name)
        self.assertFalse(name.startswith("."))
        self.assertEqual(sanitize_filename("   "), "file")

    def test_archive_filename_is_safe_and_has_zip_suffix(self):
        self.assertEqual(build_archive_filename("ALH-Pro-Mobile", "v1.1.2"), "ALH-Pro-Mobile-v1.1.2.zip")
        name = build_archive_filename("repo", "../../v1/2?")
        self.assertTrue(name.endswith(".zip"))
        self.assertNotIn("/", name)
        self.assertNotIn("\\", name)
        self.assertFalse(name.startswith("."))
        long_name = build_archive_filename("r" * 200, "t" * 200)
        self.assertLessEqual(len(long_name), 160)
        self.assertTrue(long_name.lower().endswith(".zip"))

    def test_source_asset_uses_codeload_and_safe_name(self):
        asset = build_source_asset("OctoCat/Demo-Project", "v1.4.2")
        self.assertEqual(asset["name"], "Demo-Project-v1.4.2.zip")
        self.assertEqual(asset["kind"], "source")
        self.assertEqual(asset["url"], "https://codeload.github.com/OctoCat/Demo-Project/zip/refs/tags/v1.4.2")
        slash = build_source_asset("OctoCat/Demo-Project", "release/v1.0 beta")
        self.assertEqual(slash["url"], "https://codeload.github.com/OctoCat/Demo-Project/zip/refs/tags/release/v1.0%20beta")

class GitHubServiceTests(unittest.TestCase):
    def test_fetches_all_tag_pages_and_reports_rate(self):
        service = GitHubService(token="")
        calls: list[str] = []
        repo_data = {
            "full_name": "OctoCat/Demo",
            "description": "desc",
            "html_url": "https://github.com/OctoCat/Demo",
            "stargazers_count": 7,
            "language": "Python",
            "default_branch": "main",
            "license": {"spdx_id": "MIT"},
        }
        page1 = [{"name": f"v1.0.{i}", "commit": {"sha": f"{i:040x}"}} for i in range(100)]
        page2 = [
            {"name": "v0.9.9", "commit": {"sha": "a" * 40}},
            {"name": "v0.9.8", "commit": {"sha": "b" * 40}},
        ]

        def fake_get(path, not_found=None):
            calls.append(path)
            if path.lower() == "/repos/octocat/demo":
                return repo_data, {"X-RateLimit-Limit": "60", "X-RateLimit-Remaining": "50"}
            if "/tags?" not in path:
                raise AssertionError("unexpected path " + path)
            page = path.rsplit("page=", 1)[-1]
            if page == "1":
                return page1, {
                    "X-RateLimit-Limit": "60",
                    "X-RateLimit-Remaining": "49",
                    "Link": '<https://api.github.com/repositories/1/tags?per_page=100&page=2>; rel="next"',
                }
            if page == "2":
                return page2, {"X-RateLimit-Limit": "60", "X-RateLimit-Remaining": "48"}
            raise AssertionError("unexpected path " + path)

        service._get_json = fake_get
        result = service.fetch_repo_and_tags("octocat/demo")
        self.assertEqual(result["repo"]["full_name"], "OctoCat/Demo")
        self.assertEqual(result["repo"]["license"], "MIT")
        self.assertEqual(result["tag_count"], 102)
        self.assertEqual(result["tags"][0]["name"], "v1.0.0")
        self.assertEqual(result["tags"][0]["short_sha"], "0" * 7)
        self.assertEqual(result["tags"][-1]["name"], "v0.9.8")
        self.assertEqual(result["rate"]["remaining"], 48)
        self.assertFalse(result["rate"]["authenticated"])
        self.assertEqual(sum(c.endswith("page=1") for c in calls), 1)
        self.assertEqual(sum(c.endswith("page=2") for c in calls), 1)

    def test_allows_empty_tag_list(self):
        service = GitHubService(token="")
        responses = {
            "/repos/octocat/empty": ({"full_name": "OctoCat/Empty"}, {}),
        }

        def fake_get(path, not_found=None):
            if path in responses:
                return responses[path]
            if "/tags?" in path and "page=1" in path:
                return [], {}
            raise AssertionError(path)

        service._get_json = fake_get
        result = service.fetch_repo_and_tags("octocat/empty")
        self.assertEqual(result["tag_count"], 0)
        self.assertEqual(result["tags"], [])

    def test_404_translates_to_repo_not_found(self):
        service = GitHubService(token="")

        def fake_get(path, not_found=None):
            raise not_found

        service._get_json = fake_get
        with self.assertRaises(ServiceError) as ctx:
            service.fetch_repo_and_tags("octocat/missing")
        self.assertEqual(ctx.exception.code, "repo_not_found")
        self.assertIn("公开仓库", ctx.exception.message)
        self.assertEqual(ctx.exception.http_status, 404)

class _AssetHandler(BaseHTTPRequestHandler):
    exe_bytes = b"MZ" + bytes(range(256)) * 32
    msi_bytes = b"\xd0\xcf\x11\xe0" + b"\x00" * 1024
    hits: list[str] = []
    ranges: list[str] = []
    flaky_left = 0
    big_bytes = b"MZ" + bytes(range(256)) * 2800
    resume_cut = True
    resume_ranges: list[str] = []
    stall_once = True
    stall_ranges: list[str] = []
    slow_bytes = b"MZ" + b"\x5a" * (1024 * 1024)
    zip_bytes = b"PK\x03\x04" + b"source-code-" * 2048
    multi_bytes = b"MZ" + bytes(range(256)) * 20480
    multi_ranges: list[str] = []
    multi_delay = 0.0

    def log_message(self, fmt, *args):
        return

    def _send(self, status: int, body: bytes, ctype: str, length: int | None = None):
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body) if length is None else length))
        self.end_headers()
        if body:
            self.wfile.write(body)

    def do_GET(self):
        type(self).hits.append(self.path)
        type(self).ranges.append(self.headers.get("Range") or "")
        path = self.path
        if path.startswith("/go/"):
            self.send_response(302)
            self.send_header("Location", "/files/" + path[len("/go/"):] + ".msi")
            self.send_header("Content-Length", "0")
            self.end_headers()
        elif path.endswith("/Setup-1.0.0.exe"):
            self._send(200, self.exe_bytes, "application/octet-stream")
        elif path.endswith("/LumeSetup-1.0.0.msi"):
            self._send(200, self.msi_bytes, "application/octet-stream")
        elif path.startswith("/redirect/"):
            self.send_response(302)
            self.send_header("Location", "/files" + path[len("/redirect"):])
            self.send_header("Content-Length", "0")
            self.end_headers()
        elif path.endswith("/Source-1.0.0.zip"):
            self._send(200, self.zip_bytes, "application/zip")
        elif path.endswith("/multi.exe"):
            body = type(self).multi_bytes
            rng = self.headers.get("Range") or ""
            match = re.match(r"bytes=(\d+)-(\d*)$", rng)
            if match:
                start = int(match.group(1))
                end = int(match.group(2)) if match.group(2) else len(body) - 1
                end = min(end, len(body) - 1)
                part = body[start:end + 1]
                if match.group(2):
                    type(self).multi_ranges.append(rng)
                self.send_response(206)
                self.send_header("Content-Type", "application/octet-stream")
                self.send_header("Content-Length", str(len(part)))
                self.send_header("Content-Range", f"bytes {start}-{end}/{len(body)}")
                self.end_headers()
                try:
                    if type(self).multi_delay > 0:
                        for off in range(0, len(part), 64 * 1024):
                            self.wfile.write(part[off:off + 64 * 1024])
                            self.wfile.flush()
                            time.sleep(type(self).multi_delay)
                    else:
                        self.wfile.write(part)
                except OSError:
                    return
            else:
                self._send(200, body, "application/octet-stream")
        elif path.endswith("/boom.exe"):
            self._send(500, b"", "application/octet-stream")
        elif path.endswith("/page.exe"):
            self._send(200, b"<!DOCTYPE html><html><body>blocked</body></html>", "text/html; charset=utf-8")
        elif path.endswith("/html_as_bin.exe"):
            self._send(200, b"\xef\xbb\xbf  <html><body>captive portal</body></html>", "application/octet-stream")
        elif path.endswith("/truncated.exe"):
            body = b"MZ" + b"\x00" * 99
            self.send_response(200)
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(body)
            self.close_connection = True
        elif path.endswith("/empty.exe"):
            self._send(200, b"", "application/octet-stream", length=0)
        elif path.endswith("/ranged.exe"):
            body = self.exe_bytes
            self.send_response(206)
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("Content-Range", f"bytes 0-{len(body) - 1}/{len(body)}")
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(body)
            self.close_connection = True
        elif path.endswith("/resume.exe"):
            body = type(self).big_bytes
            rng = self.headers.get("Range") or ""
            match = re.match(r"bytes=(\d+)-$", rng)
            start = int(match.group(1)) if match else 0
            if start >= len(body):
                self._send(416, b"", "application/octet-stream")
                return
            part = body[start:]
            self.send_response(206 if start > 0 else 200)
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("Content-Length", str(len(part)))
            if start > 0:
                self.send_header("Content-Range", f"bytes {start}-{len(body) - 1}/{len(body)}")
            self.end_headers()
            if start == 0 and type(self).resume_cut:
                type(self).resume_cut = False
                self.wfile.write(part[: 300 * 1024])
                self.wfile.flush()
                self.close_connection = True
                try:
                    self.connection.close()
                except OSError:
                    pass
                return
            if start > 0:
                type(self).resume_ranges.append(rng)
            self.wfile.write(part)
        elif path.endswith("/stall.exe"):
            body = type(self).big_bytes
            rng = self.headers.get("Range") or ""
            match = re.match(r"bytes=(\d+)-$", rng)
            start = int(match.group(1)) if match else 0
            part = body[start:]
            self.send_response(206 if start > 0 else 200)
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("Content-Length", str(len(part)))
            if start > 0:
                self.send_header("Content-Range", f"bytes {start}-{len(body) - 1}/{len(body)}")
            self.end_headers()
            try:
                if start == 0 and type(self).stall_once:
                    type(self).stall_once = False
                    cut = 150 * 1024
                    self.wfile.write(part[:cut])
                    self.wfile.flush()
                    time.sleep(1.5)
                    return
                if start > 0:
                    type(self).stall_ranges.append(rng)
                self.wfile.write(part)
            except OSError:
                return
        elif path.endswith("/slow.exe"):
            body = type(self).slow_bytes
            self._send(200, b"", "application/octet-stream", length=len(body))
            try:
                for offset in range(0, len(body), 64 * 1024):
                    self.wfile.write(body[offset: offset + 64 * 1024])
                    self.wfile.flush()
                    time.sleep(0.06)
            except OSError:
                return
        elif path.endswith("/flaky.exe"):
            if type(self).flaky_left > 0:
                type(self).flaky_left -= 1
                self.close_connection = True
                try:
                    self.connection.close()
                except OSError:
                    pass
                return
            self._send(200, self.exe_bytes, "application/octet-stream")
        else:
            self._send(404, b"", "application/octet-stream")

class InstallerPickTests(unittest.TestCase):
    def test_pick_installers_keeps_only_exe_and_msi(self):
        assets = [
            {"name": "Source code (zip)", "size": 1, "browser_download_url": "https://x/1"},
            {"name": "Source code (tar.gz)", "size": 1, "browser_download_url": "https://x/2"},
            {"name": "Setup-1.0.0.exe", "size": 100, "content_type": "application/octet-stream", "browser_download_url": "https://x/Setup.exe"},
            {"name": "latest.yml", "size": 1, "browser_download_url": "https://x/latest.yml"},
            {"name": "Setup-1.0.0.exe.blockmap", "size": 1, "browser_download_url": "https://x/b"},
            {"name": "LumeSetup-1.0.0.msi", "size": 200, "browser_download_url": "https://x/Lume.msi"},
            {"name": "portable.zip", "size": 1, "browser_download_url": "https://x/p.zip"},
            {"name": "APP-2.0.EXE", "size": 300, "browser_download_url": "https://x/APP.EXE"},
            {"name": "Setup (1).exe", "size": 1, "browser_download_url": "ftp://bad/Setup.exe"},
            {"name": 123, "browser_download_url": "https://x/123.exe"},
            "not-a-dict",
        ]
        picked = pick_installers(assets)
        self.assertEqual([p["name"] for p in picked], ["Setup-1.0.0.exe", "LumeSetup-1.0.0.msi", "APP-2.0.EXE"])
        self.assertEqual(picked[0]["size"], 100)
        self.assertEqual(picked[0]["url"], "https://x/Setup.exe")
        self.assertTrue(all(set(p.keys()) == {"name", "size", "content_type", "url"} for p in picked))

    def test_pick_installers_handles_empty_and_bad_input(self):
        self.assertEqual(pick_installers([]), [])
        self.assertEqual(pick_installers(None), [])
        self.assertEqual(pick_installers([{"name": "Source code (zip)"}]), [])

    def test_installer_filename_must_stay_exe_or_msi(self):
        self.assertEqual(build_installer_filename("LumeSetup-1.1.7.exe"), "LumeSetup-1.1.7.exe")
        self.assertEqual(build_installer_filename("..\\evil/Setup 1.0.MSI"), "_evil_Setup 1.0.MSI")
        for bad in ("demo.zip", "readme.txt", "", ".exe", "..."):
            with self.subTest(bad=bad):
                with self.assertRaises(ServiceError) as ctx:
                    build_installer_filename(bad)
                self.assertEqual(ctx.exception.code, "invalid_asset")

    def test_release_installers_only_from_assets(self):
        service = GitHubService(token="")
        calls: list[str] = []
        release = {
            "tag_name": "v1.1.7",
            "name": "Lume 1.1.7",
            "assets": [
                {"name": "LumeSetup-1.1.7.exe", "size": 63866376, "content_type": "application/octet-stream",
                 "browser_download_url": "https://github.com/HloongDev/Lumedesktop/releases/download/v1.1.7/LumeSetup-1.1.7.exe"},
                {"name": "LumeSetup-1.1.7.msi", "size": 50000000, "content_type": "application/octet-stream",
                 "browser_download_url": "https://github.com/HloongDev/Lumedesktop/releases/download/v1.1.7/LumeSetup-1.1.7.msi"},
            ],
        }

        def fake_get(path, not_found=None):
            calls.append(path)
            return release, {"X-RateLimit-Limit": "60", "X-RateLimit-Remaining": "55", "X-RateLimit-Reset": "1798271423"}

        service._get_json = fake_get
        result = service.fetch_release_installers("HloongDev/Lumedesktop", "v1.1.7")
        self.assertEqual(calls, ["/repos/HloongDev/Lumedesktop/releases/tags/v1.1.7"])
        self.assertEqual([i["name"] for i in result["installers"]], ["LumeSetup-1.1.7.exe", "LumeSetup-1.1.7.msi"])
        self.assertEqual(result["installers"][0]["size"], 63866376)
        self.assertEqual(result["rate"]["remaining"], 55)

    def test_release_without_installer_or_missing_is_no_installer(self):
        service = GitHubService(token="")
        release = {"tag_name": "v1.0.0", "assets": [{"name": "demo-1.0.0.zip", "browser_download_url": "https://x/a.zip"}]}
        service._get_json = lambda path, not_found=None: (release, {})
        with self.assertRaises(ServiceError) as ctx:
            service.fetch_release_installers("octocat/demo", "v1.0.0")
        self.assertEqual(ctx.exception.code, "no_installer")
        self.assertEqual(ctx.exception.title, "这个版本没有安装包")
        self.assertIn("demo-1.0.0.zip", ctx.exception.message)
        self.assertIn("源码", ctx.exception.hint)

        def missing(path, not_found=None):
            raise not_found

        service._get_json = missing
        with self.assertRaises(ServiceError) as ctx:
            service.fetch_release_installers("octocat/demo", "v9.9.9")
        self.assertEqual(ctx.exception.code, "no_installer")

class DownloadManagerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), _AssetHandler)
        cls.server.daemon_threads = True
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.base = f"http://127.0.0.1:{cls.port}"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=2)

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.downloads_dir = Path(self.tmp.name) / "downloads"
        self.manager = DownloadManager(self.downloads_dir)
        _AssetHandler.hits = []
        _AssetHandler.ranges = []
        _AssetHandler.resume_cut = True
        _AssetHandler.resume_ranges = []
        _AssetHandler.stall_once = True
        _AssetHandler.stall_ranges = []
        _AssetHandler.multi_ranges = []
        _AssetHandler.multi_delay = 0.0

    def tearDown(self):
        self.tmp.cleanup()

    def _asset(self, name: str, path: str, size: int | None = None) -> dict:
        return {"name": name, "size": size if size is not None else len(_AssetHandler.exe_bytes), "url": self.base + path}

    def _wait_job(self, job_id: str, timeout: float = 12.0) -> dict:
        return wait_until(
            lambda: (lambda j: j if j and j["status"] in ("done", "error") else None)(self.manager.get(job_id)),
            timeout=timeout,
        )

    def test_downloads_exe_and_avoids_overwrite(self):
        first = self.manager.create("octocat/demo", "v1.0.0", self._asset("Setup-1.0.0.exe", "/files/Setup-1.0.0.exe"))
        done = self._wait_job(first["id"])
        self.assertEqual(done["status"], "done", done.get("error"))
        self.assertEqual(done["bytes"], len(_AssetHandler.exe_bytes))
        self.assertEqual(done["asset"], "Setup-1.0.0.exe")
        saved = Path(done["saved_path"])
        self.assertTrue(saved.is_file())
        self.assertEqual(saved.name, "Setup-1.0.0.exe")
        self.assertEqual(saved.read_bytes(), _AssetHandler.exe_bytes)
        self.assertEqual([p.name for p in self.downloads_dir.iterdir()], ["Setup-1.0.0.exe"])

        second = self.manager.create("octocat/demo", "v1.0.0", self._asset("Setup-1.0.0.exe", "/files/Setup-1.0.0.exe"))
        done2 = self._wait_job(second["id"])
        self.assertEqual(done2["status"], "done")
        self.assertEqual(done2["filename"], "Setup-1.0.0 (2).exe")
        self.assertEqual(sorted(p.name for p in self.downloads_dir.iterdir()), ["Setup-1.0.0 (2).exe", "Setup-1.0.0.exe"])

    def test_msi_and_redirect_are_supported(self):
        asset = self._asset("LumeSetup-1.0.0.msi", "/go/LumeSetup-1.0.0", size=len(_AssetHandler.msi_bytes))
        job = self.manager.create("octocat/demo", "v1.0.0", asset)
        done = self._wait_job(job["id"])
        self.assertEqual(done["status"], "done", done.get("error"))
        saved = Path(done["saved_path"])
        self.assertEqual(saved.name, "LumeSetup-1.0.0.msi")
        self.assertEqual(saved.read_bytes(), _AssetHandler.msi_bytes)
        self.assertTrue(any(h.startswith("/go/") for h in _AssetHandler.hits))

    def test_download_sends_range_and_accepts_partial_content(self):
        first = self.manager.create("octocat/demo", "v1.0.0", self._asset("Setup-1.0.0.exe", "/files/Setup-1.0.0.exe"))
        done = self._wait_job(first["id"])
        self.assertEqual(done["status"], "done", done.get("error"))
        self.assertTrue(_AssetHandler.ranges and all(r == "bytes=0-" for r in _AssetHandler.ranges), _AssetHandler.ranges)

        job = self.manager.create("octocat/demo", "v1.0.0", self._asset("Ranged-1.0.0.exe", "/files/ranged.exe"))
        done2 = self._wait_job(job["id"])
        self.assertEqual(done2["status"], "done", done2.get("error"))
        self.assertEqual(done2["bytes"], len(_AssetHandler.exe_bytes))
        self.assertEqual(done2["total_bytes"], len(_AssetHandler.exe_bytes))
        self.assertEqual(Path(done2["saved_path"]).read_bytes(), _AssetHandler.exe_bytes)

    def test_connect_phase_retries_before_giving_up(self):
        _AssetHandler.flaky_left = 2
        job = self.manager.create("octocat/demo", "v1.0.0", self._asset("Flaky-1.0.0.exe", "/files/flaky.exe"))
        done = self._wait_job(job["id"], timeout=15.0)
        self.assertEqual(done["status"], "done", done.get("error"))
        self.assertEqual(Path(done["saved_path"]).read_bytes(), _AssetHandler.exe_bytes)
        self.assertEqual(sum(1 for h in _AssetHandler.hits if h.endswith("/flaky.exe")), 3)

        _AssetHandler.flaky_left = 10
        before = sorted(p.name for p in self.downloads_dir.iterdir())
        job2 = self.manager.create("octocat/demo", "v1.0.0", self._asset("Flaky2-1.0.0.exe", "/files/flaky.exe"))
        done2 = self._wait_job(job2["id"], timeout=15.0)
        self.assertEqual(done2["status"], "error")
        self.assertIn((done2["error"] or {}).get("code"), ("download_network", "download_timeout"))
        self.assertEqual(sorted(p.name for p in self.downloads_dir.iterdir()), before)
        _AssetHandler.flaky_left = 0

    def test_resume_after_midstream_disconnect(self):
        asset = self._asset("Resume-1.0.0.exe", "/files/resume.exe", size=len(_AssetHandler.big_bytes))
        job = self.manager.create("octocat/demo", "v1.0.0", asset)
        done = self._wait_job(job["id"], timeout=15.0)
        self.assertEqual(done["status"], "done", done.get("error"))
        self.assertEqual(done["bytes"], len(_AssetHandler.big_bytes))
        saved = Path(done["saved_path"])
        self.assertEqual(saved.name, "Resume-1.0.0.exe")
        self.assertEqual(saved.read_bytes(), _AssetHandler.big_bytes)
        self.assertTrue(_AssetHandler.resume_ranges, _AssetHandler.ranges)
        self.assertTrue(all(not r.endswith("bytes=0-") for r in _AssetHandler.resume_ranges))
        self.assertEqual([p.name for p in self.downloads_dir.iterdir()], ["Resume-1.0.0.exe"])
        self.assertTrue(any(h.startswith("/files/") for h in _AssetHandler.hits))

    def test_stalled_stream_is_detected_and_resumed(self):
        manager = DownloadManager(self.downloads_dir, stall_timeout=0.4)
        asset = self._asset("Stall-1.0.0.exe", "/files/stall.exe", size=len(_AssetHandler.big_bytes))
        started = time.time()
        job = manager.create("octocat/demo", "v1.0.0", asset)
        done = wait_until(
            lambda: (lambda j: j if j and j["status"] in ("done", "error") else None)(manager.get(job["id"])),
            timeout=6.0,
        )
        elapsed = time.time() - started
        self.assertEqual(done["status"], "done", done.get("error"))
        self.assertEqual(done["bytes"], len(_AssetHandler.big_bytes))
        self.assertEqual(Path(done["saved_path"]).read_bytes(), _AssetHandler.big_bytes)
        self.assertEqual(_AssetHandler.stall_ranges, [f"bytes={150 * 1024}-"])
        self.assertLess(elapsed, 4.0, "卡住检测应远快于旧的 45 秒超时")

    def test_slow_but_progressing_stream_completes(self):
        manager = DownloadManager(self.downloads_dir, stall_timeout=0.5)
        asset = self._asset("Slow-1.0.0.exe", "/files/slow.exe", size=len(_AssetHandler.slow_bytes))
        job = manager.create("octocat/demo", "v1.0.0", asset)
        done = wait_until(
            lambda: (lambda j: j if j and j["status"] in ("done", "error") else None)(manager.get(job["id"])),
            timeout=8.0,
        )
        self.assertEqual(done["status"], "done", done.get("error"))
        self.assertEqual(Path(done["saved_path"]).read_bytes(), _AssetHandler.slow_bytes)
        self.assertEqual(sum(1 for h in _AssetHandler.hits if h.endswith("/slow.exe")), 1)

    def test_cancel_stops_download_and_cleans_up(self):
        manager = DownloadManager(self.downloads_dir, stall_timeout=2.0)
        self.manager = manager
        asset = self._asset("Slow-1.0.0.exe", "/files/slow.exe", size=len(_AssetHandler.slow_bytes))
        job = manager.create("octocat/demo", "v1.0.0", asset)
        wait_until(lambda: (manager.get(job["id"]) or {}).get("bytes", 0) > 0, timeout=4.0)
        started = time.time()
        self.assertTrue(manager.cancel(job["id"], wait=True))
        self.assertLess(time.time() - started, 2.0, "取消应在一秒左右生效")
        result = manager.get(job["id"])
        self.assertEqual(result["status"], "cancelled")
        self.assertIsNone(result.get("saved_path"))
        self.assertEqual(list(self.downloads_dir.glob("*")), [])
        self.assertFalse(manager.cancel(job["id"]))
        job2 = manager.create("octocat/demo", "v1.0.0", self._asset("Slow-1.0.0.exe", "/files/Setup-1.0.0.exe"))
        done = self._wait_job(job2["id"])
        self.assertEqual(done["status"], "done", done.get("error"))
        self.assertEqual(done["filename"], "Slow-1.0.0.exe")

    def test_source_zip_download(self):
        asset = {
            "name": "Demo-v1.0.0.zip",
            "size": 0,
            "content_type": "application/zip",
            "url": self.base + "/files/Source-1.0.0.zip",
            "kind": "source",
        }
        job = self.manager.create("octocat/demo", "v1.0.0", asset)
        done = self._wait_job(job["id"])
        self.assertEqual(done["status"], "done", done.get("error"))
        self.assertEqual(done["kind"], "source")
        self.assertEqual(done["filename"], "Demo-v1.0.0.zip")
        saved = Path(done["saved_path"])
        self.assertEqual(saved.name, "Demo-v1.0.0.zip")
        self.assertEqual(saved.read_bytes(), _AssetHandler.zip_bytes)
        self.assertEqual([p.name for p in self.downloads_dir.iterdir()], ["Demo-v1.0.0.zip"])

    def test_large_file_uses_parallel_segments(self):
        size = len(_AssetHandler.multi_bytes)
        self.assertGreaterEqual(size, 4 * 1024 * 1024)
        job = self.manager.create("octocat/demo", "v1.0.0", self._asset("Big-1.0.0.exe", "/files/multi.exe", size=size))
        done = self._wait_job(job["id"], timeout=30.0)
        self.assertEqual(done["status"], "done", done.get("error"))
        self.assertEqual(done["bytes"], size)
        self.assertEqual(done["total_bytes"], size)
        self.assertEqual(Path(done["saved_path"]).read_bytes(), _AssetHandler.multi_bytes)
        self.assertGreaterEqual(len(_AssetHandler.multi_ranges), 4, _AssetHandler.multi_ranges[:8])
        self.assertTrue(all(not r.endswith("-") for r in _AssetHandler.multi_ranges))

    def test_cancel_parallel_download_cleans_up(self):
        _AssetHandler.multi_delay = 0.03
        manager = DownloadManager(self.downloads_dir, stall_timeout=2.0)
        self.manager = manager
        asset = self._asset("Big-1.0.0.exe", "/files/multi.exe", size=len(_AssetHandler.multi_bytes))
        job = manager.create("octocat/demo", "v1.0.0", asset)
        wait_until(lambda: (manager.get(job["id"]) or {}).get("bytes", 0) > 0, timeout=6.0)
        started = time.time()
        self.assertTrue(manager.cancel(job["id"], wait=True))
        self.assertLess(time.time() - started, 2.0, "取消应在一秒左右生效")
        result = manager.get(job["id"])
        self.assertEqual(result["status"], "cancelled")
        self.assertIsNone(result.get("saved_path"))
        self.assertEqual(list(self.downloads_dir.glob("*")), [])
        _AssetHandler.multi_delay = 0.0

    def test_asset_errors_are_friendly_and_leave_no_partial_files(self):
        cases = [
            ("missing.exe", "/files/missing.exe", None, "download_not_found"),
            ("boom.exe", "/files/boom.exe", None, "download_upstream"),
            ("page.exe", "/files/page.exe", None, "download_unexpected"),
            ("html.exe", "/files/html_as_bin.exe", None, "download_unexpected"),
            ("truncated.exe", "/files/truncated.exe", 400, "download_incomplete"),
            ("empty.exe", "/files/empty.exe", None, "empty_download"),
        ]
        for name, path, size, code in cases:
            with self.subTest(name=name):
                job = self.manager.create("octocat/demo", "v1.0.0", self._asset(name, path, size=size))
                result = self._wait_job(job["id"])
                self.assertEqual(result["status"], "error")
                self.assertEqual(result["error"]["code"], code)
                self.assertEqual(list(self.downloads_dir.glob("*")), [])
                self.assertFalse(result.get("saved_path"))

    def test_invalid_inputs_are_rejected(self):
        with self.assertRaises(ServiceError) as ctx:
            self.manager.create("octocat/demo", "")
        self.assertEqual(ctx.exception.code, "invalid_tag")

        with self.assertRaises(ServiceError) as ctx:
            self.manager.create("octocat/demo", "v1.0.0", None)
        self.assertEqual(ctx.exception.code, "installer_required")

        with self.assertRaises(ServiceError) as ctx:
            self.manager.create("octocat/demo", "v1.0.0", self._asset("source.zip", "/files/Setup-1.0.0.exe"))
        self.assertEqual(ctx.exception.code, "invalid_asset")

        with self.assertRaises(ServiceError) as ctx:
            self.manager.create("octocat/demo", "v1.0.0", {"name": "a.exe", "url": "file:///c:/a.exe"})
        self.assertEqual(ctx.exception.code, "invalid_asset")

    def test_system_downloads_dir_is_absolute(self):
        path = system_downloads_dir()
        self.assertTrue(path.is_absolute(), path)
        self.assertTrue(str(path))

if __name__ == "__main__":
    unittest.main(verbosity=2)
