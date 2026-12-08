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

# The request flow in docs/ARCHITECTURE.md: list items under its heading,
# each step naming its part, in this order (more steps may sit between).
REQUEST_FLOW_STEPS = [
    ("browser to the app in app/main.py", r"\bbrowser\b.*`app/main\.py`"),
    ("router function", r"\brouter function\b"),
    ("auth dependency require_family", r"`require_family`.*\bsession\b"),
    ("SQLAlchemy query by family_id", r"\bSQLAlchemy\b.*`current_user\.family_id`"),
    ("template response", r"`TemplateResponse`"),
]

# The assigned_to exception is owned by AGENTS.md's tenancy section. In every
# other doc, a line naming `assigned_to` must be one of these pinned lines
# (an allowlist, not a phrase denylist): the field-only mentions, and the one
# pointer to AGENTS.md's tenancy rule, which docs/ARCHITECTURE.md must hold.
# A new or changed line naming the field fails until it is reviewed here.
ASSIGNEE_POINTER = (
    "docs/ARCHITECTURE.md",
    "Known gap: the `assigned_to` exception is owned by the tenancy rule in "
    "[AGENTS.md](../AGENTS.md#tenancy-rule); it is not restated here.",
)
ASSIGNEE_FIELD_LINES = {
    "docs/ARCHITECTURE.md": [
        "- `TaskList` (`task_lists`): has `family_id`, a `list_type`, and an optional "
        "`assigned_to` user id.",
        "- `TaskItem` (`task_items`): belongs to a `TaskList` through `task_list_id` "
        "(cascade delete), with a position, an `is_completed` flag and an optional "
        "`assigned_to` user id. It has no `family_id`.",
        "- `assigned_to` is an optional user id on a list or an item (see the known gap "
        "under Tenancy).",
    ],
    "docs/GLOSSARY.md": [
        "A `TaskList` (`task_lists` table): a titled list owned by a family, with a "
        "`list_type` and an optional `assigned_to`. Deleting it deletes its items.",
        "A `TaskItem` (`task_items` table): one line on a task list, with `text`, "
        "`is_completed`, a `position` and an optional `assigned_to`. It has no "
        "`family_id`; it is reached only through its task list.",
    ],
}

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

CODE_SPAN_RE = re.compile(r"(`+)[^`\n]*?\1")
SCHEME_RE = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.-]*:")
LIST_ITEM_RE = re.compile(r"^ {0,3}(?:[-*+]|\d{1,9}[.)])(?:\s|$)")
HEADING_RE = re.compile(r"^ {0,3}(#{1,6})\s+(.+?)\s*#*\s*$")

# The docs are written in a small Markdown subset, and the guard reads only
# that subset: every line is prose, code or rejected, rejected by default.
# Code is a fence of exactly three backticks at column 0 (an optional
# one-word info string), closed by a bare ``` line.
FENCE_OPEN_RE = re.compile(r"^```[A-Za-z0-9_+-]*$")
FENCE_CLOSE = "```"
# The prose line kinds the subset allows (a positive allowlist). A line that
# matches none, or starts with whitespace, `>`, `~~~` or another backtick
# fence, is rejected.
LINE_KINDS = [
    ("heading", re.compile(r"^#{1,6} \S")),
    ("list item", re.compile(r"^(?:[-*+]|\d{1,9}[.)]) (?![>\s]|```|~~~)\S")),
    ("table row", re.compile(r"^\|.*\|$")),
    ("paragraph", re.compile(r"^(?![>#|\s]|```|~~~|[-*+] |\d{1,9}[.)] )\S")),
]
# On a prose line, once paired code spans are removed, any of these left
# anywhere on the line is outside the subset.
INLINE_REJECTS = [
    ("stray backtick", re.compile(r"`")),
    ("backslash escape", re.compile(r"\\")),
    ("raw HTML or autolink", re.compile(r"<[A-Za-z/!?]")),
    ("reference link", re.compile(r"\]\[")),
    ("reference definition", re.compile(r"\]:")),
    # An image renders no link an agent can follow, so `![...](...)` never
    # counts as one: it is outside the subset.
    ("image", re.compile(r"!\[")),
]
# Every `](` must open a simple destination: no whitespace, parentheses,
# angle brackets or quotes, then `)`. Anything else is reported, never
# truncated into a different path.
DEST_RE = re.compile(r"\]\(([^\s()<>\"']+)\)")
LINK_OPEN_RE = re.compile(r"\]\(")


def _read(root, rel):
    return (Path(root) / rel).read_text(encoding="utf-8")


def _docs(root):
    """Every Markdown doc the guard holds to the subset and checks links in:
    AGENTS.md, CLAUDE.md, README.md and every docs/**/*.md."""
    root = Path(root)
    rels = [r for r in ("AGENTS.md", "CLAUDE.md", "README.md") if (root / r).is_file()]
    if (root / "docs").is_dir():
        rels += sorted(p.relative_to(root).as_posix() for p in (root / "docs").rglob("*.md"))
    return rels


def _line_reason(line):
    """Why a line outside a fence is outside the subset; None for prose."""
    if line[0] in " \t":
        return "indented line"
    if line.startswith(">"):
        return "blockquote"
    if line.startswith("~~~"):
        return "tilde fence"
    if line.startswith("```"):
        return "fence form outside the subset"
    if not any(rx.match(line) for _, rx in LINE_KINDS):
        return "line kind outside the subset"
    rest = CODE_SPAN_RE.sub("", line)
    for reason, rx in INLINE_REJECTS:
        if rx.search(rest):
            return reason
    for m in LINK_OPEN_RE.finditer(rest):
        if not DEST_RE.match(rest, m.start()):
            return "non-simple link destination"
    return None


