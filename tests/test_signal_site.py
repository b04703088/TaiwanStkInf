import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import signal_site  # noqa: E402


def test_price_band_excludes_edges():
    # 100 × 0.97 = 97、× 1.07 = 107，都97 是 0.1 檔、107 是 0.5 檔 → 不含端點
    assert signal_site._price_band(100) == (97.1, 106.5)
    # 跨檔位：50 × 0.97 = 48.5（0.05 檔）、50 × 1.07 = 53.5（0.1 檔）
    assert signal_site._price_band(50) == (48.55, 53.4)
    assert signal_site._price_band(23.2) == (22.55, 24.8)
