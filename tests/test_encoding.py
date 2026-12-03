"""Весь текст — в UTF-8 явно. На Windows кодировка по умолчанию cp1251, и эмодзи в названии записи Twitch («🚨»)
ронял нарезку: 'charmap' codec can't encode character '\\U0001f6a8'. На Mac этого не видно, поэтому сторожит тест."""
import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent / "klipper"


def _mode(call: ast.Call, pos: int):
    if len(call.args) > pos and isinstance(call.args[pos], ast.Constant):
        return call.args[pos].value
    for k in call.keywords:
        if k.arg == "mode" and isinstance(k.value, ast.Constant):
            return k.value.value
    return None


def _offenders() -> list[str]:
    bad = []
    for f in sorted(ROOT.rglob("*.py")):
        tree = ast.parse(f.read_text(encoding="utf-8"))
        for n in ast.walk(tree):
            if not isinstance(n, ast.Call):
                continue
            kw = {k.arg for k in n.keywords}
            fn = n.func
            name = fn.attr if isinstance(fn, ast.Attribute) else fn.id if isinstance(fn, ast.Name) else ""
            where = f"{f.relative_to(ROOT.parent)}:{n.lineno}"
            if name in ("read_text", "write_text"):
                if "encoding" not in kw and len(n.args) < (1 if name == "read_text" else 2):
                    bad.append(f"{where} {name}() без encoding")
            elif name == "open" and isinstance(fn, ast.Name):          # встроенный open(path, mode)
                m = _mode(n, 1)
                if not (m and "b" in m) and "encoding" not in kw:
                    bad.append(f"{where} open() без encoding")
            elif name == "open" and isinstance(fn, ast.Attribute):     # Path.open("w") — только текстовый режим
                m = _mode(n, 0)
                if m is not None and "b" not in m and "encoding" not in kw:
                    bad.append(f"{where} .open() без encoding")
            elif name in ("run", "Popen", "check_output") and ({"text", "universal_newlines"} & kw) \
                    and "encoding" not in kw:
                bad.append(f"{where} {name}(text=True) без encoding")
    return bad


def test_all_text_io_is_explicit_utf8():
    assert _offenders() == []


def test_windows_children_run_in_utf8_mode():
    src = (ROOT / "__init__.py").read_text(encoding="utf-8")
    assert 'os.environ["PYTHONUTF8"] = "1"' in src
