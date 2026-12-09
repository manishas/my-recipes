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
- Per router: how each one reads and creates rows (the insert rule for create routes), the parts that do not use `require_family`, and the known `assigned_to` gap are in the one router table, [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md#tenancy). Read it before you add or change a route, and add a row when you add a router.

## Schema changes

`Base.metadata.create_all` (`app/main.py:71`, at startup) only creates tables that are missing. It never adds or alters a column. So a model change that adds or changes a column does not reach an existing `recipes.db` (the SQLite file named by `SQLALCHEMY_DATABASE_URL` in `app/database.py`, in the working directory, gitignored). Upgrade that file by hand, back it up first, and say in the change how to upgrade it.

- Adding a column: `ALTER TABLE ... ADD COLUMN`, which SQLite runs in place. The new column must be nullable or have a default.
- Changing a column (its type, nullability, default or foreign key): SQLite's `ALTER TABLE` cannot do this in place. Rebuild the table with SQLite's procedure below: rehearse it first, then cut over.

Rebuild (the same steps in the rehearsal and at cutover):

1. Before beginning the transaction, run `PRAGMA foreign_keys=OFF` (it is a no-op inside a transaction).
2. Note the table's indexes, unique constraints, triggers and views from `sqlite_master`.
3. Begin a transaction (`BEGIN TRANSACTION`).
4. Create the new table with the new schema, under a temporary name.
5. Copy the rows into it from the old table (`INSERT INTO ... SELECT ... FROM ...`).
6. Drop the old table.
7. Rename the new table to the old name.
8. Recreate every index and unique constraint of the old table, and every trigger and view, because dropping the table drops them (for example the unique indexes on `users` username and email and on `families` invite_code in `app/models.py`).
9. Before commit, verify that row counts match for every table touched, run `PRAGMA integrity_check` and `PRAGMA foreign_key_check`, and check that the unique indexes exist in `sqlite_master`.
10. Commit the transaction (`COMMIT`), then restore `foreign_keys` to its prior value (the app does not enable it).

Rehearsal: run the rebuild on a copy of the existing `recipes.db`, never on the original, then start the app on that copy and smoke-test it. The rehearsal copy is thrown away afterwards. Never promote the rehearsal copy: the app kept writing to the original while you rehearsed, and those writes are not in it.

Cutover:

1. Stop the app, so no writer is left: every write to `recipes.db` goes through it.
2. Keep an untouched backup of `recipes.db`: copy it aside and never migrate that copy.
3. Take a fresh snapshot of `recipes.db` now, with the app stopped, and run the rebuild on that snapshot.
4. Verify the snapshot (the checks of rebuild step 9), then promote that freshly migrated snapshot to `recipes.db` and start the app.

Deleting `recipes.db` to get a fresh schema loses every family's data: never do that to an existing database.

## Session secret

The session secret is hard-coded in `SessionMiddleware(secret_key=...)` at `app/main.py:52`. There is no configuration mechanism for it. Changing it needs a code edit, and it logs every user out (the session holds only `user_id`). Do not invent a settings path unless the task asks for one.

## Tasks feature

Code: `app/routers/tasks.py` (prefix `/tasks`), models `TaskList` and `TaskItem` in `app/models.py`.

- Scoping follows the tenancy rule above.
- `list_type` is a free string and is not validated. It defaults to `shopping` (`app/models.py:207`, `app/routers/tasks.py:55`). The UI offers the values `shopping`, `chores` and `other` (the select in `app/templates/tasks.html`); `docs/GLOSSARY.md` defines each.
- Each list and each item has an optional assignee, `assigned_to`, a user id (see the known gap in the router table).

## Other notes

- `app/schemas.py` holds Pydantic models that nothing imports: it is unused.
