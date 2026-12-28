"""한국어 위키백과에서 시드 문서와 2홉 문서를 모아 data/docs에 저장한다."""

SEEDS = [
    # 인물
    "봉준호", "박찬욱", "김지운 (영화 감독)", "송강호", "이병헌", "최민식",
    # 영화
    "기생충 (영화)", "살인의 추억", "괴물 (2006년 영화)", "설국열차",
    "마더 (2009년 영화)", "옥자", "플란다스의 개 (영화)", "공동경비구역 JSA",
    "올드보이", "친절한 금자씨", "복수는 나의 것 (2002년 영화)", "조용한 가족",
    "밀정 (영화)", "변호인 (영화)",
]

import hashlib
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import defaultdict
from pathlib import Path

API = "https://ko.wikipedia.org/w/api.php"
USER_AGENT = "cinegraph-study/0.1 (educational script; python-urllib)"
TARGET = 60
MIN_CHARS = 800
PAUSE = 0.3
MAX_TRIES = 6
BATCH = 50

ROOT = Path(__file__).resolve().parents[2]


def http_get(params):
    """API를 한 번 호출한다. 429와 503은 Retry-After만큼 기다려 재시도한다."""
    request = urllib.request.Request(
        API + "?" + urllib.parse.urlencode(params), headers={"User-Agent": USER_AGENT})
    for attempt in range(MAX_TRIES):
        try:
            with urllib.request.urlopen(request, timeout=60) as response:
                return json.load(response)
        except urllib.error.HTTPError as error:
            if error.code not in (429, 503) or attempt == MAX_TRIES - 1:
                raise
            retry_after = error.headers.get("Retry-After") or ""
            wait = int(retry_after) + 1 if retry_after.isdigit() else 5 * 2 ** attempt
            print(f"  HTTP {error.code}: {wait}초 대기", flush=True)
            time.sleep(wait)


class Wiki:
    """응답을 캐시하고 continue를 끝까지 따라가는 MediaWiki 조회기."""

    def __init__(self, cache_dir, fetch=http_get, pause=PAUSE):
        self.cache_dir, self.fetch, self.pause = Path(cache_dir), fetch, pause
        self.cache_dir.mkdir(parents=True, exist_ok=True)

    def _get(self, params):
        key = hashlib.sha256(json.dumps(params, sort_keys=True).encode()).hexdigest()
        path = self.cache_dir / f"{key}.json"
        if path.exists():
            return json.loads(path.read_text(encoding="utf-8"))
        data = self.fetch(params)
        if "error" in data:
            raise RuntimeError(f"MediaWiki 오류: {data['error']}")
        temporary = path.with_suffix(".tmp")
        temporary.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        temporary.replace(path)
        time.sleep(self.pause)
        return data

    def query(self, **params):
        base = {"action": "query", "format": "json", "formatversion": 2, "redirects": 1, **params}
        extra = {}
        while True:
            data = self._get({**base, **extra})
            yield data.get("query", {})
            if "continue" not in data:
                return
            extra = data["continue"]


def body_links(wikitext):
    """위키텍스트 본문의 [[링크]] 제목. 둘러보기 틀이 펼치는 링크는 포함되지 않는다."""
    text = re.sub(r"<!--.*?-->", "", wikitext, flags=re.S)
    titles = set()
    for raw in re.findall(r"\[\[([^\[\]|]+)", text):
        title = raw.split("#")[0].replace("_", " ").strip().lstrip(":").strip()
        if title:
            titles.add(title)
    return titles


def is_excluded(title, namespace=0, disambiguation=False):
    """연도·날짜, 목록, 틀·분류 등 본문이 아닌 이름공간, 동음이의 문서를 뺀다."""
    if namespace != 0 or disambiguation or "목록" in title or title.endswith("(동음이의)"):
        return True
    return bool(re.fullmatch(r"(기원전 )?\d{1,4}년(대)?( 영화)?|\d{1,2}월( \d{1,2}일)?|\d{1,2}세기", title))


def page_info(wiki, titles):
    """(정식 제목별 정보, 요청 제목 → 정식 제목). 없는 문서는 정보에서 빠진다."""
    info, alias = {}, {}
    titles = sorted(titles)
    for start in range(0, len(titles), BATCH):
        for query in wiki.query(prop="categories|pageprops", ppprop="disambiguation",
                                clshow="!hidden", cllimit="max",
                                titles="|".join(titles[start:start + BATCH])):
            for kind in ("normalized", "redirects"):
                for row in query.get(kind, []):
                    alias[row["from"]] = row["to"]
            for page in query.get("pages", []):
                if page.get("missing") or page.get("invalid"):
                    continue
                entry = info.setdefault(page["title"], {
                    "ns": page["ns"], "categories": set(), "disambiguation": False})
                entry["categories"] |= {c["title"].split(":", 1)[1] for c in page.get("categories", [])}
                entry["disambiguation"] |= "disambiguation" in page.get("pageprops", {})

    def canonical(title):
        seen = set()
        while title in alias and title not in seen:
            seen.add(title)
            title = alias[title]
        return title

    return info, {title: canonical(title) for title in titles}


