"""Icons, fonts and Datastar come from the app's own static files, not a CDN."""

import base64
import hashlib
import re
from http import HTTPStatus
from pathlib import Path

import pytest
from django.conf import settings
from django.contrib.staticfiles import finders
from django.urls import reverse

# The Subresource Integrity hash cdnjs publishes for Font Awesome 6.5.1's all.min.css.
FONT_AWESOME_SRI = "DTOQO9RWCH3ppGqcWaEA1BIZOC6xxalwEsw9c2QQeAIftl+Vegovlnee1c9QX4TctnWMn13TZye+giMm8e2LwA=="


@pytest.mark.django_db
def test_pages_load_icons_and_datastar_from_the_app(client, user):
    """A signed-in page links Datastar and Font Awesome from our static files and preloads the text fonts."""
    client.force_login(user)
    html = client.get(reverse("index")).content.decode()

    assert "cdnjs.cloudflare.com/ajax/libs/font-awesome" not in html
    assert "cdn.jsdelivr.net/gh/starfederation/datastar" not in html
    assert f'src="{settings.STATIC_URL}vendor/datastar-1.0.0-RC.8/datastar.js"' in html
    assert f'href="{settings.STATIC_URL}vendor/fontawesome-free-6.5.1/css/all.min.css"' in html
    for font in ("dm-sans-latin", "fraunces-latin"):
        assert re.search(
            rf'<link rel="preload" href="[^"]*fonts/{font}\.woff2" as="font" type="font/woff2" crossorigin>', html
        )


@pytest.mark.django_db
def test_signed_out_pages_load_them_from_the_app_too(client):
    """The sign-in page uses the same files."""
    response = client.get(reverse("account_login"))
    assert response.status_code == HTTPStatus.OK
    assert "vendor/datastar-1.0.0-RC.8/datastar.js" in response.content.decode()


def test_vendored_font_awesome_is_the_cdn_release():
    """The vendored stylesheet is byte for byte the one the CDN served, and its woff2 fonts are all present."""
    css_path = finders.find("vendor/fontawesome-free-6.5.1/css/all.min.css")
    assert css_path
    css = Path(css_path).read_bytes()
    assert base64.b64encode(hashlib.sha512(css).digest()).decode() == FONT_AWESOME_SRI
    fonts = set(re.findall(rb"\.\./webfonts/([\w-]+\.woff2)", css))
    assert fonts
    for font in fonts:
        assert finders.find(f"vendor/fontawesome-free-6.5.1/webfonts/{font.decode()}"), font


def test_preloaded_fonts_exist():
    """The preloaded fonts are the ones base.css asks for."""
    base_css = (settings.BASE_DIR / "css" / "base.css").read_text()
    for font in ("dm-sans-latin.woff2", "fraunces-latin.woff2"):
        assert f"../fonts/{font}" in base_css
        assert finders.find(f"fonts/{font}")
