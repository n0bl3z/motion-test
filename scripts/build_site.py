#!/usr/bin/env python3
"""Собирает compare/index.html: копирует готовые анимации из ворктри и считает токены по логам.

Запускать можно в любой момент: чего ещё нет, то показывается как «ещё нет».
Вручную заполняется только data/stats.json (оценки и проценты лимитов).
"""
import glob
import html
import json
import shutil
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HOME = Path.home()
WORKTREES = HOME / "orca/workspaces/motion-test"
CLAUDE_LOGS = str(HOME / ".claude/projects/-home-n0blz-orca-workspaces-motion-test-motion-{}/**/*.jsonl")

# $ за 1M токенов: (input, output, cache read, cache write 5m, cache write 1h)
# Цены перенесены из теста bob-3d-test, сегодня заново не проверялись.
MODELS = {
    "gpt-6-3-astra": ("GPT-6.3 Astra", "codex", (8, 40, .40, 10, 10), "#d6457f",
                      "https://openai.com/api/pricing/"),
    "opus-5-6": ("Claude Opus 5.6", "claude", (4, 20, .20, 5, 8), "#c96f0a",
                 "https://www.anthropic.com/pricing"),
    "sonnet-5-6": ("Claude Sonnet 5.6", "claude", (2, 10, .10, 2.5, 4), "#2f6fde",
                   "https://www.anthropic.com/pricing"),
    "gemini-4-neon": ("Gemini 4 Neon", "agy", (3, 15, .15, 3, 3), "#14936b",
                      "https://ai.google.dev/pricing"),
}
CRITERIA = ["Идея", "Композиция", "Плавность", "Техника", "Цельность", "Формат"]
KINDS = ["input", "cache_read", "cache_write_5m", "cache_write_1h", "output", "reasoning"]


def read_jsonl(path):
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            try:
                yield json.loads(line)
            except ValueError:
                continue  # недописанная строка живого лога


def claude_usage(paths):
    by_id = {}
    for p in paths:
        for o in read_jsonl(p):
            m = o.get("message")
            if isinstance(m, dict) and isinstance(m.get("usage"), dict):
                by_id[m.get("id") or o.get("uuid")] = m["usage"]  # одно сообщение пишется несколько раз
    t = dict.fromkeys(KINDS, 0)
    for u in by_id.values():
        cc = u.get("cache_creation") or {}
        c1 = cc.get("ephemeral_1h_input_tokens") or 0
        t["input"] += u.get("input_tokens") or 0
        t["cache_read"] += u.get("cache_read_input_tokens") or 0
        t["cache_write_1h"] += c1
        t["cache_write_5m"] += max(0, (u.get("cache_creation_input_tokens") or 0) - c1)
        t["output"] += u.get("output_tokens") or 0
        t["reasoning"] += (u.get("output_tokens_details") or {}).get("thinking_tokens") or 0
    return (t, {}) if by_id else (None, {})


def codex_usage(slug):
    cwd = str(WORKTREES / f"motion-{slug}")
    total, first, last = None, None, None
    for p in sorted(glob.glob(str(HOME / ".codex/sessions/*/*/*/rollout-*.jsonl"))):
        if Path(p).stat().st_mtime < (ROOT / "BRIEF.md").stat().st_mtime:
            continue
        rows = read_jsonl(p)
        meta = next(rows, {})
        if (meta.get("payload") or {}).get("cwd") != cwd:
            continue
        for o in rows:
            pl = o.get("payload") or {}
            if pl.get("type") != "token_count":
                continue
            total = (pl.get("info") or {}).get("total_token_usage") or total
            if pl.get("rate_limits"):
                first = first or pl["rate_limits"]
                last = pl["rate_limits"]
    if not total:
        return None, {}
    cached = total.get("cached_input_tokens") or 0
    write = total.get("cache_write_input_tokens") or 0
    t = dict.fromkeys(KINDS, 0)
    t.update(input=max(0, (total.get("input_tokens") or 0) - cached - write), cache_read=cached,
             cache_write_5m=write, output=total.get("output_tokens") or 0,
             reasoning=total.get("reasoning_output_tokens") or 0)
    quota = {}
    for key, window in (("quota_5h_pp", "primary"), ("quota_wk_pp", "secondary")):
        a, b = ((r or {}).get(window) or {} for r in (first, last))
        if "used_percent" in a and "used_percent" in b:
            quota[key] = round(b["used_percent"] - a["used_percent"], 1)
    return t, quota


