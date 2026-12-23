#!/usr/bin/env python3
"""github-repo-scout / run_eval.py

跑评测集：对 evals/queries.json 里的每条查询调用 scout.py（默认 --no-cache），
统计推荐命中率、Top3 命中率、token 与耗时，并写出报告。

  python evals/run_eval.py
  python evals/run_eval.py --limit 3 --top 3
  python evals/run_eval.py --out evals/report.json --md evals/report.md
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

EVALS_DIR = Path(__file__).resolve().parent
SCOUT = EVALS_DIR.parent / "scripts" / "scout.py"


def run_one(item: dict[str, Any], top: int, use_cache: bool, runs: int = 0) -> dict[str, Any]:
    cmd = [sys.executable, str(SCOUT), item["query"], "--top", str(top)]
    if item.get("lang"):
        cmd += ["--lang", item["lang"]]
    if runs > 0:
        cmd += ["--runs", str(runs)]
    if not use_cache:
        cmd.append("--no-cache")
    t0 = time.time()
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300)
    except subprocess.TimeoutExpired:
        return {"id": item["id"], "query": item["query"], "ok": False, "error": "timeout", "elapsed": round(time.time() - t0, 1)}
    elapsed = round(time.time() - t0, 1)
    try:
        data = json.loads(proc.stdout)
    except Exception:
        return {
            "id": item["id"], "query": item["query"], "ok": False,
            "error": (proc.stderr or proc.stdout or "no output")[-300:], "elapsed": elapsed,
        }
    if not data.get("ok"):
        return {"id": item["id"], "query": item["query"], "ok": False, "error": data.get("error", "unknown"), "elapsed": elapsed}

    expected = {e.lower() for e in item.get("expected", [])}
    cands = data.get("candidates") or []
    top_repos = [str(c.get("repo") or "").lower() for c in cands]
    rec = str(data.get("recommended") or "").lower()
    rec_hit = rec in expected
    top3_hit = any(r in expected for r in top_repos[:3])
    topk_hit = any(r in expected for r in top_repos[:top])
    st = data.get("stability") or {}
    kw = data.get("keywords") or {}
    return {
        "id": item["id"],
        "query": item["query"],
        "ok": True,
        "recommended": data.get("recommended"),
        "rec_hit": rec_hit,
        "top3_hit": top3_hit,
        "topk_hit": topk_hit,
        "matched": [r for r in top_repos[:top] if r in expected],
        "candidates": [f"{c.get('repo')}({c.get('total')})" for c in cands],
        "tokens": int((data.get("usage") or {}).get("total_tokens") or 0),
        "flagged": (data.get("security") or {}).get("readme_injection_flagged") or [],
        "warnings": data.get("warnings") or [],
        "elapsed": elapsed,
        "stability": {
            "runs": st.get("runs"),
            "top1_agreement": st.get("top1_agreement"),
            "top1_changed": st.get("top1_changed"),
            "rank_changed": st.get("rank_changed"),
            "max_total_spread": st.get("max_total_spread"),
        },
        "retried": bool(kw.get("retried")),
        "efforts": [((c.get("runnability") or {}).get("effort")) for c in cands],
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="运行 github-repo-scout 评测集")
    ap.add_argument("--file", default=str(EVALS_DIR / "queries.json"), help="评测集路径")
    ap.add_argument("--limit", type=int, default=0, help="只跑前 N 条（0 = 全部）")
    ap.add_argument("--top", type=int, default=4, help="每条输出候选数（默认 4）")
    ap.add_argument("--runs", type=int, default=0, help="传给 scout.py 的打分次数（0 = 用脚本默认值）")
    ap.add_argument("--use-cache", action="store_true", help="允许命中 scout.py 的缓存（默认强制重跑）")
    ap.add_argument("--sleep", type=float, default=2.0, help="每条查询之间的间隔秒数（默认 2s，避免触发搜索限速）")
    ap.add_argument("--out", default=str(EVALS_DIR / "last_report.json"), help="JSON 报告路径")
    ap.add_argument("--md", default=str(EVALS_DIR / "last_report.md"), help="Markdown 报告路径")
    args = ap.parse_args()

    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
        except Exception:
            pass

    spec = json.loads(Path(args.file).read_text(encoding="utf-8"))
    queries = spec.get("queries") or []
    if args.limit > 0:
        queries = queries[: args.limit]
    if not queries:
        print("评测集为空")
        return 2

    results: list[dict[str, Any]] = []
    for i, item in enumerate(queries, 1):
        r = run_one(item, args.top, args.use_cache, args.runs)
        results.append(r)
        if r.get("ok"):
            mark = "✅" if r["rec_hit"] else ("🟡" if r["top3_hit"] else "❌")
            print(
                f"[{i}/{len(queries)}] {mark} {r['id']}: rec={r['recommended']} "
                f"rec_hit={r['rec_hit']} top3={r['top3_hit']} tokens={r['tokens']} {r['elapsed']}s"
            )
            if not r["rec_hit"]:
                print(f"    top: {', '.join(r['candidates'][:args.top])}")
                if r.get("warnings"):
                    print(f"    warnings: {r['warnings'][:2]}")
        else:
            print(f"[{i}/{len(queries)}] ⚠️ {r['id']}: 失败 - {r.get('error')} ({r.get('elapsed')}s)")
        if i < len(queries) and args.sleep > 0:
            time.sleep(args.sleep)

    ok = [r for r in results if r.get("ok")]
    n = len(results)
    multi = [r for r in ok if (r.get("stability") or {}).get("runs", 0) > 1]
    summary = {
        "total": n,
        "ok": len(ok),
        "rec_hits": sum(1 for r in ok if r["rec_hit"]),
        "top3_hits": sum(1 for r in ok if r["top3_hit"]),
        "topk_hits": sum(1 for r in ok if r["topk_hit"]),
        "avg_tokens": round(sum(r["tokens"] for r in ok) / len(ok), 1) if ok else 0,
        "avg_elapsed": round(sum(r["elapsed"] for r in ok) / len(ok), 1) if ok else 0,
        "top1_consistent": sum(1 for r in multi if not (r.get("stability") or {}).get("top1_changed")),
        "multi_run_queries": len(multi),
        "avg_max_spread": round(sum(float((r.get("stability") or {}).get("max_total_spread") or 0) for r in multi) / len(multi), 2) if multi else 0,
        "retried": sum(1 for r in ok if r.get("retried")),
    }
    summary["rec_rate"] = f"{summary['rec_hits']}/{n}"
    summary["top3_rate"] = f"{summary['top3_hits']}/{n}"
    print("\n== 汇总 ==")
    print(f"成功运行: {summary['ok']}/{n}")
    print(f"推荐命中(rec): {summary['rec_hits']}/{n} ({summary['rec_hits'] / n:.0%})")
    print(f"Top3 命中: {summary['top3_hits']}/{n} ({summary['top3_hits'] / n:.0%})")
    print(f"平均 token: {summary['avg_tokens']} | 平均耗时: {summary['avg_elapsed']}s")
    if multi:
        print(
            f"多次打分一致: {summary['top1_consistent']}/{summary['multi_run_queries']} 条第一名未变，"
            f"最大分差均值 {summary['avg_max_spread']} 分；自动换词重搜 {summary['retried']} 条"
        )

    report = {"summary": summary, "top": args.top, "results": results}
    Path(args.out).write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")

    md = [
        "# github-repo-scout 评测报告",
        "",
        f"- 推荐命中：**{summary['rec_hits']}/{n}**（{summary['rec_hits'] / n:.0%}）",
        f"- Top3 命中：**{summary['top3_hits']}/{n}**（{summary['top3_hits'] / n:.0%}）",
        f"- 平均 token：{summary['avg_tokens']}，平均耗时：{summary['avg_elapsed']}s",
    ]
    if multi:
        md.append(
            f"- 多次打分一致性：**{summary['top1_consistent']}/{summary['multi_run_queries']}** 条第一名不变，"
            f"最大分差均值 {summary['avg_max_spread']} 分；自动换词重搜 {summary['retried']} 条"
        )
    md += [
        "",
        "| # | 查询 | 推荐 | 推荐命中 | Top3 命中 | 一致性 | tokens | 耗时 | 候选（分数）|",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for i, r in enumerate(results, 1):
        if not r.get("ok"):
            md.append(f"| {i} | {r['query']} | - | - | - | - | - | {r.get('elapsed')}s | 失败：{r.get('error')} |")
            continue
        st = r.get("stability") or {}
        if st.get("runs", 0) > 1:
            stab = f"{'✅' if not st.get('top1_changed') else '⚠️'} {st.get('top1_agreement')}，±{st.get('max_total_spread')}"
        else:
            stab = "-"
        md.append(
            f"| {i} | {r['query']} | {r['recommended']} | {'✅' if r['rec_hit'] else '❌'} | "
            f"{'✅' if r['top3_hit'] else '❌'} | {stab} | {r['tokens']} | {r['elapsed']}s | {', '.join(r['candidates'][:3])} |"
        )
    Path(args.md).write_text("\n".join(md) + "\n", encoding="utf-8")
    print(f"\n报告已写入：{args.out} 与 {args.md}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
