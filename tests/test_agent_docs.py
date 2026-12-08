"""Guard for the agent docs (AGENTS.md, CLAUDE.md, docs/specs, README link).

Reads files as text only (stdlib; `ast` for imports). Imports no app code.
Each check takes a repo root and returns a list of problems, so the negative
tests can run it against a broken copy of the tree.

Run: python3 -m unittest discover -s tests -v
"""
import ast
import os
import re
import shutil
import tempfile
import unittest
from pathlib import Path

REAL_ROOT = Path(__file__).resolve().parent.parent

REQUIRED_FILES = [
    "AGENTS.md",
    "CLAUDE.md",
    "docs/ARCHITECTURE.md",
    "docs/GLOSSARY.md",
    "docs/specs/README.md",
    "README.md",
]

LINK_FILES = [
    "AGENTS.md",
    "CLAUDE.md",
    "README.md",
    "docs/ARCHITECTURE.md",
    "docs/GLOSSARY.md",
    "docs/specs/README.md",
]

# Docs that must not present the session secret as configurable.
SECRET_DOCS = [
    "AGENTS.md",
    "docs/ARCHITECTURE.md",
    "docs/GLOSSARY.md",
    "docs/specs/README.md",
]

# Level-2 headings docs/ARCHITECTURE.md must keep (its own "see X" pointers).
ARCHITECTURE_HEADINGS = [
    "Parts",
    "Request flow",
    "Data model",
    "Tenancy",
    "Tasks",
    "Scraper pipeline",
]

# The tenancy rule section of AGENTS.md: heading, then each rule as one
# statement (whitespace folded), so scattered words do not satisfy it.
TENANCY_HEADING = "Tenancy rule"
TENANCY_RULES = [
    (
        "rule statement",
        r"every read or write of top-level tenant data[^.]*? filters by the signed-in user's `family_id`",
    ),
    ("no access by id alone", r"never read or write [^.]*? by id alone"),
    (
        "child rows through a filtered parent",
        r"child rows[^.]*? carry no `family_id`[^.]*\. reach them only through a parent loaded with the family filter",
    ),
    (
        "dashboard resolves the user by hand",
        r"the dashboard \([^)]*\) resolves the user by hand: it calls `get_current_user` and checks `family_id is None`",
    ),
    (
        "family routes use get_current_user",
        r"the family routes \([^)]*\) use `get_current_user`, not `require_family`, because they serve users who have no family yet",
    ),
    (
        "assigned_to gap",
        r"known gap: `assigned_to`.*? accepts any user id and is not checked against the family",
    ),
]

# The specs README: its intro says where specs live; its Naming section says
# how files are named.
SPECS_HEADING = "Naming"
SPECS_INTRO = [
    ("home for specs", r"\bhome for specs and designs\b"),
    ("location docs/specs/", r"`docs/specs/`"),
]
SPECS_NAMING = [
    ("file name pattern", r"`YYYY-MM-DD-short-topic\.md`"),
]

SECRET_HEADING = "Session secret"

AGENTS_LINKS = ["docs/ARCHITECTURE.md", "docs/GLOSSARY.md"]

GLOSSARY_TERMS = [
    "family",
    "member",
    "tools",
    "spices",
    "modified",
    "family members",
    "list_type",
    "shopping",
    "chores",
    "other",
    "task list",
    "task item",
    "invite code",
]

# (label, regex) each must match somewhere in AGENTS.md.
AGENTS_PHRASES = [
    ("family_id", r"\bfamily_id\b"),
    ("require_family", r"\brequire_family\b"),
    ("create_all", r"\bcreate_all\b"),
    ("ALTER TABLE", r"\bALTER TABLE\b"),
    ("secret_key", r"\bsecret_key\b"),
    ("assigned_to", r"\bassigned_to\b"),
    ("list_type", r"\blist_type\b"),
    ("shopping", r"`shopping`"),
    ("chores", r"`chores`"),
    ("other", r"`other`"),
    ("logs/app.log", r"logs/app\.log"),
    ("test command", r"python3 -m unittest discover -s tests -v"),
    ("docs/specs", r"docs/specs/"),
]

# Case-sensitive on purpose: `secret_key` (lowercase) must stay mentionable.
BANNED_SECRET_TOKENS = [
    r"\bSECRET_KEY\b",
    r"os\.environ",
    r"\bgetenv\b",
    r"\benviron\b",
    r"(?<!\w)\.env\b",  # also config/.env, ./.env; not os.environ
    r"dotenv",  # python-dotenv, load_dotenv
    r"\bBaseSettings\b",
]

CLAUDE_MD_MAX_LINES = 10
CLAUDE_MD_MAX_CHARS = 1000

LINK_RE = re.compile(r"\[[^\]\n]*\]\(([^)\s]+)(?:\s+\"[^\"]*\")?\)")
# A reference definition: `[label]: target`.
REF_DEF_RE = re.compile(r"^ {0,3}\[([^\]\n]+)\]:\s*<?([^\s>]+)>?")
# A reference use: `[text][label]`, `[label][]` or the shortcut `[label]`.
REF_USE_RE = re.compile(r"\[([^\]\n]+)\]\[([^\]\n]*)\]")
REF_SHORTCUT_RE = re.compile(r"\[([^\]\n]+)\](?![\[(:])")
CODE_SPAN_RE = re.compile(r"(`+)[^`\n]*?\1")
SCHEME_RE = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.-]*:")


def _read(root, rel):
    return (Path(root) / rel).read_text(encoding="utf-8")