def _scan(text):
    """(lineno, kind, line, reason) for every line: kind is "prose", "blank",
    "code" or "rejected" (reason says why). The one reader every extraction
    (links, headings, sections, entries) goes through."""
    out = []
    fence_at = None  # index in `out` of the open fence's line
    for lineno, line in enumerate(text.splitlines(), 1):
        if fence_at is not None:
            if line == FENCE_CLOSE:
                fence_at = None
            out.append((lineno, "code", line, None))
        elif FENCE_OPEN_RE.match(line):
            fence_at = len(out)
            out.append((lineno, "code", line, None))
        elif not line.strip():
            out.append((lineno, "blank", line, None))
        else:
            reason = _line_reason(line)
            out.append((lineno, "rejected" if reason else "prose", line, reason))
    if fence_at is not None:
        lineno, _, line, _ = out[fence_at]
        out[fence_at] = (lineno, "rejected", line, "unclosed fence")
    return out


def _clean(text):
    """True when no line of the doc is outside the subset."""
    return all(kind != "rejected" for _, kind, _, _ in _scan(text))


def _prose_lines(text):
    """(lineno, line) of each prose or blank line: code and rejected lines
    never count as content."""
    return [(n, ln) for n, kind, ln, _ in _scan(text) if kind in ("prose", "blank")]


def _prose_text(text):
    """The text with every code and rejected line blanked, so line numbers hold."""
    keep = dict(_prose_lines(text))
    return "\n".join(keep.get(i, "") for i in range(1, len(text.splitlines()) + 1))


def _link_targets(text):
    """(lineno, target) of every simple inline link destination on a prose
    line, outside code spans. Anything else is a check_subset problem."""
    targets = []
    for lineno, line in _prose_lines(text):
        rest = CODE_SPAN_RE.sub("", line)
        targets += [(lineno, m.group(1)) for m in DEST_RE.finditer(rest)]
    return targets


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
    """True when `rel` is inside the subset and has a link that resolves to
    the file `wanted`. A doc with any rejected line never counts as a pointer."""
    want = Path(os.path.normpath(Path(root) / wanted))
    return (
        want.is_file()
        and _clean(_read(root, rel))
        and any(resolved == want for _, _, resolved in _relative_links(root, rel))
    )


def _section(text, level, title):
    """Body of the `#`*level heading `title` (outside fences) up to the next
    heading of the same or a higher level; None when there is no such heading."""
    body = None
    for _, line in _prose_lines(text):
        m = HEADING_RE.match(line)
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
    text = _prose_text(path.read_text(encoding="utf-8"))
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
        prose = dict(_prose_lines(_read(root, rel)))
        for lineno, line in enumerate(_read(root, rel).splitlines(), 1):
            if not re.search(r"\bsecret\b", line, re.I):
                continue
            if re.search(r"hard-?coded|secret_key|literal|main\.py:\d", line, re.I) or "AGENTS.md" not in line:
                problems.append("%s restates the session secret instead of pointing to AGENTS.md" % rel)
            elif lineno in prose:
                pointers += 1  # a pointer inside a code example points nowhere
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


# Directories that hold no repo code (tooling, installed packages, caches).
NON_REPO_DIRS = {".git", "__pycache__", "venv", ".venv", "node_modules", "site-packages", ".tox"}


def _repo_python_files(root):
    """Every *.py in the repo (app, tests, scripts, anywhere), outside NON_REPO_DIRS."""
    root = Path(root)
    return sorted(
        py
        for py in root.rglob("*.py")
        if not NON_REPO_DIRS.intersection(py.relative_to(root).parts[:-1])
    )


# The note must state, on one prose line naming app/schemas.py, that nothing
# imports it and that it is unused, and must not negate either.
SCHEMAS_UNUSED_RE = re.compile(r"\bnothing imports\b.*\bit is unused\.?$")
SCHEMAS_NEGATION_RE = re.compile(r"\b(?:no longer|not|never|formerly|used to|was|now)\b|n't", re.I)


def _says_schemas_unused(text):
    """True when a prose line names app/schemas.py and affirms it is unused."""
    return any(
        "app/schemas.py" in ln
        and SCHEMAS_UNUSED_RE.search(ln)
        and not SCHEMAS_NEGATION_RE.search(ln)
        for _, ln in _prose_lines(text)
    )


def check_schemas_unused(root):
    """No Python file anywhere in the repo imports schemas, and AGENTS.md says
    app/schemas.py is unused."""
    problems = []
    for py in _repo_python_files(root):
        try:
            tree = ast.parse(py.read_text(encoding="utf-8"), filename=str(py))
        except SyntaxError as exc:
            problems.append("cannot parse %s: %s" % (py.relative_to(root).as_posix(), exc))
            continue
        if _imports_schemas(tree):
            problems.append("%s imports schemas" % py.relative_to(root).as_posix())
    agents = Path(root) / "AGENTS.md"
    if agents.is_file() and not _says_schemas_unused(agents.read_text(encoding="utf-8")):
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


def check_subset(root):
    """Every line of every doc outside the Markdown subset, with its reason.
    The guard reads nothing it does not parse: such a line is a problem."""
    return [
        "%s:%d outside the Markdown subset (%s): %s" % (rel, lineno, reason, line.strip())
        for rel in _docs(root)
        for lineno, kind, line, reason in _scan(_read(root, rel))
        if kind == "rejected"
    ]


