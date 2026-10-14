from uuid import UUID

import pytest


def api():
    try:
        from cad2gis.commands.bindings import IdentityBindings
    except ImportError:
        pytest.fail("G1 identity bindings are not implemented")
    return IdentityBindings


def test_same_native_id_in_two_options_maps_to_distinct_uuid():
    bindings = api()(UUID(int=1), "survey-v1")
    a = bindings.resolve("candidate", "CAND-1", scope="option-a")
    b = bindings.resolve("candidate", "CAND-1", scope="option-b")
    assert a != b
    assert bindings.lookup(a).native_id == "CAND-1"
    assert bindings.lookup(a).scope == "option-a"


def test_bindings_survive_reopening_and_do_not_depend_on_code_or_path():
    first = api()(UUID(int=1), "survey-v1")
    expected = first.resolve("IMB", "fid:7")
    reopened = api()(UUID(int=1), "survey-v1")
    assert reopened.resolve("IMB", "fid:7") == expected
    assert reopened.resolve("IMB", "fid:8") != expected
    assert api()(UUID(int=2), "survey-v1").resolve("IMB", "fid:7") != expected
    assert api()(UUID(int=1), "other-dataset").resolve("IMB", "fid:7") != expected


def test_identity_components_cannot_collide_at_separator_boundaries():
    bindings = api()(UUID(int=1), "survey-v1")
    assert bindings.resolve("a:b", "c", scope="d") != bindings.resolve(
        "a", "b:c", scope="d"
    )


@pytest.mark.parametrize("args", [("", "x", ""), ("IMB", " ", ""), ("IMB", 7, "")])
def test_identity_rejects_missing_or_non_text_native_identity(args):
    bindings = api()(UUID(int=1), "survey-v1")
    with pytest.raises((TypeError, ValueError)):
        bindings.resolve(args[0], args[1], scope=args[2])


def test_reverse_lookup_rejects_unregistered_uuid():
    with pytest.raises(KeyError):
        api()(UUID(int=1), "survey-v1").lookup(UUID(int=999))
