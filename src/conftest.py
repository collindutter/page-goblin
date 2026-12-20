"""Test settings shared by every app's tests."""

from typing import TYPE_CHECKING

import pytest
from django.test import override_settings

if TYPE_CHECKING:
    from collections.abc import Iterator


@pytest.fixture(autouse=True, scope="session")
def _fast_password_hasher() -> Iterator[None]:
    """Hash test passwords with MD5 instead of PBKDF2.

    Django's default hasher is deliberately slow (about a million rounds), and most
    fixtures create users with a password, so it was most of the test suite's run time
    (3.5 minutes down to under 1 on four cores). MD5 is unsafe for real passwords and is
    used here only for throwaway test users.
    """
    with override_settings(PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"]):
        yield
