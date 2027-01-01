# SPDX-License-Identifier: MIT
"""Rendered Studio shell behavior in a real browser."""
from __future__ import annotations

import base64
import http.client
import json
import os
import re
import secrets
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.parse
import urllib.error
import urllib.request
from pathlib import Path
from typing import Callable, Optional


REPO = Path(__file__).resolve().parent.parent
CLI = REPO / "bin" / "harness"
GIT_EMAIL = "studio-qualification" + "@" + "example.invalid"
sys.path.insert(0, str(REPO / "lib"))

import draft_support  # noqa: E402
from harness_core.studio import auth, first_run, state_root  # noqa: E402


def _contrast_ratio(foreground: str, background: str) -> float:
    def luminance(color: str) -> float:
        channels = [int(value) / 255 for value in re.findall(r"\d+", color)[:3]]
        if len(channels) != 3:
            raise ValueError("expected an opaque rgb color, got " + color)
        linear = [value / 12.92 if value <= 0.04045
                  else ((value + 0.055) / 1.055) ** 2.4 for value in channels]
        return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]

    lighter, darker = sorted((luminance(foreground), luminance(background)), reverse=True)
    return (lighter + 0.05) / (darker + 0.05)


# The current nav link's colours as painted over the canvas. Reduced motion gives every element a
# 0.01ms transition, which shows its starting colours until a frame passes; `moving` counts those.
LINK_COLOURS = (
    "(() => {const link = document.querySelector('.nav-link[aria-current=page]');"
    "const canvas = getComputedStyle(document.body).backgroundColor;"
    "const {color, backgroundColor} = getComputedStyle(link);"
    "return {canvas, foreground: color,"
    "background: backgroundColor === 'rgba(0, 0, 0, 0)' ? canvas : backgroundColor,"
    "moving: link.getAnimations().length + document.body.getAnimations().length};})()"
)


def _colours_settled(colours: dict, canvas: str) -> bool:
    return (colours["moving"] == 0 and colours["canvas"] == canvas
            and _contrast_ratio(colours["foreground"], colours["background"]) >= 4.5)


