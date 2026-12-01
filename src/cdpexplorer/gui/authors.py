"""Asking for the account names behind author ids, on a thread of its own.

:func:`cdpexplorer.authors.lookup` is one HTTP request, and the listing may be
short of names for a hundred user ids at once.  Doing that on the window's thread
would freeze it; doing it all at once would be rude to a server that is fifteen
years old and still answering.  So: one worker thread, one request at a time, a
breather between them, and answers sent back across as signals so the Author
column fills in a few names at a time while the window carries on being a window.

The run is background work rather than a job somebody watches: it does not drive
the bar in the status line or the Cancel button next to it, because opening a pack
and extracting one stay the two runs a person might want to stop.  It can still be
stopped - closing the window or turning the setting off does that - and it stops
between requests, so at most one request is still on its way.
"""

from __future__ import annotations

from http.client import HTTPException
from typing import Callable, Iterable

from PyQt6.QtCore import QThread, pyqtSignal

from ..authors import lookup

__all__ = ["AuthorWorker"]

#: how long to sit between one answer and the next request, in seconds
#:
#: The page answers in about a third of a second, so asking as fast as that would
#: be about three requests a second for as long as the listing needs names.  A
#: pause of the same length again keeps it to one at a time, which is what the
#: server sees either way and what a shared script can put up with.
PAUSE = 0.4


class AuthorWorker(QThread):
    """Looks up a list of user ids one at a time, away from the window.

    :sig resolved: ``(user id, account name, profile id)`` for an id the server
        knows.
    :sig unknown: a user id the server answered "NOT FOUND" for.
    :sig failed: ``(user id, why)`` for a request that never got an answer - no
        route, no server, no time.  The run carries on with the next id, because
        one request going wrong says nothing about the accounts.
    :sig progressed: ``(done, total)`` after each id the run asked about.
    :sig completed: how many were found, how many were not, how many could not be
        asked, and whether the run stopped before it was through the list.
    """

    resolved = pyqtSignal(int, str, int)
    unknown = pyqtSignal(int)
    failed = pyqtSignal(int, str)
    progressed = pyqtSignal(int, int)
    completed = pyqtSignal(int, int, int, bool)

    def __init__(
        self,
        user_ids: Iterable[int],
        *,
        fetch: Callable[[int], tuple[str, int] | None] | None = None,
        pause: float | None = None,
    ) -> None:
        super().__init__()
        self.user_ids = list(user_ids)
        #: what asks the server; a test hands over something that does not
        self.fetch = fetch or lookup
        self.pause = PAUSE if pause is None else pause
        self._stopping = False

    def run(self) -> None:  # QThread entry point
        total = len(self.user_ids)
        done = found = missing = bad = 0
        for user_id in self.user_ids:
            if self._stopping:
                break
            try:
                answer = self.fetch(user_id)
            except (OSError, ValueError, HTTPException) as exc:
                bad += 1
                self.failed.emit(user_id, str(exc))
            else:
                if answer is None:
                    missing += 1
                    self.unknown.emit(user_id)
                else:
                    found += 1
                    self.resolved.emit(user_id, answer[0], answer[1])
            done += 1
            self.progressed.emit(done, total)
            if done < total and not self._stopping:
                self._rest()
        self.completed.emit(found, missing, bad, done < total)

    def _rest(self) -> None:
        """Sit out the pause between two requests, notice a stop partway through."""
        left = int(self.pause * 1000)
        while left > 0 and not self._stopping:
            step = min(left, 100)
            self.msleep(step)
            left -= step

    def stop(self) -> None:
        """Ask the run to stop before the next request.

        The request in flight is answered and reported - pulling a half-finished
        request to bits gains nothing - and nothing after it is started.
        """
        self._stopping = True
