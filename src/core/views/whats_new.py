"""The What's new page: release notes for signed-in members."""

from __future__ import annotations

from typing import TYPE_CHECKING, cast

from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.http import HttpResponse
from django.template.response import TemplateResponse
from django.views.decorators.http import require_http_methods

from core.whats_new import combine_releases, highlights_for, published_releases, releases_since
from core.whats_new_links import try_it_url

if TYPE_CHECKING:
    from django.http import HttpRequest

    from core.models import User


@require_http_methods(["GET", "POST"])
@login_required
def whats_new_view(request: HttpRequest) -> TemplateResponse | HttpResponse:
    """Show what changed since the member last caught up, then the full history.

    GET shows the page and marks the notes as seen. POST only marks them as seen, for the
    dashboard notice's dismiss button.
    """
    user = cast("User", request.user)
    if request.method == "POST":
        user.mark_whats_new_seen()
        return HttpResponse(status=204)

    releases = published_releases()
    seen_version = user.whats_new_seen_version
    new_releases = releases_since(seen_version, releases)
    context = {
        "new_releases": new_releases,
        "highlights": [
            {"highlight": highlight, "try_url": try_it_url(highlight.try_key, user)}
            for highlight in highlights_for(new_releases, releases)
        ],
        "new_groups": combine_releases(new_releases),
        "new_note_count": sum(release.note_count for release in new_releases),
        "seen_version": seen_version,
        "current_version": settings.APP_VERSION,
        "releases": releases,
        "share_url": request.build_absolute_uri(request.path),
    }
    user.mark_whats_new_seen()
    return TemplateResponse(request, "core/whats_new.html", context)
