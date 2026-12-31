"""No test may leave a ``draft/*`` branch in the shared repository."""
from __future__ import annotations

import ast
import json
import os
import select
import subprocess
import sys
import tempfile
import unittest
import warnings
from pathlib import Path
from typing import List

import draft_support

ROOT = draft_support.ROOT
HOLD_LOCK = """
import sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from harness_core.studio import drafts
with drafts._locked(Path(sys.argv[2])):
    print("locked", flush=True)
    sys.stdin.read()
"""
GUARDS = {"register_draft_cleanup", "discard_draft"}
READY_SECONDS = 30
GUARDED_RUN = (
    "test_studio_selection_editing.SelectionEditingTests"
    ".test_saved_checkpoint_equals_sequential_real_config_set_output",
    "test_studio_selection_editing.SelectionEditingTests"
    ".test_json_type_change_is_checkpointed_and_reloads_as_boolean",
)
GUARDED_PREFIXES = ("selection-parity-", "selection-json-type-")
# Files that run the create themselves and register its cleanup only once it returns, so a create
# killed part-way leaks its branch. None is left: every create goes through
# draft_support.create_draft, and none may be added.
OWN_CREATES = frozenset()


def _is_shared_create(node: ast.AST) -> bool:
    """A ``[sys.executable, <cli>, "draft", "create", ...]`` argument list: the real CLI,
    which creates the draft in the shared repository."""
    if not isinstance(node, ast.List) or not node.elts:
        return False
    first = node.elts[0]
    if not (isinstance(first, ast.Attribute) and first.attr == "executable"
            and isinstance(first.value, ast.Name) and first.value.id == "sys"):
        return False
    words = [element.value if isinstance(element, ast.Constant) else None
             for element in node.elts]
    return any(words[index:index + 2] == ["draft", "create"] for index in range(len(words)))


def _is_guard(node: ast.AST) -> bool:
    return (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
            and node.func.attr in GUARDS and isinstance(node.func.value, ast.Name)
            and node.func.value.id == "draft_support")


def _guarded_name(node: ast.Call):
    """The draft a guard discards, as source text: its argument after the test."""
    return ast.dump(node.args[1]) if len(node.args) > 1 else None


def _missing_ok(node: ast.Call, deferred: bool = False) -> bool:
    """Whether ``node`` passes ``missing_ok=True``, or, when the call is ``deferred`` to cleanup
    time, any ``missing_ok`` that is not the constant ``False``."""
    for keyword in node.keywords:
        if keyword.arg == "missing_ok":
            constant = isinstance(keyword.value, ast.Constant)
            return keyword.value.value is True if constant else deferred
    return False


def _registered_ahead(node: ast.Call, parents) -> bool:
    """A guard safe to register before the create, so a create that writes the branch and then
    fails is still discarded: ``register_draft_cleanup(..., missing_ok=True)``, or a
    ``discard_draft`` that is the whole body of a lambda handed to ``addCleanup`` or
    ``addClassCleanup``, whose ``missing_ok`` is read when the cleanup runs."""
    if node.func.attr == "register_draft_cleanup":
        return _missing_ok(node)
    lambda_ = parents.get(id(node))
    registration = parents.get(id(lambda_))
    return (isinstance(lambda_, ast.Lambda) and lambda_.body is node
            and isinstance(registration, ast.Call) and lambda_ in registration.args
            and isinstance(registration.func, ast.Attribute)
            and registration.func.attr in ("addCleanup", "addClassCleanup")
            and _missing_ok(node, deferred=True))


def _cli_create(node: ast.AST):
    """The created name of the real CLI's ``draft create`` argument list, of a test home's
    ``cli("draft", "create", name)`` or of a ``cli(["draft", "create", name])``, else ``None``.
    Every ``cli`` helper of that shape runs the checkout's CLI in the shared repository."""
    if _is_shared_create(node):
        return _created_name(node)
    if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
            and node.func.attr == "cli"):
        return None
    if node.args and isinstance(node.args[0], ast.List):
        elements = node.args[0].elts
        return elements[2] if _words(elements[:2]) == ["draft", "create"] and len(elements) > 2 \
            else None
    return _created_name(node)


