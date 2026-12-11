"""config/supply/*.json 的完整性：連線、出處都要指到存在的節點與來源。"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import supply_site  # noqa: E402


def test_chain_files_consistent():
    chains = supply_site.load_chains(ROOT)
    assert chains
    for ch in chains:
        layers = {l["id"] for l in ch["layers"]}
        ids = {n["id"] for n in ch["nodes"]}
        assert len(ids) == len(ch["nodes"]), ch["id"]
        src = ch["sources"]
        assert all(s["grade"] in "ABC" for s in src.values())
        refs = []
        for n in ch["nodes"]:
            assert n["layer"] in layers, n["id"]
            refs += [x.get("src") for x in n.get("spec", []) + n.get("timeline", [])]
            for c, evs in (n.get("stocks") or {}).items():
                assert c in (n.get("codes") or []), (n["id"], c)
                refs += [x.get("src") for x in evs]
        for e in ch["edges"]:
            assert e["from"] in ids and e["to"] in ids, e
            assert e["type"] in ("supply", "gate", "up") and e["grade"] in "ABC", e
            refs.append(e.get("src"))
        missing = {r for r in refs if r and r not in src}
        assert not missing, (ch["id"], missing)


def test_memo_hits(tmp_path):
    d = tmp_path / "conf" / "memo"
    d.mkdir(parents=True)
    (d / "771720261116M001.md").write_text("---\ncode: 7717\ndate: 2026-11-16\n---\n## 數字\n- **衛星**營收 1.91 億\n- 毛利率 68%\n",
                                           encoding="utf-8")
    h = supply_site.memo_hits(tmp_path, "7717", ["衛星"], set())
    assert h == [{"date": "2026-11-16", "memo": "771720261116M001", "text": "衛星營收 1.91 億"}]
    assert supply_site.memo_hits(tmp_path, "7717", ["衛星"], {"771720261116M001"}) == []
