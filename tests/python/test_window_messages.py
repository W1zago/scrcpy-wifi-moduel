"""Тексти бекенда, які бачить вікно, мають переклад у ui/renderer/messages.js.

Запуск з кореня репо:  python -m unittest discover -s tests/python -v
"""
import ast
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "tools" / "scrcpy_wifi"
RULE_RE = re.compile(r"^\s*\[/(\^.*\$)/, '")
# Префікс + технічна назва: перекладати нічого
# ("7: 7" — рядок "{msg}: {ip}" розблокування, його варіанти в messages.js є окремо)
SKIP = re.compile(r"^(Tailscale|mDNS): |^7: 7$")


def _rules():
    text = (ROOT / "ui" / "renderer" / "messages.js").read_text(encoding="utf-8")
    return [re.compile(m.group(1).replace("\\/", "/"))
            for m in map(RULE_RE.match, text.splitlines()) if m]


def _texts(node):
    """Можливі значення виразу-тексту; {підстановки} -> '7'."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return [node.value]
    if isinstance(node, ast.JoinedStr):
        return ["".join(v.value if isinstance(v, ast.Constant) else "7" for v in node.values)]
    if isinstance(node, ast.IfExp):
        return _texts(node.body) + _texts(node.orelse)
    return []


def _tree(name):
    return ast.parse((SRC / name).read_text(encoding="utf-8"))


def _window_texts():
    out = []
    for n in ast.walk(_tree("ui_backend.py")):
        if isinstance(n, ast.Call) and getattr(n.func, "attr", "") == "status" and n.args:
            out += _texts(n.args[0])
        elif isinstance(n, ast.Call) and getattr(n.func, "id", "") == "fail" and n.args:
            out += _texts(n.args[0])
        elif isinstance(n, ast.Call) and getattr(n.func, "id", "") == "result" and len(n.args) > 1 \
                and isinstance(n.args[0], ast.Constant) and n.args[0].value == "error":
            out += _texts(n.args[1])
        elif isinstance(n, ast.Dict):
            for k, v in zip(n.keys, n.values):
                if getattr(k, "value", None) in ("error", "reconnecting", "reconnected", "lost"):
                    out += _texts(v)
        elif isinstance(n, ast.Assign) and getattr(n.targets[0], "id", "") == "reason":
            out += _texts(n.value)
    for fn in ast.walk(_tree("adb.py")):
        if isinstance(fn, ast.FunctionDef) and fn.name in ("explain_pair_failure",
                                                           "explain_connect_failure"):
            for n in ast.walk(fn):
                if isinstance(n, ast.Return) and n.value is not None:
                    out += _texts(n.value)
    for n in ast.walk(_tree("relay.py")):
        if isinstance(n, ast.FunctionDef) and n.name == "parse_address":
            for c in ast.walk(n):
                if isinstance(c, ast.Call) and getattr(c.func, "id", "") == "ValueError":
                    out += _texts(c.args[0])
    return out


class WindowMessagesTest(unittest.TestCase):
    def test_every_window_text_is_translated(self):
        rules, texts = _rules(), _window_texts()
        self.assertGreater(len(rules), 40)
        self.assertGreater(len(texts), 35)
        missing = [t for t in texts if not SKIP.match(t) and not any(r.match(t) for r in rules)]
        self.assertEqual(missing, [])


if __name__ == "__main__":
    unittest.main()
