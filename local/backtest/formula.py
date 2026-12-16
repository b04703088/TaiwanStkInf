"""策略公式：把 Leo 習慣的寫法直接轉成全市場向量運算。

寫法
  名稱[T] = 運算式          # 定義變數（[T] 可省略），順序不限，後面定義的可以先用
  return 運算式             # 最後的訊號（非 0 就是有訊號）
  參數 名稱 = 數值           # 介面上可以調的參數（也可寫 param）
  # 或 // 開頭是註解

  X[T]、X[T-1]、X[T+1]         當天、前一天、隔天（隔天 = 未來資料，只能當進場當下才知道的條件）
  X[T-59, T, 加總]             T-59 到 T 共 60 天加總；也可 平均、最大、最小、標準差、中位數
  if_else(條件, 是, 否)
  group_avg(X, 群組)            同一天、群組（非 0）裡 X 的平均，每檔都拿到同一個值
  group_std / group_sum / group_median / group_max / group_min / group_count
  group_rank(X, 群組)           同一天群組內百分位（0～1），群組外為空
  abs(X)  max(A, B)  min(A, B)  log(X)  sqrt(X)
  運算子：+ - * /  > < >= <= == !=  &（且） |（或） !（非）
"""
import math
import re

import numpy as np
import pandas as pd

AGG = {"加總": "sum", "總和": "sum", "sum": "sum", "平均": "mean", "mean": "mean", "avg": "mean",
       "最大": "max", "最大值": "max", "max": "max", "最小": "min", "最小值": "min", "min": "min",
       "標準差": "std", "std": "std", "中位數": "median", "median": "median"}


class FormulaError(Exception):
    pass


# ------------------------------------------------------------------ tokenizer
_TOK = re.compile(r"""
    (?P<ws>\s+)
  | (?P<num>\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)
  | (?P<op>>=|<=|==|!=|&&|\|\||[-+*/()\[\],<>&|!=])
  | (?P<id>[^\W\d]\w*)
""", re.VERBOSE | re.UNICODE)


def tokenize(s):
    out, i = [], 0
    while i < len(s):
        m = _TOK.match(s, i)
        if not m:
            raise FormulaError(f"看不懂的字元「{s[i]}」：{s}")
        i = m.end()
        k = m.lastgroup
        if k == "ws":
            continue
        v = m.group()
        if k == "op":
            v = {"&&": "&", "||": "|"}.get(v, v)
        if k == "id" and v.lower() in ("and", "or", "not"):
            k, v = "op", {"and": "&", "or": "|", "not": "!"}[v.lower()]
        out.append((k, v))
    out.append(("end", None))
    return out


# ------------------------------------------------------------------ parser (Pratt)
BIN = {"|": 1, "&": 2, ">": 3, "<": 3, ">=": 3, "<=": 3, "==": 3, "!=": 3, "+": 4, "-": 4, "*": 5, "/": 5}


class Parser:
    def __init__(self, text):
        self.t = tokenize(text)
        self.i = 0
        self.text = text

    def peek(self):
        return self.t[self.i]

    def next(self):
        tok = self.t[self.i]
        self.i += 1
        return tok

    def expect(self, v):
        k, val = self.next()
        if val != v:
            raise FormulaError(f"這裡應該是「{v}」，卻看到「{val or '結尾'}」（括號沒對齊？）：{self.text}")

    def parse(self):
        e = self.expr(0)
        if self.peek()[0] != "end":
            raise FormulaError(f"多出來的「{self.peek()[1]}」：{self.text}")
        return e

    def expr(self, rbp):
        left = self.prefix()
        while True:
            k, v = self.peek()
            if k != "op" or v not in BIN or BIN[v] <= rbp:
                return left
            self.next()
            left = ("bin", v, left, self.expr(BIN[v]))

    def prefix(self):
        k, v = self.next()
        if k == "num":
            return ("num", float(v))
        if k == "op" and v == "(":
            e = self.expr(0)
            self.expect(")")
            return e
        if k == "op" and v == "-":
            return ("neg", self.expr(5))
        if k == "op" and v == "!":
            return ("not", self.expr(3))
        if k == "id":
            if self.peek()[1] == "(":
                self.next()
                args = []
                if self.peek()[1] != ")":
                    while True:
                        args.append(self.expr(0))
                        if self.peek()[1] == ",":
                            self.next()
                            continue
                        break
                self.expect(")")
                return ("call", v.lower(), args)
            if self.peek()[1] == "[":
                self.next()
                a = self.offset()
                if self.peek()[1] == ",":
                    self.next()
                    b = self.offset()
                    self.expect(",")
                    k2, agg = self.next()
                    if agg not in AGG:
                        raise FormulaError(f"不認得的統計方式「{agg}」（可用：加總、平均、最大、最小、標準差、中位數）")
                    self.expect("]")
                    lo, hi = min(a, b), max(a, b)
                    return ("win", v, lo, hi, AGG[agg])
                self.expect("]")
                return ("ref", v, a)
            return ("ref", v, 0)
        raise FormulaError(f"這裡不該出現「{v}」：{self.text}")

    def offset(self):
        k, v = self.next()
        if v not in ("T", "t"):
            raise FormulaError(f"中括號裡要寫 T、T-1、T+1 這種格式：{self.text}")
        if self.peek()[1] in ("+", "-"):
            sign = 1 if self.next()[1] == "+" else -1
            k, n = self.next()
            if k != "num":
                raise FormulaError(f"T 後面要接數字：{self.text}")
            return sign * int(float(n))
        return 0


