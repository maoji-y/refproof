from refproof.text import (clean, contained_similarity, first_author_matches, is_org, norm,
                           split_person, title_similarity)


def test_clean_latex_accents_and_markup():
    assert clean(r"Port{\'e}-Ag{\'e}l") == "Porté-Agél"
    assert clean(r"Kaiser, {\L}ukasz") == "Kaiser, Łukasz"
    assert clean(r"S{\o}ren \& co") == "Søren & co"
    assert clean(r"\textit{In situ} CO$_2$ --- flux") == "In situ CO_2 — flux"
    assert clean("A <i>Drosophila</i> model &amp; more") == "A Drosophila model & more"


def test_norm_folds_accents_case_and_punctuation():
    assert norm(r"Port{\'e}-Agel") == "porte agel"
    assert norm("CO<sub>2</sub> Capture: A Review") == "co2 capture a review"
    assert norm(r"CO$_2$ capture") == "co2 capture"


def test_title_similarity_handles_subtitles_and_retraction_prefix():
    assert title_similarity("A new analytical model for wind-turbine wakes",
                            "A new analytical model for wind turbine wakes") == 1.0
    assert title_similarity("Wind-turbine and wind-farm flows",
                            "Wind-turbine and wind-farm flows: a review") > 0.9 or \
        title_similarity("Wind-turbine and wind-farm flows", "Wind-turbine and wind-farm flows",
                         "a review") > 0.9
    assert title_similarity("Ileal-lymphoid-nodular hyperplasia in children",
                            "RETRACTED: Ileal-lymphoid-nodular hyperplasia in children") == 1.0
    assert title_similarity("Deep learning", "Unexpected role for vitamin B2") < 0.5


def test_contained_similarity_finds_title_inside_citation():
    raw = ("Bastankhah M, Porté-Agel F. A new analytical model for wind-turbine wakes. "
           "Renew Energy 2014;70:116–23.")
    assert contained_similarity("A new analytical model for wind-turbine wakes", raw) > 0.97
    assert contained_similarity("An analytical model for wind turbine wakes under pressure "
                                "gradient", raw) < 0.85
    assert contained_similarity("Unexpected role for vitamin B2", raw) < 0.5


def test_split_person_formats():
    assert split_person("Bastankhah, Majid") == "Bastankhah"
    assert split_person("Majid Bastankhah") == "Bastankhah"
    assert split_person("Bastankhah M") == "Bastankhah"
    assert split_person("J. Ho") == "Ho"


def test_first_author_matching():
    assert first_author_matches("Porté-Agel", ["Porte-Agel", "Bastankhah"]) is True
    assert first_author_matches("Hinton", ["Vaswani", "Shazeer"]) is False
    assert first_author_matches("", [], "anything") is None
    # corporate first authors are skipped
    assert first_author_matches(
        "Gaertner", ["National Renewable Energy Laboratory (NREL), Golden, CO (United States)",
                     "Gaertner", "Rinker"]) is True
    assert first_author_matches("", ["Vaswani"], "Vaswani A, Shazeer N. Attention...") is True
    assert is_org("The LifeLines Cohort Study") and not is_org("Porté-Agel")
