"""Build the tests' 7-frame catalogue as a database, inside the runtime image.

CI's smoke test starts the real image on it. The runtime image has no pytest,
so a tiny stand-in for ``pytest.fixture`` lets tests/conftest.py be imported.

    python deploy/make_smoke_db.py /out/optifit.db
"""

import sys
import types
from pathlib import Path

stub = types.ModuleType("pytest")
stub.fixture = lambda *a, **k: a[0] if a and callable(a[0]) else (lambda f: f)
sys.modules.setdefault("pytest", stub)
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from tests.conftest import make_db  # noqa: E402

make_db(Path(sys.argv[1]))
print(f"Smoke-test database written to {sys.argv[1]}")
