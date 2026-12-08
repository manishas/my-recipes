# Architecture

my-recipes (Family Portal) is a server-rendered FastAPI app over SQLite. Each family is a tenant. Rules for agents are in `AGENTS.md`; this file describes how the parts fit.

## Parts

Every module is listed by its full path. `app/auth.py` (password and session helpers) and `app/routers/auth.py` (the login routes) are two different files.

- `app/main.py`: creates the FastAPI app, adds `SessionMiddleware`, mounts `/static`, includes the routers in this order: auth, family_routes, recipes, calendar, tasks. It sets up rotating logs in `logs/app.log`, calls `Base.metadata.create_all` at startup, turns `_LoginRequired` into a redirect to `/login` and `_FamilyRequired` into a redirect to `/family`, and serves the dashboard at `/`. The session secret is covered in `AGENTS.md`, not here; `tests/test_agent_docs.py` checks that note against `app/main.py`.
- `app/database.py`: the SQLite engine (`sqlite:///./recipes.db`, relative to the working directory), `SessionLocal`, `Base` and the `get_db` dependency.
- `app/auth.py`: bcrypt hashing, `get_current_user` (reads `user_id` from the session), `require_login` and `require_family`.
- `app/family.py`: `get_family_members`, `get_family_names` and `get_member_color`, all keyed by `family_id`. Each opens its own `SessionLocal`.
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

Three parts do not take `Depends(require_family)`: `app/routers/auth.py`, `app/routers/family_routes.py` and the dashboard (`/` in `app/main.py`). How each is scoped, and why, is owned by [AGENTS.md](../AGENTS.md#tenancy-rule).

## Data model

All models are in `app/models.py`. Tables are created by `create_all` only; there are no migrations.

- `Family` (`families`): the tenant. Has an invite code and `created_by`.
- `User` (`users`): `family_id` is nullable, so a user exists before joining a family. Each user has a colour; defaults come from `DEFAULT_COLORS`.
- `Recipe` (`recipes`): has a nullable `family_id` and an `is_modified` flag. Its children are `Ingredient`, `Direction`, `Tool` and `Spice`, each with a `recipe_id` that cascades on delete.
- `Event` (`events`): has `family_id`. Its family members are a comma-joined string of first names; see "family members" in [GLOSSARY.md](GLOSSARY.md).
- `TaskList` (`task_lists`): has `family_id`, a `list_type`, and an optional `assigned_to` user id.
- `TaskItem` (`task_items`): belongs to a `TaskList` through `task_list_id` (cascade delete), with a position, an `is_completed` flag and an optional `assigned_to` user id.

## Tenancy

Tenancy is owned by [AGENTS.md](../AGENTS.md#tenancy-rule): the family filter rule, its exceptions and the known `assigned_to` gap. This file does not restate them.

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
