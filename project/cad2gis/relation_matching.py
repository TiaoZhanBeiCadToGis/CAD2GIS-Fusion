"""Deterministic evidence matching helpers shared by service resolvers."""

from __future__ import annotations

from collections.abc import Hashable, Mapping, Set as AbstractSet
from typing import Dict, Optional, TypeVar


Left = TypeVar("Left", bound=Hashable)
Right = TypeVar("Right", bound=Hashable)


def _stable_key(value: Hashable) -> tuple[str, str]:
    return type(value).__name__, repr(value)


def unique_complete_matching(
    candidate_rights: Mapping[Left, AbstractSet[Right]],
    available_rights: AbstractSet[Right],
) -> Optional[Dict[Left, Right]]:
    """Return the sole complete left-to-right matching, if one exists.

    Completeness requires equal partition sizes and participation by every
    available right node.  Uniqueness is proven by excluding each selected
    edge in turn; if any exclusion still permits a complete matching, the
    relation remains ambiguous and ``None`` is returned.
    """

    right_nodes = set(available_rights)
    if not candidate_rights or len(candidate_rights) != len(right_nodes):
        return None
    normalized = {
        left: set(rights) & right_nodes
        for left, rights in candidate_rights.items()
    }
    if any(not rights for rights in normalized.values()):
        return None
    if set().union(*normalized.values()) != right_nodes:
        return None

    def perfect_matching(
        forbidden: Optional[tuple[Left, Right]] = None,
    ) -> Optional[Dict[Left, Right]]:
        right_to_left: Dict[Right, Left] = {}

        def augment(left: Left, visited: set[Right]) -> bool:
            for right in sorted(normalized[left], key=_stable_key):
                if forbidden == (left, right) or right in visited:
                    continue
                visited.add(right)
                owner = right_to_left.get(right)
                if owner is None or augment(owner, visited):
                    right_to_left[right] = left
                    return True
            return False

        ordered_lefts = sorted(
            normalized,
            key=lambda left: (len(normalized[left]), *_stable_key(left)),
        )
        for left in ordered_lefts:
            if not augment(left, set()):
                return None
        return {left: right for right, left in right_to_left.items()}

    selected = perfect_matching()
    if selected is None or len(selected) != len(normalized):
        return None
    for edge in selected.items():
        if perfect_matching(edge) is not None:
            return None
    return selected
