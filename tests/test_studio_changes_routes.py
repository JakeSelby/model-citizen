# SPDX-License-Identifier: MIT
"""The Changes inbox routes: the draft list, draft create and the apply journal's history."""
import importlib.machinery
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import draft_support  # noqa: E402
import test_studio_security as studio_security  # noqa: E402
from harness_core.studio import apply as draft_apply  # noqa: E402
from harness_core.studio import changes, drafts, headless, mutations, runs, server  # noqa: E402
from studio_target_support import FixtureTargetService  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
_loader = importlib.machinery.SourceFileLoader("harness_changes_test", str(ROOT / "bin" / "harness"))
_spec = importlib.util.spec_from_loader("harness_changes_test", _loader)
harness = importlib.util.module_from_spec(_spec)
_loader.exec_module(harness)

DRAFTS = "/api/changes/drafts"
CREATE = "/api/changes/drafts/create"
DISCARD = "/api/changes/drafts/discard"
HISTORY = "/api/changes/history"
APPLY_A, APPLY_B, ROLLBACK_A = "a" * 32, "b" * 32, "c" * 32


def journal_rows():
    """An apply of `one`, an apply of `two`, then a completed rollback of the first, in order."""
    return [
        {"apply_id": APPLY_A, "phase": "intent", "draft": "one", "draft_id": "id-one",
         "revision": "r1", "ts": "2026-10-01T10:00:00+00:00", "actor": "studio"},
        {"apply_id": APPLY_A, "phase": "completed"},
        {"apply_id": APPLY_B, "phase": "intent", "draft": "two", "draft_id": "id-two",
         "revision": "r2", "ts": "2026-10-02T10:00:00+00:00", "actor": "citizen"},
        {"apply_id": APPLY_B, "phase": "completed"},
        {"apply_id": ROLLBACK_A, "phase": "intent", "kind": "rollback", "reverses": APPLY_A,
         "draft": "one", "draft_id": "id-one", "revision": "r1",
         "ts": "2026-10-03T10:00:00+00:00", "actor": "studio"},
        {"apply_id": ROLLBACK_A, "phase": "completed"},
    ]


def write_journal(home, rows):
    path = draft_apply.journal_path(home)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")


