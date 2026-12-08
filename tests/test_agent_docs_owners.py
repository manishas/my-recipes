"""Guard that copies of agent-doc facts stay true to their owners.

- AGENTS.md's schema section keeps a working SQLite upgrade path: ALTER TABLE
  only adds a column; changing one is a table rebuild.
- The list_type choices and default stated in the docs match their owners:
  the select in app/templates/tasks.html, the column default in
  app/models.py and the Form default in app/routers/tasks.py.
- The tenancy rule is owned by AGENTS.md's tenancy section: the glossary
  points to it instead of restating it, the architecture table rows that
  mirror its exceptions hold the same facts, and AGENTS.md itself states the
  assigned_to gap only in that section.

Reads files as text only (stdlib; `ast` for the Python owners). Imports no app
code; it reuses the Markdown readers of test_agent_docs.

Run: python3 -m unittest discover -s tests -v
"""
import ast
import re
import shutil
import tempfile
import unittest
from pathlib import Path

from test_agent_docs import (
    REAL_ROOT,
    TENANCY_HEADING,
    _called_name,
    _entries,
    _prose_lines,
    _section,
)

# ── Schema upgrade path ─────────────────────────────────────────────────────

SCHEMA_HEADING = "Schema changes"
# Each upgrade path in AGENTS.md's schema section, as one statement (folded).
SCHEMA_RULES = [
    (
        "create_all never alters a column",
        r"`Base\.metadata\.create_all` \([^)]*\) only creates tables that are missing\. it never adds or alters a column",
    ),
    ("add a column in place", r"adding a column: `ALTER TABLE \.\.\. ADD COLUMN`, which SQLite runs in place"),
    ("ALTER TABLE cannot change a column", r"changing a column[^:]*: SQLite's `ALTER TABLE` cannot do this in place"),
    (
        "rebuild the table: create, copy, drop, rename",
        r"rebuild the table in one transaction: create the new table, copy the rows into it, "
        r"drop the old table, then rename the new one",
    ),
    ("never delete recipes.db", r"deleting `recipes\.db`[^.]*loses every family's data"),
]
# A sentence naming ALTER TABLE beside a change to a column must say it
# cannot be done; any other such sentence prescribes it.
COLUMN_CHANGE_RE = re.compile(r"\b(?:chang|alter|modif)\w*\b[^.]*\bcolumns?\b", re.I)
SENTENCE_SPLIT_RE = re.compile(r"(?<=[.:])\s+|\n")


def check_schema_upgrade(root):
    path = Path(root) / "AGENTS.md"
    if not path.is_file():
        return []
    body = _section(path.read_text(encoding="utf-8"), 2, SCHEMA_HEADING)
    if body is None:
        return ["AGENTS.md has no '## %s' section" % SCHEMA_HEADING]
    folded = " ".join(body.split())
    problems = [
        "AGENTS.md schema section lacks: " + label
        for label, rx in SCHEMA_RULES
        if not re.search(rx, folded, re.I)
    ]
    for item in body.split("\n"):
        # A list item is read with its lead-in, so "Changing a column: ..."
        # carries its subject into each sentence after the colon; a paragraph
        # is read whole, so "adds or changes a column ... Apply ALTER TABLE"
        # is caught across its sentences.
        item = " ".join(item.split())
        lead = item.split(":", 1)[0] if item.startswith("- ") else item
        for sentence in SENTENCE_SPLIT_RE.split(item):
            scope = lead + " " + sentence
            if (
                "ALTER TABLE" in sentence
                and "ADD COLUMN" not in sentence
                and COLUMN_CHANGE_RE.search(scope)
                and not re.search(r"\bcannot\b", sentence)
            ):
                problems.append(
                    "AGENTS.md schema section prescribes ALTER TABLE for a column change: "
                    + sentence
                )
    return problems


# ── list_type copies ────────────────────────────────────────────────────────