# ------------------------------------------------------------------ program
_DEF = re.compile(r"^\s*([^\W\d][\w]*)\s*(\[\s*[Tt]\s*\])?\s*=(?!=)(.*)$", re.UNICODE)
_PARAM = re.compile(r"^\s*(?:參數|param)\s+([^\W\d]\w*)\s*=\s*([-+]?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)\s*$", re.UNICODE)


class Program:
    def __init__(self, text):
        self.defs, self.params, self.ret, self.warnings = {}, {}, None, []
        self.order = []
        buf = ""
        for raw in text.splitlines():
            line = re.split(r"\s(?:#|//)|^\s*(?:#|//)", raw)[0].rstrip()
            if not line.strip() and not buf:
                continue
            buf = (buf + " " + line).strip() if buf else line.strip()
            if buf.count("(") > buf.count(")") or buf.count("[") > buf.count("]"):
                continue  # 括號沒關，接下一行
            self._line(buf)
            buf = ""
        if buf:
            self._line(buf)
        if self.ret is None:
            raise FormulaError("找不到 return（最後的訊號）")

    def _line(self, line):
        m = _PARAM.match(line)
        if m:
            self.params[m.group(1)] = float(m.group(2))
            return
        if re.match(r"^return\b", line, re.I):
            self.ret = Parser(line[6:]).parse()
            return
        m = _DEF.match(line)
        if not m:
            raise FormulaError(f"看不懂這行（要寫成 名稱[T] = 運算式 或 return 運算式）：{line}")
        name = m.group(1)
        if name in self.defs:
            self.warnings.append(f"「{name}」定義了兩次，用後面那個")
        else:
            self.order.append(name)
        self.defs[name] = Parser(m.group(3)).parse()

    # ---------- 分析：哪些項用到未來（T+1 以後）資料
    def future_refs(self, node, seen=None):
        """回傳這個節點用到的「未來」引用描述（例如 開盤位階[T+1]）。"""
        seen = set() if seen is None else seen
        out = set()
        kind = node[0]
        if kind == "ref":
            _, name, off = node
            if off > 0:
                out.add(f"{name}[T+{off}]")
            if name in self.defs and name not in seen:
                seen.add(name)
                inner = self.future_refs(self.defs[name], seen)
                out |= {f"{name}→{x}" for x in inner} if off == 0 else inner
        elif kind == "win":
            _, name, lo, hi, _agg = node
            if hi > 0:
                out.add(f"{name}[T{lo:+d},T{hi:+d}]")
            if name in self.defs and name not in seen:
                seen.add(name)
                out |= self.future_refs(self.defs[name], seen)
        elif kind == "bin":
            out |= self.future_refs(node[2], seen) | self.future_refs(node[3], seen)
        elif kind in ("neg", "not"):
            out |= self.future_refs(node[1], seen)
        elif kind == "call":
            for a in node[2]:
                out |= self.future_refs(a, seen)
        return out

    def and_terms(self, node=None):
        node = self.ret if node is None else node
        if node[0] == "bin" and node[1] == "&":
            return self.and_terms(node[2]) + self.and_terms(node[3])
        return [node]


def unparse(n):
    k = n[0]
    if k == "num":
        v = n[1]
        return str(int(v)) if v == int(v) else str(v)
    if k == "ref":
        return f"{n[1]}[T{n[2]:+d}]" if n[2] else f"{n[1]}[T]"
    if k == "win":
        return f"{n[1]}[T{n[2]:+d},T{n[3]:+d},{n[4]}]".replace("T+0", "T")
    if k == "bin":
        return f"({unparse(n[2])} {n[1]} {unparse(n[3])})"
    if k == "neg":
        return f"-{unparse(n[1])}"
    if k == "not":
        return f"!{unparse(n[1])}"
    if k == "call":
        return f"{n[1]}({', '.join(unparse(a) for a in n[2])})"
    return "?"


# ------------------------------------------------------------------ evaluation
def _b(x):
    """轉成 0/1（NaN 當 0）。"""
    if isinstance(x, pd.DataFrame):
        return (x.fillna(0) != 0).astype(float)
    return 0.0 if (x is None or (isinstance(x, float) and math.isnan(x)) or x == 0) else 1.0


