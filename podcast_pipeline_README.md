# podcast_pipeline.py

`podcast_pipeline.py` は、PodcastのURLから可能な限り音声URLを解決し、音声をダウンロードして Whisper で文字起こしするためのスクリプト。

## できること
- 直接の音声URLを処理
- RSS URL を処理
- Apple Podcasts の番組URLから feed URL を引いて処理
- 一部の番組ページ / エピソードページから RSS や audio タグを拾って処理

## 現時点の制約
- Spotify など、公開ページから実ファイルURLが取りづらいサービスは失敗することがある
- ハイライト抽出や動画生成まではまだ行わない
- まずは `音声取得 + 文字起こし` の土台

## 前提環境
- Python
- ffmpeg
- openai-whisper
- requests
- beautifulsoup4

## 使い方

```bash
python podcast_pipeline.py "https://podcasts.apple.com/jp/podcast/..."
```

```bash
python podcast_pipeline.py "https://example.com/feed.xml" --output-dir outputs/test-show
```

```bash
python podcast_pipeline.py "https://example.com/episode-page" --model base --language ja
```

## 出力
- `transcript.txt`
- `segments.json`
- `metadata.json`
- ダウンロードした音声ファイル

## 今後の拡張候補
- 重要部分抽出
- ショート動画向けフック案生成
- 字幕整形
- 画像生成プロンプト作成