def rank_candidates(pointed_by, info, seeds):
    """여러 시드가 가리키는 순, 같은 수면 제목순. 시드와 분류를 공유해야 한다."""
    seed_categories = set().union(*(info[s]["categories"] for s in seeds))
    ranked, rejected = [], {}
    for title, sources in pointed_by.items():
        if title in seeds or title not in info:
            continue
        page = info[title]
        shared = page["categories"] & seed_categories
        if is_excluded(title, page["ns"], page["disambiguation"]):
            rejected[title] = "제외 유형"
        elif not shared:
            rejected[title] = "공유 분류 없음"
        else:
            ranked.append({"title": title, "pointed_by": sorted(sources),
                           "shared_categories": sorted(shared)})
    ranked.sort(key=lambda row: (-len(row["pointed_by"]), row["title"]))
    return ranked, rejected


def fetch_body(wiki, title):
    body, revision = "", None
    for query in wiki.query(prop="extracts|revisions", explaintext=1, rvprop="ids", titles=title):
        for page in query.get("pages", []):
            body += page.get("extract", "")
            if page.get("revisions"):
                revision = page["revisions"][0]["revid"]
    return body.strip(), revision


def render(title, categories, body):
    return f"# {title}\n분류: {', '.join(sorted(categories))}\n{body}\n"


def file_name(title):
    return re.sub(r'[\\/:*?"<>|]', "_", title) + ".md"


def collect(root=ROOT, seeds=SEEDS, target=TARGET, wiki=None):
    root = Path(root)
    wiki = wiki or Wiki(root / ".cache" / "wiki")
    docs = root / "data" / "docs"
    docs.mkdir(parents=True, exist_ok=True)

    seed_info, names = page_info(wiki, seeds)
    missing = [s for s in seeds if names[s] not in seed_info or seed_info[names[s]]["disambiguation"]]
    if missing:
        raise SystemExit(f"시드 문서를 찾을 수 없거나 동음이의 문서입니다: {missing}")
    seeds = list(dict.fromkeys(names[s] for s in seeds))

    raw_links = defaultdict(set)
    for query in wiki.query(prop="revisions", rvprop="content", rvslots="main", titles="|".join(seeds)):
        for page in query.get("pages", []):
            for revision in page.get("revisions", []):
                for link in body_links(revision["slots"]["main"]["content"]):
                    raw_links[link].add(page["title"])
    print(f"시드 {len(seeds)}건, 본문 링크 {len(raw_links)}개", flush=True)

    info, names = page_info(wiki, raw_links)
    pointed_by = defaultdict(set)
    for link, sources in raw_links.items():
        pointed_by[names[link]] |= sources
    info.update(seed_info)
    ranked, rejected = rank_candidates(pointed_by, info, seeds)
    print(f"조건을 통과한 후보 {len(ranked)}건", flush=True)

    queue = [{"title": s, "hop": 1, "pointed_by": [], "shared_categories": []} for s in seeds]
    queue += [{**row, "hop": 2} for row in ranked]
    saved, short = [], []
    for row in queue:
        if len(saved) >= target:
            break
        body, revision = fetch_body(wiki, row["title"])
        if len(body) < MIN_CHARS:
            short.append({"title": row["title"], "chars": len(body), "hop": row["hop"]})
            continue
        name = file_name(row["title"])
        (docs / name).write_text(render(row["title"], info[row["title"]]["categories"], body), encoding="utf-8")
        saved.append({**row, "file": name, "chars": len(body), "revision_id": revision,
                      "url": "https://ko.wikipedia.org/wiki/" + urllib.parse.quote(row["title"].replace(" ", "_"))})
        print(f"[{len(saved):02}/{target}] {row['title']} ({len(body)}자)", flush=True)

    def dump(name, value):
        (root / "data" / name).write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    dump("manifest.json", {"seeds": seeds, "titles": [r["title"] for r in saved], "count": len(saved)})
    dump("collection-log.json", {"documents": saved, "too_short": short, "rejected": rejected})
    extra = {p.name for p in docs.glob("*.md")} - {r["file"] for r in saved}
    if extra:
        print(f"경고: 이번 수집에 없는 파일이 data/docs에 있습니다: {sorted(extra)}")
    if len(saved) < target:
        raise SystemExit(f"{target - len(saved)}건이 부족합니다. SEEDS를 늘리세요.")
    print(f"완료: {len(saved)}건 저장, 800자 미만 {len(short)}건 제외")
    return saved
