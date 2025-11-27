# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

This is a Book Club Management System built with Django 5.2.7 and Python 3.12+. The application supports book club creation, membership management, book selection via polls (including ranked-choice voting), meeting scheduling, and book ratings.

## Tech Stack

- **Backend**: Django 5.2.7 with async view support, Uvicorn ASGI server
- **Database**: SQLite (development), models use UUID primary keys
- **Frontend**: Tailwind CSS v4 (standalone CLI), Django templates
- **Package Management**: UV (Python), mise (task runner)
- **Code Quality**: Ruff (with ALL rules enabled), Pyright, django-stubs, djlint
- **Testing**: pytest with pytest-django
- **Infrastructure**: Docker with multi-stage builds, Redis for caching

## Development Commands

All development commands use mise as the task runner:

- `mise run install` - Install Python, Node dependencies, and pre-commit hooks
- `mise run serve` - Run Django dev server with Tailwind watch mode (port 8000)
- `mise run up` - Start full Docker Compose stack with watch mode
- `mise run migrate` - Run Django migrations
- `mise run makemigrations` - Create new migrations
- `mise run format` - Format code (ruff, djlint, rustywind for Tailwind classes)
- `mise run fix` - Auto-fix linting issues
- `mise run check` - Run all checks (ruff + pyright)
- `mise run test` - Run pytest suite

Single test: `mise run test -- path/to/test.py::test_name`

Docker development: `docker compose up --watch --build` (auto-rebuilds on changes)

## Architecture Patterns

### Django Models and Managers

Here's a quick set of recommendations for how to implement things:

    If you need an alternate constructor for model instances, do it as a manager method (not as a classmethod on the model, or in some other class or code elsewhere). In my ORM tutorial I use the example of a model that stores an RGB color as three integer fields, and implementing a manager method that can build an instance from a hexadecimal value, like RGBColor.objects.from_hex('#000080').
    If you have a custom, complex and/or often-used query against the model’s entire table, do it as either a manager method (if you think you’ll never need to use it chained after other query methods), or as a QuerySet method (if you will need to be able to chain it after other things). And remember you can write a QuerySet subclass with your custom method(s) and then auto-generate a model manager from it.
    If you need more complex fetching of related objects from a single model instance, do it as a method on that model class.
    Any sort of logical operation on only a single model instance should be a method on the model class.
    Any sort of logical operation on a set of instances of the same model should be a method on the model’s manager or its QuerySet.

The base pattern is “things that involve one model instance go on the model class; things involving multiple or all instances go on the model’s QuerySet or manager”.

### Models

All models use UUID primary keys for better distribution and security. The `TimestampedModel` abstract base class provides `created_at` and `updated_at` fields using Django's `DateTimeField` with `auto_now_add` and `auto_now`.

Key relationships:
- `BookClub` ↔ `User` through `BookClubMembership` (with `is_admin` flag)
- `BookClub` → `BookClubConfiguration` (OneToOne)
- `BookClubPoll` supports both ranked-choice and standard voting via `VotingType` choices
- `BookClubPollVoteOption` junction table enables ranked voting with rank ordering

All models include:
- Type-annotated `__str__` methods returning `str`
- Google-style docstrings
- Proper `related_name` on all ForeignKeys
- `ClassVar` type annotations on Meta attributes

### Views

Views use async patterns (`async def`) to support Django's async features. Example:
```python
async def index_view(request: HttpRequest) -> HttpResponse:
    """View docstring."""
    return HttpResponse("content")
```

### Template Spacing

**Layout spacing is handled automatically by `base.html`**, which applies `flex flex-col gap-6` to the content wrapper. This provides consistent 24px spacing between major page sections.

**Spacing guidelines:**
- **Page-level spacing (gap-6 / 24px)**: Automatic from base.html
- **Section-level spacing (gap-4 / 16px)**: Use `<div class="flex flex-col gap-4">` to group related content
- **Tight groupings (gap-2 / 8px)**: For closely related items like form labels and inputs
- **Horizontal layouts (gap-2 to gap-4)**: Use `<div class="flex gap-X">` for inline elements

**Example:**
```html
{% block content %}
    <h1>Page Title</h1>

    <div class="flex flex-col gap-4">
        <h2>Section Title</h2>
        <p>Section content...</p>
    </div>

    <div class="flex flex-col gap-4">
        <h2>Another Section</h2>
        <div>More content...</div>
    </div>
{% endblock %}
```

**Note:** Heading margins are automatically removed within flex containers to prevent double spacing with gap utilities.

### Static Files

- Tailwind source: `src/static/src/input.css`
- Tailwind output: `src/static/src/output.css`
- Collected static files: `staticfiles/` (gitignored)
- User uploads: `mediafiles/` (gitignored)
- ServeStatic handles static file serving with compression and cache busting

### Code Quality Standards

Ruff is configured with ALL rules enabled except:
- `PT` (pytest rules)
- `FIX002` (line-contains-todo)
- `COM812` (missing-trailing-comma)

All migration files (`src/**/migrations/*`) are exempt from linting.

Line length: 120 characters
Docstring style: Google convention

## Project Structure

```
src/
├── bookclub/          # Django project config
├── core/              # Main app (models, views, templates)
├── templates/         # Project-level templates (base.html)
└── static/src/        # Tailwind source files
```

Database schema documented in `docs/database_model.md` (Mermaid ERD).

## Docker

Multi-stage build with non-root user (appuser, UID 1000). The entrypoint script automatically:
1. Runs migrations
2. Compiles Tailwind CSS
3. Collects static files
4. Starts Uvicorn server

Watch mode volumes: `src/`, `staticfiles/`, `mediafiles/`

## Notes

- Settings are development defaults (DEBUG=True)
- Pre-commit hooks run format + check on staged files
- UV is used instead of pip/poetry for faster dependency resolution
- Use context7 when writing daisyUI or datastar code.
- ALWAYS check with me before adding a noqa to suppress a linting error
- Never start the static server yourself.