class ChangesRouteTests(studio_security.StudioSecurityFixture):
    def setUp(self):
        super().setUp()
        _issued, status, headers, _body = self.bootstrap(origin="null")
        self.assertEqual(status, 200)
        self.cookie_value = self.cookie(headers)
        _status, _headers, body = self.request("GET", "/api/session", {"Cookie": self.cookie_value})
        self.csrf = json.loads(body)["csrf_token"]

    def get(self, path, cookie=True):
        status, headers, body = self.request("GET", path, {"Cookie": self.cookie_value} if cookie else {})
        return status, headers, json.loads(body)

    def post(self, path, payload, csrf=True):
        body = json.dumps(payload).encode("utf-8")
        headers = {"Cookie": self.cookie_value, "Content-Type": "application/json",
                   "Content-Length": str(len(body)), "Origin": self.record["url"].rstrip("/")}
        if csrf:
            headers["X-Studio-CSRF"] = self.csrf
        status, _headers, answer = self.request("POST", path, headers, body)
        return status, json.loads(answer)

    def test_history_is_empty_in_a_fresh_home(self):
        status, headers, document = self.get(HISTORY)
        self.assertEqual(status, 200, document)
        self.assertEqual(headers.get_content_type(), "application/json")
        self.assertEqual(document, {"schema_version": 1, "entries": []})

    def test_history_lists_applies_and_rollbacks_newest_first(self):
        write_journal(self.home, journal_rows())
        status, _headers, document = self.get(HISTORY)
        self.assertEqual(status, 200, document)
        self.assertEqual([(e["apply_id"], e["kind"], e["status"], e["draft"]) for e in document["entries"]],
                         [(ROLLBACK_A, "rollback", "completed", "one"),
                          (APPLY_B, "apply", "completed", "two"),
                          (APPLY_A, "apply", "completed", "one")])
        self.assertEqual(document["entries"][0]["reverses"], APPLY_A)
        self.assertEqual(set(document["entries"][0]),
                         {"apply_id", "kind", "status", "draft", "draft_id", "revision", "ts",
                          "actor", "reverses"})

    def test_anonymous_is_refused_on_every_changes_route(self):
        for path in (DRAFTS, HISTORY):
            status, _headers, document = self.get(path, cookie=False)
            self.assertEqual((status, document), (401, {"error": "unauthorized"}), path)
        for path in (CREATE, DISCARD):
            status, _headers, body = self.request("POST", path, {"Content-Type": "application/json"},
                                                  b"{}")
            self.assertEqual((status, json.loads(body)), (401, {"error": "unauthorized"}), path)

    def test_create_without_the_csrf_token_is_refused(self):
        status, document = self.post(CREATE, {"draft": "never-made", "source": "stances"}, csrf=False)
        self.assertEqual((status, document), (403, {"error": "request_refused"}))

    def test_create_refuses_a_bad_name_source_or_body(self):
        for payload in ({"draft": "Not A Name", "source": ""}, {"draft": "ok", "source": "Stances"},
                        {"draft": "ok"}, {"draft": "ok", "source": "", "extra": 1},
                        {"draft": 3, "source": ""}):
            status, document = self.post(CREATE, payload)
            self.assertEqual((status, document), (400, {"error": "invalid_request"}), payload)

    def test_discard_needs_the_csrf_token_and_a_draft_name(self):
        status, document = self.post(DISCARD, {"draft": "never-made"}, csrf=False)
        self.assertEqual((status, document), (403, {"error": "request_refused"}))
        for payload in ({"draft": "Not A Name"}, {"draft": "--help"}, {"draft": 3}, {},
                        {"draft": "ok", "extra": 1}):
            status, document = self.post(DISCARD, payload)
            self.assertEqual((status, document), (400, {"error": "invalid_request"}), payload)

    def test_discard_refuses_as_the_cli_does_then_removes_the_draft(self):
        name = draft_support.draft_name("discard-")
        self.addCleanup(draft_support.discard_draft, self, name, self.env, missing_ok=True)
        status, created = self.post(CREATE, {"draft": name, "source": ""})
        self.assertEqual(status, 200, created)
        stray = Path(created["path"]) / "unsaved-note.txt"
        stray.write_text("keep me\n", encoding="utf-8")
        status, refused = self.post(DISCARD, {"draft": name})
        self.assertEqual((status, refused["error"]), (409, "discard-failed"))
        self.assertIn("refusing to discard draft with modified, untracked, or ignored files",
                      refused["reason"])
        self.assertIn("unsaved-note.txt", refused["reason"])
        self.assertTrue(stray.exists(), "a refused discard deleted the file it refused over")

        stray.unlink()
        status, discarded = self.post(DISCARD, {"draft": name})
        self.assertEqual((status, discarded), (200, {
            "discarded": name, "draft_id": created["draft_id"], "branch": created["branch"],
            "kept": []}))
        self.assertFalse(Path(created["path"]).exists())
        status, again = self.post(DISCARD, {"draft": name})
        self.assertEqual((status, again["error"]), (409, "not-found"))
        self.assertIn(name, again["reason"])

    def test_an_unknown_draft_path_is_404(self):
        status, _headers, document = self.get(DRAFTS + "/nonesuch")
        self.assertEqual((status, document), (404, {"error": "not_found"}))
        status, _headers, document = self.get(DRAFTS + "?draft=nonesuch")
        self.assertEqual(status, 404)

    def test_a_created_draft_is_listed_open_with_its_source(self):
        name = draft_support.draft_name("changes-")
        self.addCleanup(draft_support.discard_draft, self, name, self.env, missing_ok=True)
        status, created = self.post(CREATE, {"draft": name, "source": "stances"})
        self.assertEqual(status, 200, created)
        server.DRAFT_DESCRIBED.validate(created)
        self.assertEqual((created["name"], created["source"]), (name, "stances"))

        status, again = self.post(CREATE, {"draft": name, "source": ""})
        self.assertEqual((status, again), (409, {"error": "draft-exists"}))

        status, _headers, document = self.get(DRAFTS)
        self.assertEqual(status, 200, document)
        server.CHANGES_DRAFTS.validate(document)
        listed = {item["name"]: item for item in document["drafts"]}
        self.assertIn(name, listed)
        item = listed[name]
        self.assertEqual((item["status"], item["source"], item["tests"], item["applied"],
                          item["rolled_back"]), ("open", "stances", 0, None, None))
        self.assertEqual(item["draft_id"], created["draft_id"])

    def test_routes_name_their_citizen_commands(self):
        routes = {(r.method, r.path): r for r in server.ROUTES.entries}
        self.assertEqual(routes[("GET", DRAFTS)].cli_command, ("citizen", "draft", "list", "--json"))
        self.assertEqual(routes[("GET", HISTORY)].cli_command, ("citizen", "draft", "history", "--json"))
        self.assertEqual(routes[("POST", CREATE)].request_media_type, "application/json")
        self.assertEqual(routes[("POST", DISCARD)].cli_command,
                         ("citizen", "draft", "discard", "{draft}", "--json"))
        for key in (("GET", DRAFTS), ("GET", HISTORY), ("POST", CREATE), ("POST", DISCARD)):
            self.assertIsNone(routes[key].parity_exemption)