NUMBER_WORDS = r"(?:one|two|three|four|five|six|seven|eight|nine|ten|\d+)"


def list_type_sources(root):
    """(options, defaults) read from the owners: the `list_type` select of
    app/templates/tasks.html, the `TaskList.list_type` column default in
    app/models.py, and each `list_type = Form(...)` default in
    app/routers/tasks.py ({owner: value}). None when an owner is missing."""
    tmpl = Path(root) / "app" / "templates" / "tasks.html"
    models = Path(root) / "app" / "models.py"
    router = Path(root) / "app" / "routers" / "tasks.py"
    if not (tmpl.is_file() and models.is_file() and router.is_file()):
        return None
    m = re.search(
        r'<select\b[^>]*\bname="list_type"[^>]*>(.*?)</select>',
        tmpl.read_text(encoding="utf-8"),
        re.S,
    )
    options = re.findall(r'<option\b[^>]*\bvalue="([^"]*)"', m.group(1)) if m else []
    defaults = {}
    for node in ast.walk(ast.parse(models.read_text(encoding="utf-8"))):
        if not (isinstance(node, ast.ClassDef) and node.name == "TaskList"):
            continue
        for stmt in node.body:
            if (
                isinstance(stmt, (ast.AnnAssign, ast.Assign))
                and "list_type" in [getattr(t, "id", None) for t in getattr(stmt, "targets", [getattr(stmt, "target", None)])]
                and isinstance(stmt.value, ast.Call)
            ):
                for kw in stmt.value.keywords:
                    if kw.arg == "default" and isinstance(kw.value, ast.Constant):
                        defaults["app/models.py"] = kw.value.value
    for node in ast.walk(ast.parse(router.read_text(encoding="utf-8"))):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        args = node.args.args
        for arg, default in zip(args[len(args) - len(node.args.defaults):], node.args.defaults):
            if (
                arg.arg == "list_type"
                and isinstance(default, ast.Call)
                and _called_name(default.func) == "Form"
                and default.args
                and isinstance(default.args[0], ast.Constant)
            ):
                defaults["app/routers/tasks.py:" + node.name] = default.args[0].value
    return options, defaults


def _section_prose(text, title):
    body = _section(text, 2, title)
    if body is None:
        return None
    return " ".join(" ".join(ln for _, ln in _prose_lines(body)).split())


# Each doc copy of the list_type facts: (doc, its text holding them).
LIST_TYPE_COPIES = [
    ("AGENTS.md", lambda t: _section_prose(t, "Tasks feature")),
    ("docs/ARCHITECTURE.md", lambda t: _section_prose(t, "Tasks")),
    ("docs/GLOSSARY.md", lambda t: _entries(t).get("list_type")),
]


def check_list_type_copies(root):
    """Every doc copy of the list_type choices and default matches its owners,
    and the owners agree with each other."""
    sources = list_type_sources(root)
    if sources is None:
        return []
    options, defaults = sources
    if not options:
        return ["app/templates/tasks.html has no list_type options"]
    problems = []
    if not defaults:
        problems.append("no list_type default found in app/models.py or app/routers/tasks.py")
    if len(set(defaults.values())) > 1:
        problems.append("list_type defaults disagree: %s" % sorted(defaults.items()))
    default = next(iter(defaults.values()), None)
    if default is not None and default not in options:
        problems.append("list_type default %r is not a UI option" % default)
    for rel, extract in LIST_TYPE_COPIES:
        path = Path(root) / rel
        if not path.is_file():
            continue
        text = extract(path.read_text(encoding="utf-8"))
        if text is None:
            problems.append("%s has no list_type section to check" % rel)
            continue
        offered = re.search(r"\boffers\b(.*?)(?:\.(?:\s|$)|$)", text)
        named = re.findall(r"`([^`]+)`", re.sub(r"\([^)]*\)", "", offered.group(1))) if offered else None
        if named != options:
            problems.append(
                "%s list_type choices %s do not match app/templates/tasks.html %s"
                % (rel, named, options)
            )
        if re.search(r"\boffers " + NUMBER_WORDS + r"\b", text):
            problems.append("%s counts the list_type choices; name them instead" % rel)
        said = re.findall(r"\bdefault(?:ing)?(?: to)? `([^`]+)`", text)
        if not said or any(d != default for d in said):
            problems.append(
                "%s list_type default %s does not match the code default %r" % (rel, said, default)
            )
    gloss = Path(root) / "docs" / "GLOSSARY.md"
    if gloss.is_file():
        entries = _entries(gloss.read_text(encoding="utf-8"))
        for value in options:
            entry = entries.get(value)
            if entry is None:
                problems.append("docs/GLOSSARY.md has no entry for list_type value: " + value)
            elif bool(re.search(r"\bdefault\b", entry)) != (value == default):
                problems.append(
                    "docs/GLOSSARY.md entry %r disagrees with the list_type default %r"
                    % (value, default)
                )
    return problems


