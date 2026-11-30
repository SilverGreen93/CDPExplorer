"""The search behind the Find panel: which cell values say which text."""

from cdpexplorer.search import row_matches

ROW = ["<kuid:5699:223000>", "1w ancor", "track", "WX", "1.3", "RO", "2000s", "",
       "tests\\test_files\\5st.cdp"]


def test_a_plain_search_finds_the_text_in_any_column():
    assert row_matches(ROW, "ancor")
    assert row_matches(ROW, "5st.cdp")
    assert not row_matches(ROW, "vehicle")


def test_a_search_ignores_the_letters_case_unless_asked_not_to():
    assert row_matches(ROW, "ANCOR")
    assert row_matches(ROW, "ANCOR", match_case=True) is False
    assert row_matches(ROW, "ancor", match_case=True)


def test_whole_word_keeps_out_the_text_joined_into_a_longer_word():
    joined = ["<kuid:303030:10091>", "Al_trava_1", "scenery", "BH", "1.0", "SU", "1950s", "",
              "pack.cdp"]
    assert row_matches(joined, "trava")
    assert row_matches(joined, "trava", whole_word=True) is False
    assert row_matches(joined, "Al_trava_1", whole_word=True)
    # the dash is a word character here too: kuid-table is one word, not two
    assert row_matches(["kuid-table", ""], "kuid", whole_word=True) is False
    # and a match ringed on one side only is still half a word
    assert row_matches(ROW, "ancor", whole_word=True)


def test_special_characters_are_text_and_never_a_pattern():
    assert not row_matches(ROW, "5st.cdx")
    assert row_matches(ROW, "<kuid:5699:223000>", whole_word=True)


def test_looking_for_nothing_finds_nothing():
    assert not row_matches(ROW, "")