class InboxRouteTests(unittest.TestCase):
    """The draft-list route over a private repository holding exactly the drafts this test made."""

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(os.path.realpath(temporary.name))
        self.repo = self.root / "repos" / "project"
        self.repo.mkdir(parents=True)
        for args in (("init", "-q", "-b", "main"), ("config", "user.name", "Test"),
                     ("config", "user.email", "test" + "@" + "example.invalid")):
            self.git(*args)
        (self.repo / "README.md").write_text("base\n", encoding="utf-8")
        self.git("add", ".")
        self.git("commit", "-qm", "initial")
        self.home = self.root / "home"
        self.config = self.home / ".config" / "agent-harness" / "config.json"
        self.config.parent.mkdir(parents=True)
        self.config.write_text('{"identity":{"name":"A Name"}}\n', encoding="utf-8")
        self.state = self.home / ".local" / "state" / "agent-harness" / "studio"
        self.state.mkdir(parents=True)
        environment = {key: value for key, value in os.environ.items() if key != "HARNESS_QUIET"}
        environment.update(HOME=str(self.home), HARNESS_HOME=str(self.home),
                           HARNESS_WORKTREE_ROOT=str(self.root / "worktrees"))
        patcher = mock.patch.dict(os.environ, environment, clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)

    def git(self, *args):
        return subprocess.run(["git", "-C", str(self.repo), *args], check=True,
                              capture_output=True, text=True)

    def create(self, name, source=""):
        def worktree(repo, worktree_name, branch, base):
            dest, run = harness.create_managed_worktree(repo, worktree_name, branch, base, fetch=False)
            if run.returncode:
                raise SystemExit(run.stderr)
            return dest

        def remove(repo, dest, branch, revision):
            raise AssertionError("no create in this test is expected to clean up")

        return drafts.create(self.repo, name, "installed", self.config, worktree, remove, source=source)

    def seed_run(self, status):
        """A run in the Studio state root, walked through the supervisor's legal transitions to
        `status` (queued, running or a terminal status)."""
        catalog = self.root / "suites.json"
        catalog.write_text(json.dumps({"schema_version": 1, "suites": [{
            "id": "fixture", "version": 1, "argv": [sys.executable, "-c", "pass"], "parameters": {},
            "cost_class": "free", "expected_duration_seconds": 1, "timeout_seconds": 10,
            "targets": ["installed"]}]}), encoding="utf-8")
        supervisor = runs.RunSupervisor(self.state, catalog, target_service=FixtureTargetService())
        self.addCleanup(supervisor.close)
        with mock.patch.object(supervisor, "_admit_locked"):
            run_id = supervisor.start("fixture", {}, "installed", "current")["run_id"]
        identity = runs.process_identity(os.getpid())
        steps = [] if status == "queued" else [
            {"status": "admitted", "admission_token": "a" * 32},
            {"status": "starting", "runner_pid": os.getpid(), "runner_identity": identity},
            {"status": "running", "command_pid": os.getpid(), "command_identity": identity,
             "started_at": runs.utc_now()}]
        if status not in ("queued", "running"):
            steps.append({"status": status, "completed_at": runs.utc_now(),
                          "returncode": 0 if status == "succeeded" else 1})
        with supervisor.lock():
            record = supervisor._read(run_id)
            for step in steps:
                record.update(step)
                supervisor._write(record)
        self.assertEqual(runs.read_only_list(self.state)[-1]["status"], status)
        return run_id

    def record(self, created, status="succeeded"):
        """A draft-test record for the draft's current revision, in `draft_tests.record`'s shape,
        naming a run that reached `status`, or a run the store never held when `status` is None."""
        directory = self.state / "draft-tests"
        directory.mkdir(mode=0o700, exist_ok=True)
        run_id = self.seed_run(status) if status is not None else "00000000-0000-4000-8000-000000000001"
        (directory / (run_id + ".json")).write_text(json.dumps({
            "schema_version": 1, "run_id": run_id, "draft": created["name"],
            "draft_id": created["draft_id"], "revision": created["revision"], "config_digest": "0" * 64,
            "base_revision": created["base_revision"], "power": {}, "created_at": "2026-10-12T00:00:00+00:00",
            "registration": None, "deviations": []}), encoding="utf-8")

    def test_the_route_lists_every_draft_with_its_status(self):
        applied = self.create("applied-one")
        tested = self.create("tested-one", source="rules")
        self.create("open-one", source="stances")
        self.record(tested)
        write_journal(self.home, [
            {"apply_id": APPLY_A, "phase": "intent", "draft": "applied-one", "draft_id": applied["draft_id"],
             "revision": applied["revision"], "ts": "2026-10-01T10:00:00+00:00", "actor": "studio"},
            {"apply_id": APPLY_A, "phase": "completed"}])
        status, document = headless.call_route(self.repo, self.state, "GET", DRAFTS)
        self.assertEqual(status, 200, document)
        server.CHANGES_DRAFTS.validate(document)
        self.assertEqual(sorted((item["name"], item["status"], item["source"]) for item in document["drafts"]),
                         [("applied-one", "applied", ""), ("open-one", "open", "stances"),
                          ("tested-one", "tested", "rules")])
        listed = {item["name"]: item for item in document["drafts"]}
        self.assertEqual(listed["applied-one"]["applied"]["apply_id"], APPLY_A)
        self.assertEqual(listed["tested-one"]["tests"], 1)

    def test_an_unsafe_records_directory_reads_as_untested(self):
        created = self.create("only-one")
        self.record(created)
        with mock.patch.object(changes.draft_tests, "read_records",
                               side_effect=changes.draft_tests.DraftTestError("unsafe", "draft_test_records_unsafe")):
            document = changes.inbox(self.repo, self.home, self.state)
        self.assertEqual([(item["name"], item["status"]) for item in document["drafts"]], [("only-one", "open")])

    def test_tested_only_when_the_run_for_its_current_revision_succeeded(self):
        for status, expected in (("queued", "open"), ("running", "open"), ("failed", "open"),
                                 ("cancelled", "open"), (None, "open"), ("succeeded", "tested")):
            with self.subTest(run=status):
                created = self.create("draft-%s" % (status or "missing"))
                self.record(created, status)
                listed = {item["name"]: item for item in changes.inbox(self.repo, self.home, self.state)["drafts"]}
                self.assertEqual((listed[created["name"]]["status"], listed[created["name"]]["tests"]),
                                 (expected, 1))

    def test_an_unreadable_run_reads_as_open_without_failing_the_inbox(self):
        created = self.create("unreadable-run")
        self.record(created)
        with mock.patch.object(changes.runs, "_load_json", side_effect=runs.RunError("run state is unreadable")):
            document = changes.inbox(self.repo, self.home, self.state)
        self.assertEqual([(item["name"], item["status"]) for item in document["drafts"]],
                         [("unreadable-run", "open")])

    def test_discard_asks_again_while_the_draft_is_busy_then_says_so(self):
        busy = ({}, "busy", "this draft is being changed")
        done = ({"discarded": "ok", "draft_id": "1", "branch": "draft/ok", "kept": []}, "", "")
        with mock.patch.object(server, "_run_draft_cli", side_effect=[busy, done]) as run:
            status, document = headless.call_route(self.repo, self.state, "POST", DISCARD,
                                                    {"draft": "ok"})
        self.assertEqual((status, document, run.call_count), (200, done[0], 2))
        with mock.patch.object(server, "_run_draft_cli", return_value=busy), \
                mock.patch.object(server, "DISCARD_BUSY_WAIT", 0):
            status, document = headless.call_route(self.repo, self.state, "POST", DISCARD,
                                                    {"draft": "ok"})
        self.assertEqual((status, document),
                         (429, {"error": "busy", "reason": "this draft is being changed"}))

    def test_an_empty_repository_lists_nothing(self):
        status, document = headless.call_route(self.repo, self.state, "GET", DRAFTS)
        self.assertEqual((status, document), (200, {"schema_version": 1, "drafts": []}))


