"""Tests for cdpexplorer.authors: the names behind the author ids.

The two things worth pinning down are the page and the file.  The page is a
fifteen-year-old script whose answers are copied here exactly as it gives them -
found, not found, and an id that is nobody at all - because a parser written
against what a page is supposed to say stops working on what it does say.  The
file is the record stream Trainz keeps in its own ``assets.tdx``, described in
``tdx-format.md``, so it is checked as a format: the bytes of one record, a file
cut short in the middle, and a file that is the game's database rather than this
program's table.

Nothing here reaches the internet.
"""

from __future__ import annotations

import pytest

from cdpexplorer.authors import (
    AUTHORS_NAME,
    GAME_TDX_MAGIC,
    PROFILE_URL,
    AuthorCache,
    authors_file,
    lookup,
    pack_record,
    parse_reply,
    read_records,
    reserved_name,
)

# ---------------------------------------------------------------------------
# the answers, as the page gives them
# ---------------------------------------------------------------------------
FOUND = """
0
{
userid 474195
profileid 444195
username VVMM
}
"""

NOT_FOUND = """
0
{
userid 4033655
result "NOT FOUND"
}
"""

BUILTIN = """
0
{
userid -1
profileid 1
username Helpdesk
}
"""


def test_an_account_found_on_the_page_comes_back_with_its_profile():
    assert parse_reply(FOUND, 474195) == ("VVMM", 444195)


def test_an_account_that_is_not_there_is_no_name():
    assert parse_reply(NOT_FOUND, 4033655) is None


def test_asking_the_page_about_an_account_that_is_not_there_answers_nothing():
    def answer(request, *, timeout):
        return _Page(NOT_FOUND.encode("utf-8"))

    assert lookup(4033655, opener=answer) is None


def test_a_request_that_cannot_be_made_raises_rather_than_saying_nobody_is_there():
    """No route, no server and no time are not answers about the account."""
    def refuse(request, *, timeout):
        raise OSError("no route to the host")

    with pytest.raises(OSError):
        lookup(474195, opener=refuse)


def test_the_build_in_account_of_negative_ids_is_a_name_like_any_other():
    """``#-1`` answers ``Helpdesk`` on the page, which is why it is not asked."""
    assert parse_reply(BUILTIN, -1) == ("Helpdesk", 1)


def test_a_page_that_says_nothing_at_all_is_no_name():
    assert parse_reply("", 1234) is None
    assert parse_reply("0\n", 1234) is None


def test_a_page_that_is_not_the_page_at_all_is_no_name():
    """A server that has gone wrong says so in HTML, and HTML has no answer."""
    assert parse_reply("<html><body>Database error</body></html>", 1234) is None


def test_an_answer_about_somebody_else_is_not_the_name_that_was_asked_for():
    assert parse_reply(FOUND, 999999) is None


def test_a_name_with_a_space_in_it_keeps_all_of_it():
    page = '0\n{\nuserid 7\nprofileid 8\nusername "Old Fart Hands"\n}\n'
    assert parse_reply(page, 7) == ("Old Fart Hands", 8)


def test_the_page_writes_its_lines_with_spaces_and_the_name_last():
    """Key order is not fixed; the name is looked for by its word, not its place."""
    page = "0\n{\nusername ge_alex\nprofileid 300000\nuserid 300000\n}\n"
    assert parse_reply(page, 300000) == ("ge_alex", 300000)


# ---------------------------------------------------------------------------
# the request, and what comes back
# ---------------------------------------------------------------------------
class _Page:
    """A response, as far as :func:`lookup` cares: a body, read once."""

    def __init__(self, body: bytes) -> None:
        self._body = body

    def read(self) -> bytes:
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def test_the_request_is_the_one_the_game_sends():
    """The same page, the same search, and no more of a visitor than the game.

    The timeout is asked for by name, because the second thing ``urlopen`` takes
    is the body of a POST: a number written in that place is a request that falls
    apart somewhere inside ``http.client``.
    """
    asked = []

    def open_it(request, *, timeout):
        asked.append((request.full_url, request.get_header("User-agent"), timeout))
        return _Page(b"0\n{\nuserid 474195\nprofileid 444195\nusername VVMM\n}\n")

    assert lookup(474195, opener=open_it) == ("VVMM", 444195)
    url, agent, timeout = asked[0]
    assert url == f"{PROFILE_URL}?SearchCriteria=474195&SearchType=1"
    assert agent
    assert timeout > 0, "the page is old and slow, so the wait is spelled out"


