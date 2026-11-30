#!/usr/bin/env python3
"""
AISコード意味検索ツール（スタンドアロン）

患者コーディングの文脈とは関係なく、病名・損傷記述を単独で入力して
AISコードの候補を検索・対話的に確定するためのツール。

埋め込みはGemini Embedding APIを使い、コードブック全件（8部位・約2000コード）を
ベクトル化してファイルにキャッシュする。検索はキャッシュに対するbrute-force
コサイン類似度で行う（規模が小さいためベクトルDBは使わない）。

使い方:
  uv run jtdb_code_search.py                 # REPL起動（キャッシュが無ければ自動構築）
  uv run jtdb_code_search.py --rebuild-index  # 索引を強制再構築してから起動
"""

import os
import sys
import json
from pathlib import Path
from dotenv import load_dotenv

load_dotenv(Path(__file__).parent / ".env")        # scripts/.env（開発時）
load_dotenv(Path(__file__).parent.parent / ".env") # プロジェクトルートの .env

import numpy as np

from jtdb_ais_coder import (
    DATA_JSON_DIR,
    load_codebook,
    _flatten_entries,
    exact_name_candidates,
    merge_candidates,
    _drill_down,
    _lookup_codebook_entry,
    _note_severity,
    _severity_from_code,
    parse_injury_attrs,
)

EMBED_MODEL = "gemini-embedding-001"
EMBED_BATCH_SIZE = 100  # 1回のembed_content呼び出しあたりの件数

EMBED_DIR     = Path(__file__).parent.parent / "output" / "codebook_v2" / "embeddings"
VECTORS_PATH  = EMBED_DIR / "vectors.npy"
META_PATH     = EMBED_DIR / "meta.json"


# ─── 索引構築 ────────────────────────────────────────────────────────────────

def _codebook_mtime() -> float:
    return max((f.stat().st_mtime for f in DATA_JSON_DIR.glob("*.json")), default=0.0)


def _flatten_all(codebook: dict[str, list[dict]]) -> list[dict]:
    """全部位のコードブックをフラット化し、埋め込み・表示用メタデータの行リストにする"""
    rows: list[dict] = []
    for body_part, entries in codebook.items():
        for e in _flatten_entries(entries):
            code = e.get("code") or ""
            if not code:
                continue
            rows.append({
                "code":           code,
                "japanese":       e.get("title_ja", ""),
                "english":        e.get("title_en", ""),
                "description_ja": e.get("description_ja") or e.get("title_ja") or "",
                "body_part":      body_part,
                "section":        e.get("section", ""),
                "severity":       e.get("ais_severity", 0),
            })
    return rows


def _embed_texts(client, texts: list[str]) -> np.ndarray:
    """テキスト群をバッチでベクトル化し、コサイン類似度用にL2正規化して返す"""
    vectors: list[list[float]] = []
    for i in range(0, len(texts), EMBED_BATCH_SIZE):
        batch = texts[i:i + EMBED_BATCH_SIZE]
        resp = client.models.embed_content(model=EMBED_MODEL, contents=batch)
        vectors.extend(e.values for e in resp.embeddings)
    arr = np.array(vectors, dtype=np.float32)
    norms = np.linalg.norm(arr, axis=1, keepdims=True)
    norms[norms == 0] = 1.0
    return arr / norms


