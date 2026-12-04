"""Skip tests that read exemplar data when the .jsonl files are absent (the public repo
leaves them out; design 2026-11-29). The skip reason is the command that fetches them."""

import pytest

from sift_construction import exemplars

FETCH = "python -m sift_construction.exemplars fetch"


def needs(*names):
    missing = [
        n for n in names if not (exemplars.EXEMPLAR_DIR / n / exemplars.SETS[n].file).is_file()
    ]
    return pytest.mark.skipif(
        bool(missing),
        reason=f"exemplar data not present ({', '.join(missing)}); run: {FETCH}",
    )