def test_a_negative_id_is_answered_by_the_page_as_any_other():
    """What the page says about ``#-1`` - which is why this program does not ask.

    The id is settled by :func:`reserved_name` instead, because the account
    behind the number is a login, not the maker of a built-in asset.
    """
    asked = []

    def open_it(request, *, timeout):
        asked.append(request.full_url)
        return _Page(BUILTIN.encode("utf-8"))

    assert lookup(-1, opener=open_it) == ("Helpdesk", 1)
    assert asked == [f"{PROFILE_URL}?SearchCriteria=-1&SearchType=1"]


# ---------------------------------------------------------------------------
# the ids that are not accounts
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    "user_id,name",
    [
        (0, "-"),
        (-2, "unknown"),
        (-1, "Auran"),
        (-3, "Auran"),
        (-16777032, "Auran"),
        (474195, ""),
        (1, ""),
    ],
)
def test_an_id_that_is_not_an_account_has_its_name_written_down_here(user_id, name):
    assert reserved_name(user_id) == name


def test_such_an_id_is_never_read_out_of_the_name_table(where):
    """An old file may hold ``#-1``; its own name is the one that is shown."""
    where.write_bytes(
        pack_record(-1, 1, "Helpdesk") + pack_record(474195, 444195, "VVMM")
    )
    cache = AuthorCache(where)
    assert cache.name(-1) == ""
    assert cache.name(474195) == "VVMM"
    assert len(cache) == 1


def test_such_an_id_is_never_written_to_the_name_table(where):
    cache = AuthorCache(where)
    cache.add(-1, "Helpdesk", 1)
    cache.add(0, "Auran", 6869)
    cache.add(-2, "someone", 3)
    cache.save()
    assert where.read_bytes() == b""
    assert len(cache) == 0


# ---------------------------------------------------------------------------
# one record, and a file of them
# ---------------------------------------------------------------------------
def test_one_record_is_a_length_the_name_a_NUL_and_two_numbers():
    """The length counts the NUL, which is the part that is easy to get wrong."""
    assert pack_record(474195, 444195, "VVMM") == (
        b"\x05\x00\x00\x00"  # four for VVMM, and its NUL
        b"VVMM\x00"
        b"\x23\xc7\x06\x00"  # profileid 444195
        b"\x53\x3c\x07\x00"  # userid 474195
    )


def test_a_negative_user_id_is_written_and_read_back_as_the_same_number():
    """Trainz counts its own assets from -1, and the record has to carry that."""
    record = pack_record(-1, 1, "Helpdesk")
    assert list(read_records(record)) == [(-1, 1, "Helpdesk")]


def test_a_file_of_records_gives_back_every_name_in_it():
    data = pack_record(474195, 444195, "VVMM") + pack_record(330374, 300374, "francelinetony")
    assert list(read_records(data)) == [
        (474195, 444195, "VVMM"),
        (330374, 300374, "francelinetony"),
    ]


def test_a_file_cut_short_in_a_record_loses_that_record_and_keeps_the_rest():
    """Half a file is what a program stopped halfway leaves behind."""
    whole = pack_record(1, 2, "one") + pack_record(3, 4, "two")
    cut = whole[:-3]
    assert list(read_records(cut)) == [(1, 2, "one")]


def test_a_length_that_does_not_add_up_ends_the_file_where_it_is():
    """Nothing after a record that cannot be measured is worth trusting."""
    broken = pack_record(1, 2, "one") + b"\xff\xff\xff\xffname"
    assert list(read_records(broken)) == [(1, 2, "one")]


