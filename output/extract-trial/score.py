"""고정한 정답(gold.json)과 시험 추출 결과를 비교한다."""
import json, re, sys
from pathlib import Path
D = Path(__file__).parent; G = json.loads((D / "gold.json").read_text())
sq = lambda s: re.sub(r"[\s·,'’\"]", "", s)
for m in sorted(p for p in D.iterdir() if p.is_dir()):
    print("\n##", m.name)
    for doc in ("마더 (2009년 영화)", "최우식", "백상예술대상"):
        f = m / f"{doc}.json"
        if not f.exists(): print(doc, "결과 없음"); continue
        R = json.loads(f.read_text()); rows = R["llm"]; g = G[doc]; used = set(); out = []
        for rel in ("DIRECTED", "WROTE", "ACTED_IN"):
            if rel in g:
                key = (lambda r: r["h"]) if doc.startswith("마더") else (lambda r: r["t"])
                got = [i for i, r in enumerate(rows) if r["r"] == rel and (doc.startswith("마더") or r["h"] == doc)]
                hit = {key(rows[i]) for i in got} & set(g[rel]); used |= {i for i in got if key(rows[i]) in g[rel]}
                out.append(f"{rel} {len(hit)}/{len(g[rel])}" + (f" 누락{sorted(set(g[rel])-hit)}" if len(hit) < len(g[rel]) else ""))
        for name, person in (("people_awards", True), ("film_awards", False)):
            if name in g:
                miss = []
                for a in g[name]:
                    aw, cat = a[-2:]
                    ok = [i for i, r in enumerate(rows) if i not in used and r["r"] == "WON_AWARD" and (r["h"] == a[0] if person else r["head_type"] == "Movie")
                          and sq(aw) in sq(r["t"] + r["props"].get("award_category", "")) and sq(cat) in sq(r["t"] + r["props"].get("award_category", ""))]
                    if ok: used.add(ok[0])
                    else: miss.append(a)
                out.append(f"{name} {len(g[name])-len(miss)}/{len(g[name])}" + (f" 누락{miss}" if miss else ""))
        print(f"[{doc}] {' | '.join(out) or '정답 0건'} | 전체 {len(rows)}행, 탈락 {len(R['rejected'])}, {R['seconds']}초")
        for i, r in enumerate(rows):
            if i not in used: print("   추가:", r["h"], r["r"], r["t"], r["props"] or "", "<-", r["evidence"][:60].replace("\n", "/"))
        for r in R["rejected"]: print("   탈락:", r["h"], r["r"], r["t"], r["reason"])