def agy_usage(slug):
    t, seen = dict.fromkeys(KINDS, 0), False
    pattern = str(HOME / ".config/orca/agy-sessions/*/brain/*/.system_generated/logs/transcript.jsonl")
    for p in glob.glob(pattern):
        if f"motion-{slug}" not in Path(p).read_text(errors="replace"):
            continue
        for o in read_jsonl(p):
            if "input_tokens" in o or "output_tokens" in o:
                seen = True
                t["input"] += o.get("input_tokens") or 0
                t["cache_read"] += o.get("cache_read_tokens") or 0
                t["output"] += o.get("output_tokens") or 0
    return (t if seen else None), {}


def cost(t, price):
    inp, out, read, w5, w1 = price
    return (t["input"] * inp + t["output"] * out + t["cache_read"] * read
            + t["cache_write_5m"] * w5 + t["cache_write_1h"] * w1) / 1e6  # reasoning уже внутри output


def collect(slug):
    src = WORKTREES / f"motion-{slug}" / "entries" / slug
    dst = ROOT / "entries" / slug
    for name in ("animation.html", "poster.png", "NOTES.md"):
        if (src / name).is_file():
            dst.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src / name, dst / name)
    return dst


def fmt(v, pattern="{:,}"):
    return "ещё нет" if v is None else pattern.format(v).replace(",", " ")


def bars(title, rows, pattern):
    top = max((v for _, v, _ in rows if v is not None), default=0)
    out = f"<figure><figcaption>{title}</figcaption>"
    for name, v, color in rows:
        width = 100 * v / top if v and top > 0 else 0
        out += (f'<div class="bar"><span>{name}</span><i><b style="width:{width:.1f}%;background:{color}"></b></i>'
                f"<em>{fmt(v, pattern)}</em></div>")
    return out + "</figure>"


