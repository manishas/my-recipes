# Glossary

Terms as this codebase uses them. Each entry is one heading holding the bare term. For the rules around them, see `AGENTS.md`.

### family

The tenant. One row in the `families` table (`Family`, `app/models.py:12`). Recipes, events and task lists carry a `family_id` naming their family. How queries are scoped to it is owned by the tenancy rule in [AGENTS.md](../AGENTS.md#tenancy-rule).

### member

A `User` whose `family_id` is that family's id (`User`, `app/models.py:26`). A user with no family is not yet a member of any. Each member has a `color` (a hex string), picked at register time from `DEFAULT_COLORS` in `app/models.py`.

### invite code

The short random string on `Family.invite_code`, generated when a family is created (`app/routers/family_routes.py`). A user joins a family by submitting it. Which lookups may cross families is owned by the tenancy rule in [AGENTS.md](../AGENTS.md#tenancy-rule).

### tools

The cooking tools detected in a recipe (`Tool` rows, child of `Recipe`). Detection matches a keyword list, `KNOWN_TOOLS` in `app/scraper.py`, against the ingredient and direction text. Matching is case-insensitive and whole-word, and the list is tried longest phrase first.

### spices

The spices detected in a recipe (`Spice` rows, child of `Recipe`). Detected the same way as tools, from `KNOWN_SPICES` in `app/scraper.py`.

### modified

`Recipe.is_modified`. It is set to true on any save through the recipe edit route (`/recipes/{id}/edit`), whether or not the text really changed. Templates show a "Modified" badge when it is set. It is not set for an image update.

### family members

The `Event.family_members` column: a comma-joined string of members' first names, not a list or a foreign key (`app/models.py`, `member_list` splits it). Colours are looked up by first name within the event's `family_id`, so two members of one family with the same first name share a match.

### task list

A `TaskList` (`task_lists` table): a titled list owned by a family, with a `list_type` and an optional `assigned_to`. Deleting it deletes its items.

### task item

A `TaskItem` (`task_items` table): one line on a task list, with `text`, `is_completed`, a `position` and an optional `assigned_to`. It has no `family_id`; it is reached only through its task list.

### list_type

`TaskList.list_type`: a free string with no validation, defaulting to `shopping`. The task page offers `shopping`, `chores` and `other`.

### shopping

A `list_type` value, and the default for a new task list.

### chores

A `list_type` value for household chores.

### other

A `list_type` value for any list that is neither shopping nor chores.