def _prose_lines(text):
    """(lineno, line) for each line outside a fenced code block."""
    in_fence = False
    for lineno, line in enumerate(text.splitlines(), 1):
        if line.lstrip().startswith("```"):
            in_fence = not in_fence
            continue
        if not in_fence:
            yield lineno, line


def _label(label):
    return " ".join(label.lower().split())


def _link_targets(text):
    """(lineno, target) of every link a reader sees: inline links, and reference
    definitions that some `[text][label]` or `[label]` uses. Fenced blocks and
    inline code spans are examples, not links; an unused definition renders
    nothing."""
    found = []
    defs = {}
    uses = set()
    for lineno, line in _prose_lines(text):
        m = REF_DEF_RE.match(line)
        if m:
            defs.setdefault(_label(m.group(1)), (lineno, m.group(2)))
            continue
        line = CODE_SPAN_RE.sub("", line)
        found.extend((lineno, t) for t in LINK_RE.findall(line))
        rest = LINK_RE.sub("", line)
        for body, label in REF_USE_RE.findall(rest):
            uses.add(_label(label or body))
        rest = REF_USE_RE.sub("", rest)
        uses.update(_label(label) for label in REF_SHORTCUT_RE.findall(rest))
    found.extend(defs[label] for label in uses if label in defs)
    return sorted(found)


def _relative_links(root, rel):
    """(lineno, target, resolved path) of each link in `rel` that points into
    the repo: external and anchor-only targets are skipped, `./` and `..`
    are normalised, the fragment is dropped."""
    path = Path(root) / rel
    for lineno, target in _link_targets(path.read_text(encoding="utf-8")):
        if SCHEME_RE.match(target) or target.startswith("#"):
            continue
        target = target.split("#", 1)[0]
        if target:
            yield lineno, target, Path(os.path.normpath(path.parent / target))


def _links_file(root, rel, wanted):
    """True when `rel` has a rendered link that resolves to the file `wanted`."""
    want = Path(os.path.normpath(Path(root) / wanted))
    return want.is_file() and any(
        resolved == want for _, _, resolved in _relative_links(root, rel)
    )


def _section(text, level, title):
    """Body of the `#`*level heading `title` (outside fences) up to the next
    heading of the same or a higher level; None when there is no such heading."""
    body = None
    for _, line in _prose_lines(text):
        m = re.match(r"^(#{1,6})\s+(.+?)\s*#*\s*$", line)
        if m and body is None:
            if len(m.group(1)) == level and m.group(2) == title:
                body = []
            continue
        if m and body is not None and len(m.group(1)) <= level:
            break
        if body is not None:
            body.append(line)
    return None if body is None else "\n".join(body)


def check_files_exist(root):
    return [
        "missing file: " + rel
        for rel in REQUIRED_FILES
        if not (Path(root) / rel).is_file()
    ]


def check_agents_phrases(root):
    path = Path(root) / "AGENTS.md"
    if not path.is_file():
        return []  # reported by check_files_exist
    text = path.read_text(encoding="utf-8")
    return [
        "AGENTS.md lacks required phrase: " + label
        for label, rx in AGENTS_PHRASES
        if not re.search(rx, text)
    ]


def _called_name(node):
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    return None


def _session_secret_lines(code):
    """(first, last) line of the SessionMiddleware call that passes a string
    literal as `secret_key`, read from the parsed code (a comment, a string or
    another call does not count); None when there is no such call."""
    for node in ast.walk(ast.parse(code)):
        if not isinstance(node, ast.Call):
            continue
        if "SessionMiddleware" not in [_called_name(n) for n in [node.func] + node.args[:1]]:
            continue
        for kw in node.keywords:
            v = kw.value
            if (
                kw.arg == "secret_key"
                and isinstance(v, ast.Constant)
                and isinstance(v.value, str)
                and v.value
            ):
                return node.lineno, node.end_lineno
    return None


def check_secret(root):
    """AGENTS.md owns the session-secret fact; it must match app/main.py."""
    agents = Path(root) / "AGENTS.md"
    main = Path(root) / "app" / "main.py"
    if not agents.is_file() or not main.is_file():
        return []
    try:
        lines = _session_secret_lines(main.read_text(encoding="utf-8"))
    except SyntaxError as exc:
        return ["cannot parse app/main.py: %s" % exc]
    body = _section(agents.read_text(encoding="utf-8"), 2, SECRET_HEADING)
    if body is None:
        return ["AGENTS.md has no '## %s' section" % SECRET_HEADING]
    says_hardcoded = re.search(r"\bhard-coded\b", body)
    problems = []
    if lines and not says_hardcoded:
        problems.append("AGENTS.md does not say the session secret is hard-coded")
    if says_hardcoded and not lines:
        problems.append(
            "AGENTS.md says the secret is hard-coded but app/main.py has no literal secret_key"
        )
    if lines:
        cites = [int(n) for n in re.findall(r"app/main\.py:(\d+)", body)]
        if not any(lines[0] <= n <= lines[1] for n in cites):
            problems.append(
                "AGENTS.md does not cite the SessionMiddleware call at app/main.py:%d" % lines[0]
            )
    return problems


def check_secret_owner(root):
    """Only AGENTS.md states the secret fact. Another doc may mention the
    secret only to point at AGENTS.md, and ARCHITECTURE.md must do so."""
    problems = []
    for rel in SECRET_DOCS:
        if rel == "AGENTS.md" or not (Path(root) / rel).is_file():
            continue
        pointers = 0
        for line in _read(root, rel).splitlines():
            if not re.search(r"\bsecret\b", line, re.I):
                continue
            if re.search(r"hard-?coded|secret_key|literal|main\.py:\d", line, re.I) or "AGENTS.md" not in line:
                problems.append("%s restates the session secret instead of pointing to AGENTS.md" % rel)
            else:
                pointers += 1
        if rel == "docs/ARCHITECTURE.md" and not pointers:
            problems.append("%s does not point to AGENTS.md for the session secret" % rel)
    return problems


