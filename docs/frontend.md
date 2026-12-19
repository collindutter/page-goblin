# Frontend

Django renders pages. Cotton owns reusable markup. Datastar handles server-driven updates. Tailwind v4 supplies layout utilities; native CSS owns the visual components. No UI framework sits between the templates and browser.

## Why this split

Tailwind keeps responsive layout local to its markup and removes unused utilities at build time. Native CSS makes component states, themes, pseudo-elements and accessibility rules readable without repeating them across templates. Cotton centralizes markup when a shared class alone is not enough. A SPA or React-only component library would duplicate the existing server-rendered architecture.

Before adding or changing UI, read the [UI principles](ui-principles.md): what earns space on a page, and the PR checklist.

Open the [brand palette](palette.html) locally for live swatches and guidance on choosing shades.

## Files

| File | Responsibility |
| --- | --- |
| `src/css/input.css` | Build entry point and imports |
| `src/css/tokens.css` | Paper/ink palettes, fonts, radii and Tailwind token bridge |
| `src/css/base.css` | Local fonts, typography, focus, safe areas and reduced motion |
| `src/css/components/{controls,forms,navigation,feedback,content}.css` | Shared primitives and states |
| `src/css/components/shell.css` | Navigation, landing, dashboard and Cotton layouts |
| `src/css/components/screens.css` | Screen-specific compositions |
| `src/css/components/club-cycle.css` | Application header, club home, shelf and organizer layouts |
| `src/core/templates/cotton/` | Shared template components |
| `src/static/src/output.css` | Generated, ignored build output |

Run `npm run build:css` or `mise run build:tailwind`. Tailwind v4 uses CSS configuration, not a JavaScript config file.

## Conventions

- Components use `pg-*` classes in `@layer components`. Utilities can override them. Keep layout utilities such as `flex`, `gap-4` and `md:grid-cols-2` in templates.
- Use semantic heading classes (`heading-page`, `heading-section`, etc.) and theme colors, not literal colors for UI states.
- Root `data-theme="paper"` or `"ink"` selects a palette. `@theme inline` exposes semantic utilities such as `bg-base-100` and `text-primary`. Backend constants live in `settings.py`.
- DM Sans and Fraunces are self-hosted Latin variable fonts with system fallbacks. Their SIL OFL licenses live in `src/static/fonts/`.
- Prefer native forms, `<details>` and `<dialog>`. Use Datastar for reactive state and server requests. Preserve IDs used by DOM patches.
- Component class changes must include Python widget attributes and JavaScript selectors, not just HTML.
- Count badges use `<c-notification-indicator>`.

## Interaction contracts

Club tabs keep the existing hashes: `overview` (This read), `meetings` (Meet), `books` (Shelf), `members` (People) and `admin` (Organize). `choose` contains polls. Radio inputs alternate with `.pg-tab-content` siblings; Datastar synchronizes checked properties, keyboard movement and history. Tab changes use `pushState`, avoiding fragment scroll. A default checked tab works without Datastar.

This read owns the single current-book rating/progress form and its patch IDs. Shelf retains previous-book ratings, history and comparisons. Organize is visible to admins and managers; settings and rotation controls retain their admin-only gates. The application header provides a club switcher and a shared navigation dialog on desktop and phones.

Native dialogs retain Escape, focus containment and backdrop-close forms. Navigation restores focus to its opener. Details-based menus work without scripting; remaining focus-based dropdowns expose their contents on `:focus-within`.

Half-star ratings use ten ordered radio inputs with alternating `pg-mask-half-1` and `pg-mask-half-2`. Do not add background-color utilities to them. The group supplies a visible focus outline because masks clip individual outlines.

Ranked ballots retain SortableJS and the existing submission payload. Drag handles also accept Up/Down keys; both paths update Datastar's option order.

Validation errors remain visible beneath labeled fields. Input labels may wrap. Controls use 44px minimum heights; reduced-motion preferences disable transitions. Task forms use `pg-task-form` and wrapping `pg-form-actions`.

Account settings are page links in a labeled navigation landmark, with `aria-current="page"`, not ARIA tabs. Club settings carry each form's operation in a hidden control and render save feedback in a persistent live region.

Book search keeps results open while focus stays inside the widget. Escape dismisses results; clearing a selection restores search focus. Pet Goblin's rename form supports Enter to save and Escape to cancel.

See [the demo and browser checks](frontend-demo.md). Tailwind references: [theme variables](https://tailwindcss.com/docs/theme), [component layers](https://tailwindcss.com/docs/adding-custom-styles).
