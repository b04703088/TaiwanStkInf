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