def _chrome() -> Optional[str]:
    # Release qualification names the Chrome whose version it records; honour it exactly.
    chosen = os.environ.get("HARNESS_STUDIO_CHROME")
    if chosen:
        return chosen if Path(chosen).is_file() else None
    for candidate in (
        shutil.which("google-chrome"),
        shutil.which("chromium"),
        shutil.which("chromium-browser"),
        "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    ):
        if candidate and Path(candidate).is_file():
            return candidate
    return None


def devtools_port(browser: subprocess.Popen, active: Path, log: Path,
                  seconds: float = 60.0) -> int:
    """The port Chrome wrote to `active`. A Chrome that is alive is waited for, since a loaded
    machine starts it slowly, and `seconds` only guards against one that hangs; a Chrome that has
    exited fails at once. Either failure says which it was and ends with Chrome's stderr."""
    started = time.monotonic()
    while True:
        # Before the read, so a port written just ahead of an exit is still seen.
        status = browser.poll()
        try:
            port = int(active.read_text().splitlines()[0])
            if port > 0:
                return port
        except (OSError, ValueError, IndexError):
            pass
        if status is not None or time.monotonic() - started >= seconds:
            break
        time.sleep(0.05)
    state = "still running" if status is None else "exited with status %d" % status
    tail = log.read_text(encoding="utf-8", errors="replace")[-2000:]
    raise AssertionError("Chrome did not open its DevTools endpoint: %s after %.1f s; stderr: %s"
                         % (state, time.monotonic() - started, tail.strip() or "(empty)"))


class DevTools:
    def __init__(self, url: str):
        parsed = urllib.parse.urlsplit(url)
        self.socket = socket.create_connection((parsed.hostname, parsed.port), timeout=5)
        key = base64.b64encode(secrets.token_bytes(16)).decode("ascii")
        request = (
            "GET %s HTTP/1.1\r\nHost: %s:%d\r\nUpgrade: websocket\r\n"
            "Connection: Upgrade\r\nSec-WebSocket-Key: %s\r\nSec-WebSocket-Version: 13\r\n\r\n"
            % (parsed.path, parsed.hostname, parsed.port, key)
        )
        self.socket.sendall(request.encode("ascii"))
        response = self._until(b"\r\n\r\n")
        if not response.startswith(b"HTTP/1.1 101"):
            raise RuntimeError("Chrome refused the DevTools websocket")
        self.next_id = 1

    def close(self):
        self.socket.close()

    def _until(self, marker: bytes) -> bytes:
        data = b""
        while marker not in data:
            part = self.socket.recv(4096)
            if not part:
                raise RuntimeError("Chrome closed the DevTools websocket")
            data += part
        return data

    def _receive(self) -> dict:
        first = self._exact(2)
        opcode = first[0] & 0x0F
        length = first[1] & 0x7F
        if length == 126:
            length = struct.unpack("!H", self._exact(2))[0]
        elif length == 127:
            length = struct.unpack("!Q", self._exact(8))[0]
        payload = self._exact(length)
        if opcode == 9:
            self._send(payload, opcode=10)
            return self._receive()
        if opcode != 1:
            return self._receive()
        return json.loads(payload)

    def _exact(self, length: int) -> bytes:
        data = b""
        while len(data) < length:
            part = self.socket.recv(length - len(data))
            if not part:
                raise RuntimeError("Chrome closed the DevTools websocket")
            data += part
        return data

    def _send(self, payload: bytes, opcode: int = 1) -> None:
        mask = secrets.token_bytes(4)
        length = len(payload)
        header = bytes((0x80 | opcode, 0x80 | length)) if length < 126 else (
            bytes((0x80 | opcode, 0x80 | 126)) + struct.pack("!H", length)
        )
        masked = bytes(value ^ mask[index % 4] for index, value in enumerate(payload))
        self.socket.sendall(header + mask + masked)

    def call(self, method: str, params=None) -> dict:
        request_id = self.next_id
        self.next_id += 1
        payload = json.dumps({"id": request_id, "method": method, "params": params or {}})
        self._send(payload.encode("utf-8"))
        while True:
            response = self._receive()
            if response.get("id") == request_id:
                if "error" in response:
                    raise RuntimeError(response["error"])
                return response["result"]

    def evaluate(self, expression: str):
        result = self.call("Runtime.evaluate", {"expression": expression, "returnByValue": True})
        if "exceptionDetails" in result:
            raise RuntimeError(result["exceptionDetails"])
        return result["result"].get("value")


class DraftLoading:
    """Shared by every browser class that loads a draft on Changes, including the classes that
    borrow Configure's helpers, so a borrowed `_load_draft` always finds `_click_load_draft`."""

    def _click_load_draft(self, draft: str) -> None:
        # Load draft stays disabled until the schema is read and a name is typed.
        self.devtools.evaluate("__setLabelValue('Draft name', %s)" % json.dumps(draft))
        self._wait(
            "[...document.querySelectorAll('button')].some(b => b.textContent === 'Load draft' && !b.disabled)",
            "draft load did not enable",
        )
        self.devtools.evaluate(
            "[...document.querySelectorAll('button')].find(b => b.textContent === 'Load draft').click()"
        )


class DevToolsPortTests(unittest.TestCase):
    """A stand-in process, so the start-up failure is checked without a Chrome."""

    def _failure(self, code: str, wait: bool, seconds: float) -> str:
        with tempfile.TemporaryDirectory() as directory:
            log = Path(directory) / "stderr.log"
            with log.open("wb") as stderr:
                process = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.DEVNULL,
                                           stderr=stderr)
            try:
                if wait:
                    process.wait()
                with self.assertRaises(AssertionError) as caught:
                    devtools_port(process, Path(directory) / "DevToolsActivePort", log, seconds)
            finally:
                process.kill()
                process.wait()
        return str(caught.exception)

    def test_an_exited_browser_is_reported_with_its_status_and_stderr(self):
        message = self._failure("import sys; sys.stderr.write('no framework'); sys.exit(21)",
                                wait=True, seconds=60.0)
        self.assertIn("exited with status 21", message)
        self.assertIn("no framework", message)

    def test_a_silent_browser_is_reported_as_still_running(self):
        message = self._failure("import time; time.sleep(600)", wait=False, seconds=0.2)
        self.assertIn("still running", message)


