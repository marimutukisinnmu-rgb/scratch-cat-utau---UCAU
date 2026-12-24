# Scratch Cat UTAU - UCAU

Scratch の音声合成 API を使って、日本語のかな・拗音ごとの音声素材を集めるプロジェクトです。

## 音声素材の取得

Python 3.10 以降を推奨します。追加ライブラリは不要です。

PowerShell でリポジトリのルートから実行:

```powershell
python .\download_cataudio.py
```

音声ファイルは `./cataudio/` に `あ.mp3`、`きゃ.mp3` のような名前で保存されます。取得したファイルの情報は `cataudio/manifest.json` に記録します。

## 収録する音

- 基本のひらがな
- 濁音・半濁音
- 拗音（きゃ・きゅ・きょ、しゃ・しゅ・しょ など）

`っ` は単独で発音する音ではないため、初期セットには含めていません。

## オプション

```powershell
# 収録対象を表示
python .\download_cataudio.py --list-only

# 一部だけ取得
python .\download_cataudio.py --only あ い う え お きゃ きゅ きょ

# 男声を使う (既定は female / Alto)
python .\download_cataudio.py --gender male

# 既存ファイルも再取得
python .\download_cataudio.py --overwrite
```

## API とファイル形式

Scratch の音声合成サービス `https://synthesis-service.scratch.mit.edu/synth` を利用します。パラメーターは `locale=ja-JP`、`gender=female|male`、`text=<かな>` です。

API が返す音声は MP3 なので、拡張子も `.mp3` です。WAV に偽装して保存することはしません。変換が必要になった段階で別工程として追加できます。

## 注意

- API に負荷をかけないよう、既定では同時数2・リクエスト開始間隔5秒で動作します（120回/10分を超えないための保守的な設定）。再試行も同じ間隔制御を通ります。
- 取得に失敗した音は表示されます。再実行すると、取得済みファイルをスキップして続きから処理できます。
- Scratch のサービス仕様や利用条件が変わると、取得できなくなる場合があります。


### 並列数の変更

`--heiretu` で同時ダウンロード数を指定できます（1〜4、既定値2）。旧オプションの `--workers` も互換性のため利用できます。

```powershell
python .\\download_cataudio.py --heiretu 3
```
