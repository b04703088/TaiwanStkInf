import importlib.util
from pathlib import Path

spec = importlib.util.spec_from_file_location("cp", Path(__file__).resolve().parent.parent / "scripts" / "company_profile.py")
cp = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cp)


def test_profiles_have_sources():
    rows = cp.load()
    assert len(rows) >= 20
    for d in rows:
        assert d["tags"], d["code"]
