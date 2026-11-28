from crawler.extract.jsonpath import first, resolve

DOC = {
    "a": {"b": 1, "c": None, "arr": [1, 2, 3]},
    "posts": [
        {"title": "t1", "meta": {"date": "d1"}},
        {"title": "t2", "meta": {"date": "d2"}},
    ],
    "items": [{"title": "x"}, {"title": "y"}],
}


def test_plain_path():
    assert resolve(DOC, "$.a.b") == [1]


def test_missing_path_returns_empty():
    assert resolve(DOC, "$.a.zzz") == []


def test_wildcard_list():
    assert resolve(DOC, "$.a.arr[*]") == [1, 2, 3]


def test_index():
    assert resolve(DOC, "$.a.arr[0]") == [1]


def test_root_wildcard():
    assert resolve(["x", "y"], "$[*]") == ["x", "y"]


def test_nested_after_wildcard():
    assert resolve(DOC, "$.posts[*].title") == ["t1", "t2"]


def test_two_levels_nesting():
    assert resolve(DOC, "$.posts[*].meta.date") == ["d1", "d2"]


def test_first():
    assert first(DOC, "$.a.arr") == [1, 2, 3]
    assert first(DOC, "$.missing") is None


def test_wordpress_nested_rendered():
    wp = [{"title": {"rendered": "Hello"}, "link": "u"}]
    assert resolve(wp, "$[0].title.rendered") == ["Hello"]
