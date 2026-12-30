import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import supply_net  # noqa: E402


def test_link_one_memo_strong_text_weak():
    cfg, nodes = supply_net.load_cfg(ROOT)
    body = "## 數字\n- AI 伺服器占營收 40%。\n- 客戶包含 NVIDIA。\n"
    full = "液冷 液冷 液冷 CDU"
    r = supply_net.link_one(nodes, body, full)
    assert r["ai_server"][0] == 2 and "AI 伺服器" in r["ai_server"][1]
    assert r["c:NVIDIA"][0] == 2
    assert r["cooling"][0] == 1  # 只在全文出現 ≥3 次
    assert "leo" not in r


def test_ascii_keyword_boundary():
    _, nodes = supply_net.load_cfg(ROOT)
    r = supply_net.link_one(nodes, "- 產品 PCBA 與 EPC 工程。\n", "")
    assert "pcb" not in r  # PCB 不能誤中 PCBA


def test_config_ids_unique():
    cfg, nodes = supply_net.load_cfg(ROOT)
    ids = [n for n, _ in nodes]
    assert len(ids) == len(set(ids))


def test_year_links_tags_mix_and_named_customers():
    _, nodes = supply_net.load_cfg(ROOT)
    d = {"tags": [{"tag": "散熱", "basis": "原文", "src": "年報 p.5"}, {"tag": "AI 伺服器", "basis": "推論", "src": "x"}],
         "revenue_mix": [{"item": "散熱模組", "pct": 60, "period": "2025"}, {"item": "散熱模組", "pct": 55, "period": "2024"}],
         "customers": [{"name": "客戶 A", "pct": 40, "src": "p.9"}, {"name": "NVIDIA", "pct": 12, "src": "p.9"},
                       {"name": "台積電", "pct": None, "src": "p.9"}],
         "suppliers": []}
    L = supply_net.year_links(nodes, d, [("台積電", "2330")], "9999")
    by = {l[1]: l for l in L}
    assert by["cooling"][2] == 2 and by["cooling"][5] == 60  # 只取最新一期，不重複加總
    assert by["ai_server"][2] == 1 and by["ai_server"][4] == "yi:"
    assert "c:NVIDIA" in by and "s:2330" in by
    assert not any("客戶 A" in l[3] for l in L)  # 代號客戶不連線