def _is_shared_cli_create(node: ast.AST) -> bool:
    return _is_shared_create(node) or _cli_create(node) is not None


def _can_fail(node: ast.AST) -> bool:
    """A statement or call that fails a test in its normal course: an assertion, ``fail``,
    ``skipTest`` or ``raise``."""
    if isinstance(node, (ast.Assert, ast.Raise)):
        return True
    return (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
            and (node.func.attr.startswith("assert") or node.func.attr in ("fail", "skipTest")))


def _start(node: ast.AST):
    return node.lineno, node.col_offset


def _end(node: ast.AST):
    return node.end_lineno, node.end_col_offset


def _within(inner: ast.AST, outer: ast.AST) -> bool:
    return _start(outer) <= _start(inner) and _end(inner) <= _end(outer)


def _skippable(create: ast.AST, guard: ast.AST, failing) -> bool:
    """Whether something that can fail runs after the create finishes and before the guard:
    anything ending after the create (an assertion wrapping it included) and starting before
    the guard, unless it wraps the guard too."""
    return any(_end(node) > _end(create) and _start(node) < _start(guard)
               and not _within(guard, node) for node in failing)


def _in_finally_of_its_try(create: ast.AST, guard: ast.AST, tries) -> bool:
    """The create sits in a ``try`` body and the guard in that same ``try``'s ``finally``."""
    return any(any(_within(create, statement) for statement in node.body)
               and any(_within(guard, statement) for statement in node.finalbody)
               for node in tries)


def _discarding_containers(tree: ast.AST) -> set:
    """Each ``X`` a ``finally`` drains with ``for name in X:`` around a ``draft_support`` guard
    of ``name`` passing ``missing_ok=True``, as source text: a name appended to ``X`` before
    its create is discarded even when the create fails."""
    containers = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.Try):
            continue
        for statement in node.finalbody:
            for loop in ast.walk(statement):
                if not (isinstance(loop, ast.For) and isinstance(loop.target, ast.Name)):
                    continue
                if any(_is_guard(call) and len(call.args) > 1
                       and isinstance(call.args[1], ast.Name)
                       and call.args[1].id == loop.target.id and _missing_ok(call)
                       for inner in loop.body for call in ast.walk(inner)):
                    containers.add(ast.dump(loop.iter))
    return containers


def _tracked_ahead(create: ast.AST, name: str, own, containers) -> bool:
    """A ``X.append(<name>)`` before the create, ``X`` one of the draining ``containers``."""
    return any(isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
               and node.func.attr == "append" and ast.dump(node.func.value) in containers
               and len(node.args) == 1 and ast.dump(node.args[0]) == name
               and _start(node) < _start(create) for node in own)