class StudioBrowserTests(unittest.TestCase):
    def setUp(self):
        chrome = _chrome()
        if chrome is None:
            self.skipTest("Chrome or Chromium is required for rendered Studio checks")
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.home = Path(os.path.realpath(self.temporary.name)) / "home"
        self.home.mkdir()
        self.env = dict(os.environ, HOME=str(self.home), HARNESS_HOME=str(self.home),
                        PYTHONDONTWRITEBYTECODE="1",
                        GIT_AUTHOR_NAME="Studio Qualification",
                        GIT_AUTHOR_EMAIL=GIT_EMAIL,
                        GIT_COMMITTER_NAME="Studio Qualification",
                        GIT_COMMITTER_EMAIL=GIT_EMAIL)
        self.addCleanup(self._stop_studio)
        launched = subprocess.run(
            # `studio_cli`: a class that serves a checkout of its own names its CLI there.
            [sys.executable, str(getattr(self, "studio_cli", CLI)), "studio", "--detach", "--no-open", "--json"],
            env=self.env, capture_output=True, text=True, timeout=45)
        self.assertEqual(launched.returncode, 0, launched.stderr)
        self.started = json.loads(launched.stdout)
        record = json.loads((state_root(self.home) / "instance.json").read_text())
        self.cookie = self._bootstrap(record)
        self.profile = Path(self.temporary.name) / "chrome"
        # The suite runs on a disposable HOME (`isolation.SUITE_HOME`) with no login keychain;
        # macOS Chrome then stalls on keychain access past the DevTools socket timeout.
        chrome_log = Path(self.temporary.name) / "chrome-stderr.log"
        with chrome_log.open("wb") as stderr:
            self.browser = subprocess.Popen(
                [chrome, "--headless=new", "--disable-gpu", "--no-sandbox", "--use-mock-keychain",
                 "--disable-background-timer-throttling", "--disable-renderer-backgrounding",
                 "--disable-backgrounding-occluded-windows",
                 "--remote-debugging-port=0", "--user-data-dir=" + str(self.profile),
                 "about:blank"],
                stdout=subprocess.DEVNULL, stderr=stderr)
        self.addCleanup(self._stop_browser)
        port = devtools_port(self.browser, self.profile / "DevToolsActivePort", chrome_log)
        request = urllib.request.Request(
            "http://127.0.0.1:%d/json/new?about:blank" % port, method="PUT")
        target = None
        for _ in range(20):
            try:
                with urllib.request.urlopen(request, timeout=0.5) as response:
                    target = json.load(response)
                break
            except (OSError, urllib.error.URLError, ValueError):
                time.sleep(0.1)
        self.assertIsNotNone(target, "Chrome did not accept a DevTools target")
        assert target is not None
        self.devtools = DevTools(target["webSocketDebuggerUrl"])
        self.addCleanup(self._close_devtools)

    def _close_devtools(self):
        if hasattr(self, "devtools"):
            try:
                self.devtools.close()
            except OSError:
                pass

    def _stop_browser(self):
        if hasattr(self, "browser"):
            if self.browser.poll() is None:
                self.browser.terminate()
                try:
                    self.browser.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    self.browser.kill()
                    self.browser.wait()

    def _stop_studio(self):
        if hasattr(self, "env"):
            subprocess.run([sys.executable, str(CLI), "studio", "stop", "--json"],
                           env=self.env, capture_output=True, text=True,
                           timeout=draft_support.STUDIO_STOP_HANG_GUARD_SECONDS)

    def _bootstrap(self, record: dict) -> str:
        connection = http.client.HTTPConnection("127.0.0.1", self.started["port"], timeout=2)
        connection.request("POST", "/__studio/control/bootstrap", headers={
            "Host": record["host"],
            "Authorization": "Bearer " + record["control_credential"],
        })
        issued = json.loads(connection.getresponse().read())
        form = urllib.parse.urlencode({"token": issued["token"]}).encode("ascii")
        connection.request("POST", "/__studio/bootstrap", body=form, headers={
            "Host": record["host"],
            "Origin": "null",
            "Content-Type": "application/x-www-form-urlencoded",
            "Content-Length": str(len(form)),
        })
        response = connection.getresponse()
        response.read()
        self.assertEqual(response.status, 200)
        cookie = response.headers["Set-Cookie"].split(";", 1)[0]
        connection.close()
        return cookie

    def _wait_for_shell(self):
        for _ in range(100):
            if self.devtools.evaluate("document.querySelector('.studio-frame') !== null"):
                return
            time.sleep(0.05)
        state = self.devtools.evaluate(
            "JSON.stringify({href:location.href,body:document.body?.innerHTML,title:document.title})"
        )
        self.fail("Studio shell did not render: " + str(state))

    def _read_until(self, expression: str, ready: Callable[[dict], bool]) -> dict:
        """The first reading of `expression` that is `ready`, or the last one taken, so that a
        state that never arrives fails the caller's own assertions."""
        reading: dict = {}
        for _ in range(100):
            reading = json.loads(self.devtools.evaluate("JSON.stringify(%s)" % expression))
            if ready(reading):
                break
            time.sleep(0.05)
        return reading

    def _wait_for_first_run_answer(self):
        """Home asks where the first run stands, and the answer can move the page to the guide."""
        answered = ("performance.getEntriesByType('resource').some("
                    "entry => entry.name.endsWith('/api/first-run') && entry.responseEnd > 0)")
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            if self.devtools.evaluate(answered):
                return
            time.sleep(0.05)
        self.fail("Home's first-run read was not answered")

    def test_shell_routes_focuses_and_styles_under_the_production_csp(self):
        # A fresh install is sent from Home to the guide once the server answers, so this home has
        # a configuration. A draft in the repository would hide a missing one: no install that has
        # drafts is fresh. The guide's own opening is tested in test_e2e_studio_shell.
        config_path = self.home / ".config" / "agent-harness" / "config.json"
        config_path.parent.mkdir(parents=True)
        config_path.write_bytes((REPO / "config.example.json").read_bytes())
        self.assertTrue(first_run.configured(self.home), "the test home is a fresh install")
        name, value = self.cookie.split("=", 1)
        self.devtools.call("Network.enable")
        self.devtools.call("Page.enable")
        self.devtools.call("Network.setCookie", {
            "name": name, "value": value, "url": self.started["url"],
            "httpOnly": True, "sameSite": "Strict",
        })
        self.devtools.call("Page.addScriptToEvaluateOnNewDocument", {"source": (
            "globalThis.__studioCspViolations=[];"
            "document.addEventListener('securitypolicyviolation',event=>"
            "globalThis.__studioCspViolations.push(event.violatedDirective));"
        )})
        self.devtools.call("Emulation.setEmulatedMedia", {"features": [
            {"name": "prefers-color-scheme", "value": "dark"},
        ]})
        self.devtools.call("Emulation.setDeviceMetricsOverride", {
            "width": 390, "height": 844, "deviceScaleFactor": 1, "mobile": True,
        })
        self.devtools.call("Page.navigate", {"url": self.started["url"] + "#/not-a-route"})
        self._wait_for_shell()
        self._wait_for_first_run_answer()
        # The hash changes before the redirected page renders. A skip link followed in between is
        # carried on to the new page's heading, so the page has to be there first.
        home = {"hash": "#/home", "title": "Home · Model Citizen Studio", "heading": "Home",
                "active": "Home", "stack": True}
        self.assertEqual(self._read_until("({"
            "hash:location.hash,title:document.title,"
            "heading:document.querySelector('h1')?.textContent,"
            "active:document.querySelector('.nav-link[aria-current=page]')?.textContent,"
            "stack:document.querySelector('#main-content > .mantine-Stack-root') !== null"
            "})", lambda page: page == home), home)

        self.devtools.evaluate("document.querySelector('.skip-link').click()")
        rendered = self._read_until("({"
            "hash:location.hash,title:document.title,"
            "heading:document.querySelector('h1')?.textContent,"
            "active:document.querySelector('.nav-link[aria-current=page]')?.textContent,"
            "navLabel:document.querySelector('nav')?.getAttribute('aria-label'),"
            "focused:document.activeElement?.id,"
            "scheme:document.documentElement.dataset.mantineColorScheme,"
            "colours:" + LINK_COLOURS + ","
            "direction:getComputedStyle(document.querySelector('.studio-shell')).flexDirection,"
            "navbarWidth:document.querySelector('.studio-navbar').getBoundingClientRect().width,"
            "stylePadding:getComputedStyle(document.querySelector('#main-content > .mantine-Stack-root')).rowGap,"
            "styleAttribute:document.querySelector('#main-content > .mantine-Stack-root').getAttribute('style'),"
            "nonce:document.querySelector('style[data-mantine-styles]')?.nonce,"
            "declaredNonce:document.querySelector('meta[name=studio-style-nonce]')?.content,"
            "violations:globalThis.__studioCspViolations ?? ['listener-missing']"
            "})", lambda page: page["focused"] == "main-content"
            and _colours_settled(page["colours"], "rgb(22, 24, 27)"))
        self.assertEqual(rendered["hash"], "#/home")
        self.assertEqual(rendered["title"], "Home · Model Citizen Studio")
        self.assertEqual(rendered["heading"], "Home")
        self.assertEqual(rendered["active"], "Home")
        self.assertEqual(rendered["navLabel"], "Studio")
        self.assertEqual(rendered["focused"], "main-content")
        self.assertEqual(rendered["scheme"], "dark")
        dark = rendered["colours"]
        self.assertEqual(dark["moving"], 0)
        self.assertEqual(dark["canvas"], "rgb(22, 24, 27)")
        self.assertGreaterEqual(_contrast_ratio(dark["foreground"], dark["background"]), 4.5)
        # One column on a phone: the navbar stacks above the header at the full viewport width.
        self.assertEqual(rendered["direction"], "column")
        self.assertEqual(rendered["navbarWidth"], 390)
        # Home's page stack takes its gap from a Mantine style attribute the CSP must allow.
        self.assertEqual(rendered["stylePadding"], "16px")
        self.assertIn("--stack-gap:", rendered["styleAttribute"])
        self.assertEqual(rendered["nonce"], rendered["declaredNonce"])
        self.assertEqual(rendered["violations"], [])

        self.devtools.call("Emulation.setEmulatedMedia", {"features": [
            {"name": "prefers-color-scheme", "value": "light"},
        ]})
        light = self._read_until(
            "({scheme:document.documentElement.dataset.mantineColorScheme,..." + LINK_COLOURS + "})",
            lambda page: page["scheme"] == "light"
            and _colours_settled(page, "rgb(248, 249, 250)"))
        self.assertEqual(light["scheme"], "light")
        self.assertEqual(light["moving"], 0)
        self.assertEqual(light["canvas"], "rgb(248, 249, 250)")
        self.assertGreaterEqual(_contrast_ratio(light["foreground"], light["background"]), 4.5)

        # An old route lands on its regrouped page.
        self.devtools.evaluate("location.hash = '#/reports'")
        for _ in range(100):
            active = self.devtools.evaluate(
                "document.querySelector('.nav-link[aria-current=page]')?.textContent"
            )
            if active == "Evals":
                break
            time.sleep(0.05)
        self.assertEqual(active, "Evals")
        self.assertEqual(self.devtools.evaluate("location.hash"), "#/evals")

        # The old Library route lands on the module browser, its query kept.
        self.devtools.evaluate("location.hash = '#/library?path=rules/a.md'")
        moved = None
        for _ in range(100):
            moved = json.loads(self.devtools.evaluate("JSON.stringify({"
                "active:document.querySelector('.nav-link[aria-current=page]')?.textContent,"
                "hash:location.hash,"
                "heading:document.querySelector('h1')?.textContent"
                "})"))
            if moved.get("active") == "Sources" and (moved.get("heading") or "").startswith("Every module"):
                break
            time.sleep(0.05)
        self.assertEqual(moved["active"], "Sources")
        self.assertEqual(moved["hash"], "#/harness/sources/modules?path=rules/a.md")
        self.assertEqual(moved["heading"], "Every module, from source to runtime.")

        # Sources itself links one level down to the module browser.
        self.devtools.evaluate("location.hash = '#/harness/sources'")
        sources = None
        for _ in range(100):
            sources = json.loads(self.devtools.evaluate("JSON.stringify({"
                "active:document.querySelector('.nav-link[aria-current=page]')?.textContent,"
                "hash:location.hash,"
                "heading:document.querySelector('h1')?.textContent"
                "})"))
            if sources.get("active") == "Sources" and sources.get("heading") == "Sources":
                break
            time.sleep(0.05)
        self.assertEqual(sources["active"], "Sources")
        self.assertEqual(sources["hash"], "#/harness/sources")
        self.assertEqual(sources["heading"], "Sources")

        self.devtools.evaluate("location.hash = '#/harness/sources/modules'")
        library = None
        for _ in range(100):
            value = self.devtools.evaluate("JSON.stringify({"
                "active:document.querySelector('.nav-link[aria-current=page]')?.textContent,"
                "heading:document.querySelector('h1')?.textContent,"
                "modules:document.querySelectorAll('.library-module').length,"
                "filters:new Set(Array.from(document.querySelectorAll('[aria-label^=\"Filter by\"]')).map(node=>node.getAttribute('aria-label'))).size"
                "})")
            library = json.loads(value)
            if library.get("active") == "Sources" and library.get("modules", 0) > 0:
                break
            time.sleep(0.05)
        self.assertEqual(library["heading"], "Every module, from source to runtime.")
        self.assertGreater(library["modules"], 0)
        self.assertEqual(library["filters"], 4)


if __name__ == "__main__":
    unittest.main()
