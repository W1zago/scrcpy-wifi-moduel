#!/usr/bin/env python3
"""
vendor_fonts.py — кладе шрифти UI в ui/renderer/fonts/, щоб вікно працювало офлайн.

  * Inter і JetBrains Mono (latin + cyrillic) копіюються з @fontsource.
  * Material Symbols Outlined (4 МБ) обрізається до іконок, які реально
    використовуються в renderer/*.html|js і android/.../assets/web/ (кілька десятків КБ).

Запуск (dev-only, результат комітиться — користувачам нічого робити не треба):
    cd ui && npm install && pip install fonttools brotli
    npm run build:fonts

Після додавання нової іконки в UI — перезапустити.
"""
import re
import shutil
import sys
from pathlib import Path

UI = Path(__file__).resolve().parent.parent
NM = UI / "node_modules"
RENDERER = UI / "renderer"
# Екран Android-застосунку (WebView) — той самий шрифт іконок
ANDROID_WEB = UI.parent / "android" / "app" / "src" / "main" / "assets" / "web"
OUT = RENDERER / "fonts"

TEXT_FONTS = {
    # family -> (пакет, префікс файлів, ваги)
    "Inter": ("@fontsource/inter", "inter", (400, 500, 600, 700)),
    "JetBrains Mono": ("@fontsource/jetbrains-mono", "jetbrains-mono", (400, 500, 600)),
}
SUBSETS = {
    # unicode-range з @fontsource — браузер вантажить лише потрібний файл
    "latin": "U+0000-00FF,U+0131,U+0152-0153,U+02BB-02BC,U+02C6,U+02DA,U+02DC,"
             "U+0304,U+0308,U+0329,U+2000-206F,U+20AC,U+2122,U+2191,U+2193,"
             "U+2212,U+2215,U+FEFF,U+FFFD",
    "cyrillic": "U+0301,U+0400-045F,U+0490-0491,U+04B0-04B1,U+2116",
}

DIGITS = ["zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine"]
GLYPH_CHAR = {"underscore": "_", **{f"digit_{d}": str(i) for i, d in enumerate(DIGITS)}}


def ligature_map(font):
    """'add_circle_outline' -> назва гліфа (з урахуванням псевдонімів)."""
    out = {}
    for lookup in font["GSUB"].table.LookupList.Lookup:
        for st in lookup.SubTable:
            st = getattr(st, "ExtSubTable", st)
            for first, ligs in getattr(st, "ligatures", {}).items():
                for lig in ligs:
                    name = "".join(GLYPH_CHAR.get(g, g) for g in [first] + lig.Component)
                    out[name] = lig.LigGlyph
    return out


def used_icon_words():
    """Усі слова-кандидати з renderer: текст у span-іконках і рядкові літерали в JS."""
    words = set()
    sources = [p for d in (RENDERER, ANDROID_WEB) for ext in ("*.html", "*.js") for p in d.glob(ext)]
    for p in sources:
        text = p.read_text(encoding="utf-8")
        words.update(re.findall(r"material-symbols-outlined[^>]*>\s*([a-z0-9_]+)\s*<", text))
        words.update(re.findall(r"['\"`]([a-z][a-z0-9_]{1,40})['\"`]", text))
    return words


def build_icons():
    from fontTools import subset
    from fontTools.ttLib import TTFont

    src = NM / "material-symbols" / "material-symbols-outlined.woff2"
    font = TTFont(src)
    ligs = ligature_map(font)
    icons = sorted(w for w in used_icon_words() if w in ligs)
    order = set(font.getGlyphOrder())
    keep = sorted({g for i in icons for g in (ligs[i], ligs[i] + ".fill") if g in order})

    opts = subset.Options()
    opts.layout_features = ["*"]
    opts.layout_closure = False      # лише ліґатури до збережених гліфів
    opts.flavor = "woff2"
    opts.notdef_outline = True
    opts.name_IDs = ["*"]
    sub = subset.Subsetter(opts)
    sub.populate(glyphs=keep, text="abcdefghijklmnopqrstuvwxyz0123456789_")
    sub.subset(font)
    dst = OUT / "material-symbols-outlined.woff2"
    font.save(dst)

    # Перевірка: кожна знайдена іконка має пережити обрізання
    missing = [i for i in icons if i not in ligature_map(TTFont(dst))]
    if missing:
        sys.exit(f"Іконки загубились при обрізанні: {missing}")
    print(f"Material Symbols: {len(icons)} іконок, {dst.stat().st_size // 1024} КБ")
    print("  " + " ".join(icons))


def build_text_fonts():
    css = []
    for family, (pkg, prefix, weights) in TEXT_FONTS.items():
        for w in weights:
            for subset_name, urange in SUBSETS.items():
                fname = f"{prefix}-{subset_name}-{w}-normal.woff2"
                shutil.copyfile(NM / pkg / "files" / fname, OUT / fname)
                css.append(
                    "@font-face {\n"
                    f"  font-family: '{family}';\n"
                    "  font-style: normal;\n"
                    "  font-display: swap;\n"
                    f"  font-weight: {w};\n"
                    f"  src: url('./{fname}') format('woff2');\n"
                    f"  unicode-range: {urange};\n"
                    "}\n"
                )
    return css


ICON_CSS = """@font-face {
  font-family: 'Material Symbols Outlined';
  font-style: normal;
  font-weight: 100 700;
  font-display: block;
  src: url('./material-symbols-outlined.woff2') format('woff2');
}
.material-symbols-outlined {
  font-family: 'Material Symbols Outlined';
  font-weight: normal;
  font-style: normal;
  font-size: 24px;
  line-height: 1;
  letter-spacing: normal;
  text-transform: none;
  display: inline-block;
  white-space: nowrap;
  word-wrap: normal;
  direction: ltr;
  -webkit-font-smoothing: antialiased;
  text-rendering: optimizeLegibility;
  font-feature-settings: 'liga';
}
"""


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    for old in OUT.glob("*.woff2"):
        old.unlink()
    css = build_text_fonts()
    build_icons()
    header = "/* Згенеровано ui/scripts/vendor_fonts.py — не редагувати вручну */\n"
    (OUT / "fonts.css").write_text(header + "".join(css) + ICON_CSS, encoding="utf-8", newline="\n")
    total = sum(p.stat().st_size for p in OUT.iterdir())
    print(f"renderer/fonts: {total // 1024} КБ")


if __name__ == "__main__":
    main()
