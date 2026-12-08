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
- Changing a column (its type, nullability, default or foreign key): SQLite's `ALTER TABLE` cannot do this in place. Rebuild the table with SQLite's procedure, step by step:

1. Make a copy of the existing `recipes.db` and do every step below on a copy of the existing `recipes.db` first, never on the original.
2. Before beginning the transaction, run `PRAGMA foreign_keys=OFF` (it is a no-op inside a transaction).
3. Begin one transaction. Note the table's indexes, unique constraints, triggers and views from `sqlite_master`.
4. Create the new table, copy the rows into it, drop the old table, then rename the new one to the old name.
5. Recreate every index and unique constraint of the old table, and every trigger and view, because dropping the table drops them (for example the unique indexes on `users` username and email and on `families` invite_code in `app/models.py`).
6. Before commit, verify that row counts match for every table touched, run `PRAGMA integrity_check` and `PRAGMA foreign_key_check`, and check that the unique indexes exist in `sqlite_master`.
7. Commit, restore `foreign_keys` to its prior value (the app does not enable it), and start the app on the copy. Replace the original only after that works.

Deleting `recipes.db` to get a fresh schema loses every family's data: never do that to an existing database.

## Session secret

The session secret is hard-coded in `SessionMiddleware(secret_key=...)` at `app/main.py:52`. There is no configuration mechanism for it. Changing it needs a code edit, and it logs every user out (the session holds only `user_id`). Do not invent a settings path unless the task asks for one.

## Tasks feature

Code: `app/routers/tasks.py` (prefix `/tasks`), models `TaskList` and `TaskItem` in `app/models.py`.

- Scoping follows the tenancy rule above.
- `list_type` is a free string and is not validated. Its values and its default are owned by the code (the select in `app/templates/tasks.html`, defaults in `app/models.py` and `app/routers/tasks.py`); no doc lists them.
- Each list and each item has an optional assignee, `assigned_to`, a user id (see the known gap in the tenancy rule).

## Other notes

- `app/schemas.py` holds Pydantic models that nothing imports: it is unused.
