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

### Static Files

- Tailwind source: `src/static/src/input.css`
- Tailwind output: `src/static/src/output.css`
- Collected static files: `staticfiles/` (gitignored)
- User uploads: `mediafiles/` (gitignored)
- Django Compressor handles CSS/JS compression in production

### Code Quality Standards

Ruff is configured with ALL rules enabled except:
- `PT` (pytest rules)
- `FIX002` (line-contains-todo)
- `COM812` (missing-trailing-comma)

All migration files (`src/**/migrations/*`) are exempt from linting.

Line length: 120 characters
Docstring style: Google convention

You must always run `mise run format` before a task is considered done.

### Type Checking

Pyright is the type checker with django-stubs providing Django type support. When defining Meta classes in models that inherit from `TimestampedModel`, use `# type: ignore[reportIncompatibleVariableOverride]` to suppress the known Django pattern of Meta class inheritance.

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