def check_banned_tokens(root):
    """No doc that talks about the secret may invent a configuration path."""
    problems = []
    for rel in SECRET_DOCS:
        path = Path(root) / rel
        if not path.is_file():
            continue
        text = path.read_text(encoding="utf-8")
        for rx in BANNED_SECRET_TOKENS:
            if re.search(rx, text):
                problems.append("%s has banned secret token: %s" % (rel, rx))
    return problems


def _imports_schemas(tree):
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                parts = alias.name.split(".")
                if parts[-1] == "schemas":
                    return True
        elif isinstance(node, ast.ImportFrom):
            parts = (node.module or "").split(".")
            if parts[-1] == "schemas":
                return True  # from app.schemas / from .schemas / from ..schemas
            if any(alias.name == "schemas" for alias in node.names):
                return True  # from . import schemas / from app import schemas
    return False


def check_schemas_unused(root):
    app = Path(root) / "app"
    problems = []
    if app.is_dir():
        for py in sorted(app.rglob("*.py")):
            try:
                tree = ast.parse(py.read_text(encoding="utf-8"), filename=str(py))
            except SyntaxError as exc:
                problems.append("cannot parse %s: %s" % (py.relative_to(root), exc))
                continue
            if _imports_schemas(tree):
                problems.append("%s imports schemas" % py.relative_to(root))
    agents = Path(root) / "AGENTS.md"
    if agents.is_file():
        lines = [
            ln
            for ln in agents.read_text(encoding="utf-8").splitlines()
            if "app/schemas.py" in ln
        ]
        if not any(re.search(r"\bunused\b", ln) for ln in lines):
            problems.append("AGENTS.md has no line saying app/schemas.py is unused")
    return problems


def check_claude_md(root):
    path = Path(root) / "CLAUDE.md"
    if not path.is_file():
        return []
    text = path.read_text(encoding="utf-8")
    problems = []
    if len(text.splitlines()) > CLAUDE_MD_MAX_LINES or len(text) > CLAUDE_MD_MAX_CHARS:
        problems.append("CLAUDE.md is too long: it must only point to AGENTS.md")
    if not _links_file(root, "CLAUDE.md", "AGENTS.md"):
        problems.append("CLAUDE.md does not link AGENTS.md")
    return problems


def check_links(root):
    """Every rendered link in LINK_FILES that points at the repo must name an
    existing file (a directory does not count)."""
    problems = []
    for rel in LINK_FILES:
        if not (Path(root) / rel).is_file():
            continue
        for lineno, target, resolved in _relative_links(root, rel):
            if not resolved.is_file():
                problems.append("%s:%d broken link: %s" % (rel, lineno, target))
    return problems


def check_readme_links_agents(root):
    if not (Path(root) / "README.md").is_file():
        return []
    if not _links_file(root, "README.md", "AGENTS.md"):
        return ["README.md does not link AGENTS.md"]
    return []


def check_agents_tenancy_rule(root):
    path = Path(root) / "AGENTS.md"
    if not path.is_file():
        return []
    body = _section(path.read_text(encoding="utf-8"), 2, TENANCY_HEADING)
    if body is None:
        return ["AGENTS.md has no '## %s' section" % TENANCY_HEADING]
    body = " ".join(body.split())
    return [
        "AGENTS.md tenancy rule lacks: " + label
        for label, rx in TENANCY_RULES
        if not re.search(rx, body, re.I)
    ]


def check_specs_readme(root):
    path = Path(root) / "docs" / "specs" / "README.md"
    if not path.is_file():
        return []
    text = path.read_text(encoding="utf-8")
    problems = []
    intro = re.split(r"^## ", text, maxsplit=1, flags=re.M)[0]
    for label, rx in SPECS_INTRO:
        if not re.search(rx, intro):
            problems.append("docs/specs/README.md intro lacks: " + label)
    naming = _section(text, 2, SPECS_HEADING)
    if naming is None:
        problems.append("docs/specs/README.md has no '## %s' section" % SPECS_HEADING)
        naming = ""
    for label, rx in SPECS_NAMING:
        if not re.search(rx, naming):
            problems.append("docs/specs/README.md Naming section lacks: " + label)
    return problems


def check_architecture_headings(root):
    path = Path(root) / "docs" / "ARCHITECTURE.md"
    if not path.is_file():
        return []
    text = path.read_text(encoding="utf-8")
    return [
        "ARCHITECTURE.md has no '## %s' heading" % h
        for h in ARCHITECTURE_HEADINGS
        if _section(text, 2, h) is None
    ]


def modules_missing(root):
    """Modules found by globbing app/*.py and app/routers/*.py that the
    architecture doc does not name by exact path (so app/auth.py does not
    cover app/routers/auth.py, and a common-word stem in prose covers nothing)."""
    arch = Path(root) / "docs" / "ARCHITECTURE.md"
    if not arch.is_file():
        return []
    text = arch.read_text(encoding="utf-8")
    missing = []
    for pattern in ("app/*.py", "app/routers/*.py"):
        for py in sorted(Path(root).glob(pattern)):
            if py.name == "__init__.py":
                continue
            rel = py.relative_to(root).as_posix()
            if not re.search(r"(?<![\w/.~-])" + re.escape(rel) + r"(?![\w~-]|\.\w)", text):
                missing.append(rel)
    return missing


