# Architecture

my-recipes (Family Portal) is a server-rendered FastAPI app over SQLite. Each family is a tenant. Rules for agents are in `AGENTS.md`; this file describes how the parts fit.

## Parts

Every module is listed by its full path. `app/auth.py` (password and session helpers) and `app/routers/auth.py` (the login routes) are two different files.

- `app/main.py`: creates the FastAPI app, adds `SessionMiddleware`, mounts `/static`, includes each router under `app/routers/` (their order is the `include_router` calls there). It sets up rotating logs in `logs/app.log`, calls `Base.metadata.create_all` at startup, turns `_LoginRequired` into a redirect to `/login` and `_FamilyRequired` into a redirect to `/family`, and serves the dashboard at `/`. The session secret is covered in `AGENTS.md`, not here; `tests/test_agent_docs.py` checks that note against `app/main.py`.
- `app/database.py`: the SQLite engine (its URL, `SQLALCHEMY_DATABASE_URL`, names the file `recipes.db`, relative to the working directory), `SessionLocal`, `Base` and the `get_db` dependency.
- `app/auth.py`: bcrypt hashing, `get_current_user` (reads `user_id` from the session), `require_login` and `require_family`.
- `app/family.py`: `get_family_members`, `get_family_names` and `get_member_color`, all keyed by `family_id`. `get_family_members` opens its own `SessionLocal`; `get_family_names` and `get_member_color` call it.
- `app/models.py`: the SQLAlchemy models (see Data model).
- `app/scraper.py`: fetches a recipe URL and extracts it (see Scraper pipeline).
- `app/schemas.py`: Pydantic models that nothing imports; it is unused.
- `app/routers/__init__.py`: the package marker for `app/routers/`.
- `app/routers/auth.py`: `/login`, `/register` and `/logout` (no prefix).
- `app/routers/family_routes.py`: `/family` page and `create`, `join`, `leave`.
- `app/routers/recipes.py`: `/recipes` list, add, view, update image, edit, delete.
- `app/routers/calendar.py`: `/calendar` month view, day view, add, edit, delete events.
- `app/routers/tasks.py`: `/tasks` lists and their items (see Tasks).
- `app/templates/`: Jinja templates. `app/static/style.css`: the stylesheet.

## Request flow