def _cmp(op, a, b):
    f = {">": np.greater, "<": np.less, ">=": np.greater_equal, "<=": np.less_equal,
         "==": np.equal, "!=": np.not_equal}[op]
    r = f(a, b)
    if isinstance(r, pd.DataFrame):
        return r.astype(float)
    return float(r)


def _shift(x, n):
    return x.shift(-n) if (isinstance(x, pd.DataFrame) and n) else x


class Evaluator:
    def __init__(self, program, data, params=None):
        self.p = program
        self.d = data
        self.params = dict(program.params)
        self.params.update(params or {})
        self.memo = {}
        self.stack = []

    def name_value(self, name):
        if name in self.memo:
            return self.memo[name]
        if name in self.params:
            return self.params[name]
        if name in self.p.defs:
            if name in self.stack:
                raise FormulaError(f"循環定義：{' → '.join(self.stack + [name])}")
            self.stack.append(name)
            v = self.ev(self.p.defs[name])
            self.stack.pop()
            if isinstance(v, (bool, np.bool_)):
                v = float(v)
        elif self.d.is_field(name):
            v = self.d.field(name)
        else:
            raise FormulaError(f"不認得「{name}」：不是資料欄位，也沒有定義")
        self.memo[name] = v
        return v

    def _frame(self, x):
        if isinstance(x, pd.DataFrame):
            return x
        return pd.DataFrame(float(x), index=self.d.dates_all, columns=self.d.codes)

    def ev(self, n):
        k = n[0]
        if k == "num":
            return n[1]
        if k == "ref":
            return _shift(self.name_value(n[1]), n[2])
        if k == "win":
            _, name, lo, hi, agg = n
            x = self._frame(self.name_value(name))
            w = hi - lo + 1
            r = getattr(x.rolling(w, min_periods=w), agg)()
            return _shift(r, hi)
        if k == "neg":
            return -self.ev(n[1])
        if k == "not":
            return 1 - _b(self.ev(n[1]))
        if k == "bin":
            op = n[1]
            a, b = self.ev(n[2]), self.ev(n[3])
            if op == "&":
                return _b(a) * _b(b)
            if op == "|":
                return ((_b(a) + _b(b)) > 0) * 1.0
            if op in ("+", "-", "*", "/"):
                if op == "/":
                    r = a / b if not (isinstance(b, (int, float)) and b == 0) else np.nan
                    return r.replace([np.inf, -np.inf], np.nan) if isinstance(r, pd.DataFrame) else r
                return a + b if op == "+" else (a - b if op == "-" else a * b)
            return _cmp(op, a, b)
        if k == "call":
            return self.call(n[1], [self.ev(a) for a in n[2]])
        raise FormulaError(f"內部錯誤：{n}")

    def call(self, fn, args):
        def need(m):
            if len(args) != m:
                raise FormulaError(f"{fn} 要 {m} 個參數，給了 {len(args)} 個")

        if fn == "if_else":
            need(3)
            c = _b(args[0])
            if not isinstance(c, pd.DataFrame):
                return args[1] if c else args[2]
            a, b = self._frame(args[1]), self._frame(args[2])
            return a.where(c != 0, b)
        if fn.startswith("group_"):
            stat = fn[6:]
            if stat == "count":
                if len(args) not in (1, 2):
                    raise FormulaError("group_count(群組) 或 group_count(X, 群組)")
                m = _b(self._frame(args[-1]))
                s = m.sum(axis=1)
                return self._bcast(s)
            need(2)
            x, m = self._frame(args[0]), _b(self._frame(args[1]))
            xm = x.where(m != 0)
            if stat == "rank":
                return xm.rank(axis=1, pct=True)
            if stat not in ("avg", "mean", "std", "sum", "median", "max", "min"):
                raise FormulaError(f"不認得的函數 {fn}")
            stat = {"avg": "mean"}.get(stat, stat)
            return self._bcast(getattr(xm, stat)(axis=1))
        if fn == "abs":
            need(1)
            return abs(args[0])
        if fn in ("max", "min"):
            need(2)
            a, b = args
            if isinstance(a, pd.DataFrame) or isinstance(b, pd.DataFrame):
                a, b = self._frame(a), self._frame(b)
                return np.maximum(a, b) if fn == "max" else np.minimum(a, b)
            return max(a, b) if fn == "max" else min(a, b)
        if fn in ("log", "sqrt"):
            need(1)
            x = args[0]
            with np.errstate(all="ignore"):
                r = getattr(np, fn)(x.where(x > 0) if fn == "log" and isinstance(x, pd.DataFrame) else x)
            return r
        raise FormulaError(f"不認得的函數 {fn}")

    def _bcast(self, s):
        v = np.broadcast_to(s.values[:, None], (len(s), len(self.d.codes)))
        return pd.DataFrame(v.copy(), index=s.index, columns=self.d.codes)

    def signal(self, node=None):
        v = self.ev(self.p.ret if node is None else node)
        return _b(self._frame(v)) != 0