def unguarded_creates(source: str, filename: str = "<source>") -> List[str]:
    """Each shared-repository ``draft create`` whose function registers no guard for its draft.

    Every create needs its own ``draft_support`` guard naming the same draft, in the same
    function, that nothing can skip: one registered ahead (``_registered_ahead``), one after it
    with nothing that can fail in between (``_can_fail``), or one in the ``finally`` of the
    ``try`` holding the create. A name appended before its create to a container a ``finally``
    discards is guarded too. A second create beside a guarded one, or one whose guard names
    another draft, is still reported.
    """
    found = []
    with warnings.catch_warnings():
        # Another test file's invalid escape sequence is not this scan's concern.
        warnings.simplefilter("ignore", SyntaxWarning)
        tree = ast.parse(source, filename)
    parents = {id(child): node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)}
    containers = _discarding_containers(tree)
    for function in ast.walk(tree):
        if not isinstance(function, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        nested = {id(node) for inner in ast.walk(function)
                  if inner is not function
                  and isinstance(inner, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
                  for node in ast.walk(inner)}
        own = [node for node in ast.walk(function) if id(node) not in nested]
        failing = [node for node in own if _can_fail(node)]
        tries = [node for node in own if isinstance(node, ast.Try)]
        creates = sorted((node for node in own if _is_shared_cli_create(node)), key=_start)
        guards = sorted((node for node in own if _is_guard(node)), key=_start)
        for create in creates:
            name = _cli_create(create)
            name = ast.dump(name) if name is not None else None
            mine = [guard for guard in guards
                    if name is not None and _guarded_name(guard) == name]
            later = [guard for guard in mine if _start(guard) > _end(create)
                     and (_in_finally_of_its_try(create, guard, tries)
                          or not _skippable(create, guard, failing))]
            ahead = [guard for guard in mine if _end(guard) < _start(create)
                     and _registered_ahead(guard, parents)]
            if later or ahead:
                guards.remove((later or ahead)[0])
            elif name is None or not _tracked_ahead(create, name, own, containers):
                found.append(f"{filename}:{create.lineno}")
    return found


CREATING_ROUTES = {"/api/first-run/start"}


def _words(elements) -> List[object]:
    return [element.value if isinstance(element, ast.Constant) else None for element in elements]


def _new_branch(elements):
    """The ``<name>`` of a ``"-b", "draft/" + <name>`` pair among git arguments, or ``None``."""
    words = _words(elements)
    for index, element in enumerate(elements[1:], 1):
        if (words[index - 1] == "-b" and isinstance(element, ast.BinOp)
                and isinstance(element.op, ast.Add) and isinstance(element.left, ast.Constant)
                and element.left.value == "draft/"):
            return element.right
    return None


def _is_cli_create(node: ast.AST) -> bool:
    """A test home's ``cli("draft", "create", name, ...)``."""
    return (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
            and node.func.attr == "cli" and _words(node.args[:2]) == ["draft", "create"]
            and len(node.args) > 2)


def own_creates(source: str, filename: str = "<source>") -> List[str]:
    """Each real CLI ``draft create`` a test runs itself, not through ``create_draft``."""
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", SyntaxWarning)
        tree = ast.parse(source, filename)
    return ["%s:%d" % (filename, line) for line in sorted(
        node.lineno for node in ast.walk(tree) if _is_shared_create(node) or _is_cli_create(node))]


def _created_name(node: ast.AST):
    """The draft-name expression of a create in the shared repository, or ``None``.

    Five shapes create one: ``draft_support.create_draft``, the real CLI's ``draft create``
    argument list, a test home's ``cli("draft", "create", name)``, a ``-b draft/<name>`` git
    argument list and a POST to a route that creates its draft, whose JSON body names it under
    ``draft``.
    """
    if isinstance(node, ast.List):
        words = _words(node.elts)
        if _is_shared_create(node):
            index = next(index for index in range(len(words))
                         if words[index:index + 2] == ["draft", "create"])
            return node.elts[index + 2] if index + 2 < len(node.elts) else None
        return _new_branch(node.elts)
    if not isinstance(node, ast.Call):
        return None
    branch = _new_branch(node.args)
    if branch is not None:
        return branch
    if _is_cli_create(node):
        return node.args[2]
    if (isinstance(node.func, ast.Attribute) and node.func.attr == "create_draft"
            and isinstance(node.func.value, ast.Name) and node.func.value.id == "draft_support"
            and len(node.args) > 1):
        return node.args[1]
    if any(isinstance(arg, ast.Constant) and arg.value in CREATING_ROUTES for arg in node.args):
        for arg in node.args:
            if isinstance(arg, ast.Dict):
                for key, value in zip(arg.keys, arg.values):
                    if isinstance(key, ast.Constant) and key.value == "draft":
                        return value
    return None


def _is_draft_name(node: ast.AST) -> bool:
    return (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
            and node.func.attr == "draft_name" and isinstance(node.func.value, ast.Name)
            and node.func.value.id == "draft_support")


def _bound(target: ast.AST) -> List[ast.AST]:
    """The names a binding target binds: itself, or each element it unpacks into."""
    if isinstance(target, (ast.Tuple, ast.List)):
        return [name for element in target.elts for name in _bound(element)]
    if isinstance(target, ast.Starred):
        return _bound(target.value)
    return [target]


COMPREHENSIONS = (ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)


def _assigned(scope: ast.AST, matches, use: ast.AST = None) -> List[ast.AST]:
    """The value of every binding in ``scope`` whose target ``matches``, as ``use`` sees it.

    A single-target assignment gives its value. Any other binding (a loop target, a
    ``with ... as``, an unpacked element) gives the target itself, which is never a
    ``draft_name`` call, so a name it rebinds stays unproven. A comprehension binds its targets
    for its own body only, so they count just when ``use`` is in that body; its first iterable
    is read outside it. With no ``use`` every comprehension target counts.
    """
    values = []
    for node in ast.walk(scope):
        if isinstance(node, COMPREHENSIONS):
            if use is None or (_within(use, node)
                               and not _within(use, node.generators[0].iter)):
                values += [name for generator in node.generators
                           for name in _bound(generator.target) if matches(name)]
            continue
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if matches(target):
                    values.append(node.value)
                else:
                    values += [name for name in _bound(target) if matches(name)]
        elif isinstance(node, (ast.AnnAssign, ast.AugAssign)) and matches(node.target):
            values.append(node.value if node.value is not None else node.target)
        elif isinstance(node, ast.NamedExpr) and matches(node.target):
            values.append(node.value)
        else:
            if isinstance(node, (ast.For, ast.AsyncFor)):
                targets = [node.target]
            elif isinstance(node, ast.withitem) and node.optional_vars is not None:
                targets = [node.optional_vars]
            else:
                continue
            values += [name for target in targets for name in _bound(target) if matches(name)]
    return values


def unstamped_creates(source: str, filename: str = "<source>") -> List[str]:
    """Each shared-repository draft create whose name does not come from ``draft_name``.

    The name is the call itself, a local whose every assignment in the function is one, or an
    attribute whose every assignment in the module is one. A parameter, a literal or a
    hand-built name is reported, since a leak check scoped to the run token cannot see it.
    """
    found = []
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", SyntaxWarning)
        tree = ast.parse(source, filename)
    functions = [node for node in ast.walk(tree)
                 if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))]
    for node in ast.walk(tree):
        name = _created_name(node)
        if name is None:
            continue
        if isinstance(name, ast.Name):
            scope = min((function for function in functions
                         if function.lineno <= node.lineno <= function.end_lineno),
                        key=lambda function: function.end_lineno - function.lineno, default=tree)
            values = _assigned(scope, lambda target: isinstance(target, ast.Name)
                               and target.id == name.id, node)
        elif isinstance(name, ast.Attribute):
            values = _assigned(tree, lambda target: isinstance(target, ast.Attribute)
                               and target.attr == name.attr)
        else:
            values = [name]
        if not values or not all(_is_draft_name(value) for value in values):
            found.append((node.lineno, f"{filename}:{node.lineno}"))
    return [location for _line, location in sorted(found)]


