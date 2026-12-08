# AGENTS.md

Entry file for agents working in my-recipes (Family Portal): a multi-tenant FastAPI + SQLAlchemy + SQLite app with Jinja templates. Each family is a tenant.

## Run and test

- Run the app: see "Quick Start" in `README.md` (`uvicorn app.main:app --reload`).
- Test command: `python3 -m unittest discover -s tests -v` (standard library only; the tests read files and import no app code).
- Logs go to `logs/app.log` (rotating file handler, `app/main.py:24-44`).
- Specs and designs live in `docs/specs/` (see `docs/specs/README.md`).
- How the parts fit: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md). Terms used in the code and UI: [docs/GLOSSARY.md](docs/GLOSSARY.md).

## Tenancy rule

Every read or write of top-level tenant data (recipes, events, task lists) filters by the signed-in user's `family_id`. Routers get the user from `require_family` (`app/auth.py:47`), which redirects a user with no family, and query with `current_user.family_id`. Never read or write one of these rows by id alone.

- Child rows (`TaskItem`, `Ingredient`, `Direction`, `Tool`, `Spice`) carry no `family_id` of their own. Reach them only through a parent loaded with the family filter.
- The dashboard (`app/main.py:89-99`) resolves the user by hand: it calls `get_current_user` and checks `family_id is None` itself, because it opens its own session instead of using `Depends`. Keep that check when you edit it.
- The family routes (`app/routers/family_routes.py:27,64,93,123`) use `get_current_user`, not `require_family`, because they serve users who have no family yet. Joining by invite code is the one intended cross-family lookup.
- Login and register look users up globally by username or email: no tenant exists yet at that point.
- Known gap: `assigned_to` on task lists and task items (`app/routers/tasks.py:61,151`) accepts any user id and is not checked against the family. Do not rely on it to isolate users. It is documented, not fixed.

## Schema changes

`Base.metadata.create_all` (`app/main.py:71`, at startup) only creates tables that are missing. It never adds or alters a column. So a model change that adds or changes a column does not reach an existing `recipes.db` (SQLite, `sqlite:///./recipes.db` in the working directory, gitignored). Upgrade that file by hand, back it up first, and say in the change how to upgrade it.

- Adding a column: `ALTER TABLE ... ADD COLUMN`, which SQLite runs in place. The new column must be nullable or have a default.
- Changing a column (its type, nullability, default or foreign key): SQLite's `ALTER TABLE` cannot do this in place. Rebuild the table in one transaction: create the new table, copy the rows into it, drop the old table, then rename the new one to the old name.

Deleting `recipes.db` to get a fresh schema loses every family's data: never do that to an existing database.

## Session secret

The session secret is hard-coded in `SessionMiddleware(secret_key=...)` at `app/main.py:52`. There is no configuration mechanism for it. Changing it needs a code edit, and it logs every user out (the session holds only `user_id`). Do not invent a settings path unless the task asks for one.

## Tasks feature

Code: `app/routers/tasks.py` (prefix `/tasks`), models `TaskList` and `TaskItem` in `app/models.py`.

- A `TaskList` is scoped by `family_id`. Its `TaskItem` rows are reached only through their list: load the list with the family filter first, then query items by `task_list_id`.
- `list_type` is a free string, not validated (`app/routers/tasks.py:55`), defaulting to `shopping` (`app/models.py:207`). The UI offers `shopping`, `chores` and `other` (`app/templates/tasks.html`). `tests/test_agent_docs_owners.py` checks these values against those files.
- Each list and each item has an optional assignee, `assigned_to`, a user id (see the known gap in the tenancy rule).

## Other notes

- `app/schemas.py` holds Pydantic models that nothing imports: it is unused.