1. The browser submits a form or loads a page; the FastAPI app in `app/main.py` passes the request to the matching router.
2. On a family-scoped route (every route in `app/routers/recipes.py`, `app/routers/calendar.py` and `app/routers/tasks.py`), the router function takes `Depends(get_db)` for a session and `Depends(require_family)` for the user, plus `Form` parameters only when it reads a submitted form (for example, `GET /tasks` takes none).
3. `require_family` reads `user_id` from the session cookie. No user raises `_LoginRequired` (redirect to `/login`). A user with no family raises `_FamilyRequired` (redirect to `/family`).
4. The router queries SQLAlchemy, scoped under the tenancy rule: [AGENTS.md](../AGENTS.md#tenancy-rule).
5. It returns a `TemplateResponse`, or a 303 redirect, often with a `?message=` text.

Three parts do not take `Depends(require_family)`: `app/routers/auth.py`, `app/routers/family_routes.py` and the dashboard (`/` in `app/main.py`). How each is scoped, and why, is in the router table under Tenancy.

## Data model

All models are in `app/models.py`. Tables are created by `create_all` only; there are no migrations.

- `Family` (`families`): the tenant. Has an invite code and `created_by`.
- `User` (`users`): `family_id` is nullable, so a user exists before joining a family. Each user has a colour; defaults come from `DEFAULT_COLORS`.
- `Recipe` (`recipes`): has a nullable `family_id` and an `is_modified` flag. Its children are `Ingredient`, `Direction`, `Tool` and `Spice`, each with a `recipe_id` that cascades on delete.
- `Event` (`events`): has `family_id`. Its family members are a comma-joined string of first names; see "family members" in [GLOSSARY.md](GLOSSARY.md).
- `TaskList` (`task_lists`): has `family_id`, a `list_type`, and an optional `assigned_to` user id.
- `TaskItem` (`task_items`): belongs to a `TaskList` through `task_list_id` (cascade delete), with a position, an `is_completed` flag and an optional `assigned_to` user id.

## Tenancy

The general rule is in [AGENTS.md](../AGENTS.md#tenancy-rule). This section owns how each router applies it: the table below is the only per-router copy, with one row per file in `app/routers/` and one for the dashboard.

Insert rule: a create route sets `family_id` from the current user (`current_user.family_id`, from `require_family`), never from the request (no form field, query parameter or path segment names the family).

| Part | Reads | Creates | Notes |
|---|---|---|---|
| `app/routers/auth.py` | Users by username or email, globally: no tenant exists yet at login or register. | `register` creates a `User` with no `family_id`. | No `require_family`: it serves signed-out users. |
| `app/routers/family_routes.py` | The family and its members by the user's own `family_id`. `join` looks a `Family` up by invite code, the one intended cross-family lookup. | `create` makes a `Family` and sets the creator's `family_id` to it; `join` sets it to the invited family; `leave` clears it. | Uses `get_current_user`, not `require_family`, because it serves users who have no family yet. |
| `app/routers/recipes.py` | Every route filters `Recipe.family_id == current_user.family_id` (list, duplicate check, view, image, edit, delete). `Ingredient`, `Direction`, `Tool` and `Spice` rows are reached through the loaded recipe. | `add` sets `family_id=current_user.family_id` (`app/routers/recipes.py:105`). | `Depends(require_family)` on every route. |
| `app/routers/calendar.py` | Every route filters `Event.family_id == current_user.family_id` (month, day, edit, delete). The member filter is a substring match on the names string. | `add` sets `family_id=current_user.family_id` (`app/routers/calendar.py:178`). | `Depends(require_family)` on every route. |
| `app/routers/tasks.py` | Lists filter `TaskList.family_id == current_user.family_id`; items are reached through the loaded list; members filter `User.family_id`. | `add` sets `family_id=current_user.family_id` (`app/routers/tasks.py:66`); an item takes the `task_list_id` of the loaded list. | Known gap: `assigned_to` (`app/routers/tasks.py:61,151`) accepts any user id and is not checked against the family. Do not rely on it to isolate users; it is documented, not fixed. |
| dashboard (`app/main.py`) | Recipes, events and task lists filtered by the user's `family_id`. | Nothing. | Resolves the user by hand: it calls `get_current_user` and checks `family_id is None` itself, because it opens its own session instead of using `Depends`. Keep that check when you edit it. |

## Tasks

Code: `app/routers/tasks.py` (prefix `/tasks`), `TaskList` and `TaskItem` in `app/models.py`, templates `tasks.html` and `task_detail.html`.

- `GET /tasks` lists the family's lists; `POST /tasks/add` creates one.
- `GET /tasks/{id}` shows a list and its items.
- `POST /tasks/{id}/items/add` adds an item at the next position (max position of that list plus one).
- `POST /tasks/{id}/items/{item_id}/toggle` flips `is_completed`; `.../delete` removes an item.
- `POST /tasks/{id}/delete` removes a list and its items.
- `list_type` is a free string; its values and default are defined in the code, not here (see the Tasks feature section of [AGENTS.md](../AGENTS.md)).
- `assigned_to` is an optional user id on a list or an item (see the known gap under Tenancy).

## Scraper pipeline

`scrape_recipe(url)` in `app/scraper.py`:

1. Fetch the page with `requests` (15 second timeout). A fetch failure raises `ScrapingError`.
2. Primary: `recipe-scrapers` (`_scrape_with_recipe_scrapers`). A `ScrapingError` from it (for example no title) is raised at once, with no fallback; any other error falls through.
3. Fallback: BeautifulSoup reads the `application/ld+json` scripts (`_scrape_with_beautifulsoup`). A `ScrapingError` from it is raised as is; any other error becomes a `ScrapingError` saying the page may have no structured recipe data.
4. Tools and spices are detected from the recipe text by `_extract_tools_and_spices`. It matches whole words against `KNOWN_TOOLS` and `KNOWN_SPICES`, longest name first.
5. The result is a dict of title, url, description, image_url, servings, prep_time, cook_time, total_time, ingredients, directions, tools, spices and nutrients. `app/routers/recipes.py` stores everything but the nutrients as a `Recipe` with its child rows.
