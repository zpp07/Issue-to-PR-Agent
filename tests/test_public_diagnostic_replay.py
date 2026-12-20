import pytest

from benchmark.public_diagnostic_replay import replay


@pytest.mark.parametrize("selector", [
    "tests/private_test.py::test_secret",
    "tests/public_test.py",
    "../outside.py::test_bad",
])
def test_focused_replay_requires_selector_from_public_files(tmp_path, selector):
    item = {"public_test_paths": ["tests/public_test.py"]}
    with pytest.raises(ValueError, match="existing public test file"):
        replay(item, selector, tmp_path / "output")
    assert not (tmp_path / "output").exists()
