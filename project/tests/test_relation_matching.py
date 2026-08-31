from cad2gis.relation_matching import unique_complete_matching


def test_returns_only_complete_matching_when_it_is_unique():
    assert unique_complete_matching(
        {"A": {1, 2}, "B": {2}}, {1, 2}
    ) == {"A": 1, "B": 2}


def test_rejects_second_complete_matching():
    assert unique_complete_matching(
        {"A": {1, 2}, "B": {1, 2}}, {1, 2}
    ) is None


def test_rejects_partial_matching():
    assert unique_complete_matching({"A": {1}}, {1, 2}) is None
