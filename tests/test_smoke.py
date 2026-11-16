"""Smoke test: the package and core dependencies import correctly."""


def test_core_imports():
    import fastapi  # noqa: F401
    import pandas  # noqa: F401
    import optifit

    assert callable(optifit.main)