# ── Tenancy copies ──────────────────────────────────────────────────────────

# docs/GLOSSARY.md defines terms; a line of it stating how access is scoped
# is a copy of AGENTS.md's tenancy rule, and is reported.
GLOSSARY_TENANCY_RESTATEMENTS = [
    ("query scope", re.compile(r"\b(?:every|each|all|any)\b[^.]*\b(?:query|queries|read|reads|write|writes)\b", re.I)),
    ("filter rule", re.compile(r"\bfilter(?:s|ed)? by\b", re.I)),
    ("cross-family exception", re.compile(r"\b(?:intended|only|one)\b[^.]*\bacross families\b", re.I)),
    ("every row belongs to a family", re.compile(r"\ball\b[^.]*\bbelongs? to\b", re.I)),
]
TENANCY_POINTER = "](../AGENTS.md#tenancy-rule)"
# Rows of docs/ARCHITECTURE.md's tenancy table that mirror an exception of
# AGENTS.md's tenancy rule: (first-cell regex, label, facts both must state).
ARCHITECTURE_TENANCY_ROWS = [
    (
        r"^Dashboard \(`app/main\.py`",
        "the dashboard",
        [r"\bresolves the user by hand\b", r"`get_current_user`", r"`family_id is None`"],
    ),
    (
        r"^`app/routers/family_routes\.py`$",
        "the family routes",
        [
            r"`get_current_user`, not `require_family`",
            r"\busers who have no family yet\b",
            r"\binvite code\b",
            r"\bthe one intended cross-family lookup\b",
        ],
    ),
    (
        r"^`app/routers/auth\.py`$",
        "login and register",
        [r"\busers up globally by username or email\b", r"\bno tenant exists yet\b"],
    ),
]
# The assigned_to gap, as AGENTS.md's tenancy rule words it: outside that
# section, a line of AGENTS.md naming `assigned_to` may point to it but not
# restate it.
ASSIGNEE_GAP_RE = re.compile(
    r"\b(?:not|never|no)\b[^.]*\b(?:family[- ]checked|checked against the family|validated against)"
    r"|\baccepts any user id\b|\bany user\b",
    re.I,
)


