"""News store in the lake: lake/news/articles.parquet and lake/news/labels.parquet.

articles: uid (sha1 of the normalised URL, or of title+date when there is no URL), pub_date, title,
          description, url, source, origin (oilforecast / rss / nyt_uk), query, added_at
labels:   uid, model, category, direction (-1/0/1), magnitude (1-3), confidence (1-3), relevance (0-3),
          horizon (days/weeks/months/years), reasoning, labelled_at

Only headlines, short descriptions and links are kept; articles stay the publishers' copyright.
"""
from __future__ import annotations

import hashlib
import re
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

ARTICLE_COLS = ["uid", "pub_date", "title", "description", "url", "source", "origin", "query", "added_at"]
LABEL_COLS = ["uid", "model", "category", "direction", "magnitude", "confidence", "relevance", "horizon",
              "reasoning", "labelled_at"]


def _norm_url(url: str) -> str:
    u = (url or "").strip().lower()
    u = re.sub(r"^https?://(www\.)?", "", u)
    u = re.sub(r"[?#].*$", "", u)
    return u.rstrip("/")


def uid_for(url: str, title: str, pub_date: str) -> str:
    key = _norm_url(url) or f"{(title or '').strip().lower()}|{str(pub_date)[:10]}"
    return hashlib.sha1(key.encode("utf-8")).hexdigest()


class NewsStore:
    def __init__(self, lake_root: Path):
        self.dir = Path(lake_root) / "news"
        self.dir.mkdir(parents=True, exist_ok=True)
        self.a_path = self.dir / "articles.parquet"
        self.l_path = self.dir / "labels.parquet"

    # ------------------------------------------------------------ articles
    def articles(self) -> pd.DataFrame:
        if not self.a_path.exists():
            return pd.DataFrame(columns=ARTICLE_COLS)
        return pd.read_parquet(self.a_path)

    def add_articles(self, df: pd.DataFrame) -> int:
        """Insert new articles (by uid); existing ones are kept as they are. Returns the number added."""
        if df is None or df.empty:
            return 0
        df = df.copy()
        for c in ARTICLE_COLS:
            if c not in df:
                df[c] = None
        df["title"] = df["title"].fillna("").astype(str).str.strip()
        df = df[df["title"].str.len() > 8]
        df["pub_date"] = pd.to_datetime(df["pub_date"], errors="coerce", utc=True).dt.tz_localize(None).dt.normalize()
        df = df.dropna(subset=["pub_date"])
        df["description"] = df["description"].fillna("").astype(str).str.slice(0, 600)
        df["uid"] = [uid_for(u, t, d) for u, t, d in zip(df["url"].fillna(""), df["title"], df["pub_date"])]
        df["added_at"] = datetime.now(timezone.utc).replace(tzinfo=None)
        df = df.drop_duplicates("uid")[ARTICLE_COLS]
        old = self.articles()
        new = df[~df["uid"].isin(set(old["uid"]))]
        if new.empty:
            return 0
        allx = pd.concat([old, new], ignore_index=True) if len(old) else new
        allx.sort_values("pub_date").reset_index(drop=True).to_parquet(self.a_path, index=False)
        return len(new)

    # ------------------------------------------------------------ labels
    def labels(self) -> pd.DataFrame:
        if not self.l_path.exists():
            return pd.DataFrame(columns=LABEL_COLS)
        return pd.read_parquet(self.l_path)

    def add_labels(self, df: pd.DataFrame) -> int:
        if df is None or df.empty:
            return 0
        df = df[LABEL_COLS].copy()
        old = self.labels()
        allx = pd.concat([old, df], ignore_index=True) if len(old) else df
        allx = allx.drop_duplicates("uid", keep="last")
        allx.to_parquet(self.l_path, index=False)
        return len(df)

    def unlabelled(self, since=None) -> pd.DataFrame:
        a = self.articles()
        done = set(self.labels()["uid"])
        a = a[~a["uid"].isin(done)]
        if since is not None:
            a = a[a["pub_date"] >= pd.Timestamp(since)]
        return a.sort_values("pub_date", ascending=False)

    def labelled(self) -> pd.DataFrame:
        return self.articles().merge(self.labels(), on="uid", how="inner")
