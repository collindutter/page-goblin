# Vendored front-end files

Served from our own static files instead of a CDN, so a slow or blocked CDN can't leave
pages without working taps (Datastar) or icons (Font Awesome). Each folder holds one exact
upstream release, unchanged, with its license. Update by replacing the folder with a newer
release and changing the path in `src/templates/base.html`.

| Folder | Source | Notes |
|--------|--------|-------|
| `datastar-1.0.0-RC.8/` | `https://cdn.jsdelivr.net/gh/starfederation/datastar@1.0.0-RC.8/bundles/datastar.js` | Source map left out (only used by browser dev tools). |
| `fontawesome-free-6.5.1/` | `https://cdnjs.cloudflare.com/ajax/libs/font-awesome/6.5.1/` (`css/all.min.css`, `webfonts/*.woff2`) | `all.min.css` matches the SRI hash the CDN link used. The `.ttf` fallbacks are left out: every browser that runs Datastar reads `.woff2`. |

The app's own text fonts live in `src/static/fonts/` and are preloaded in `base.html`.