def check_tenancy_copies(root):
    """The glossary points to AGENTS.md's tenancy rule instead of restating
    it, and each architecture table row mirroring an AGENTS.md exception
    states the same facts as the owner."""
    problems = []
    gloss = Path(root) / "docs" / "GLOSSARY.md"
    if gloss.is_file():
        text = gloss.read_text(encoding="utf-8")
        for lineno, line in _prose_lines(text):
            for label, rx in GLOSSARY_TENANCY_RESTATEMENTS:
                if rx.search(line):
                    problems.append(
                        "docs/GLOSSARY.md:%d restates the tenancy rule (%s) instead of "
                        "pointing to AGENTS.md" % (lineno, label)
                    )
        if TENANCY_POINTER not in _entries(text).get("family", ""):
            problems.append("docs/GLOSSARY.md family entry does not point to AGENTS.md's tenancy rule")
    agents = Path(root) / "AGENTS.md"
    arch = Path(root) / "docs" / "ARCHITECTURE.md"
    if not (agents.is_file() and arch.is_file()):
        return problems
    owner = " ".join((_section(agents.read_text(encoding="utf-8"), 2, TENANCY_HEADING) or "").split())
    body = _section(arch.read_text(encoding="utf-8"), 2, "Tenancy") or ""
    rows = {}
    for line in body.splitlines():
        if line.startswith("|"):
            cells = [c.strip() for c in line.strip().strip("|").split("|")]
            if len(cells) >= 2:
                rows[cells[0]] = " ".join(cells[1:])
    for part_rx, label, facts in ARCHITECTURE_TENANCY_ROWS:
        row = next((v for k, v in rows.items() if re.search(part_rx, k)), None)
        if row is None:
            problems.append("docs/ARCHITECTURE.md tenancy table has no row for " + label)
            continue
        for fact in facts:
            if not re.search(fact, owner, re.I):
                problems.append(
                    "AGENTS.md tenancy rule no longer states %s for %s; update the "
                    "docs/ARCHITECTURE.md row with it" % (fact, label)
                )
            elif not re.search(fact, row, re.I):
                problems.append(
                    "docs/ARCHITECTURE.md tenancy row for %s lacks %s, which AGENTS.md's "
                    "tenancy rule states" % (label, fact)
                )
    return problems


def check_agents_assignee_owner(root):
    """Inside AGENTS.md, the assigned_to gap is stated only in the tenancy
    section; a line elsewhere naming `assigned_to` may only point to it."""
    path = Path(root) / "AGENTS.md"
    if not path.is_file():
        return []
    text = path.read_text(encoding="utf-8")
    owner = set((_section(text, 2, TENANCY_HEADING) or "").splitlines())
    return [
        "AGENTS.md:%d restates the assigned_to gap outside the tenancy rule: %s"
        % (lineno, line.strip())
        for lineno, line in enumerate(text.splitlines(), 1)
        if "assigned_to" in line and line not in owner and ASSIGNEE_GAP_RE.search(line)
    ]


CHECKS = [
    check_schema_upgrade,
    check_list_type_copies,
    check_tenancy_copies,
    check_agents_assignee_owner,
]


def run_all(root):
    problems = []
    for check in CHECKS:
        problems.extend(check(root))
    return problems


class RealTreeTest(unittest.TestCase):
    def test_real_tree_has_no_problems(self):
        self.assertEqual(run_all(REAL_ROOT), [])


