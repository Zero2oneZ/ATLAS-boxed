"""seo_ingest.py · SEO mention ingestion + keyword extraction + sentiment
Pulls RSS / API / webhook payloads into guild_hub seo_mentions table.
"""

import json, re, urllib.request, urllib.error, html
from datetime import datetime, timezone

# ── Simple keyword extractor (no external deps) ──
STOPWORDS = {"the","a","an","and","or","but","in","on","at","to","for","of","with","by","is","are","was","were","be","been","have","has","had","do","does","did","will","would","could","should","may","might","can","shall"}

def extract_keywords(text: str, top_n: int = 12) -> list:
    """Extract simple unigram/bigram keywords from text."""
    text = html.unescape(text)
    text = re.sub(r"[^\w\s'-]", " ", text.lower())
    tokens = [t.strip("'-") for t in text.split() if len(t.strip("'-")) > 2]
    # unigrams
    unis = [t for t in tokens if t not in STOPWORDS and not t.isdigit()]
    # bigrams
    bigs = [f"{unis[i]} {unis[i+1]}" for i in range(len(unis)-1)]
    # frequency
    freq = {}
    for w in unis + bigs:
        freq[w] = freq.get(w, 0) + 1
    # score by freq * len
    scored = [(w, c * (1 + len(w.split())*0.5)) for w, c in freq.items()]
    scored.sort(key=lambda x: x[1], reverse=True)
    return [w for w, _ in scored[:top_n]]

def sentiment_score(text: str) -> float:
    """Naïve lexicon-based sentiment [-1.0, +1.0]."""
    text = text.lower()
    pos = {"good","great","excellent","best","love","amazing","awesome","fantastic","happy","win","gain","profit","growth","success","strong","recommend","easy","fast"}
    neg = {"bad","worst","terrible","awful","hate","poor","slow","broken","bug","fail","loss","drop","weak","avoid","scam","fraud","difficult","slow"}
    tokens = re.findall(r"\b\w+\b", text)
    score = sum(1 for t in tokens if t in pos) - sum(1 for t in tokens if t in neg)
    # normalize roughly to [-1,1]
    if score == 0: return 0.0
    return max(-1.0, min(1.0, score / (len(tokens)**0.5 + 1)))

# ── RSS ingestion ──
def fetch_rss(feed_url: str, timeout: int = 15) -> list:
    """Fetch RSS/Atom feed and return list of item dicts."""
    items = []
    try:
        req = urllib.request.Request(feed_url, headers={"User-Agent":"ATLAS-seo-bot/1.0"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = resp.read().decode("utf-8", "replace")
    except Exception as e:
        return [{"error": str(e)}]
    # Very simple regex-based RSS parser (no xml dep)
    entries = re.findall(r"<item>(.*?)\s*</item>", body, re.S) or re.findall(r"<entry>(.*?)\s*</entry>", body, re.S)
    for ent in entries[:50]:
        title = re.search(r"<title>\s*<!\[CDATA\[(.*?)\]\]>\s*</title>", ent) or re.search(r"<title>(.*?)\s*</title>", ent)
        link  = re.search(r"<link>(.*?)\s*</link>", ent) or re.search(r"href\s*=\s*\"(.*?)\"", ent)
        desc  = re.search(r"<description>\s*<!\[CDATA\[(.*?)\]\]>\s*</description>", ent, re.S) or re.search(r"<description>(.*?)\s*</description>", ent, re.S)
        pub   = re.search(r"<pubDate>(.*?)\s*</pubDate>", ent) or re.search(r"<published>(.*?)\s*</published>", ent)
        items.append({
            "title": html.unescape(title.group(1).strip()) if title else "",
            "url": html.unescape(link.group(1).strip()) if link else "",
            "summary": html.unescape(re.sub(r"<.*?>", " ", desc.group(1).strip())) if desc else "",
            "published": pub.group(1).strip() if pub else ""
        })
    return items

def ingest_rss(feed_url: str, guild_id: str, store) -> dict:
    """Fetch RSS and write seo_mention rows. Returns counts."""
    items = fetch_rss(feed_url)
    created = 0
    for it in items:
        if "error" in it:
            return {"ok": False, "error": it["error"]}
        text = f"{it['title']} {it['summary']}"
        if not text.strip(): continue
        store.ingest_mention(
            url=it["url"] or feed_url,
            title=it["title"],
            content_snippet=it["summary"][:500],
            source_domain="",
            guild_tags=[guild_id],
            keywords=extract_keywords(text),
            sentiment=sentiment_score(text),
            ingest_method="rss",
            raw_json=json.dumps(it)
        )
        created += 1
    return {"ok": True, "created": created, "feed": feed_url}

def ingest_api(endpoint: str, guild_id: str, store, headers=None, method="GET", body=None) -> dict:
    """Generic JSON API ingestion."""
    try:
        req = urllib.request.Request(endpoint, method=method,
            headers={"User-Agent":"ATLAS-seo-bot/1.0", "Accept":"application/json", **(headers or {})})
        if body and method in ("POST","PUT","PATCH"):
            req.data = body.encode("utf-8") if isinstance(body,str) else body
        with urllib.request.urlopen(req, timeout=15) as resp:
            data = json.loads(resp.read().decode("utf-8","replace"))
    except Exception as e:
        return {"ok": False, "error": str(e)}
    # Heuristic: if list, iterate; if dict with known keys, use those
    entries = data if isinstance(data, list) else data.get("results", data.get("items", data.get("data", [data])))
    created = 0
    for ent in entries:
        if not isinstance(ent, dict): continue
        text = f"{ent.get('title','')} {ent.get('description','')} {ent.get('text','')} {ent.get('snippet','')}"
        if not text.strip(): continue
        store.ingest_mention(
            url=ent.get("url", ent.get("link", endpoint)),
            title=ent.get("title",""),
            content_snippet=text[:500],
            source_domain="",
            guild_tags=[guild_id],
            keywords=extract_keywords(text),
            sentiment=sentiment_score(text),
            ingest_method="api",
            raw_html=json.dumps(ent)
        )
        created += 1
    return {"ok": True, "created": created, "endpoint": endpoint}

def process_webhook(payload: dict, guild_id: str, store) -> dict:
    """Ingest a webhook payload into seo_mentions."""
    text = f"{payload.get('title','')} {payload.get('description','')} {payload.get('text','')} {payload.get('snippet','')}"
    if not text.strip():
        return {"ok": False, "error": "empty text"}
    store.ingest_mention(
        url=payload.get("url", payload.get("source_url", "")),
        title=payload.get("title",""),
        content_snippet=text[:500],
        source_domain="",
        guild_tags=[guild_id],
        keywords=extract_keywords(text),
        sentiment=sentiment_score(text),
        ingest_method=payload.get("source_type", "webhook"),
        raw_html=json.dumps(payload)
    )
    return {"ok": True, "created": 1}
