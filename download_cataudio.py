#!/usr/bin/env python3
"""Download Japanese kana/mora audio from Scratch's official TTS service.

The service returns MP3 audio. Files are saved as cataudio/<mora>.mp3.
Only Python's standard library is required.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent
OUTPUT_DIR = ROOT / "cataudio"
MANIFEST_PATH = OUTPUT_DIR / "manifest.json"
API_URL = "https://synthesis-service.scratch.mit.edu/synth"

# Basic kana, voiced/semi-voiced kana, and standard contracted sounds (拗音).
BASE_ROWS = [
    "あいうえお",
    "かきくけこ", "さしすせそ", "たちつてと",
    "なにぬねの", "はひふへほ", "まみむめも",
    "やゆよ", "らりるれろ", "わを", "ん",
    "がぎぐげご", "ざじずぜぞ", "だぢづでど",
    "ばびぶべぼ", "ぱぴぷぺぽ",
]
YOON_BASES = [
    "き", "ぎ", "し", "じ", "ち", "ぢ", "に",
    "ひ", "び", "ぴ", "み", "り",
]
YOON = [base + small for base in YOON_BASES for small in "ゃゅょ"]

def build_mora_list() -> list[str]:
    result: list[str] = []
    for row in BASE_ROWS:
        result.extend(row)
    result.extend(YOON)
    # Preserve order while removing any accidental duplicates.
    return list(dict.fromkeys(result))


def read_manifest() -> dict:
    if not MANIFEST_PATH.exists():
        return {
            "service": API_URL,
            "locale": "ja-JP",
            "gender": "female",
            "format": "mp3",
            "files": {},
        }
    try:
        return json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        print(f"警告: {MANIFEST_PATH} を読み込めないため、新しい manifest を作成します。", file=sys.stderr)
        return {"service": API_URL, "files": {}}


def write_manifest(data: dict) -> None:
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    temp_path = MANIFEST_PATH.with_suffix(".json.tmp")
    temp_path.write_text(
        json.dumps(data, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    temp_path.replace(MANIFEST_PATH)


def make_request(mora: str, locale: str, gender: str, timeout: float) -> bytes:
    query = urllib.parse.urlencode({
        "locale": locale,
        "gender": gender,
        "text": mora,
    })
    request = urllib.request.Request(
        f"{API_URL}?{query}",
        headers={
            "User-Agent": "Scratch-Cat-UTAU-Cataudio/1.0",
            "Accept": "audio/mpeg, audio/*;q=0.9, */*;q=0.8",
        },
    )

    last_error: Exception | None = None
    for attempt in range(4):
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                content_type = response.headers.get("Content-Type", "").lower()
                data = response.read()
            if not data:
                raise RuntimeError("API が空のレスポンスを返しました")
            # Scratch TTS normally returns MPEG audio. Reject HTML/JSON error pages.
            if "text/html" in content_type or "application/json" in content_type:
                raise RuntimeError(f"音声ではないレスポンスです (Content-Type: {content_type})")
            if not (data.startswith(b"ID3") or (len(data) > 1 and data[0] == 0xFF and (data[1] & 0xE0) == 0xE0)):
                raise RuntimeError("レスポンスが MP3 データとして認識できません")
            return data
        except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError, RuntimeError) as exc:
            last_error = exc
            if isinstance(exc, urllib.error.HTTPError) and exc.code not in (429, 500, 502, 503, 504):
                break
            if attempt < 3:
                wait = min(2 ** attempt, 8)
                print(f"  再試行 {attempt + 1}/3 ({exc})。{wait} 秒待機...")
                time.sleep(wait)
    raise RuntimeError(f"{mora!r} の取得に失敗: {last_error}") from last_error


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Scratch の音声合成 API から日本語かな音声を cataudio/ に保存します。"
    )
    parser.add_argument("--locale", default="ja-JP", help="音声の言語 (既定: ja-JP)")
    parser.add_argument("--gender", choices=("female", "male"), default="female",
                        help="Scratch TTS の音声 (既定: female / Alto)")
    parser.add_argument("--delay", type=float, default=0.5,
                        help="リクエスト間隔・秒 (既定: 0.5)")
    parser.add_argument("--timeout", type=float, default=30.0, help="通信タイムアウト秒")
    parser.add_argument("--overwrite", action="store_true", help="既存 MP3 も再取得する")
    parser.add_argument("--list-only", action="store_true", help="対象のかな一覧だけ表示する")
    parser.add_argument("--only", nargs="+", metavar="MORA",
                        help="指定した音だけ取得 (例: --only あ い きゃ)")
    args = parser.parse_args()

    if args.delay < 0 or args.timeout <= 0:
        parser.error("--delay は 0 以上、--timeout は 0 より大きい値にしてください")

    moras = args.only if args.only else build_mora_list()
    if any(not mora or "/" in mora or chr(92) in mora for mora in moras):
        parser.error("音の指定に空文字やパス区切り文字は使えません")
    moras = list(dict.fromkeys(moras))
    if args.list_only:
        print(" ".join(moras))
        print(f"合計: {len(moras)} 音")
        return 0

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    manifest = read_manifest()
    manifest.update({
        "service": API_URL,
        "locale": args.locale,
        "gender": args.gender,
        "format": "mp3",
        "updated_at": datetime.now(timezone.utc).isoformat(),
    })

    completed = 0
    skipped = 0
    failed: list[str] = []

    print(f"取得対象: {len(moras)} 音")
    print(f"保存先: {OUTPUT_DIR}")
    print(f"音声: {args.locale} / {args.gender}")
    print("Scratch TTS API へ順番にリクエストします。")

    for index, mora in enumerate(moras, start=1):
        destination = OUTPUT_DIR / f"{mora}.mp3"
        if destination.exists() and not args.overwrite:
            print(f"[{index}/{len(moras)}] SKIP {mora} (既存)")
            skipped += 1
            continue

        print(f"[{index}/{len(moras)}] GET  {mora} ...", end=" ", flush=True)
        try:
            audio = make_request(mora, args.locale, args.gender, args.timeout)
            temp_path = destination.with_suffix(".mp3.tmp")
            temp_path.write_bytes(audio)
            temp_path.replace(destination)
            manifest.setdefault("files", {})[mora] = {
                "file": destination.name,
                "bytes": len(audio),
                "updated_at": datetime.now(timezone.utc).isoformat(),
            }
            write_manifest(manifest)
            print(f"OK ({len(audio):,} bytes)")
            completed += 1
        except Exception as exc:
            print(f"ERROR: {exc}")
            failed.append(mora)
        if index < len(moras) and args.delay:
            time.sleep(args.delay)

    print("\n--- 結果 ---")
    print(f"新規取得/更新: {completed}")
    print(f"スキップ:      {skipped}")
    print(f"失敗:          {len(failed)}")
    if failed:
        print("失敗した音: " + "、".join(failed))
        print("再実行すると、成功済みファイルは自動でスキップされます。")
        return 1
    print("完了！")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
