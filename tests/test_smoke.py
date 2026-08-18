import sys

import interview_bruder


def test_python_is_39_or_newer():
    assert sys.version_info[:2] >= (3, 9)


def test_package_is_importable():
    assert interview_bruder.__version__ == "0.1.0"