def test_no_name_means_no_record():
    """A record of nothing at all would hold a kuid to no author."""
    assert list(read_records(b"\x01\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00")) == []
    with pytest.raises(ValueError):
        pack_record(1, 2, "")


def test_a_name_of_anything_the_file_can_hold_is_a_record():
    """Trainz's own reader takes the bytes as they are, and so does this one."""
    odd = pack_record(5, 6, "Grünbeck")
    assert list(read_records(odd)) == [(5, 6, "Grünbeck")]


# ---------------------------------------------------------------------------
# the file as the program uses it
# ---------------------------------------------------------------------------
@pytest.fixture
def where(tmp_path):
    """The name table, in a folder that is not the real settings folder."""
    return tmp_path / AUTHORS_NAME


def test_the_name_table_lives_beside_the_settings_file():
    assert authors_file().name == "local_assets.tdx"
    assert authors_file().parent.name == "CDPExplorer"


def test_no_file_yet_is_no_names_and_no_complaint(where):
    cache = AuthorCache(where)
    assert cache.broken == ""
    assert len(cache) == 0
    assert cache.name(474195) == ""
    assert not where.exists(), "looking something up leaves nothing behind"


def test_a_name_learned_once_is_on_the_file_and_in_the_next_window(where):
    cache = AuthorCache(where)
    cache.add(474195, "VVMM", 444195)
    cache.add(393457, "shaggy_PL", 363457)
    cache.save()

    again = AuthorCache(where)
    assert again.broken == ""
    assert again.name(474195) == "VVMM"
    assert again.name(393457) == "shaggy_PL"
    assert len(again) == 2


def test_the_name_is_kept_spelled_as_the_server_spelled_it(where):
    """The game lowercases its own copy; the listing is meant to show the name."""
    cache = AuthorCache(where)
    cache.add(474195, "VVMM", 444195)
    cache.save()
    assert AuthorCache(where).name(474195) == "VVMM"


def test_an_id_the_server_does_not_know_is_not_written_down(where):
    """A NOT FOUND is today's answer, and an account can appear by next week."""
    cache = AuthorCache(where)
    cache.add(4033655, "")
    cache.save()
    assert where.read_bytes() == b""


def test_the_whole_file_is_rewritten_rather_than_added_to(where):
    cache = AuthorCache(where)
    cache.add(1, "one", 1)
    cache.save()
    cache.add(2, "two", 2)
    cache.add(1, "someone else", 1)
    cache.save()

    again = AuthorCache(where)
    assert len(again) == 2
    assert again.name(1) == "someone else"


def test_clearing_forgets_the_names_and_takes_the_file_away(where):
    cache = AuthorCache(where)
    cache.add(474195, "VVMM", 444195)
    cache.save()
    assert where.is_file()

    cache.clear()
    assert len(cache) == 0
    assert cache.name(474195) == ""
    assert not where.exists()


def test_clearing_a_cache_that_was_never_written_is_not_a_complaint(where):
    cache = AuthorCache(where)
    cache.clear()
    assert cache.broken == ""
    assert not where.exists()


def test_the_games_own_database_is_not_read_as_though_it_were_this_program_s(where):
    """``assets.tdx`` in a Trainz folder has the same name and a table of its own."""
    where.write_bytes(GAME_TDX_MAGIC + pack_record(1, 2, "one"))
    cache = AuthorCache(where)
    assert cache.name(1) == ""
    assert "local_assets.tdx" in cache.broken
    assert "Trainz" in cache.broken


def test_a_folder_where_the_table_should_be_is_no_names_and_no_fuss(where):
    """Somebody made a folder of the name; there is nothing in it to read."""
    where.mkdir()
    cache = AuthorCache(where)
    assert len(cache) == 0
    assert cache.broken == ""


def test_a_file_that_cannot_be_written_leaves_the_reason(tmp_path):
    """The folder the table goes in is sometimes a file, or read-only."""
    blocked = tmp_path / "settings.json"
    blocked.write_text("in the way of the folder it needs", encoding="utf-8")
    cache = AuthorCache(blocked / AUTHORS_NAME)
    cache.add(1, "one", 1)
    cache.save()
    assert "could not write" in cache.broken
