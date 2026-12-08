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
4. The router queries SQLAlchemy with `current_user.family_id` in the filter.
5. It returns a `TemplateResponse`, or a 303 redirect, often with a `?message=` text.

Not every route is family-scoped. Three parts do not use `require_family`, because they serve users who are not signed in or have no family yet, and a new login, register or onboarding route must not require it either. `app/routers/auth.py` has no user dependency: `GET /login`, `GET /register` and `GET /logout` read the session directly and take no `get_db`, and `POST /login` and `POST /register` take `Form` parameters and `Depends(get_db)` only. `app/routers/family_routes.py` takes `Depends(get_db)` and calls `get_current_user` in the function body, so a signed-in user with no family can view, create or join one. The dashboard (`/` in `app/main.py`) resolves the user by hand. See Tenancy for how each part is scoped.

## Data model

All models are in `app/models.py`. Tables are created by `create_all` only; there are no migrations.

- `Family` (`families`): the tenant. Has an invite code and `created_by`.
- `User` (`users`): `family_id` is nullable, so a user exists before joining a family. Each user has a colour; defaults come from `DEFAULT_COLORS`.
- `Recipe` (`recipes`): has a nullable `family_id` and an `is_modified` flag. Its children are `Ingredient`, `Direction`, `Tool` and `Spice`, each with a `recipe_id` that cascades on delete. They have no `family_id`.
- `Event` (`events`): has `family_id`. The family members on an event are stored as one comma-joined string of first names (`family_members`); `member_colors` looks each name up by first name and `family_id`.
- `TaskList` (`task_lists`): has `family_id`, a `list_type`, and an optional `assigned_to` user id.
- `TaskItem` (`task_items`): belongs to a `TaskList` through `task_list_id` (cascade delete), with a position, an `is_completed` flag and an optional `assigned_to` user id. It has no `family_id`.

Only top-level content tables carry `family_id`. Child tables are scoped through their parent.

## Tenancy

The rule: every read or write of a top-level row filters by `current_user.family_id`. Child rows are reached only after their parent is loaded with that filter. An insert has no row to filter, so it assigns `family_id=current_user.family_id` to the new row instead (recipe add, event add and task list add do this). Reads, updates and deletes filter by it. The table says how each part holds to it.

| Part | How it is scoped |
| --- | --- |
| `app/routers/recipes.py` | `require_family`. List, the add duplicate check, view, update image, edit and delete filter `Recipe.family_id`. The add itself is an insert: it assigns `family_id=current_user.family_id` to the new `Recipe`, and its child rows follow the recipe. |
| `app/routers/calendar.py` | `require_family`. Month, day, edit and delete filter `Event.family_id`. Add is an insert, not a query: it assigns `family_id=current_user.family_id` to the new `Event` (`app/routers/calendar.py:155-180`), and every create route must do the same. The member filter is a substring match on the name string. |
| `app/routers/tasks.py` | `require_family`. Reads, updates and deletes of lists filter `TaskList.family_id`; add list is an insert that assigns `family_id=current_user.family_id` to the new `TaskList`. Items are added and queried by `task_list_id` only after the list is loaded with the family filter; a new `TaskItem` has no `family_id`. The member list filters `User.family_id`. |
| `app/routers/family_routes.py` | Uses `get_current_user`, not `require_family`, because it serves users who have no family yet. View and leave use the user's own `family_id`; create inserts a `Family` and sets the user's `family_id` to it. Join looks a family up by invite code: the one intended cross-family lookup. |
| `app/routers/auth.py` | Looks users up globally by username or email: no tenant exists yet at login or register. |
| Dashboard (`app/main.py`, route `/`) | Resolves the user by hand: opens its own session with `next(get_db())`, calls `get_current_user`, redirects when the user is missing or `family_id is None`, then filters recipes, events and task lists by `family_id`. |
| `app/family.py` and `Event.member_colors` | Filter users by `family_id`. |

Known gap: the `assigned_to` exception is owned by the tenancy rule in [AGENTS.md](../AGENTS.md#tenancy-rule); it is not restated here.

## Tasks

Code: `app/routers/tasks.py` (prefix `/tasks`), `TaskList` and `TaskItem` in `app/models.py`, templates `tasks.html` and `task_detail.html`.

- `GET /tasks` lists the family's lists; `POST /tasks/add` creates one.
- `GET /tasks/{id}` shows a list and its items.
- `POST /tasks/{id}/items/add` adds an item at the next position (max position of that list plus one).
- `POST /tasks/{id}/items/{item_id}/toggle` flips `is_completed`; `.../delete` removes an item.
- `POST /tasks/{id}/delete` removes a list and its items.
- `list_type` is a free string, default `shopping`; the UI offers `shopping`, `chores` and `other`. It is not validated.
- `assigned_to` is an optional user id on a list or an item (see the known gap under Tenancy).

## Scraper pipeline

`scrape_recipe(url)` in `app/scraper.py`:

1. Fetch the page with `requests` (15 second timeout). A fetch failure raises `ScrapingError`.
2. Primary: `recipe-scrapers` (`_scrape_with_recipe_scrapers`). A `ScrapingError` from it (for example no title) is raised at once, with no fallback; any other error falls through.
3. Fallback: BeautifulSoup reads the `application/ld+json` scripts (`_scrape_with_beautifulsoup`). A `ScrapingError` from it is raised as is; any other error becomes a `ScrapingError` saying the page may have no structured recipe data.
4. Tools and spices are detected from the recipe text by `_extract_tools_and_spices`. It matches whole words against `KNOWN_TOOLS` and `KNOWN_SPICES`, longest name first.
5. The result is a dict of title, url, description, image_url, servings, prep_time, cook_time, total_time, ingredients, directions, tools, spices and nutrients. `app/routers/recipes.py` stores everything but the nutrients as a `Recipe` with its child rows.