class NegativeTests(unittest.TestCase):
    """Each builds a copy of the real tree, breaks it, and asserts a report."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        for rel in [
            "AGENTS.md",
            "docs/ARCHITECTURE.md",
            "docs/GLOSSARY.md",
            "app/templates/tasks.html",
            "app/models.py",
            "app/routers/tasks.py",
        ]:
            (self.root / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(REAL_ROOT / rel, self.root / rel)

    def edit(self, rel, fn):
        """Apply `fn` to a file; a no-op edit fails, so a case always holds
        the input it names."""
        path = self.root / rel
        before = path.read_text(encoding="utf-8")
        after = fn(before)
        self.assertNotEqual(before, after, "edit of %s changed nothing" % rel)
        path.write_text(after, encoding="utf-8")

    def test_copy_is_clean(self):
        self.assertEqual(run_all(self.root), [])

    # Schema upgrade path

    def test_alter_table_prescribed_for_any_column_change_is_reported(self):
        # The wording this guard replaced: ALTER TABLE for an added or changed column.
        forms = [
            "Apply it by hand with `ALTER TABLE` on that file, and say so in the change.",
            "To change a column, run `ALTER TABLE` on that file.",
            "Alter the column with `ALTER TABLE ... ALTER COLUMN`.",
        ]
        for form in forms:
            with self.subTest(form=form):
                shutil.copy2(REAL_ROOT / "AGENTS.md", self.root / "AGENTS.md")
                self.edit(
                    "AGENTS.md",
                    lambda t: t.replace(
                        "Upgrade that file by hand, back it up first, and say in the change how to upgrade it.",
                        "Upgrade that file by hand. " + form,
                    ),
                )
                problems = check_schema_upgrade(self.root)
                self.assertTrue(
                    any("prescribes ALTER TABLE for a column change" in p for p in problems), problems
                )

    def test_each_schema_upgrade_path_is_required(self):
        removals = [
            ("create_all never alters a column", "It never adds or alters a column. "),
            ("add a column in place", "`ALTER TABLE ... ADD COLUMN`, which SQLite runs in place"),
            ("ALTER TABLE cannot change a column", "SQLite's `ALTER TABLE` cannot do this in place. "),
            ("rebuild the table: create, copy, drop, rename", "copy the rows into it, "),
            ("never delete recipes.db", "loses every family's data"),
        ]
        for label, snippet in removals:
            with self.subTest(label=label):
                shutil.copy2(REAL_ROOT / "AGENTS.md", self.root / "AGENTS.md")
                self.edit("AGENTS.md", lambda t: t.replace(snippet, "", 1))
                self.assertIn(
                    "AGENTS.md schema section lacks: " + label, check_schema_upgrade(self.root)
                )

    def test_rebuild_moved_outside_schema_section_does_not_count(self):
        def move(t):
            line = next(ln for ln in t.splitlines() if ln.startswith("- Changing a column"))
            return t.replace(line + "\n", "") + "\n" + line + "\n"

        self.edit("AGENTS.md", move)
        problems = check_schema_upgrade(self.root)
        self.assertIn("AGENTS.md schema section lacks: ALTER TABLE cannot change a column", problems)

    # list_type copies

    def test_new_ui_option_leaves_every_doc_copy_stale(self):
        self.edit(
            "app/templates/tasks.html",
            lambda t: t.replace(
                '<option value="other">',
                '<option value="errands">🚗 Errands</option>\n        <option value="other">',
            ),
        )
        problems = check_list_type_copies(self.root)
        for rel in ["AGENTS.md", "docs/ARCHITECTURE.md", "docs/GLOSSARY.md"]:
            self.assertTrue(any(p.startswith(rel + " list_type choices") for p in problems), (rel, problems))
        self.assertIn("docs/GLOSSARY.md has no entry for list_type value: errands", problems)

    def test_changed_default_in_both_owners_leaves_every_doc_copy_stale(self):
        self.edit("app/models.py", lambda t: t.replace('default="shopping"', 'default="chores"'))
        self.edit("app/routers/tasks.py", lambda t: t.replace('Form("shopping")', 'Form("chores")'))
        problems = check_list_type_copies(self.root)
        for rel in ["AGENTS.md", "docs/ARCHITECTURE.md", "docs/GLOSSARY.md"]:
            self.assertTrue(any(p.startswith(rel + " list_type default") for p in problems), (rel, problems))
        self.assertTrue(any("entry 'shopping' disagrees" in p for p in problems), problems)
        self.assertTrue(any("entry 'chores' disagrees" in p for p in problems), problems)

    def test_owners_that_disagree_on_the_default_are_reported(self):
        self.edit("app/routers/tasks.py", lambda t: t.replace('Form("shopping")', 'Form("other")'))
        self.assertTrue(
            any(p.startswith("list_type defaults disagree") for p in check_list_type_copies(self.root))
        )

    def test_doc_choices_reordered_or_dropped_are_reported(self):
        self.edit("AGENTS.md", lambda t: t.replace("`shopping`, `chores` and `other` (", "`shopping` and `other` ("))
        problems = check_list_type_copies(self.root)
        self.assertEqual(len(problems), 1, problems)
        self.assertIn("AGENTS.md list_type choices ['shopping', 'other']", problems[0])

    def test_counting_the_choices_is_reported(self):
        self.edit("docs/GLOSSARY.md", lambda t: t.replace("page offers `shopping`", "page offers four values: `shopping`"))
        self.assertIn(
            "docs/GLOSSARY.md counts the list_type choices; name them instead",
            check_list_type_copies(self.root),
        )

    # Tenancy copies

    def test_glossary_restating_the_tenancy_rule_is_reported(self):
        forms = [
            "All recipes, events and task lists belong to one family through `family_id`.",
            "Every query filters by `family_id`.",
            "This is the one intended lookup across families.",
            "Each read of a recipe is scoped to the family.",
        ]
        for form in forms:
            with self.subTest(form=form):
                shutil.copy2(REAL_ROOT / "docs" / "GLOSSARY.md", self.root / "docs" / "GLOSSARY.md")
                self.edit("docs/GLOSSARY.md", lambda t: t.replace("### member\n", form + "\n\n### member\n"))
                problems = check_tenancy_copies(self.root)
                self.assertTrue(any("restates the tenancy rule" in p for p in problems), problems)

    def test_glossary_family_entry_without_pointer_is_reported(self):
        self.edit("docs/GLOSSARY.md", lambda t: t.replace("(../AGENTS.md#tenancy-rule)", "(../AGENTS.md)", 1))
        self.assertIn(
            "docs/GLOSSARY.md family entry does not point to AGENTS.md's tenancy rule",
            check_tenancy_copies(self.root),
        )

    def test_architecture_row_drifting_from_agents_is_reported(self):
        self.edit("docs/ARCHITECTURE.md", lambda t: t.replace("redirects when the user is missing or `family_id is None`", "redirects when the user is missing"))
        problems = check_tenancy_copies(self.root)
        self.assertEqual(len(problems), 1, problems)
        self.assertIn("tenancy row for the dashboard lacks", problems[0])

    def test_agents_exception_changed_leaves_architecture_row_flagged(self):
        self.edit("AGENTS.md", lambda t: t.replace("Joining by invite code is the one intended cross-family lookup.", "Joining uses an invite code."))
        problems = check_tenancy_copies(self.root)
        self.assertTrue(any("no longer states" in p and "family routes" in p for p in problems), problems)

    def test_architecture_row_removed_is_reported(self):
        self.edit("docs/ARCHITECTURE.md", lambda t: "\n".join(ln for ln in t.splitlines() if not ln.startswith("| `app/routers/auth.py`")) + "\n")
        self.assertIn(
            "docs/ARCHITECTURE.md tenancy table has no row for login and register",
            check_tenancy_copies(self.root),
        )

    def test_assignee_gap_restated_in_agents_tasks_section_is_reported(self):
        forms = [
            "It is not family-checked (see the known gap above).",
            "It accepts any user id.",
            "It is never checked against the family.",
        ]
        for form in forms:
            with self.subTest(form=form):
                shutil.copy2(REAL_ROOT / "AGENTS.md", self.root / "AGENTS.md")
                self.edit("AGENTS.md", lambda t: t.replace("a user id (see the known gap in the tenancy rule).", "a user id. " + form))
                problems = check_agents_assignee_owner(self.root)
                self.assertEqual(len(problems), 1, problems)
                self.assertIn("restates the assigned_to gap outside the tenancy rule", problems[0])

    def test_assignee_gap_in_tenancy_section_is_its_owner(self):
        self.assertIn("accepts any user id", (self.root / "AGENTS.md").read_text(encoding="utf-8"))
        self.assertEqual(check_agents_assignee_owner(self.root), [])


if __name__ == "__main__":
    unittest.main()
