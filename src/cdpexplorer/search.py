"""Whether a row of the listing says the text somebody typed into the Find box.

Free of Qt, like ``chump.py``: the whole question - does this set of cell
values contain that string - has an answer that has nothing to do with a
window.  The panel in ``gui/find.py`` asks it of each row in turn and moves
the selection to the answer.

The text asked for is always plain text and never a pattern; the two extra
questions a caller can ask are whether the letters have to match, and whether
the text counts only where it stands as a word of its own.
"""

from __future__ import annotations

import re

__all__ = ["row_matches"]

#: What a word is made of here: the same set of characters the Trainz tags are
#: built from, the dash and underscore included because they join the parts of
#: a Trainz name together - to a bare ``\b`` the ``kuid`` of ``kuid-table``
#: would stand at a word edge, which is exactly the half-word the tick box
#: exists to keep out.
_WORD_EDGE = r"[A-Za-z0-9_-]"


def row_matches(
    values: list[str],
    sought: str,
    *,
    match_case: bool = False,
    whole_word: bool = False,
) -> bool:
    """Whether any of a row's cell values says ``sought``.

    With ``whole_word`` the place has to be a word of its own: the characters
    on either side may not continue the word, so a sought ``ancor`` is found
    in ``1w ancor`` and passed over inside ``ancor_v2``.
    """
    if not sought:
        return False
    plain = re.escape(sought)
    pattern = f"(?<!{_WORD_EDGE}){plain}(?!{_WORD_EDGE})" if whole_word else plain
    flags = 0 if match_case else re.IGNORECASE
    return any(re.search(pattern, value or "", flags) for value in values)