class DraftStatusTests(unittest.TestCase):
    """`changes._status`: open, tested, applied and rolled back, from the journal and test records."""

    def entries(self, rows):
        import tempfile
        with tempfile.TemporaryDirectory() as home:
            write_journal(Path(home), rows)
            return changes._summaries(Path(home))

    def status(self, draft, rows=(), records=(), run_status=lambda run_id: "succeeded"):
        """Every run a record names succeeded unless the test passes its own `run_status`."""
        return changes._status(draft, self.entries(list(rows)), list(records), run_status)

    def test_open_without_tests_or_applies(self):
        self.assertEqual(self.status({"draft_id": "id-new", "revision": "r9"}, journal_rows())["status"], "open")

    def test_tested_only_for_its_current_revision(self):
        draft = {"draft_id": "id-new", "revision": "r9"}
        current = [{"draft_id": "id-new", "revision": "r9"}]
        stale = [{"draft_id": "id-new", "revision": "r8"}, {"draft_id": "other", "revision": "r9"}]
        self.assertEqual(self.status(draft, records=current)["status"], "tested")
        answer = self.status(draft, records=stale)
        self.assertEqual((answer["status"], answer["tests"]), ("open", 1))

    def test_tested_needs_a_succeeded_run_and_reads_only_current_revision_runs(self):
        draft = {"draft_id": "id-new", "revision": "r9"}
        records = [{"draft_id": "id-new", "revision": "r8", "run_id": "old"},
                   {"draft_id": "id-new", "revision": "r9", "run_id": "current"}]
        for state in sorted(runs.STATUSES - {"succeeded"}) + [None]:
            asked = []
            with self.subTest(run=state):
                answer = self.status(draft, records=records,
                                     run_status=lambda run_id, state=state: asked.append(run_id) or state)
                self.assertEqual((answer["status"], answer["tests"], asked), ("open", 2, ["current"]))
        answer = self.status(draft, records=records, run_status={"current": "succeeded"}.get)
        self.assertEqual(answer["status"], "tested")

    def test_applied_and_rolled_back(self):
        applied = self.status({"draft_id": "id-two", "revision": "r2"}, journal_rows())
        self.assertEqual((applied["status"], applied["applied"]["apply_id"]), ("applied", APPLY_B))
        rolled = self.status({"draft_id": "id-one", "revision": "r1"}, journal_rows())
        self.assertEqual((rolled["status"], rolled["rolled_back"]["apply_id"]), ("rolled back", ROLLBACK_A))

    def test_an_applied_draft_is_tested_only_when_a_run_of_its_revision_succeeded(self):
        draft = {"draft_id": "id-two", "revision": "r2"}
        record = {"draft_id": "id-two", "revision": "r2"}
        for records, run, tested in (((), "succeeded", False), ((record,), "failed", False),
                                     ((dict(record, revision="r1"),), "succeeded", False),
                                     ((record,), "succeeded", True)):
            with self.subTest(records=records, run=run):
                answer = self.status(draft, journal_rows(), records, lambda run_id, run=run: run)
                self.assertEqual((answer["status"], answer["tested"]), ("applied", tested))

    def test_a_rolled_back_rollback_leaves_the_apply_in_effect(self):
        rows = journal_rows() + [
            {"apply_id": "d" * 32, "phase": "intent", "kind": "rollback", "reverses": ROLLBACK_A,
             "draft": "one", "draft_id": "id-one", "revision": "r1", "ts": "2026-10-04T10:00:00+00:00"},
            {"apply_id": "d" * 32, "phase": "completed"}]
        self.assertEqual(self.status({"draft_id": "id-one", "revision": "r1"}, rows)["status"], "applied")

    def test_a_draft_moved_past_its_apply_is_open_again(self):
        answer = self.status({"draft_id": "id-two", "revision": "r3"}, journal_rows())
        self.assertEqual((answer["status"], answer["applied"]["revision"]), ("open", "r2"))

    def test_an_interrupted_or_failed_apply_is_not_applied(self):
        intent = {"apply_id": APPLY_A, "phase": "intent", "draft": "one", "draft_id": "id-one",
                  "revision": "r1", "ts": "t"}
        # A failed apply is its intent then a `failed` row recording whether it was restored.
        failed = dict(intent, phase="failed", ts="t2", reason="sync-refused", restored=True)
        for name, rows in (("interrupted", [intent]), ("failed", [intent, failed])):
            with self.subTest(apply=name):
                answer = self.status({"draft_id": "id-one", "revision": "r1"}, rows)
                self.assertEqual((answer["status"], answer["applied"]), ("open", None))