def build_index(client, codebook: dict, force: bool = False) -> tuple[np.ndarray, list[dict]]:
    """埋め込み索引をキャッシュから読むか、無効/強制なら再構築する"""
    EMBED_DIR.mkdir(parents=True, exist_ok=True)
    mtime = _codebook_mtime()

    if not force and VECTORS_PATH.exists() and META_PATH.exists():
        meta = json.loads(META_PATH.read_text(encoding="utf-8"))
        if meta.get("codebook_mtime") == mtime:
            return np.load(VECTORS_PATH), meta["rows"]
        print("  → コードブックが更新されています。索引を再構築します。")

    print("索引を構築中（初回のみ・Gemini Embedding APIを使用）...")
    rows = _flatten_all(codebook)
    vectors = _embed_texts(client, [r["description_ja"] for r in rows])

    np.save(VECTORS_PATH, vectors)
    META_PATH.write_text(
        json.dumps({"codebook_mtime": mtime, "rows": rows}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(f"  → {len(rows)}件を索引化しました")
    return vectors, rows


# ─── 検索 ───────────────────────────────────────────────────────────────────

def semantic_search(client, query: str, vectors: np.ndarray, rows: list[dict],
                    top_n: int = 9) -> list[dict]:
    qvec = _embed_texts(client, [query])[0]
    sims = vectors @ qvec
    order = np.argsort(-sims)[:top_n]
    out = []
    for idx in order:
        r = rows[int(idx)]
        out.append({
            "code":           r["code"],
            "japanese":       r["japanese"],
            "english":        r["english"],
            "description_ja": "",
            "severity":       _severity_from_code(r["code"], r.get("severity", 0)),
            "confidence":     "medium",
        })
    return out


def search_candidates(client, codebook: dict, query: str,
                      vectors: np.ndarray, rows: list[dict], top_n: int = 9) -> list[dict]:
    body_parts_all = list(codebook.keys())
    exact = exact_name_candidates(codebook, body_parts_all, query)
    semantic = semantic_search(client, query, vectors, rows, top_n=top_n)
    return merge_candidates(exact, semantic, limit=top_n)


# ─── REPL ───────────────────────────────────────────────────────────────────

_BADGE = {"high": "◎", "medium": "○", "low": "△", "manual": "✍"}


def run_repl(client, codebook: dict, vectors: np.ndarray, rows: list[dict]):
    body_parts_all = list(codebook.keys())

    print()
    print("=" * 60)
    print("AISコード意味検索（終了: quit / Ctrl+C）")
    print("=" * 60)

    while True:
        try:
            query = input("\n病名・損傷記述 > ").strip()
        except (KeyboardInterrupt, EOFError):
            print("\n終了します")
            return

        if not query:
            continue
        if query.lower() in ("quit", "exit", "q"):
            print("終了します")
            return

        candidates = search_candidates(client, codebook, query, vectors, rows)
        if not candidates:
            print("  → 候補が見つかりませんでした")
            continue

        print()
        for i, c in enumerate(candidates, 1):
            badge = _BADGE.get(c.get("confidence", ""), " ")
            num = str(i % 10)  # 1-9、10番目→0
            print(f"  {badge}{num}. [{c.get('code','')}] AIS{c.get('severity','')}  {c.get('japanese','')}")

        try:
            ans = input("\n  選択 (1-9 / 0=10番目 / Enter=1番目 / s=スキップ) > ").strip()
        except (KeyboardInterrupt, EOFError):
            continue

        if ans.lower() == "s":
            continue

        selected = None
        if not ans:
            selected = candidates[0]
        elif ans.isdigit():
            n   = int(ans)
            idx = (n - 1) if n > 0 else 9
            if 0 <= idx < len(candidates):
                selected = candidates[idx]

        if not selected:
            print("  ⚠ 無効な選択です")
            continue

        code = selected.get("code") or ""
        entry = {
            "description":    query,
            "code":           code,
            "japanese":       selected.get("japanese", ""),
            "description_ja": "",
            "english":        selected.get("english", ""),
            "severity":       _severity_from_code(code, selected.get("severity", 0)),
            "confidence":     selected.get("confidence", ""),
        }

        cb_entry = _lookup_codebook_entry(code, body_parts_all, codebook)
        attrs    = parse_injury_attrs(query)
        entry    = _drill_down(entry, cb_entry, attrs)
        _note_severity(entry)

        print(f"\n  ✓ 確定: [{entry['code']}] AIS{entry['severity']}  {entry['japanese']}")


# ─── エントリポイント ─────────────────────────────────────────────────────────

def main():
    import argparse
    from google import genai

    parser = argparse.ArgumentParser(
        prog="jtdb-code-search",
        description="AISコード意味検索ツール（病名から対話的にAISコードを検索・確定する）",
    )
    parser.add_argument(
        "--rebuild-index", action="store_true",
        help="埋め込み索引を強制的に再構築する",
    )
    parsed = parser.parse_args()

    api_key = os.environ.get("GEMINI_API_KEY")
    if not api_key:
        print("ERROR: GEMINI_API_KEY が .env に設定されていません")
        sys.exit(1)

    client   = genai.Client(api_key=api_key)
    codebook = load_codebook()
    vectors, rows = build_index(client, codebook, force=parsed.rebuild_index)

    try:
        run_repl(client, codebook, vectors, rows)
    except KeyboardInterrupt:
        print("\n終了します")


if __name__ == "__main__":
    main()
