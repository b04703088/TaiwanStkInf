import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import push_data as P  # noqa: E402

SCRIPT = ROOT / "scripts" / "push_data.py"


def sh(cwd, *args):
    p = subprocess.run(args, cwd=cwd, capture_output=True, text=True)
    if p.returncode:
        raise AssertionError(f"{args}: {p.stderr}{p.stdout}")
    return p.stdout


class MergeRowsTest(unittest.TestCase):
    def test_csv_both_add_rows(self):
        base = "date,code,v\n2026-12-01,1101,1\n"
        up = base + "2026-12-02,1101,2\n"
        mine = base + "2026-12-03,1101,3\n"
        self.assertEqual(P.merge_csv(base, up, mine),
                         "date,code,v\n2026-12-01,1101,1\n2026-12-02,1101,2\n2026-12-03,1101,3\n")

    def test_csv_same_key_prefers_mine(self):
        base = "date,symbol,close\n2026-12-01,AAPL,1\n"
        up = base + "2026-12-02,AAPL,2.0\n"
        mine = base + "2026-12-02,AAPL,2.5\n"
        self.assertEqual(P.merge_csv(base, up, mine),
                         "date,symbol,close\n2026-12-01,AAPL,1\n2026-12-02,AAPL,2.5\n")

    def test_csv_upstream_edit_and_delete_kept(self):
        base = "date,code,v\n2026-10-01,1,a\n2026-12-01,1,b\n"
        up = "date,code,v\n2026-12-01,1,B\n"          # 刪掉舊列、改一列
        mine = base + "2026-12-02,1,c\n"
        self.assertEqual(P.merge_csv(base, up, mine), "date,code,v\n2026-12-01,1,B\n2026-12-02,1,c\n")

    def test_csv_duplicate_keys_use_whole_row(self):
        base = "date,v\n2026-12-01,1\n"
        up = base + "2026-12-01,2\n"
        mine = base + "2026-12-01,3\n"
        self.assertEqual(P.merge_csv(base, up, mine), "date,v\n2026-12-01,1\n2026-12-01,2\n2026-12-01,3\n")

    def test_csv_header_changed_returns_none(self):
        self.assertIsNone(P.merge_csv("a\n1\n", "a,b\n1,2\n", "a\n1\n3\n"))

    def test_csv_bom_and_unsorted_kept(self):
        base = "\ufeff時間,代號\n10:00,2\n"
        up = base + "09:00,1\n"
        mine = base + "08:00,3\n12:00,4\n"                   # 沒排序 → 保持原順序，別人新增的接在後面
        self.assertEqual(P.merge_csv(base, up, mine), "\ufeff時間,代號\n10:00,2\n08:00,3\n12:00,4\n09:00,1\n")

    def test_lines_union(self):
        self.assertEqual(P.merge_lines("a\nb\n", "a\nb\nc\n", "a\nb\nd\n"), "a\nb\nc\nd\n")
        self.assertEqual(P.merge_lines("a\nb\n", "b\n", "a\nb\nd\n"), "b\nd\n")


class PushTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        t = Path(self.tmp.name)
        self.origin, self.a, self.b = t / "origin.git", t / "a", t / "b"
        sh(t, "git", "init", "-q", "--bare", "-b", "main", str(self.origin))
        sh(t, "git", "clone", "-q", str(self.origin), str(self.a))
        for d in (self.a,):
            sh(d, "git", "config", "user.email", "x@y")
            sh(d, "git", "config", "user.name", "x")
        (self.a / "data").mkdir()
        (self.a / "data/news.csv").write_text("code,enter_date,serial,subject\n1101,1151201,1,a\n")
        (self.a / "data/days.txt").write_text("2026-12-01\n")
        (self.a / "data/sources.json").write_text('{"generated": "1"}\n')
        sh(self.a, "git", "add", "-A")
        sh(self.a, "git", "commit", "-qm", "base")
        sh(self.a, "git", "push", "-q", "origin", "main")
        sh(t, "git", "clone", "-q", str(self.origin), str(self.b))
        sh(self.b, "git", "config", "user.email", "x@y")
        sh(self.b, "git", "config", "user.name", "x")

    def tearDown(self):
        self.tmp.cleanup()

    def test_conflicting_runs_both_kept(self):
        # 另一個排程先推
        (self.b / "data/news.csv").write_text("code,enter_date,serial,subject\n1101,1151201,1,a\n2330,1151202,1,b\n")
        (self.b / "data/days.txt").write_text("2026-12-01\n2026-12-02\n")
        (self.b / "data/sources.json").write_text('{"generated": "2"}\n')
        sh(self.b, "git", "commit", "-qam", "other")
        sh(self.b, "git", "push", "-q", "origin", "main")
        # 這次的排程改到同一批檔
        (self.a / "data/news.csv").write_text("code,enter_date,serial,subject\n1101,1151201,1,a\n2317,1151203,1,c\n")
        (self.a / "data/days.txt").write_text("2026-12-01\n2026-12-03\n")
        (self.a / "data/sources.json").write_text('{"generated": "3"}\n')
        sh(self.a, "git", "commit", "-qam", "mine")
        p = subprocess.run([sys.executable, str(SCRIPT)], cwd=self.a, capture_output=True, text=True)
        self.assertEqual(p.returncode, 0, p.stderr + p.stdout)
        sh(self.b, "git", "pull", "-q")
        self.assertEqual((self.b / "data/news.csv").read_text(),
                         "code,enter_date,serial,subject\n1101,1151201,1,a\n2317,1151203,1,c\n2330,1151202,1,b\n")
        self.assertEqual((self.b / "data/days.txt").read_text(), "2026-12-01\n2026-12-02\n2026-12-03\n")
        self.assertEqual((self.b / "data/sources.json").read_text(), '{"generated": "3"}\n')
        self.assertFalse((self.a / ".git" / "rebase-merge").exists())

    def test_no_conflict_plain_push(self):
        (self.a / "data/new.csv").write_text("a\n1\n")
        sh(self.a, "git", "add", "-A")
        sh(self.a, "git", "commit", "-qm", "mine")
        p = subprocess.run([sys.executable, str(SCRIPT)], cwd=self.a, capture_output=True, text=True)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("new.csv", sh(self.b, "git", "pull", "-q") + " ".join(os.listdir(self.b / "data")))


if __name__ == "__main__":
    unittest.main()