class CreateOffTheMutationWorkerTests(unittest.TestCase):
    """A draft create runs on its request thread, so a slow one never holds a queued save."""

    def _route(self, path):
        return next(route for route in server.ROUTES.entries if route.path == path)

    def _handler(self, request, executor):
        handler = mock.Mock()
        handler.request_json = request
        handler.server.repo_root = ROOT
        handler.server.mutations = executor
        return handler

    def test_a_settings_save_completes_while_a_create_is_held_open(self):
        executor = mutations.MutationExecutor()
        self.addCleanup(executor.close)
        entered, release = threading.Event(), threading.Event()

        def held_create(_repo, _name, _source="", timeout=None):
            entered.set()
            release.wait(30)
            return "create-timeout"

        name = draft_support.draft_name("held-")
        creator = self._handler({"draft": name, "source": "stances"}, executor)
        with mock.patch.object(server, "_run_draft_create", side_effect=held_create), \
                mock.patch.object(server.first_run, "clear_partial") as clear:
            thread = threading.Thread(target=server._changes_create,
                                      args=(creator, self._route(CREATE)))
            thread.start()
            try:
                self.assertTrue(entered.wait(30), "the create never started")
                saver = self._handler({"draft": draft_support.draft_name("absent-"), "base_revision": "r",
                                       "idempotency_key": "k", "changes": {}}, executor)
                finished = threading.Thread(target=server._configure_save,
                                            args=(saver, self._route("/api/configure/save")))
                finished.start()
                finished.join(30)
                self.assertFalse(finished.is_alive(), "the save waited behind the create")
                status, payload = saver._json.call_args[0]
                self.assertEqual((status, payload["saved"]), (200, False))
                self.assertTrue(thread.is_alive())
            finally:
                release.set()
                thread.join(30)
        creator._error.assert_called_once_with(409, "create-timeout")
        clear.assert_called_once_with(ROOT, name)

    def test_a_create_refused_busy_answers_429_and_waits_long_enough(self):
        name = draft_support.draft_name("busy-")
        creator = self._handler({"draft": name, "source": "stances"}, mock.Mock())
        with mock.patch.object(server, "_run_draft_create", return_value="busy") as create, \
                mock.patch.object(server.first_run, "clear_partial"):
            server._changes_create(creator, self._route(CREATE))
        creator._error.assert_called_once_with(429, "busy")
        # The child's timeout covers the create lock wait as well as the create itself.
        self.assertEqual(create.call_args.kwargs["timeout"],
                         drafts.CREATE_LOCK_TIMEOUT + server.CREATE_TIMEOUT)
        creator.server.mutations.call.assert_not_called()


if __name__ == "__main__":
    unittest.main()
