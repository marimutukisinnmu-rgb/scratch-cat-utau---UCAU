#!/usr/bin/env python3
"""Polite concurrent downloader for Japanese kana audio from Scratch TTS.

Audio is saved as cataudio/<mora>.mp3. Uses only the Python standard library.
"""
from __future__ import annotations

import argparse
import json
import random
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent
OUTPUT_DIR = ROOT / "cataudio"
MANIFEST_PATH = OUTPUT_DIR / "manifest.json"
API_URL = "https://synthesis-service.scratch.mit.edu/synth"

BASE_ROWS = [
    "あいうえお",
    "かきくけこ", "さしすせそ", "たちつてと",
    "なにぬねの", "はひふへほ", "まみむめも",
    "やゆよ", "らりるれろ", "わを", "ん",
    "がぎぐげご", "ざじずぜぞ", "だぢづでど",
    "ばびぶべぼ", "ぱぴぷぺぽ",
]
YOON_BASES = ["き", "ぎ", "し", "じ", "ち", "ぢ", "に",
              "ひ", "び", "ぴ", "み", "り"]
YOON = [base + small for base in YOON_BASES for small in "ゃゅょ"]


def build_mora_list() -> list[str]:
    result = [char for row in BASE_ROWS for char in row] + YOON
    return list(dict.fromkeys(result))


def read_manifest() -> dict:
    if not MANIFEST_PATH.exists():
        return {"service": API_URL, "locale": "ja-JP", "gender": "female",
                "format": "mp3", "files": {}}
    try:
        return json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        print(f"警告: {MANIFEST_PATH} を読み込めません。新規作成します。", file=sys.stderr)
        return {"service": API_URL, "files": {}}


def write_manifest(data: dict, lock: threading.Lock) -> None:
    with lock:
        OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
        temp = MANIFEST_PATH.with_suffix(".json.tmp")
        temp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n",
                        encoding="utf-8")
        temp.replace(MANIFEST_PATH)


class RequestPacer:
    """Enforce a minimum gap between the start of all requests."""
    def __init__(self, delay: float):
        self.delay = delay
        self.lock = threading.Lock()
        self.next_start = 0.0

    def wait_turn(self) -> None:
        with self.lock:
            now = time.monotonic()
            wait = max(0.0, self.next_start - now)
            self.next_start = max(now, self.next_start) + self.delay
        if wait:
            time.sleep(wait)


def retry_after_seconds(value: str | None) -> float | None:
    if not value:
        return None
    try:
        return max(0.0, float(value))
    except ValueError:
        try:
            dt = parsedate_to_datetime(value)
            return max(0.0, (dt - datetime.now(dt.tzinfo)).total_seconds())
        except (TypeError, ValueError, OverflowError):
            return None


