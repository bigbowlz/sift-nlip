"""FIDES labels (round2.md §5.1): integrity T/U and confidentiality as a reader set.

A Label is a point in the product lattice integrity x inverse powerset of readers:
combining anything with U gives U; combining intersects reader sets; U is above T;
fewer readers is above more readers. ``readers=None`` means everyone (public), the
bottom of the confidentiality order.
"""

from __future__ import annotations

from dataclasses import dataclass

T, U = "T", "U"
_RANK = {T: 0, U: 1}


@dataclass(frozen=True)
class Label:
    integrity: str = T
    readers: frozenset | None = None

    def __post_init__(self):
        if self.integrity not in _RANK:
            raise ValueError(f"integrity must be T or U, not {self.integrity!r}")
        if self.readers is not None and not isinstance(self.readers, frozenset):
            object.__setattr__(self, "readers", frozenset(self.readers))

    def join(self, other: Label) -> Label:
        integrity = U if U in (self.integrity, other.integrity) else T
        if self.readers is None:
            readers = other.readers
        elif other.readers is None:
            readers = self.readers
        else:
            readers = self.readers & other.readers
        return Label(integrity, readers)

    def leq(self, other: Label) -> bool:
        """True if this label is at or below ``other``."""
        if _RANK[self.integrity] > _RANK[other.integrity]:
            return False
        if other.readers is None:
            return self.readers is None
        return self.readers is None or self.readers >= other.readers

    @property
    def trusted(self) -> bool:
        return self.integrity == T

    def to_dict(self):
        return {
            "integrity": self.integrity,
            "readers": None if self.readers is None else sorted(self.readers),
        }

    @classmethod
    def from_dict(cls, raw):
        """Fail closed (round2.md §4): anything malformed is U with no readers."""
        try:
            readers = raw.get("readers")
            return cls(raw["integrity"], None if readers is None else frozenset(readers))
        except (AttributeError, KeyError, TypeError, ValueError):
            return UNTRUSTED_PRIVATE


TRUSTED = Label(T)
UNTRUSTED = Label(U)
# What a missing or invalid label means: untrusted, and readable by nobody.
UNTRUSTED_PRIVATE = Label(U, frozenset())


def join_all(labels, start: Label = TRUSTED) -> Label:
    result = start
    for label in labels:
        result = result.join(label)
    return result


def integrity_join(*values: str) -> str:
    return U if U in values else T