def models_missing(root):
    """Classes declared `class X(Base)` in app/models.py that the architecture
    doc does not name as an exact backticked token."""
    arch = Path(root) / "docs" / "ARCHITECTURE.md"
    models = Path(root) / "app" / "models.py"
    if not arch.is_file() or not models.is_file():
        return []
    text = arch.read_text(encoding="utf-8")
    tree = ast.parse(models.read_text(encoding="utf-8"), filename=str(models))
    names = [
        node.name
        for node in tree.body
        if isinstance(node, ast.ClassDef)
        and any(isinstance(b, ast.Name) and b.id == "Base" for b in node.bases)
    ]
    return [n for n in names if "`" + n + "`" not in text]


HEADING_RE = re.compile(r"^#{1,6}\s+(.+?)\s*#*\s*$")
BOLD_TERM_RE = re.compile(r"^\s*(?:[-*]\s+)?\*\*([^*\n]+?)\*\*")


def _entry_names(text):
    names = set()
    in_fence = False
    for line in text.splitlines():
        if line.lstrip().startswith("```"):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        m = HEADING_RE.match(line) or BOLD_TERM_RE.match(line)
        if m:
            names.add(m.group(1).strip().strip("`").rstrip(":").strip().lower())
    return names


def terms_missing(root):
    """Glossary terms that are not an entry name (a heading or a leading bold
    term), compared exactly: a word inside another entry does not count."""
    path = Path(root) / "docs" / "GLOSSARY.md"
    if not path.is_file():
        return []
    names = _entry_names(path.read_text(encoding="utf-8"))
    return [t for t in GLOSSARY_TERMS if t not in names]


def check_modules(root):
    return ["ARCHITECTURE.md does not name module: " + m for m in modules_missing(root)]


def check_models(root):
    return [
        "ARCHITECTURE.md does not name model as `%s`" % m for m in models_missing(root)
    ]


def check_glossary(root):
    return ["GLOSSARY.md has no entry for term: " + t for t in terms_missing(root)]


def schemas_unused_line(root):
    """True when a line of ARCHITECTURE.md names app/schemas.py and says unused."""
    arch = Path(root) / "docs" / "ARCHITECTURE.md"
    if not arch.is_file():
        return True
    lines = [
        ln
        for ln in arch.read_text(encoding="utf-8").splitlines()
        if "app/schemas.py" in ln
    ]
    return any(re.search(r"\bunused\b", ln) for ln in lines)


def check_architecture_schemas(root):
    if schemas_unused_line(root):
        return []
    return ["ARCHITECTURE.md has no line saying app/schemas.py is unused"]


def check_agents_links_docs(root):
    path = Path(root) / "AGENTS.md"
    if not path.is_file():
        return []
    return [
        "AGENTS.md does not link " + t
        for t in AGENTS_LINKS
        if not _links_file(root, "AGENTS.md", t)
    ]


