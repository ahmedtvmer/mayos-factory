import pytest


@pytest.mark.parametrize("x", ["private words"])
def test_fails(x):
    raise AssertionError