def check_links(root):
    """Every link on a prose line of every doc that points at the repo must
    name an existing file (a directory does not count). Links in rejected
    lines are check_subset's."""
    problems = []
    for rel in _docs(root):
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
    intro = re.split(r"^## ", _prose_text(text), maxsplit=1, flags=re.M)[0]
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
    cover app/routers/auth.py, and a common-word stem in prose covers nothing).
    A package initializer (__init__.py) is skipped only while it holds no code:
    once it holds any, it is a module like the others and must be named."""
    arch = Path(root) / "docs" / "ARCHITECTURE.md"
    if not arch.is_file():
        return []
    text = _prose_text(arch.read_text(encoding="utf-8"))
    missing = []
    for pattern in ("app/*.py", "app/routers/*.py"):
        for py in sorted(Path(root).glob(pattern)):
            if py.name == "__init__.py" and not py.read_text(encoding="utf-8").strip():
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
    text = _prose_text(arch.read_text(encoding="utf-8"))
    tree = ast.parse(models.read_text(encoding="utf-8"), filename=str(models))
    names = [
        node.name
        for node in tree.body
        if isinstance(node, ast.ClassDef)
        and any(isinstance(b, ast.Name) and b.id == "Base" for b in node.bases)
    ]
    return [n for n in names if "`" + n + "`" not in text]


BOLD_TERM_RE = re.compile(r"^\s*(?:[-*]\s+)?\*\*([^*\n]+?)\*\*(.*)$")


def _entry_name(name):
    return name.strip().strip("`").rstrip(":").strip().lower()


def _entries(text):
    """{name: definition} of each glossary entry: a heading, or a leading bold
    term, outside code. The definition is the prose after the bold term on its
    line and every prose line up to the next entry."""
    entries = {}
    current = None
    for _, line in _prose_lines(text):
        h = HEADING_RE.match(line)
        b = None if h else BOLD_TERM_RE.match(line)
        if h or b:
            current = _entry_name(h.group(2) if h else b.group(1))
            rest = "" if h else b.group(2).lstrip(" :-")
            entries.setdefault(current, [])
            entries[current].append(rest)
            continue
        if current is not None:
            entries[current].append(line)
    return {name: " ".join(" ".join(lines).split()) for name, lines in entries.items()}


def _entry_names(text):
    return set(_entries(text))


def terms_missing(root):
    """Glossary terms that are not an entry name (a heading or a leading bold
    term), compared exactly: a word inside another entry does not count."""
    path = Path(root) / "docs" / "GLOSSARY.md"
    if not path.is_file():
        return []
    names = _entry_names(path.read_text(encoding="utf-8"))
    return [t for t in GLOSSARY_TERMS if t not in names]


def terms_undefined(root):
    """Glossary terms whose entry exists but holds no definition text."""
    path = Path(root) / "docs" / "GLOSSARY.md"
    if not path.is_file():
        return []
    entries = _entries(path.read_text(encoding="utf-8"))
    return [t for t in GLOSSARY_TERMS if t in entries and not re.search(r"\w", entries[t])]


def check_modules(root):
    return ["ARCHITECTURE.md does not name module: " + m for m in modules_missing(root)]


def check_models(root):
    return [
        "ARCHITECTURE.md does not name model as `%s`" % m for m in models_missing(root)
    ]


def check_glossary(root):
    return [
        "GLOSSARY.md has no entry for term: " + t for t in terms_missing(root)
    ] + [
        "GLOSSARY.md entry has no definition: " + t for t in terms_undefined(root)
    ]


def _list_items(body):
    """Text of each top-level list item (bulleted or numbered) in a section
    body; its continuation lines are folded in, a blank line ends it."""
    items = []
    open_item = False
    for line in body.splitlines():
        if LIST_ITEM_RE.match(line):
            items.append(LIST_ITEM_RE.sub("", line, count=1))
            open_item = True
        elif open_item and line.strip():
            items[-1] += " " + line.strip()
        else:
            open_item = False
    return [" ".join(i.split()) for i in items]


def check_architecture_sections(root):
    """Each required heading holds prose, and the request flow is a list of
    steps naming the parts in flow order (a heading alone is not content)."""
    path = Path(root) / "docs" / "ARCHITECTURE.md"
    if not path.is_file():
        return []
    text = path.read_text(encoding="utf-8")
    problems = []
    for h in ARCHITECTURE_HEADINGS:
        body = _section(text, 2, h)
        if body is not None and not re.search(r"\w", body):
            problems.append("ARCHITECTURE.md '## %s' section is empty" % h)
    body = _section(text, 2, "Request flow")
    if body is None:
        return problems  # reported by check_architecture_headings
    items = _list_items(body)
    if len(items) < len(REQUEST_FLOW_STEPS):
        problems.append(
            "ARCHITECTURE.md request flow has %d steps, needs at least %d"
            % (len(items), len(REQUEST_FLOW_STEPS))
        )
        return problems
    i = 0
    for label, rx in REQUEST_FLOW_STEPS:
        while i < len(items) and not re.search(rx, items[i]):
            i += 1
        if i == len(items):
            problems.append("ARCHITECTURE.md request flow lacks step, in order: " + label)
            return problems
        i += 1
    return problems


def _router_scoping(root):
    """For each app/routers/*.py with routes: True when every route takes
    Depends(require_family), else False. Read with ast, never imported."""
    out = {}
    for path in sorted((Path(root) / "app" / "routers").glob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        routes = []
        for node in ast.walk(tree):
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            if not any(
                isinstance(d, ast.Call)
                and isinstance(d.func, ast.Attribute)
                and isinstance(d.func.value, ast.Name)
                and d.func.value.id == "router"
                for d in node.decorator_list
            ):
                continue
            defaults = node.args.defaults + [d for d in node.args.kw_defaults if d]
            routes.append(
                any(
                    isinstance(d, ast.Call)
                    and isinstance(d.func, ast.Name)
                    and d.func.id == "Depends"
                    and any(isinstance(a, ast.Name) and a.id == "require_family" for a in d.args)
                    for d in defaults
                )
            )
        if routes:
            out["app/routers/%s.py" % path.stem] = all(routes)
    return out


def check_request_flow_scope(root):
    """The request-flow step naming `Depends(require_family)` names exactly
    the routers whose every route takes it; every other router, and the
    dashboard in app/main.py, is named as an exception in the section."""
    path = Path(root) / "docs" / "ARCHITECTURE.md"
    if not path.is_file():
        return []
    body = _section(path.read_text(encoding="utf-8"), 2, "Request flow")
    if body is None:
        return []
    steps = [i for i in _list_items(body) if "`Depends(require_family)`" in i]
    if len(steps) != 1:
        return ["ARCHITECTURE.md request flow needs one step naming `Depends(require_family)`"]
    step = steps[0]
    named = set(re.findall(r"`(app/routers/\w+\.py)`", step))
    rest = " ".join(_prose_text(body).split()).replace(step, "")
    problems = []
    for router, scoped in sorted(_router_scoping(root).items()):
        if scoped and router not in named:
            problems.append("ARCHITECTURE.md request flow omits family-scoped router: " + router)
        if not scoped and router in named:
            problems.append("ARCHITECTURE.md request flow calls router family-scoped: " + router)
        if not scoped and "`%s`" % router not in rest:
            problems.append("ARCHITECTURE.md request flow does not name exception: " + router)
    for router in sorted(named - set(_router_scoping(root))):
        problems.append("ARCHITECTURE.md request flow names unknown router: " + router)
    if "`app/main.py`" not in rest or "dashboard" not in rest.lower():
        problems.append("ARCHITECTURE.md request flow does not name exception: dashboard in app/main.py")
    return problems


def check_assignee_owner(root):
    """AGENTS.md's tenancy section owns the assigned_to exception. In every
    other doc, each line naming `assigned_to` (code or prose) must be one of
    the pinned lines for that doc, and docs/ARCHITECTURE.md must hold the
    pointer line as prose. Any other wording, restating or not, is reported."""
    problems = []
    pointer_doc, pointer = ASSIGNEE_POINTER
    for rel in _docs(root):
        if rel == "AGENTS.md":
            continue
        text = _read(root, rel)
        allowed = set(ASSIGNEE_FIELD_LINES.get(rel, []))
        if rel == pointer_doc:
            allowed.add(pointer)
        for lineno, line in enumerate(text.splitlines(), 1):
            if "assigned_to" in line and line not in allowed:
                problems.append(
                    "%s:%d names assigned_to outside its pinned lines (the exception is "
                    "owned by AGENTS.md's tenancy rule): %s" % (rel, lineno, line.strip())
                )
        if rel == pointer_doc:
            if [ln for _, ln in _prose_lines(text)].count(pointer) != 1:
                problems.append(
                    "%s does not hold the one pinned pointer to AGENTS.md for the "
                    "assigned_to exception" % rel
                )
    return problems


def schemas_unused_line(root):
    """True when a line of ARCHITECTURE.md names app/schemas.py and affirms unused."""
    arch = Path(root) / "docs" / "ARCHITECTURE.md"
    if not arch.is_file():
        return True
    return _says_schemas_unused(arch.read_text(encoding="utf-8"))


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
    check_architecture_sections,
    check_request_flow_scope,
    check_assignee_owner,
    check_schemas_unused,
    check_claude_md,
    check_subset,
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
        problems = check_subset(self.root)
        self.assertEqual(len(problems), 2, problems)
        self.assertIn("(reference link)", problems[0])
        self.assertIn("(reference definition)", problems[1])
        self.assertIn("docs/gone.md", problems[1])

    def test_reference_definition_is_reported_in_every_form(self):
        # A definition is rejected wherever its `]:` sits, so no form of it
        # (wrapped, indented, in a list item or a quote) can define a link.
        forms = [
            "See [a][ref].\n\n[ref]: missing.md\n",
            "See [ref][].\n\n[ref]: missing.md\n",
            "See [ref].\n\n[ref]: missing.md\n",
            "See [ref].\n\n[ ref ]: missing.md\n",
            "See [guide].\n\n[guide]:\n    docs/missing.md\n",
            "See [g].\n\n   [g]: <missing.md> 'title'\n",
            "[unused]: AGENTS.md\n",
            "See [g].\n\n- [g]: docs/missing.md\n",
            "See [g].\n\n1. [g]: x\n",
            "> See [guide][g].\n>\n> [g]: docs/missing.md\n",
            "| a | [g]: x |\n",
        ]
        for form in forms:
            with self.subTest(form=form):
                shutil.copy2(REAL_ROOT / "docs" / "GLOSSARY.md", self.root / "docs" / "GLOSSARY.md")
                self.edit("docs/GLOSSARY.md", lambda t: t + "\n" + form)
                problems = check_subset(self.root)
                self.assertTrue(problems)
                self.assertTrue(all(p.startswith("docs/GLOSSARY.md:") for p in problems))
                self.assertEqual(check_links(self.root), [])

    def test_wrapped_reference_definition_to_missing_file_is_reported(self):
        n = len(_read(REAL_ROOT, "AGENTS.md").splitlines())
        self.edit("AGENTS.md", lambda t: t + "\nSee [guide].\n\n[guide]:\n    docs/missing.md\n")
        self.assertEqual(
            [p.split(": ", 1)[0] for p in check_subset(self.root)],
            [
                "AGENTS.md:%d outside the Markdown subset (reference definition)" % (n + 4),
                "AGENTS.md:%d outside the Markdown subset (indented line)" % (n + 5),
            ],
        )

    def test_reference_link_definition_is_checked_in_each_doc(self):
        docs = _docs(self.root)
        self.assertIn("docs/GLOSSARY.md", docs)
        for rel in docs:
            self.edit(rel, lambda t: t + "\nSee [x][ref].\n")
        self.assertEqual(len(check_subset(self.root)), len(docs))

    def test_new_doc_under_docs_is_held_to_the_subset_and_links(self):
        (self.root / "docs" / "specs" / "2026-01-01-x.md").write_text(
            "# X\n\n> quoted\n\nSee [a](gone.md).\n", encoding="utf-8"
        )
        self.assertEqual(len(check_subset(self.root)), 1)
        self.assertEqual(
            check_links(self.root), ["docs/specs/2026-01-01-x.md:5 broken link: gone.md"]
        )

    def test_simple_inline_link_forms_are_checked(self):
        forms = [
            "See [a](./docs/../missing.md).\n",
            "See [a](missing.md#frag).\n",
            "See [a [nested] text](missing.md).\n",
            "- See [a](missing.md).\n",
            "| x | [a](missing.md) |\n",
            "See [a link\nwrapped](missing.md).\n",
        ]
        for form in forms:
            with self.subTest(form=form):
                shutil.copy2(REAL_ROOT / "docs" / "GLOSSARY.md", self.root / "docs" / "GLOSSARY.md")
                self.edit("docs/GLOSSARY.md", lambda t: t + "\n" + form)
                self.assertEqual(check_subset(self.root), [])
                self.assertEqual(len(check_links(self.root)), 1)

    def test_non_simple_destination_is_reported_not_truncated(self):
        # Each would be read as a different path if truncated at its first
        # space or `)`; it is reported whole instead.
        nonsimple = "(non-simple link destination)"
        forms = [
            ("See [spec](docs/specs/task-assignees(v2).md).\n", nonsimple),
            ("See [a](<missing file.md>).\n", "(raw HTML or autolink)"),
            ("See [a](<missing.md>).\n", "(raw HTML or autolink)"),
            ("See [a](missing.md 'title').\n", nonsimple),
            ('See [a](missing.md "title").\n', nonsimple),
            ("See [a](missing.md (title)).\n", nonsimple),
            ("See [a]( missing.md).\n", nonsimple),
            ("See [a](missing.md\n", nonsimple),
        ]
        for form, reason in forms:
            with self.subTest(form=form):
                shutil.copy2(REAL_ROOT / "docs" / "GLOSSARY.md", self.root / "docs" / "GLOSSARY.md")
                self.edit("docs/GLOSSARY.md", lambda t: t + "\n" + form)
                problems = check_subset(self.root)
                self.assertEqual(len(problems), 1, problems)
                self.assertIn(reason, problems[0])
                self.assertEqual(check_links(self.root), [])

    def test_parenthesised_file_name_is_never_checked_as_its_prefix(self):
        (self.root / "docs" / "specs" / "task-assignees(v2).md").write_text("# v2\n", encoding="utf-8")
        self.edit("AGENTS.md", lambda t: t + "\nSee [v2](docs/specs/task-assignees(v2).md).\n")
        self.assertEqual(check_links(self.root), [])
        self.assertEqual(len(check_subset(self.root)), 1)

    def test_code_span_renders_no_link(self):
        self.edit(
            "docs/GLOSSARY.md",
            lambda t: t + "\nWrite `[x](nope.md)` or `[y][z]`.\n",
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

    def test_scan_classifies_every_line(self):
        text = (
            "# T\n\n## A\n\nprose [x](a.md)\n\n```\n## B\n[y](b.md)\n[r]: c.md\n```\n\n"
            "    ## C\n> [z](d.md)\n- item [w](e.md)\n"
        )
        kinds = [(n, k) for n, k, _, _ in _scan(text)]
        self.assertEqual(
            kinds,
            [(1, "prose"), (2, "blank"), (3, "prose"), (4, "blank"), (5, "prose"), (6, "blank"),
             (7, "code"), (8, "code"), (9, "code"), (10, "code"), (11, "code"), (12, "blank"),
             (13, "rejected"), (14, "rejected"), (15, "prose")],
        )
        self.assertEqual([t for _, t in _link_targets(text)], ["a.md", "e.md"])
        self.assertIsNone(_section(text, 2, "B"))
        self.assertIsNone(_section(text, 2, "C"))
        self.assertEqual(set(_entries(text)), {"t", "a"})

    def test_every_construct_outside_the_subset_is_rejected(self):
        # One row per construct the guard does not parse: each is reported by
        # check_subset, and a README holding it never counts as a pointer.
        cases = [
            ("blockquote", "> See [AGENTS.md](AGENTS.md).\n"),
            ("indented line", "\n    [AGENTS.md](AGENTS.md)\n"),
            ("indented line", "\n\t[AGENTS.md](AGENTS.md)\n"),
            ("indented line", "10. Example\n\n    ```md\n    [AGENTS.md](AGENTS.md)\n    ```\n"),
            ("indented line", "- item\n\n  ```\n  x\n  ```\n"),
            ("tilde fence", "~~~md\n[AGENTS.md](AGENTS.md)\n~~~\n"),
            ("fence form outside the subset", "````\n[AGENTS.md](AGENTS.md)\n````\n"),
            ("fence form outside the subset", "```md title\n[AGENTS.md](AGENTS.md)\n```\n"),
            ("unclosed fence", "```\n[AGENTS.md](AGENTS.md)\n"),
            ("reference link", "See [AGENTS.md][a].\n"),
            ("reference definition", "[a]: AGENTS.md\n"),
            ("reference definition", "- [g]: docs/missing.md\n"),
            ("reference definition", "1. [g]: x\n"),
            ("raw HTML or autolink", "<a href=\"AGENTS.md\">AGENTS.md</a>\n"),
            ("raw HTML or autolink", "See <https://example.com>.\n"),
            ("raw HTML or autolink", "<!-- [AGENTS.md](AGENTS.md) -->\n"),
            ("backslash escape", "See \\[AGENTS.md](AGENTS.md).\n"),
            ("stray backtick", "See `[AGENTS.md](AGENTS.md).\n"),
            ("image", "See ![AGENTS.md](AGENTS.md).\n"),
            ("non-simple link destination", "See [AGENTS.md](AGENTS.md \"t\").\n"),
            ("line kind outside the subset", "#Heading without a space\n"),
        ]
        for reason, block in cases:
            with self.subTest(block=block):
                shutil.copy2(REAL_ROOT / "README.md", self.root / "README.md")
                self.edit(
                    "README.md",
                    lambda t: t.replace("[AGENTS.md](AGENTS.md)", "AGENTS.md") + "\n" + block,
                )
                problems = check_subset(self.root)
                self.assertTrue(any("(%s)" % reason in p for p in problems), problems)
                self.assertTrue(all(p.startswith("README.md:") for p in problems), problems)
                self.assertEqual(
                    check_readme_links_agents(self.root), ["README.md does not link AGENTS.md"]
                )

    def test_live_pointer_in_a_doc_with_a_rejected_line_does_not_count(self):
        self.edit("README.md", lambda t: t + "\n> A quoted note.\n")
        self.assertEqual(check_readme_links_agents(self.root), ["README.md does not link AGENTS.md"])
        self.assertEqual(len(check_subset(self.root)), 1)

    def test_readme_agents_link_by_reference_definition_is_reported(self):
        self.edit(
            "README.md",
            lambda t: t.replace("[AGENTS.md](AGENTS.md)", "[AGENTS.md][a]") + "\n[a]: AGENTS.md\n",
        )
        self.assertEqual(
            check_readme_links_agents(self.root), ["README.md does not link AGENTS.md"]
        )
        self.assertEqual(len(check_subset(self.root)), 2)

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

    def test_package_initializer_with_code_is_missing_until_named(self):
        for rel in ["app/__init__.py", "app/routers/__init__.py"]:
            with self.subTest(rel=rel):
                shutil.copy2(REAL_ROOT / rel, self.root / rel)
                shutil.copy2(REAL_ROOT / "docs" / "ARCHITECTURE.md", self.root / "docs" / "ARCHITECTURE.md")
                self.assertEqual(modules_missing(self.root), [])
                self.edit(rel, lambda t: t + "from fastapi import APIRouter\nrouter = APIRouter()\n")
                self.assertEqual(modules_missing(self.root), [rel])
                self.edit("docs/ARCHITECTURE.md", lambda t: t + "\n`" + rel + "`: sets up the router.\n")
                self.assertEqual(modules_missing(self.root), [])
                shutil.copy2(REAL_ROOT / rel, self.root / rel)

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

    def test_agents_doc_links_by_reference_definition_are_reported(self):
        def refs(t):
            t = t.replace("[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)", "[arch][a]")
            t = t.replace("[docs/GLOSSARY.md](docs/GLOSSARY.md)", "[gloss]")
            return t + "\n[a]: docs/ARCHITECTURE.md\n[gloss]: ./docs/GLOSSARY.md\n"

        self.edit("AGENTS.md", refs)
        self.assertEqual(
            check_agents_links_docs(self.root),
            ["AGENTS.md does not link docs/ARCHITECTURE.md", "AGENTS.md does not link docs/GLOSSARY.md"],
        )
        self.assertEqual(len(check_subset(self.root)), 3)

    def test_agents_doc_links_as_images_are_reported(self):
        # A leading `!` renders an image, not a link an agent can follow.
        for target in AGENTS_LINKS:
            with self.subTest(target=target):
                shutil.copy2(REAL_ROOT / "AGENTS.md", self.root / "AGENTS.md")
                link = "[%s](%s)" % (target, target)
                self.edit("AGENTS.md", lambda t: t.replace(link, "!" + link))
                # The image line is rejected, so the doc fails closed: no
                # pointer in it counts, the imaged one included.
                missing = check_agents_links_docs(self.root)
                self.assertIn("AGENTS.md does not link " + target, missing)
                self.assertEqual(
                    missing,
                    ["AGENTS.md does not link docs/ARCHITECTURE.md", "AGENTS.md does not link docs/GLOSSARY.md"],
                )
                problems = check_subset(self.root)
                self.assertEqual(len(problems), 1, problems)
                self.assertIn("(image)", problems[0])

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

    def test_schemas_import_outside_app_is_reported(self):
        # Tests, scripts and top-level files count: the docs say nothing imports it.
        for rel in ["tests/test_zz_probe.py", "scripts/zz_probe.py", "zz_probe.py", "tests/sub/zz.py"]:
            with self.subTest(rel=rel):
                target = self.root / rel
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text("from app.schemas import X\n", encoding="utf-8")
                self.assertEqual(check_schemas_unused(self.root), [rel + " imports schemas"])
                target.unlink()
        # Installed packages and caches are not repo code.
        for rel in [".venv/lib/x.py", "venv/x.py", "node_modules/x.py"]:
            with self.subTest(rel=rel):
                target = self.root / rel
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text("from app.schemas import X\n", encoding="utf-8")
                self.assertEqual(check_schemas_unused(self.root), [])
                target.unlink()

    def test_schemas_note_saying_used_is_reported_in_both_docs(self):
        # Each rewording keeps `app/schemas.py` and the word `unused` (or the
        # whole phrase) yet says the module is used: none may pass.
        rewordings = [
            ("it is unused", "it is no longer unused"),
            ("it is unused", "it is not unused"),
            ("it is unused", "it was unused"),
            ("it is unused", "it isn't unused"),
            ("it is unused", "it is never unused"),
            ("it is unused", "it is unused. Now app/main.py uses it"),
            ("nothing imports", "app/main.py imports"),
            ("it is unused", "it is unused but app/main.py imports it"),
        ]
        cases = [
            ("AGENTS.md", check_schemas_unused, "AGENTS.md has no line saying app/schemas.py is unused"),
            (
                "docs/ARCHITECTURE.md",
                check_architecture_schemas,
                "ARCHITECTURE.md has no line saying app/schemas.py is unused",
            ),
        ]
        for rel, check, expected in cases:
            for old, new in rewordings:
                with self.subTest(doc=rel, new=new):
                    shutil.copy2(REAL_ROOT / rel, self.root / rel)
                    self.edit(rel, lambda t: t.replace(old, new))
                    self.assertEqual(check(self.root), [expected])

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

    def test_request_flow_steps_removed_while_heading_stays(self):
        self.edit(
            "docs/ARCHITECTURE.md",
            lambda t: re.sub(r"(## Request flow\n\n)(?:\d\. .*\n)+", r"\1", t),
        )
        self.assertIsNotNone(_section(_read(self.root, "docs/ARCHITECTURE.md"), 2, "Request flow"))
        self.assertEqual(check_architecture_headings(self.root), [])
        self.assertEqual(
            check_architecture_sections(self.root),
            ["ARCHITECTURE.md request flow has 0 steps, needs at least 5"],
        )

    def test_each_request_flow_step_is_required(self):
        lines = [
            ln for ln in _section(_read(REAL_ROOT, "docs/ARCHITECTURE.md"), 2, "Request flow").splitlines()
            if re.match(r"^\d\. ", ln)
        ]
        self.assertEqual(len(lines), 5)
        for label, _ in REQUEST_FLOW_STEPS:
            with self.subTest(step=label):
                shutil.copy2(REAL_ROOT / "docs" / "ARCHITECTURE.md", self.root / "docs" / "ARCHITECTURE.md")
                rx = dict(REQUEST_FLOW_STEPS)[label]
                line = next(ln for ln in lines if re.search(rx, ln))
                # Replace the step with a vague one, so the count still holds.
                self.edit("docs/ARCHITECTURE.md", lambda t: t.replace(line, line[:3] + "Something happens."))
                self.assertEqual(
                    check_architecture_sections(self.root),
                    ["ARCHITECTURE.md request flow lacks step, in order: " + label],
                )

    def test_request_flow_steps_out_of_order(self):
        def swap(t):
            body = _section(t, 2, "Request flow")
            steps = [ln for ln in body.splitlines() if re.match(r"^\d\. ", ln)]
            return t.replace(steps[3] + "\n" + steps[4], steps[4] + "\n" + steps[3])

        self.edit("docs/ARCHITECTURE.md", swap)
        self.assertEqual(
            check_architecture_sections(self.root),
            ["ARCHITECTURE.md request flow lacks step, in order: template response"],
        )

    def test_request_flow_steps_only_in_code_block(self):
        self.edit(
            "docs/ARCHITECTURE.md",
            lambda t: re.sub(r"(## Request flow\n\n)((?:\d\. .*\n)+)", r"\1```\n\2```\n", t),
        )
        self.assertEqual(
            check_architecture_sections(self.root),
            ["ARCHITECTURE.md request flow has 0 steps, needs at least 5"],
        )

    def test_request_flow_scope_matches_router_dependencies(self):
        step2 = "2. On a family-scoped route (every route in "
        # (edit, expected problems): each way the flow can overstate or drop scope.
        cases = [
            (
                lambda t: t.replace(
                    "`app/routers/calendar.py` and `app/routers/tasks.py`",
                    "`app/routers/calendar.py`, `app/routers/tasks.py` and `app/routers/auth.py`",
                ),
                ["ARCHITECTURE.md request flow calls router family-scoped: app/routers/auth.py"],
            ),
            (
                lambda t: t.replace("`app/routers/calendar.py` and ", ""),
                ["ARCHITECTURE.md request flow omits family-scoped router: app/routers/calendar.py"],
            ),
            (
                lambda t: t.replace("`app/routers/family_routes.py` takes", "The family router takes"),
                ["ARCHITECTURE.md request flow does not name exception: app/routers/family_routes.py"],
            ),
            (
                lambda t: t.replace("The dashboard (`/` in `app/main.py`) resolves the user by hand. ", ""),
                ["ARCHITECTURE.md request flow does not name exception: dashboard in app/main.py"],
            ),
            (
                lambda t: re.sub(
                    r"2\. On a family-scoped route.*\n",
                    "2. The router function receives `Form` parameters, `Depends(get_db)` and "
                    "`Depends(require_family)`.\n",
                    t,
                ),
                [
                    "ARCHITECTURE.md request flow omits family-scoped router: app/routers/calendar.py",
                    "ARCHITECTURE.md request flow omits family-scoped router: app/routers/recipes.py",
                    "ARCHITECTURE.md request flow omits family-scoped router: app/routers/tasks.py",
                ],
            ),
        ]
        self.assertIn(step2, (REAL_ROOT / "docs/ARCHITECTURE.md").read_text(encoding="utf-8"))
        for i, (fn, expected) in enumerate(cases):
            with self.subTest(case=i):
                shutil.copy2(REAL_ROOT / "docs/ARCHITECTURE.md", self.root / "docs/ARCHITECTURE.md")
                self.edit("docs/ARCHITECTURE.md", fn)
                self.assertEqual(check_request_flow_scope(self.root), expected)

    def test_router_dropping_require_family_leaves_flow_stale(self):
        self.edit(
            "app/routers/tasks.py",
            lambda t: t.replace("Depends(require_family)", "Depends(get_current_user)", 1),
        )
        self.assertEqual(
            check_request_flow_scope(self.root),
            [
                "ARCHITECTURE.md request flow calls router family-scoped: app/routers/tasks.py",
                "ARCHITECTURE.md request flow does not name exception: app/routers/tasks.py",
            ],
        )

    def test_every_architecture_section_must_hold_content(self):
        for h in ARCHITECTURE_HEADINGS:
            with self.subTest(heading=h):
                shutil.copy2(REAL_ROOT / "docs" / "ARCHITECTURE.md", self.root / "docs" / "ARCHITECTURE.md")
                self.edit(
                    "docs/ARCHITECTURE.md",
                    lambda t: re.sub(
                        r"(^## " + re.escape(h) + r"\n).*?(?=^## |\Z)", r"\1\n", t, flags=re.M | re.S
                    ),
                )
                problems = check_architecture_sections(self.root)
                self.assertIn("ARCHITECTURE.md '## %s' section is empty" % h, problems)

    def test_assignee_exception_restated_beside_the_field_bullet(self):
        # No banned word: the allowlist, not a phrase list, catches it.
        sentence = "The `assigned_to` user does not have to belong to the current family."
        self.edit(
            "docs/ARCHITECTURE.md",
            lambda t: t.replace(
                "under Tenancy).\n", "under Tenancy).\n- " + sentence + "\n", 1
            ),
        )
        problems = check_assignee_owner(self.root)
        self.assertEqual(len(problems), 1, problems)
        self.assertIn("names assigned_to outside its pinned lines", problems[0])
        self.assertIn(sentence, problems[0])

    def test_assignee_exception_restated_in_each_other_doc(self):
        phrasings = [
            "`assigned_to` is not family-checked.",
            "`assigned_to` accepts any user id.",
            "`assigned_to` can be anyone.",
            "Any user may be the `assigned_to` of a list.",
            "```\n`assigned_to` may be any user.\n```",
        ]
        for rel in _docs(self.root):
            if rel == "AGENTS.md":
                continue
            for text in phrasings:
                with self.subTest(doc=rel, text=text):
                    for doc in _docs(REAL_ROOT):
                        shutil.copy2(REAL_ROOT / doc, self.root / doc)
                    self.edit(rel, lambda t: t + "\n" + text + "\n")
                    problems = check_assignee_owner(self.root)
                    self.assertEqual(len(problems), 1, problems)
                    self.assertTrue(problems[0].startswith(rel + ":"), problems)

    def test_pinned_field_line_reworded_is_reported(self):
        self.edit(
            "docs/GLOSSARY.md",
            lambda t: t.replace("an optional `assigned_to`. Deleting", "an `assigned_to` from any family. Deleting"),
        )
        problems = check_assignee_owner(self.root)
        self.assertEqual(len(problems), 1, problems)
        self.assertTrue(problems[0].startswith("docs/GLOSSARY.md:"))

    def test_architecture_without_assignee_pointer(self):
        _, pointer = ASSIGNEE_POINTER
        self.edit("docs/ARCHITECTURE.md", lambda t: t.replace(pointer + "\n", ""))
        self.assertEqual(
            check_assignee_owner(self.root),
            ["docs/ARCHITECTURE.md does not hold the one pinned pointer to AGENTS.md for the assigned_to exception"],
        )

    def test_assignee_pointer_only_in_code_block_does_not_count(self):
        _, pointer = ASSIGNEE_POINTER
        self.edit("docs/ARCHITECTURE.md", lambda t: t.replace(pointer + "\n", "```\n" + pointer + "\n```\n"))
        self.assertEqual(
            check_assignee_owner(self.root),
            ["docs/ARCHITECTURE.md does not hold the one pinned pointer to AGENTS.md for the assigned_to exception"],
        )

    def test_glossary_definition_removed_while_heading_stays(self):
        self.edit(
            "docs/GLOSSARY.md",
            lambda t: re.sub(r"(### family\n)\n.*?\n(?=\n### )", r"\1", t, flags=re.S),
        )
        text = _read(self.root, "docs/GLOSSARY.md")
        self.assertIn("### family\n\n### member\n", text)
        self.assertEqual(terms_missing(self.root), [])
        self.assertEqual(
            check_glossary(self.root), ["GLOSSARY.md entry has no definition: family"]
        )

    def test_glossary_every_definition_is_checked(self):
        for term in GLOSSARY_TERMS:
            with self.subTest(term=term):
                shutil.copy2(REAL_ROOT / "docs" / "GLOSSARY.md", self.root / "docs" / "GLOSSARY.md")
                self.edit(
                    "docs/GLOSSARY.md",
                    lambda t: re.sub(
                        r"(^### " + re.escape(term) + r"\n).*?(?=^### |\Z)", r"\1\n", t, flags=re.M | re.S
                    ),
                )
                self.assertEqual(terms_undefined(self.root), [term])

    def test_glossary_definition_only_in_code_block_or_bold_lead_is_empty(self):
        self.edit(
            "docs/GLOSSARY.md",
            lambda t: re.sub(
                r"(### family\n)\n(.*?)\n(?=\n### )", r"\1\n```\n\2\n```\n", t, flags=re.S
            ),
        )
        self.assertEqual(terms_undefined(self.root), ["family"])
        self.edit("docs/GLOSSARY.md", lambda t: t.replace("### member\n", "**member**:\n"))
        self.edit(
            "docs/GLOSSARY.md",
            lambda t: re.sub(r"(\*\*member\*\*:\n)\n.*?\n(?=\n### )", r"\1", t, flags=re.S),
        )
        self.assertEqual(terms_undefined(self.root), ["family", "member"])
        self.edit("docs/GLOSSARY.md", lambda t: t.replace("**member**:\n", "**member**: a user of the family.\n"))
        self.assertEqual(terms_undefined(self.root), ["family"])

    def test_required_text_only_in_code_block_does_not_count(self):
        # Every extraction goes through the shared stripper: a required fact
        # moved into a ``` example is reported by its own check.
        cases = [
            ("docs/ARCHITECTURE.md", "`app/scraper.py`", check_modules, "app/scraper.py"),
            ("docs/ARCHITECTURE.md", "`Spice`", check_models, "Spice"),
            ("AGENTS.md", "logs/app.log", check_agents_phrases, "logs/app.log"),
            ("AGENTS.md", "app/schemas.py", check_schemas_unused, "schemas.py"),
            ("docs/ARCHITECTURE.md", "app/schemas.py", check_architecture_schemas, "schemas.py"),
            ("docs/specs/README.md", "`docs/specs/`", check_specs_readme, "docs/specs/"),
            ("docs/ARCHITECTURE.md", "covered in `AGENTS.md`", check_secret_owner, "session secret"),
        ]
        for rel, needle, check, expect in cases:
            with self.subTest(doc=rel, needle=needle):
                shutil.copy2(REAL_ROOT / rel, self.root / rel)
                lines = [ln for ln in _read(self.root, rel).splitlines() if needle in ln]
                self.assertTrue(lines)

                def move(t):
                    for ln in lines:
                        t = t.replace(ln + "\n", "")
                    return t + "\n```\n" + "\n".join(lines) + "\n```\n"

                self.edit(rel, move)
                self.assertTrue(any(expect in p for p in check(self.root)), check(self.root))

    def test_overlong_claude_md(self):
        self.edit("CLAUDE.md", lambda t: t + "\n" + "A copied rule line.\n" * 20)
        self.assertTrue(any("too long" in p for p in check_claude_md(self.root)))

    def test_claude_md_without_pointer(self):
        (self.root / "CLAUDE.md").write_text("# CLAUDE.md\n\nNothing.\n", encoding="utf-8")
        self.assertEqual(check_claude_md(self.root), ["CLAUDE.md does not link AGENTS.md"])


if __name__ == "__main__":
    unittest.main()
