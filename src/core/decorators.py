"""Custom decorators for the core app."""

from collections.abc import Callable
from typing import Any, TypeVar

from guardian.decorators import permission_required as guardian_permission_required

_View = TypeVar("_View", bound=Callable[..., Any])


def permission_required(
    perm: str,
    lookup_variables: tuple[Any, ...] | None = None,
    **kwargs: Any,  # noqa: ANN401
) -> Callable[[_View], _View]:
    """Wrapper around guardian's permission_required that returns 404 by default.

    This prevents information disclosure (confirming resource existence) and avoids
    infinite redirect loops for authenticated users without permission.
    """
    kwargs.setdefault("return_404", True)
    return guardian_permission_required(perm, lookup_variables, **kwargs)  # type: ignore[return-value]