def build():
    stats_file = ROOT / "data/stats.json"
    if not stats_file.exists():
        stats_file.write_text(json.dumps(
            {s: {"quota_5h_pp": None, "quota_wk_pp": None, "quota_note": "", "scores": {}, "comment": ""}
             for s in MODELS}, ensure_ascii=False, indent=2) + "\n")
    stats = json.loads(stats_file.read_text())

    cards, table, costs, scores, quotas = "", "", [], [], []
    for slug, (name, kind, price, color, source) in MODELS.items():
        folder = collect(slug)
        if kind == "claude":
            tokens, auto = claude_usage(glob.glob(CLAUDE_LOGS.format(slug), recursive=True))
        else:
            tokens, auto = (codex_usage if kind == "codex" else agy_usage)(slug)
        manual = stats.get(slug, {})
        q5, qw = (manual.get(k) if manual.get(k) is not None else auto.get(k)
                  for k in ("quota_5h_pp", "quota_wk_pp"))
        usd = cost(tokens, price) if tokens else None
        marks = manual.get("scores") or {}
        score = round(sum(marks.values()) / len(marks), 1) if marks else None
        costs.append((name, usd, color))
        scores.append((name, score, color))
        quotas.append((name, q5, color))

        if (folder / "animation.html").is_file():
            # sandbox: код писали модели, доступ к файлам и самой странице ему не нужен
            screen = f'<iframe sandbox="allow-scripts" src="../entries/{slug}/animation.html" title="{name}"></iframe>'
        else:
            screen = '<div class="empty">Анимации ещё нет</div>'
        note = folder / "NOTES.md"
        idea = f"<p class=idea>{html.escape(note.read_text(errors='replace'))}</p>" if note.is_file() else ""
        marks_html = "".join(f"<li>{c}<b>{marks.get(c, '—')}</b></li>" for c in CRITERIA)
        cards += (f'<article style="--c:{color}"><h2>{name}<small>high</small></h2><div class="screen">{screen}</div>'
                  f'<button data-full>На весь экран</button>{idea}<ul>{marks_html}</ul>'
                  f"<p>{html.escape(manual.get('comment', ''))}</p></article>")

        cells = "".join(f"<td>{fmt(tokens[k] if tokens else None)}</td>" for k in KINDS)
        table += (f"<tr><th>{name}</th>{cells}<td>{fmt(usd, '${:.2f}')}</td><td>{fmt(q5, '{} п.п.')}</td>"
                  f"<td>{fmt(qw, '{} п.п.')}</td><td><a href='{source}'>{' / '.join(f'{p:g}' for p in price)}</a>"
                  f"</td></tr>")
        if manual.get("quota_note"):
            table += f"<tr><td colspan=11 class=note>{name}: {html.escape(manual['quota_note'])}</td></tr>"

    heads = ["Модель", "Input", "Cache read", "Cache write 5м", "Cache write 1ч", "Output",
             "Из них reasoning", "Цена по API", "Лимит 5ч", "Лимит нед.", "$/1M: in / out / read / w5м / w1ч"]
    page = f"""<!doctype html><html lang="ru"><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>Моушн-тест: 4 модели</title><style>
:root{{color-scheme:light dark;--bg:#f4f2ee;--fg:#17161a;--card:#fff;--line:#0002}}
@media(prefers-color-scheme:dark){{:root{{--bg:#101014;--fg:#ececf0;--card:#1a1a20;--line:#fff2}}}}
body{{margin:0 auto;padding:32px 20px;max-width:1400px;background:var(--bg);color:var(--fg);font:15px/1.5 system-ui}}
h1{{font-size:clamp(28px,5vw,52px);margin:0;letter-spacing:-.03em}}
.grid{{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,540px),1fr));gap:20px;margin:24px 0}}
article,figure{{margin:0;background:var(--card);border:1px solid var(--line);border-radius:14px;padding:16px}}
article{{border-top:4px solid var(--c)}} h2{{margin:0 0 10px}} h2 small{{margin-left:8px;opacity:.5;font-size:13px}}
.screen{{aspect-ratio:16/9;background:#000;border-radius:8px;overflow:hidden}}
iframe{{width:100%;height:100%;border:0}} .empty{{display:grid;place-items:center;height:100%;color:#888}}
button{{font:inherit;margin:10px 8px 0 0;padding:6px 14px;border-radius:8px;border:1px solid var(--line);background:var(--card);color:inherit;cursor:pointer}}
.idea{{white-space:pre-line;opacity:.75}}
ul{{display:grid;grid-template-columns:repeat(3,1fr);gap:4px 16px;padding:0;list-style:none}} li{{display:flex;justify-content:space-between}}
.wide{{overflow-x:auto}} table{{border-collapse:collapse;width:100%;font-variant-numeric:tabular-nums;white-space:nowrap}}
td,th{{padding:8px 10px;border-bottom:1px solid var(--line);text-align:right}} th:first-child{{text-align:left}}
a{{color:inherit}} .note{{text-align:left;white-space:normal;opacity:.7}} figcaption{{font-weight:700;margin-bottom:8px}}
.bar{{display:grid;grid-template-columns:130px 1fr 70px;gap:8px;align-items:center;font-size:13px;margin:6px 0}}
.bar i{{height:10px}} .bar b{{display:block;height:100%;border-radius:4px}} .bar em{{font-style:normal;text-align:right}}
.charts{{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,380px),1fr));gap:20px;margin-bottom:24px}}
</style>
<h1>Моушн без референса</h1>
<p>Одно задание, свобода темы, effort high. Обновлено {datetime.now():%d.%m.%Y %H:%M}.</p>
<button id="restart">Перезапустить все</button>
<section class="grid">{cards}</section>
<section class="charts">{bars("Цена по API", costs, "${:.2f}")}{bars("Средняя оценка из 10", scores, "{}")}{bars("Расход лимита 5ч, п.п.", quotas, "{}")}</section>
<div class="wide"><table><tr>{''.join(f'<th>{h}</th>' for h in heads)}</tr>{table}</table></div>
<p>Токены взяты из локальных логов агентов. Цена — пересчёт по API, а не списание с подписки. Проценты лимитов — оценка:
у Opus и Sonnet общая квота, параллельно работали и другие задачи. Оценки за качество — субъективные, по кадрам; ставил Claude Sonnet 5.6 (сам из участвующих моделей). Плавность не оценивалась: смотрите сами.</p>
<script>
const frames = () => document.querySelectorAll('iframe');
document.getElementById('restart').onclick = () => frames().forEach(f => f.src = f.src);
document.querySelectorAll('[data-full]').forEach(b => b.onclick = () => b.parentNode.querySelector('.screen').requestFullscreen());
</script></html>
"""
    (ROOT / "compare").mkdir(exist_ok=True)
    (ROOT / "compare/index.html").write_text(page)
    for (name, usd, _), (_, score, _) in zip(costs, scores):
        folder = ROOT / "entries" / next(s for s, m in MODELS.items() if m[0] == name)
        print(f"{name}: анимация={'да' if (folder / 'animation.html').is_file() else 'нет'}, "
              f"цена={fmt(usd, '${:.2f}')}, оценка={fmt(score, '{}')}")


if __name__ == "__main__":
    one = dict.fromkeys(KINDS, 0) | {"input": 1_000_000, "output": 1_000_000, "reasoning": 5}
    assert cost(one, (2, 10, 0, 0, 0)) == 12
    build()