def make_request(mora: str, locale: str, gender: str, timeout: float,
                 retries: int, pacer: RequestPacer) -> bytes:
    query = urllib.parse.urlencode({"locale": locale, "gender": gender, "text": mora})
    request = urllib.request.Request(
        f"{API_URL}?{query}",
        headers={
            "User-Agent": "Scratch-Cat-UTAU-Cataudio/1.1",
            "Accept": "audio/mpeg, audio/*;q=0.9, */*;q=0.8",
        },
    )
    last_error: Exception | None = None

    for attempt in range(retries + 1):
        pacer.wait_turn()
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                content_type = response.headers.get("Content-Type", "").lower()
                data = response.read()
            if not data:
                raise RuntimeError("API が空のレスポンスを返しました")
            if "text/html" in content_type or "application/json" in content_type:
                raise RuntimeError(f"音声ではないレスポンスです (Content-Type: {content_type})")
            if not (data.startswith(b"ID3") or
                    (len(data) > 1 and data[0] == 0xFF and (data[1] & 0xE0) == 0xE0)):
                raise RuntimeError("MP3 データとして認識できません")
            return data

        except urllib.error.HTTPError as exc:
            last_error = exc
            if exc.code not in (408, 429, 500, 502, 503, 504) or attempt >= retries:
                break
            server_wait = retry_after_seconds(exc.headers.get("Retry-After"))
            backoff = min(2 ** attempt, 60) + random.uniform(0, 0.5)
            wait = max(server_wait or 0.0, backoff)
            print(f"[{mora}] HTTP {exc.code}: {wait:.1f} 秒待機して再試行", flush=True)
            time.sleep(wait)

        except (urllib.error.URLError, TimeoutError, OSError, RuntimeError) as exc:
            last_error = exc
            if attempt >= retries:
                break
            wait = min(2 ** attempt, 30) + random.uniform(0, 0.5)
            print(f"[{mora}] 通信/応答エラー: {wait:.1f} 秒後に再試行 ({exc})", flush=True)
            time.sleep(wait)

    raise RuntimeError(f"{mora!r} の取得に失敗: {last_error}") from last_error


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Scratch TTS から日本語かな音声を控えめな並列数で取得します。")
    parser.add_argument("--locale", default="ja-JP")
    parser.add_argument("--gender", choices=("female", "male"), default="female")
    parser.add_argument("--workers", type=int, default=2,
                        help="同時ダウンロード数 (既定: 2)")
    parser.add_argument("--delay", type=float, default=1.0,
                        help="全リクエスト共通の開始間隔・秒 (既定: 1.0)")
    parser.add_argument("--timeout", type=float, default=15.0,
                        help="1リクエストのタイムアウト秒 (既定: 15)")
    parser.add_argument("--retries", type=int, default=3,
                        help="失敗時の再試行回数 (既定: 3)")
    parser.add_argument("--overwrite", action="store_true")
    parser.add_argument("--list-only", action="store_true")
    parser.add_argument("--only", nargs="+", metavar="MORA")
    args = parser.parse_args()

    if args.workers < 1 or args.workers > 4:
        parser.error("--workers は 1〜4 にしてください (API負荷を抑えるため)")
    if args.delay < 0 or args.timeout <= 0 or args.retries < 0:
        parser.error("--delay は0以上、--timeoutは0より大きく、--retriesは0以上にしてください")

    moras = list(dict.fromkeys(args.only if args.only else build_mora_list()))
    if any(not mora or "/" in mora or chr(92) in mora for mora in moras):
        parser.error("音の指定に空文字やパス区切り文字は使えません")
    if args.list_only:
        print(" ".join(moras))
        print(f"合計: {len(moras)} 音")
        return 0

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    manifest = read_manifest()
    manifest.update({"service": API_URL, "locale": args.locale,
                     "gender": args.gender, "format": "mp3",
                     "updated_at": datetime.now(timezone.utc).isoformat()})

    pending: list[str] = []
    skipped = 0
    for mora in moras:
        path = OUTPUT_DIR / f"{mora}.mp3"
        if path.is_file() and path.stat().st_size > 0 and not args.overwrite:
            skipped += 1
        else:
            pending.append(mora)

    print(f"対象: {len(moras)} 音 | 取得: {len(pending)} | スキップ: {skipped}")
    print(f"同時数: {args.workers} | 開始間隔: {args.delay:.2f} 秒 | timeout: {args.timeout:.1f} 秒")
    print(f"保存先: {OUTPUT_DIR}")
    if not pending:
        print("すべて取得済みです。")
        return 0

    pacer = RequestPacer(args.delay)
    manifest_lock = threading.Lock()
    completed = 0
    failed: list[str] = []
    interrupted = False

    def download_one(mora: str) -> tuple[str, int]:
        audio = make_request(mora, args.locale, args.gender,
                             args.timeout, args.retries, pacer)
        destination = OUTPUT_DIR / f"{mora}.mp3"
        temp = destination.with_name(destination.name + ".tmp")
        temp.write_bytes(audio)
        temp.replace(destination)
        with manifest_lock:
            manifest.setdefault("files", {})[mora] = {
                "file": destination.name,
                "bytes": len(audio),
                "updated_at": datetime.now(timezone.utc).isoformat(),
            }
            manifest["updated_at"] = datetime.now(timezone.utc).isoformat()
            write_manifest(manifest, manifest_lock)
        return mora, len(audio)

    executor = ThreadPoolExecutor(max_workers=args.workers)
    futures = {executor.submit(download_one, mora): mora for mora in pending}
    try:
        for future in as_completed(futures):
            mora = futures[future]
            try:
                name, size = future.result()
                completed += 1
                print(f"[{completed + len(failed)}/{len(pending)}] OK {name} ({size:,} bytes)",
                      flush=True)
            except Exception as exc:
                failed.append(mora)
                print(f"[失敗] {mora}: {exc}", flush=True)
    except KeyboardInterrupt:
        interrupted = True
        print("\n中断要求を受信。進行中の通信を終了しています...", flush=True)
        for future in futures:
            future.cancel()
    finally:
        executor.shutdown(wait=True, cancel_futures=True)

    print("\n--- 結果 ---")
    print(f"成功: {completed} | スキップ: {skipped} | 失敗: {len(failed)}")
    if failed:
        print("失敗した音: " + "、".join(failed))
        print("再実行すると、保存済みファイルはスキップされます。")
    if interrupted:
        print("中断しました。保存済みの音声は保持されています。")
        return 130
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