def tearDownModule():
    leaked = draft_support.leaked_drafts(("cleanup-guard-",))
    if leaked:
        raise AssertionError("draft branches survived the cleanup tests: " + ", ".join(leaked))


class DraftCleanupTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        home = Path(os.path.realpath(temporary.name)) / "home"
        config = home / ".config" / "agent-harness" / "config.json"
        config.parent.mkdir(parents=True)
        config.write_bytes((ROOT / "config.example.json").read_bytes())
        self.env = {key: value for key, value in os.environ.items()
                    if not key.startswith("HARNESS_")}
        self.env.update({
            "HOME": str(home),
            "HARNESS_HOME": str(home),
            "HARNESS_WORKTREE_ROOT": str(Path(temporary.name) / "worktrees"),
        })
        self.name = draft_support.draft_name("cleanup-guard-")
        # Its cleanup is registered before the holder's, so it runs after the holder is released.
        created = draft_support.create_draft(self, self.name, self.env, timeout=30,
                                             missing_ok=True)
        self.assertEqual(created.returncode, 0, created.stderr or created.stdout)
        self.worktree = Path(json.loads(created.stdout)["path"])

    def _hold_lock(self) -> subprocess.Popen:
        holder = subprocess.Popen(
            [sys.executable, "-c", HOLD_LOCK, str(ROOT / "lib"), str(self.worktree)],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
        )
        self.addCleanup(self._release, holder)
        ready, _, _ = select.select([holder.stdout], [], [], READY_SECONDS)
        if not ready:
            holder.kill()
            holder.wait(timeout=10)
            self.fail("the lock holder did not report it held the lock within %ds" % READY_SECONDS)
        self.assertEqual(holder.stdout.readline().strip(), "locked")
        return holder

    @staticmethod
    def _release(holder: subprocess.Popen) -> None:
        if holder.poll() is None:
            holder.stdin.close()
            holder.wait(timeout=10)
        holder.stdout.close()

    def test_cleanup_stops_the_writer_before_discarding(self):
        holder = self._hold_lock()
        draft_support.discard_draft(self, self.name, self.env, stop=lambda: self._release(holder))
        self.assertFalse(draft_support.draft_branch_exists(self.name))
        self.assertFalse(draft_support.draft_worktree_registered(self.name))

    def test_cleanup_fails_the_test_when_the_branch_survives(self):
        self._hold_lock()
        with self.assertRaisesRegex(AssertionError, "busy"):
            draft_support.discard_draft(self, self.name, self.env, attempts=2)
        self.assertTrue(draft_support.draft_branch_exists(self.name))

    def test_cleanup_sees_a_busy_refusal_from_a_quiet_environment(self):
        self._hold_lock()
        quiet = dict(self.env, HARNESS_QUIET="1")
        with self.assertRaisesRegex(AssertionError, "busy"):
            draft_support.discard_draft(self, self.name, quiet, attempts=2)
        self.assertTrue(draft_support.draft_branch_exists(self.name))

    def test_cleanup_discards_even_when_stopping_the_studio_raises(self):
        def stop():
            raise subprocess.TimeoutExpired("studio", 10)

        with self.assertRaises(subprocess.TimeoutExpired):
            draft_support.discard_draft(self, self.name, self.env, stop=stop)
        self.assertFalse(draft_support.draft_branch_exists(self.name))
        self.assertFalse(draft_support.draft_worktree_registered(self.name))

    def test_guarded_studio_tests_leave_no_draft_branch(self):
        # A token of its own, so only the drafts this child run creates can count as leaks.
        token = draft_support.new_run_token()
        log = Path(self.env["HOME"]).parent / "draft-names"
        env = {key: value for key, value in os.environ.items() if not key.startswith("HARNESS_")}
        env.update({draft_support.RUN_TOKEN_ENV: token, draft_support.NAME_LOG_ENV: str(log)})
        run = subprocess.run(
            [sys.executable, "-m", "unittest", *GUARDED_RUN],
            cwd=ROOT / "tests", env=env, capture_output=True, text=True, timeout=300,
        )
        self.assertEqual(run.returncode, 0, run.stderr[-2000:])
        self.assertIn("Ran 2 tests", run.stderr)
        # Positive control: the child named its drafts with this token, so the filter sees them.
        created = log.read_text(encoding="utf-8").split()
        self.assertEqual(len(created), 2, created)
        for name in created:
            self.assertTrue(draft_support.owned_by(name, GUARDED_PREFIXES, token), name)
            self.assertFalse(draft_support.draft_branch_exists(name), f"draft/{name} leaked")
        self.assertEqual(draft_support.leaked_drafts(GUARDED_PREFIXES, token), [])