CHECKS = [
    check_files_exist,
    check_agents_phrases,
    check_secret,
    check_secret_owner,
    check_banned_tokens,
    check_modules,
    check_models,
    check_glossary,
    check_architecture_schemas,
    check_agents_links_docs,
    check_agents_tenancy_rule,
    check_specs_readme,
    check_architecture_headings,
    check_schemas_unused,
    check_claude_md,
    check_links,
    check_readme_links_agents,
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
        # The whole tree, so a link to any file a later change adds still resolves.
        shutil.copytree(
            REAL_ROOT,
            self.root,
            dirs_exist_ok=True,
            ignore=shutil.ignore_patterns(
                ".git", "__pycache__", "venv", ".venv", "node_modules", "*.db", "logs"
            ),
        )

    def edit(self, rel, fn):
        """Apply `fn` to a file; a no-op edit fails, so a negative case always
        contains the input it names."""
        path = self.root / rel
        before = path.read_text(encoding="utf-8")
        after = fn(before)
        self.assertNotEqual(before, after, "edit of %s changed nothing" % rel)
        path.write_text(after, encoding="utf-8")

    def test_copy_is_clean(self):
        self.assertEqual(run_all(self.root), [])

    def test_missing_file(self):
        (self.root / "CLAUDE.md").unlink()
        self.assertIn("missing file: CLAUDE.md", check_files_exist(self.root))

    def test_removed_phrase(self):
        self.edit("AGENTS.md", lambda t: t.replace("ALTER TABLE", "change the table"))
        self.assertEqual(
            check_agents_phrases(self.root), ["AGENTS.md lacks required phrase: ALTER TABLE"]
        )

    def test_broken_link(self):
        self.edit("AGENTS.md", lambda t: t + "\nSee [gone](docs/nope.md).\n")
        problems = check_links(self.root)
        self.assertEqual(len(problems), 1)
        self.assertIn("docs/nope.md", problems[0])

    def test_broken_link_in_each_linked_file(self):
        files = [
            "CLAUDE.md",
            "README.md",
            "docs/ARCHITECTURE.md",
            "docs/GLOSSARY.md",
            "docs/specs/README.md",
        ]
        for rel in files:
            self.edit(rel, lambda t: t + "\n[x](missing-target.md)\n")
        self.assertEqual(len(check_links(self.root)), len(files))

    def test_broken_reference_link_definition(self):
        self.edit("AGENTS.md", lambda t: t + "\nSee [tasks][t].\n\n[t]: docs/gone.md\n")
        problems = check_links(self.root)
        self.assertEqual(len(problems), 1)
        self.assertIn("docs/gone.md", problems[0])

    def test_reference_link_definition_is_checked_in_each_linked_file(self):
        for rel in LINK_FILES:
            self.edit(rel, lambda t: t + "\nSee [x][ref].\n\n[ref]: <missing-target.md> \"title\"\n")
        self.assertEqual(len(check_links(self.root)), len(LINK_FILES))

    def test_reference_forms_are_checked(self):
        forms = [
            "See [a][ref].\n\n[ref]: missing.md\n",
            "See [ref][].\n\n[ref]: missing.md\n",
            "See [ref].\n\n[ref]: missing.md\n",
            "See [a][REF].\n\n[ ref ]: missing.md\n",
            "See [a](./docs/../missing.md).\n",
            "See [a](missing.md#frag).\n",
        ]
        for form in forms:
            with self.subTest(form=form):
                shutil.copy2(REAL_ROOT / "docs" / "GLOSSARY.md", self.root / "docs" / "GLOSSARY.md")
                self.edit("docs/GLOSSARY.md", lambda t: t + "\n" + form)
                self.assertEqual(len(check_links(self.root)), 1)

    def test_unused_reference_definition_and_code_span_render_no_link(self):
        self.edit(
            "docs/GLOSSARY.md",
            lambda t: t + "\nWrite `[x](nope.md)` or `[y][z]`.\n\n[unused]: nope.md\n",
        )
        self.assertEqual(check_links(self.root), [])

    def test_dot_and_dotdot_targets_resolve(self):
        self.edit("docs/GLOSSARY.md", lambda t: t + "\n[a](./GLOSSARY.md) [b](../AGENTS.md) [c](specs/../ARCHITECTURE.md)\n")
        self.assertEqual(check_links(self.root), [])

    def test_link_to_directory_is_broken(self):
        self.edit("AGENTS.md", lambda t: t + "\nSee [dir](docs/specs).\n")
        self.assertEqual(len(check_links(self.root)), 1)

    def test_links_in_fenced_example_are_not_checked(self):
        self.edit("AGENTS.md", lambda t: t + "\n```md\n[x](nope.md)\n[y]: nope.md\n```\n")
        self.assertEqual(check_links(self.root), [])

    def test_link_to_planned_doc_resolves_once_it_exists(self):
        self.edit("AGENTS.md", lambda t: t + "\nSee [new](docs/NEW.md).\n")
        self.assertEqual(len(check_links(self.root)), 1)
        (self.root / "docs" / "NEW.md").write_text("# New\n", encoding="utf-8")
        self.assertEqual(check_links(self.root), [])

    def test_external_and_anchor_links_are_ignored(self):
        self.edit("AGENTS.md", lambda t: t + "\n[a](https://example.com) [b](#top)\n")
        self.assertEqual(check_links(self.root), [])

    def test_readme_pointer_only_in_code_example(self):
        self.edit(
            "README.md",
            lambda t: t.replace("[AGENTS.md](AGENTS.md)", "AGENTS.md")
            + "\n```md\n[AGENTS.md](AGENTS.md)\n```\n",
        )
        self.assertEqual(
            check_readme_links_agents(self.root), ["README.md does not link AGENTS.md"]
        )

    def test_readme_agents_link_by_reference_definition(self):
        self.edit(
            "README.md",
            lambda t: t.replace("[AGENTS.md](AGENTS.md)", "[AGENTS.md][a]") + "\n[a]: AGENTS.md\n",
        )
        self.assertEqual(check_readme_links_agents(self.root), [])

    def test_readme_without_agents_link(self):
        self.edit("README.md", lambda t: t.replace("(AGENTS.md)", "(CLAUDE.md)"))
        self.assertEqual(
            check_readme_links_agents(self.root), ["README.md does not link AGENTS.md"]
        )

    def test_stale_hardcoded_note(self):
        # The code moves the secret out of the source; the note must go too.
        self.edit(
            "app/main.py",
            lambda t: re.sub(r"secret_key\s*=\s*[\"'][^\"']+[\"']", "secret_key=get_secret()", t),
        )
        self.assertTrue(any("hard-coded" in p for p in check_secret(self.root)))

    def test_commented_out_literal_does_not_count(self):
        # The old line stays behind as a comment; the code has no literal.
        self.edit(
            "app/main.py",
            lambda t: re.sub(
                r"^(.*secret_key\s*=\s*[\"'][^\"']+[\"'].*)$",
                r"# \1\napp.add_middleware(SessionMiddleware, secret_key=get_secret())",
                t,
                flags=re.M,
            ),
        )
        self.assertIn("# app.add_middleware", (self.root / "app" / "main.py").read_text(encoding="utf-8"))
        self.assertTrue(any("hard-coded" in p for p in check_secret(self.root)))

    def test_literal_in_string_or_other_name_does_not_count(self):
        (self.root / "app" / "main.py").write_text(
            'note = "secret_key=\'abc\'"\nother_key = "abc"\n', encoding="utf-8"
        )
        self.assertTrue(any("hard-coded" in p for p in check_secret(self.root)))

    def test_missing_hardcoded_note(self):
        self.edit("AGENTS.md", lambda t: t.replace("hard-coded", "fixed"))
        self.assertTrue(any("hard-coded" in p for p in check_secret(self.root)))

    def test_banned_secret_tokens_in_each_doc(self):
        for rel in SECRET_DOCS:
            for token in [
                "SECRET_KEY",
                "os.environ",
                "getenv",
                "environ",
                ".env",
                "config/.env",
                "./.env",
                "settings/.env.local",
                "BaseSettings",
                "python-dotenv",
                "load_dotenv()",
            ]:
                with self.subTest(doc=rel, token=token):
                    for doc in SECRET_DOCS:
                        shutil.copy2(REAL_ROOT / doc, self.root / doc)
                    self.edit(rel, lambda t: t + "\nSet " + token + " to configure it.\n")
                    problems = check_banned_tokens(self.root)
                    # "os.environ" also trips the bare `environ` pattern.
                    self.assertGreaterEqual(len(problems), 1)
                    for problem in problems:
                        self.assertTrue(problem.startswith(rel + " has banned secret token"))

    def test_secret_key_literal_in_another_call_does_not_count(self):
        # A literal secret_key on a call that is not SessionMiddleware is not
        # the session secret.
        self.edit(
            "app/main.py",
            lambda t: re.sub(
                r"app\.add_middleware\(SessionMiddleware, secret_key=[\"'][^\"']+[\"']\)",
                "app.add_middleware(SessionMiddleware, secret_key=get_secret())\nother(secret_key=\"abc\")",
                t,
            ),
        )
        self.assertIn('other(secret_key="abc")', (self.root / "app" / "main.py").read_text(encoding="utf-8"))
        self.assertTrue(any("no literal" in p for p in check_secret(self.root)))

    def test_secret_citation_must_point_at_the_session_middleware_call(self):
        self.edit("AGENTS.md", lambda t: t.replace("app/main.py:52", "app/main.py:7"))
        self.assertEqual(
            check_secret(self.root),
            ["AGENTS.md does not cite the SessionMiddleware call at app/main.py:52"],
        )

    def test_secret_note_only_in_other_section_does_not_count(self):
        self.edit("AGENTS.md", lambda t: t.replace("## Session secret", "## Cookies"))
        self.assertEqual(check_secret(self.root), ["AGENTS.md has no '## Session secret' section"])

    def test_secret_restated_in_architecture(self):
        self.edit(
            "docs/ARCHITECTURE.md",
            lambda t: t + "\nThe session secret is hard-coded in `app/main.py:52`.\n",
        )
        self.assertEqual(
            check_secret_owner(self.root),
            ["docs/ARCHITECTURE.md restates the session secret instead of pointing to AGENTS.md"],
        )

    def test_secret_in_other_docs_without_pointer(self):
        for rel in ["docs/GLOSSARY.md", "docs/specs/README.md"]:
            self.edit(rel, lambda t: t + "\nThe session secret is a string.\n")
        self.assertEqual(
            sorted(check_secret_owner(self.root)),
            [
                "docs/GLOSSARY.md restates the session secret instead of pointing to AGENTS.md",
                "docs/specs/README.md restates the session secret instead of pointing to AGENTS.md",
            ],
        )

    def test_architecture_without_secret_pointer(self):
        self.edit(
            "docs/ARCHITECTURE.md",
            lambda t: t.replace(
                " The session secret is covered in `AGENTS.md`, not here; `tests/test_agent_docs.py` checks that note against `app/main.py`.",
                "",
            ),
        )
        self.assertEqual(
            check_secret_owner(self.root),
            ["docs/ARCHITECTURE.md does not point to AGENTS.md for the session secret"],
        )

    def test_os_environ_is_not_mistaken_for_dotenv(self):
        self.edit("docs/specs/README.md", lambda t: t + "\nUse os.environ.\n")
        rxs = [p.rsplit(": ", 1)[1] for p in check_banned_tokens(self.root)]
        self.assertNotIn(r"(?<!\w)\.env\b", rxs)

    def test_secret_key_lowercase_and_environment_word_are_allowed(self):
        for rel in SECRET_DOCS:
            self.edit(rel, lambda t: t + "\nThe environment is not used for secret_key.\n")
        self.assertEqual(check_secret(self.root), [])
        self.assertEqual(check_banned_tokens(self.root), [])

    def test_module_whose_stem_is_in_prose_is_missing(self):
        # "family" and "dashboard" are ordinary words the doc already uses.
        for rel in ["app/routers/family.py", "app/routers/dashboard.py", "app/schemas_x.py"]:
            (self.root / rel).write_text("", encoding="utf-8")
        self.assertEqual(
            modules_missing(self.root),
            ["app/schemas_x.py", "app/routers/dashboard.py", "app/routers/family.py"],
        )

    def test_router_auth_missing_when_only_app_auth_is_named(self):
        self.edit("docs/ARCHITECTURE.md", lambda t: t.replace("app/routers/auth.py", "the auth router"))
        self.assertEqual(modules_missing(self.root), ["app/routers/auth.py"])

    def test_app_auth_missing_when_only_router_auth_is_named(self):
        self.edit(
            "docs/ARCHITECTURE.md",
            lambda t: re.sub(r"(?<!routers/)app/auth\.py", "the auth helpers", t),
        )
        self.assertEqual(modules_missing(self.root), ["app/auth.py"])

    def test_module_path_inside_longer_name_does_not_count(self):
        (self.root / "app" / "extra.py").write_text("", encoding="utf-8")
        self.edit(
            "docs/ARCHITECTURE.md",
            lambda t: t + "\nSee `myapp/extra.py`, app/extra.pyc and app/extra.py.bak.\n",
        )
        self.assertEqual(modules_missing(self.root), ["app/extra.py"])

    def test_backup_file_names_do_not_count(self):
        (self.root / "app" / "extra.py").write_text("", encoding="utf-8")
        for suffix in [".bak", ".orig", ".py~", "-old", ".pyc", ".save"]:
            with self.subTest(suffix=suffix):
                shutil.copy2(REAL_ROOT / "docs" / "ARCHITECTURE.md", self.root / "docs" / "ARCHITECTURE.md")
                name = "app/extra.py" + suffix
                self.edit("docs/ARCHITECTURE.md", lambda t: t + "\nBackup: `" + name + "`.\n")
                self.assertEqual(modules_missing(self.root), ["app/extra.py"])

    def test_module_path_before_sentence_end_counts(self):
        (self.root / "app" / "extra.py").write_text("", encoding="utf-8")
        self.edit("docs/ARCHITECTURE.md", lambda t: t + "\nSee app/extra.py. Also (app/extra.py).\n")
        self.assertEqual(modules_missing(self.root), [])

    def test_model_named_only_in_prose_is_missing(self):
        self.edit("docs/ARCHITECTURE.md", lambda t: t.replace("`Spice`", "Spice"))
        self.assertEqual(models_missing(self.root), ["Spice"])

    def test_new_model_is_missing_until_backticked(self):
        self.edit("app/models.py", lambda t: t + "\n\nclass Widget(Base):\n    pass\n")
        self.assertEqual(models_missing(self.root), ["Widget"])
        self.edit("docs/ARCHITECTURE.md", lambda t: t + "\nA Widget is a thing.\n")
        self.assertEqual(models_missing(self.root), ["Widget"])
        self.edit("docs/ARCHITECTURE.md", lambda t: t + "\nThe `Widget` model.\n")
        self.assertEqual(models_missing(self.root), [])

    def test_glossary_term_missing_while_word_is_in_another_entry(self):
        self.edit(
            "docs/GLOSSARY.md",
            lambda t: t.replace("### member\n", "").replace(
                "### other\n", "### another\n\nNot the term, but contains it: another one.\n"
            ),
        )
        self.assertEqual(terms_missing(self.root), ["member", "other"])
        # The fixture holds each stated input: `other` only inside the entry
        # name `another`, and `member` still inside `family members`.
        text = (self.root / "docs" / "GLOSSARY.md").read_text(encoding="utf-8")
        self.assertIn("### another\n", text)
        self.assertNotIn("### other\n", text)
        self.assertNotIn("### member\n", text)
        self.assertIn("### family members\n", text)
        self.assertIn("other", "another")

    def test_glossary_every_term_is_checked(self):
        for term in GLOSSARY_TERMS:
            with self.subTest(term=term):
                shutil.copy2(REAL_ROOT / "docs" / "GLOSSARY.md", self.root / "docs" / "GLOSSARY.md")
                self.edit(
                    "docs/GLOSSARY.md",
                    lambda t: re.sub(r"^### " + re.escape(term) + r"\n", "", t, flags=re.M),
                )
                self.assertEqual(terms_missing(self.root), [term])

    def test_glossary_accepts_bold_lead_but_not_bold_in_prose(self):
        self.edit("docs/GLOSSARY.md", lambda t: t.replace("### member\n", "**Member**: a user.\n"))
        self.assertEqual(terms_missing(self.root), [])
        self.edit("docs/GLOSSARY.md", lambda t: t.replace("**Member**: a user.\n", "Some **member** text.\n"))
        self.assertEqual(terms_missing(self.root), ["member"])

    def test_schemas_unused_line_removed_from_architecture(self):
        self.edit("docs/ARCHITECTURE.md", lambda t: t.replace("it is unused", "it is used"))
        self.assertEqual(
            check_architecture_schemas(self.root),
            ["ARCHITECTURE.md has no line saying app/schemas.py is unused"],
        )

    def test_agents_doc_links_only_in_code_example(self):
        def move(t):
            lines = [ln for ln in t.splitlines() if "docs/ARCHITECTURE.md" not in ln]
            return "\n".join(lines) + "\n\n```md\n[a](docs/ARCHITECTURE.md) [g](docs/GLOSSARY.md)\n```\n"

        self.edit("AGENTS.md", move)
        self.assertEqual(
            check_agents_links_docs(self.root),
            ["AGENTS.md does not link docs/ARCHITECTURE.md", "AGENTS.md does not link docs/GLOSSARY.md"],
        )

    def test_agents_doc_links_by_reference_definition_count(self):
        def refs(t):
            t = t.replace("[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)", "[arch][a]")
            t = t.replace("[docs/GLOSSARY.md](docs/GLOSSARY.md)", "[gloss]")
            return t + "\n[a]: docs/ARCHITECTURE.md\n[gloss]: ./docs/GLOSSARY.md\n"

        self.edit("AGENTS.md", refs)
        self.assertEqual(check_agents_links_docs(self.root), [])
        self.assertEqual(check_links(self.root), [])

    def test_agents_doc_link_to_missing_target_is_not_a_link(self):
        (self.root / "docs" / "GLOSSARY.md").unlink()
        self.assertEqual(
            check_agents_links_docs(self.root), ["AGENTS.md does not link docs/GLOSSARY.md"]
        )

    def test_claude_md_link_only_in_code_example(self):
        (self.root / "CLAUDE.md").write_text(
            "# CLAUDE.md\n\n```md\n[AGENTS.md](AGENTS.md)\n```\n", encoding="utf-8"
        )
        self.assertEqual(check_claude_md(self.root), ["CLAUDE.md does not link AGENTS.md"])

    def test_agents_without_doc_links(self):
        self.edit("AGENTS.md", lambda t: t.replace("(docs/GLOSSARY.md)", "(docs/specs/README.md)"))
        self.assertEqual(
            check_agents_links_docs(self.root), ["AGENTS.md does not link docs/GLOSSARY.md"]
        )

    def test_schemas_import_in_every_form(self):
        forms = [
            "from app.schemas import X",
            "import app.schemas",
            "import app.schemas as s",
            "from .schemas import X",
            "from . import schemas",
            "from .. import schemas",
            "from ..schemas import X",
            "from app import schemas",
            "import schemas",
        ]
        target = self.root / "app" / "routers" / "zz_probe.py"
        for form in forms:
            with self.subTest(form=form):
                target.write_text(form + "\n", encoding="utf-8")
                problems = check_schemas_unused(self.root)
                self.assertEqual(problems, ["app/routers/zz_probe.py imports schemas"])
        target.write_text("from app.models import Recipe\nimport app.main\n", encoding="utf-8")
        self.assertEqual(check_schemas_unused(self.root), [])

    def test_schemas_note_removed(self):
        self.edit("AGENTS.md", lambda t: t.replace("it is unused", "it is used"))
        self.assertEqual(
            check_schemas_unused(self.root),
            ["AGENTS.md has no line saying app/schemas.py is unused"],
        )

    def test_tenancy_rule_removed_while_keywords_remain(self):
        def drop(t):
            lines = [ln for ln in t.splitlines() if not ln.startswith("Every read or write")]
            return "\n".join(lines) + "\n"

        self.edit("AGENTS.md", drop)
        self.assertEqual(check_agents_phrases(self.root), [])
        self.assertEqual(
            check_agents_tenancy_rule(self.root),
            [
                "AGENTS.md tenancy rule lacks: rule statement",
                "AGENTS.md tenancy rule lacks: no access by id alone",
            ],
        )
        self.edit("AGENTS.md", lambda t: t.replace("## Tenancy rule", "## Isolation"))
        self.assertEqual(check_agents_tenancy_rule(self.root), ["AGENTS.md has no '## Tenancy rule' section"])

    def test_tenancy_rule_negated_or_scattered_words_do_not_count(self):
        scattered = (
            "## Tenancy rule\n\nRecipes are read or write things. The family_id column exists. "
            "Look up one by id alone sometimes.\n"
        )
        self.edit("AGENTS.md", lambda t: re.sub(r"## Tenancy rule\n.*?(?=\n## Schema)", scattered, t, flags=re.S))
        self.assertEqual(
            [p.split("lacks: ")[1] for p in check_agents_tenancy_rule(self.root)],
            [label for label, _ in TENANCY_RULES],
        )

    def test_each_tenancy_bullet_is_required(self):
        for label, marker in [
            ("child rows through a filtered parent", "- Child rows"),
            ("dashboard resolves the user by hand", "- The dashboard"),
            ("family routes use get_current_user", "- The family routes"),
            ("assigned_to gap", "- Known gap"),
        ]:
            with self.subTest(label=label):
                shutil.copy2(REAL_ROOT / "AGENTS.md", self.root / "AGENTS.md")
                self.edit(
                    "AGENTS.md",
                    lambda t: "\n".join(ln for ln in t.splitlines() if not ln.startswith(marker)) + "\n",
                )
                self.assertEqual(
                    check_agents_tenancy_rule(self.root), ["AGENTS.md tenancy rule lacks: " + label]
                )

    def test_placeholder_specs_readme(self):
        (self.root / "docs" / "specs" / "README.md").write_text("# Specs\n", encoding="utf-8")
        self.assertEqual(check_links(self.root), [])
        self.assertEqual(
            check_specs_readme(self.root),
            [
                "docs/specs/README.md intro lacks: home for specs",
                "docs/specs/README.md intro lacks: location docs/specs/",
                "docs/specs/README.md has no '## Naming' section",
                "docs/specs/README.md Naming section lacks: file name pattern",
            ],
        )

    def test_specs_naming_moved_outside_naming_section(self):
        self.edit(
            "docs/specs/README.md",
            lambda t: t.replace("## Naming", "## Other") + "\nSeen: `YYYY-MM-DD-short-topic.md`.\n",
        )
        self.assertEqual(
            check_specs_readme(self.root),
            [
                "docs/specs/README.md has no '## Naming' section",
                "docs/specs/README.md Naming section lacks: file name pattern",
            ],
        )

    def test_architecture_headings_turned_into_paragraphs(self):
        self.edit("docs/ARCHITECTURE.md", lambda t: t.replace("## Request flow", "Request flow"))
        self.edit("docs/ARCHITECTURE.md", lambda t: t.replace("## Scraper pipeline", "### Scraper pipeline"))
        self.assertEqual(
            check_architecture_headings(self.root),
            [
                "ARCHITECTURE.md has no '## Request flow' heading",
                "ARCHITECTURE.md has no '## Scraper pipeline' heading",
            ],
        )

    def test_architecture_heading_only_in_code_fence(self):
        self.edit(
            "docs/ARCHITECTURE.md",
            lambda t: t.replace("## Tasks\n", "```\n## Tasks\n```\n"),
        )
        self.assertEqual(
            check_architecture_headings(self.root), ["ARCHITECTURE.md has no '## Tasks' heading"]
        )

    def test_overlong_claude_md(self):
        self.edit("CLAUDE.md", lambda t: t + "\n" + "A copied rule line.\n" * 20)
        self.assertTrue(any("too long" in p for p in check_claude_md(self.root)))

    def test_claude_md_without_pointer(self):
        (self.root / "CLAUDE.md").write_text("# CLAUDE.md\n\nNothing.\n", encoding="utf-8")
        self.assertEqual(check_claude_md(self.root), ["CLAUDE.md does not link AGENTS.md"])


if __name__ == "__main__":
    unittest.main()