class GuardScanTests(unittest.TestCase):
    def test_every_shared_repository_draft_is_discarded_through_the_guard(self):
        unguarded = []
        for path in sorted((ROOT / "tests").glob("test_*.py")):
            unguarded += unguarded_creates(path.read_text(encoding="utf-8"), path.name)
        self.assertEqual(unguarded, [])

    def test_every_shared_repository_draft_is_named_with_the_run_token(self):
        unstamped = []
        for path in sorted((ROOT / "tests").glob("test_*.py")):
            unstamped += unstamped_creates(path.read_text(encoding="utf-8"), path.name)
        self.assertEqual(unstamped, [])

    def test_every_shared_repository_draft_is_made_through_create_draft(self):
        own = {}
        for path in sorted((ROOT / "tests").glob("test_*.py")):
            creates = own_creates(path.read_text(encoding="utf-8"), path.name)
            if creates:
                own[path.name] = creates
        self.assertEqual(set(own), OWN_CREATES, "use draft_support.create_draft, and drop a "
                         "moved file from OWN_CREATES: %s" % own)

    def test_own_create_scan_reports_both_cli_shapes_and_not_the_helper(self):
        source = (
            "def test_a(self):\n"
            "    run([sys.executable, CLI, 'draft', 'create', name])\n"
            "    home.cli('draft', 'create', name, '--json')\n"
            "    draft_support.create_draft(self, name, env, timeout=30)\n"
        )
        self.assertEqual(own_creates(source), ["<source>:2", "<source>:3"])

    def test_name_scan_reports_a_hand_built_name_in_every_create_shape(self):
        source = (
            "def test_a(self):\n"
            "    name = 'selection-parity-' + uuid.uuid4().hex\n"
            "    run([sys.executable, CLI, 'draft', 'create', name])\n"
            "    home.cli('draft', 'create', name, '--json')\n"
            "    git('worktree', 'add', '-b', 'draft/' + name, path)\n"
            "    self._post('/api/first-run/start', {'draft': name})\n"
            "    run([sys.executable, CLI, 'draft', 'create', 'literal'])\n"
            "    draft_support.create_draft(self, name, env, timeout=30)\n"
        )
        self.assertEqual(unstamped_creates(source),
                         ["<source>:%d" % line for line in (3, 4, 5, 6, 7, 8)])

    def test_name_scan_reports_a_parameter_and_a_mixed_attribute(self):
        source = (
            "def helper(self, name):\n"
            "    home.cli('draft', 'create', name)\n"
            "def setUp(self):\n"
            "    self.draft = draft_support.draft_name('x-')\n"
            "def other(self):\n"
            "    self.draft = 'x-' + secrets.token_hex(4)\n"
            "    run([sys.executable, CLI, 'draft', 'create', self.draft])\n"
        )
        self.assertEqual(unstamped_creates(source), ["<source>:2", "<source>:7"])

    def test_name_scan_accepts_names_from_draft_name(self):
        source = (
            "def setUp(self):\n"
            "    self.draft = draft_support.draft_name('x-')\n"
            "    run([sys.executable, CLI, 'draft', 'create', self.draft])\n"
            "def test_a(self, prefix):\n"
            "    name = draft_support.draft_name(prefix + '-')\n"
            "    home.cli('draft', 'create', name, '--json')\n"
            "    self._post('/api/first-run/start', {'draft': name})\n"
            "    run([sys.executable, CLI, 'draft', 'create', draft_support.draft_name('y-')])\n"
        )
        self.assertEqual(unstamped_creates(source), [])

    def test_scan_catches_a_multi_line_create_without_a_guard(self):
        source = (
            "def test_a(self):\n"
            "    subprocess.run(\n"
            "        [sys.executable, str(CLI),\n"
            "         'draft',\n"
            "         'create', name, '--json'],\n"
            "    )\n"
        )
        self.assertEqual(unguarded_creates(source), ["<source>:3"])

    def test_scan_needs_one_guard_per_create(self):
        source = (
            "def test_a(self):\n"
            "    run([sys.executable, CLI, 'draft', 'create', one])\n"
            "    draft_support.register_draft_cleanup(self, one, env)\n"
            "    run([sys.executable, CLI, 'draft', 'create', two])\n"
        )
        self.assertEqual(unguarded_creates(source), ["<source>:4"])

    def test_scan_rejects_a_guard_before_the_create_and_one_in_another_function(self):
        source = (
            "def helper(self):\n"
            "    draft_support.discard_draft(self, name, env)\n"
            "def test_a(self):\n"
            "    draft_support.register_draft_cleanup(self, name, env)\n"
            "    run([sys.executable, CLI, 'draft', 'create', name])\n"
        )
        self.assertEqual(unguarded_creates(source), ["<source>:5"])

    def test_scan_matches_each_guard_to_the_draft_it_discards(self):
        source = (
            "def test_a(self):\n"
            "    run([sys.executable, CLI, 'draft', 'create', one])\n"
            "    run([sys.executable, CLI, 'draft', 'create', two])\n"
            "    draft_support.register_draft_cleanup(self, one, env)\n"
            "    draft_support.register_draft_cleanup(self, one, env)\n"
        )
        self.assertEqual(unguarded_creates(source), ["<source>:3"])

    def test_scan_accepts_a_cleanup_registered_ahead_only_with_missing_ok(self):
        source = (
            "def test_a(self):\n"
            "    draft_support.register_draft_cleanup(self, one, env, missing_ok=True)\n"
            "    draft_support.register_draft_cleanup(self, two, env, missing_ok=False)\n"
            "    draft_support.discard_draft(self, three, env, missing_ok=True)\n"
            "    run([sys.executable, CLI, 'draft', 'create', one])\n"
            "    run([sys.executable, CLI, 'draft', 'create', two])\n"
            "    run([sys.executable, CLI, 'draft', 'create', three])\n"
        )
        self.assertEqual(unguarded_creates(source), ["<source>:6", "<source>:7"])

    def test_name_scan_reports_a_name_rebound_by_a_loop_or_unpacking(self):
        source = (
            "def test_a(self):\n"
            "    name = draft_support.draft_name('x-')\n"
            "    for name in ('bare',):\n"
            "        run([sys.executable, CLI, 'draft', 'create', name])\n"
            "def test_b(self):\n"
            "    name = draft_support.draft_name('x-')\n"
            "    other, name = 'a', 'bare'\n"
            "    home.cli('draft', 'create', name)\n"
            "def test_c(self):\n"
            "    name = draft_support.draft_name('x-')\n"
            "    with open(path) as name:\n"
            "        home.cli('draft', 'create', name)\n"
        )
        self.assertEqual(unstamped_creates(source), ["<source>:4", "<source>:8", "<source>:12"])

    def test_name_scan_keeps_a_comprehension_target_to_the_comprehension(self):
        source = (
            "def test_a(self):\n"
            "    name = draft_support.draft_name('x-')\n"
            "    labels = [name for name in ('one', 'two')]\n"
            "    home.cli('draft', 'create', name)\n"
            "def test_b(self):\n"
            "    name = draft_support.draft_name('x-')\n"
            "    made = [home.cli('draft', 'create', name) for name in ('one', 'two')]\n"
            "def test_c(self):\n"
            "    name = draft_support.draft_name('x-')\n"
            "    made = {key: home.cli('draft', 'create', name) for key, name in pairs}\n"
            "def test_d(self):\n"
            "    name = draft_support.draft_name('x-')\n"
            "    made = [label for label in home.cli('draft', 'create', name).stdout.split()\n"
            "            for name in label]\n"
        )
        self.assertEqual(unstamped_creates(source), ["<source>:7", "<source>:10"])

    def test_scan_accepts_every_create_with_its_own_later_guard(self):
        source = (
            "def test_a(self):\n"
            "    run([sys.executable, CLI, 'draft', 'create', one])\n"
            "    draft_support.register_draft_cleanup(self, one, env)\n"
            "    run([sys.executable, CLI, 'draft', 'create', two])\n"
            "    draft_support.discard_draft(self, two, env)\n"
        )
        self.assertEqual(unguarded_creates(source), [])

    def test_scan_rejects_a_later_guard_that_a_failure_can_skip(self):
        source = (
            "def test_a(self):\n"
            "    created = run([sys.executable, CLI, 'draft', 'create', one])\n"
            "    self.assertEqual(created.returncode, 0)\n"
            "    draft_support.register_draft_cleanup(self, one, env)\n"
            "def test_b(self):\n"
            "    created = run([sys.executable, CLI, 'draft', 'create', two])\n"
            "    if created.returncode:\n"
            "        raise AssertionError(created.stderr)\n"
            "    draft_support.register_draft_cleanup(self, two, env)\n"
            "def test_c(self):\n"
            "    self.assertEqual(run([sys.executable, CLI, 'draft', 'create', three]).returncode, 0)\n"
            "    draft_support.register_draft_cleanup(self, three, env)\n"
            "def test_d(self):\n"
            "    run([sys.executable, CLI, 'draft', 'create', four])\n"
            "    assert four\n"
            "    draft_support.discard_draft(self, four, env)\n"
        )
        self.assertEqual(unguarded_creates(source),
                         ["<source>:2", "<source>:6", "<source>:11", "<source>:14"])

    def test_scan_sees_a_test_home_cli_create(self):
        source = (
            "def test_a(self):\n"
            "    home.cli('draft', 'create', name, '--json')\n"
            "def test_b(cls):\n"
            "    cls.cli(['draft', 'create', cls.draft])\n"
            "def test_c(self):\n"
            "    draft_support.register_draft_cleanup(self, name, env, missing_ok=True)\n"
            "    home.cli('draft', 'create', name, '--json')\n"
        )
        self.assertEqual(unguarded_creates(source), ["<source>:2", "<source>:4"])

    def test_scan_accepts_a_guard_in_the_finally_of_the_creates_try(self):
        source = (
            "def test_a(self):\n"
            "    try:\n"
            "        created = home.cli('draft', 'create', one, '--json')\n"
            "        self.assertEqual(created.returncode, 0)\n"
            "    finally:\n"
            "        draft_support.discard_draft(self, one, env, missing_ok=True)\n"
            "def test_b(self):\n"
            "    created = home.cli('draft', 'create', two, '--json')\n"
            "    self.assertEqual(created.returncode, 0)\n"
            "    try:\n"
            "        pass\n"
            "    finally:\n"
            "        draft_support.discard_draft(self, two, env)\n"
        )
        self.assertEqual(unguarded_creates(source), ["<source>:8"])

    def test_scan_accepts_a_guard_registered_ahead_with_missing_ok(self):
        source = (
            "def test_a(self):\n"
            "    draft_support.register_draft_cleanup(self, one, env, missing_ok=True)\n"
            "    created = run([sys.executable, CLI, 'draft', 'create', one])\n"
            "    self.assertEqual(created.returncode, 0)\n"
            "    draft_support.register_draft_cleanup(self, two, env, missing_ok=True)\n"
            "    home.cli('draft', 'create', two, '--json')\n"
            "    self.fail('stop')\n"
        )
        self.assertEqual(unguarded_creates(source), [])

    def test_scan_accepts_a_name_tracked_before_create_in_a_drained_container(self):
        source = (
            "def home(self):\n"
            "    self.drafts = []\n"
            "    try:\n"
            "        yield\n"
            "    finally:\n"
            "        for name in self.drafts:\n"
            "            draft_support.discard_draft(self, name, env, missing_ok=True)\n"
            "def draft(self, home, name):\n"
            "    self.drafts.append(name)\n"
            "    created = home.cli('draft', 'create', name, '--json')\n"
            "    self.assertEqual(created.returncode, 0)\n"
            "def late(self, home, name):\n"
            "    created = home.cli('draft', 'create', name, '--json')\n"
            "    self.drafts.append(name)\n"
            "def other(self, home, name):\n"
            "    self.others.append(name)\n"
            "    home.cli('draft', 'create', name, '--json')\n"
        )
        self.assertEqual(unguarded_creates(source), ["<source>:13", "<source>:17"])

    def test_scan_accepts_a_deferred_class_cleanup_registered_ahead(self):
        source = (
            "def setUpClass(cls):\n"
            "    cls.addClassCleanup(lambda: draft_support.discard_draft(\n"
            "        unittest.TestCase(), cls.one, cls.env, missing_ok=not cls.created))\n"
            "    cls.addClassCleanup(lambda: draft_support.discard_draft(\n"
            "        unittest.TestCase(), cls.two, cls.env, missing_ok=False))\n"
            "    cls.addClassCleanup(lambda: draft_support.discard_draft(\n"
            "        unittest.TestCase(), cls.three, cls.env))\n"
            "    cls.cli(['draft', 'create', cls.one])\n"
            "    cls.cli(['draft', 'create', cls.two])\n"
            "    cls.cli(['draft', 'create', cls.three])\n"
        )
        self.assertEqual(unguarded_creates(source), ["<source>:9", "<source>:10"])

    def test_scan_skips_creates_in_a_throwaway_repository(self):
        # A clone's or a temporary repository's helpers (``cli_json``, ``run_cli``, the CLI's
        # ``main``) create drafts the shared repository never sees.
        source = (
            "def test_a(self):\n"
            "    self.cli_json('draft', 'create', DRAFT, timeout=60)\n"
            "    self.run_cli('draft', 'create', 'held', '--json')\n"
            "    harness.main(['draft', 'create', 'cli', '--json'])\n"
        )
        self.assertEqual(unguarded_creates(source), [])


if __name__ == "__main__":
    unittest.main()
