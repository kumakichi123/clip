from __future__ import annotations

import argparse
import html
import json
import os
import re
import subprocess
import sys
import textwrap
import urllib.parse
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

import requests
import whisper
from bs4 import BeautifulSoup


USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/132.0 Safari/537.36"
)
MEDIA_EXTENSIONS = (".mp3", ".m4a", ".mp4", ".aac", ".wav", ".ogg", ".opus")


class PipelineError(RuntimeError):
    pass


def fetch_text(url: str, timeout: int = 20) -> tuple[str, requests.Response]:
    response = requests.get(
        url,
        timeout=timeout,
        headers={"User-Agent": USER_AGENT},
        allow_redirects=True,
    )
    response.raise_for_status()
    return response.text, response


def fetch_json(url: str, timeout: int = 20) -> Any:
    response = requests.get(
        url,
        timeout=timeout,
        headers={"User-Agent": USER_AGENT},
        allow_redirects=True,
    )
    response.raise_for_status()
    return response.json()


def safe_filename(value: str, limit: int = 80) -> str:
    value = re.sub(r"[^\w\-\.]+", "_", value, flags=re.UNICODE).strip("._")
    return value[:limit] or "podcast"


def extract_collection_id(url: str) -> str | None:
    match = re.search(r"/id(\d+)", url)
    return match.group(1) if match else None


def parse_feed_xml(feed_text: str) -> tuple[str | None, list[dict[str, str]]]:
    root = ET.fromstring(feed_text)
    channel = root.find("channel")
    if channel is None:
        raise PipelineError("RSS feed does not contain a channel node.")

    title = channel.findtext("title")
    entries: list[dict[str, str]] = []

    for item in channel.findall("item"):
        enclosure = item.find("enclosure")
        audio_url = enclosure.attrib.get("url") if enclosure is not None else None
        if not audio_url:
            continue
        entries.append(
            {
                "title": item.findtext("title", default="episode"),
                "audio_url": audio_url,
                "pub_date": item.findtext("pubDate", default=""),
                "guid": item.findtext("guid", default=""),
            }
        )

    return title, entries


def resolve_apple_feed(url: str) -> tuple[str, str | None]:
    collection_id = extract_collection_id(url)
    if not collection_id:
        raise PipelineError("Could not extract Apple Podcasts collection id from URL.")

    lookup_url = f"https://itunes.apple.com/lookup?id={collection_id}&entity=podcastEpisode&country=JP"
    data = fetch_json(lookup_url)
    results = data.get("results", [])
    if not results:
        raise PipelineError("Apple Podcasts lookup returned no results.")

    feed_url = results[0].get("feedUrl")
    collection_name = results[0].get("collectionName")
    if not feed_url:
        raise PipelineError("Apple Podcasts lookup did not include a feed URL.")

    return feed_url, collection_name


def find_feed_links_in_html(page_url: str, html_text: str) -> list[str]:
    soup = BeautifulSoup(html_text, "html.parser")
    feed_links: list[str] = []

    for link in soup.find_all("link", href=True):
        href = link["href"]
        rel = " ".join(link.get("rel", []))
        link_type = link.get("type", "")
        if "alternate" in rel or "rss" in link_type or "xml" in link_type:
            feed_links.append(urllib.parse.urljoin(page_url, href))

    body_text = soup.get_text(" ", strip=True)
    for match in re.findall(r"https?://[^\s\"'>]+", body_text):
        if "rss" in match or match.endswith(".xml"):
            feed_links.append(match)

    deduped = []
    for feed_link in feed_links:
        if feed_link not in deduped:
            deduped.append(feed_link)
    return deduped


def find_audio_links_in_html(page_url: str, html_text: str) -> list[str]:
    soup = BeautifulSoup(html_text, "html.parser")
    found: list[str] = []

    for tag in soup.find_all(["audio", "source"], src=True):
        found.append(urllib.parse.urljoin(page_url, tag["src"]))

    for meta in soup.find_all("meta", attrs={"content": True}):
        content = meta["content"]
        if content.startswith("http") and any(ext in content.lower() for ext in MEDIA_EXTENSIONS):
            found.append(content)

    for match in re.findall(r"https?://[^\"'\\\s>]+", html_text):
        decoded = html.unescape(match)
        if any(ext in decoded.lower() for ext in MEDIA_EXTENSIONS):
            found.append(decoded)

    deduped = []
    for audio_link in found:
        if audio_link not in deduped:
            deduped.append(audio_link)
    return deduped


def resolve_source(url: str) -> tuple[str, str | None, dict[str, Any]]:
    lower_url = url.lower()
    metadata: dict[str, Any] = {"input_url": url}

    if lower_url.endswith(MEDIA_EXTENSIONS):
        return url, None, metadata

    if "podcasts.apple.com" in lower_url:
        feed_url, collection_name = resolve_apple_feed(url)
        metadata["feed_url"] = feed_url
        metadata["collection_name"] = collection_name
        feed_text, _ = fetch_text(feed_url)
        feed_title, entries = parse_feed_xml(feed_text)
        if not entries:
            raise PipelineError("Feed was resolved but no playable episodes were found.")
        metadata["feed_title"] = feed_title
        metadata["selected_episode"] = entries[0]
        return entries[0]["audio_url"], feed_title or collection_name, metadata

    page_text, response = fetch_text(url)
    content_type = response.headers.get("content-type", "")

    if "xml" in content_type or page_text.lstrip().startswith("<?xml"):
        feed_title, entries = parse_feed_xml(page_text)
        if not entries:
            raise PipelineError("RSS feed found but no playable episodes were present.")
        metadata["feed_title"] = feed_title
        metadata["selected_episode"] = entries[0]
        return entries[0]["audio_url"], feed_title, metadata

    feed_links = find_feed_links_in_html(url, page_text)
    for feed_link in feed_links:
        try:
            feed_text, _ = fetch_text(feed_link)
            feed_title, entries = parse_feed_xml(feed_text)
        except Exception:
            continue
        if entries:
            metadata["feed_url"] = feed_link
            metadata["feed_title"] = feed_title
            metadata["selected_episode"] = entries[0]
            return entries[0]["audio_url"], feed_title, metadata

    audio_links = find_audio_links_in_html(url, page_text)
    if audio_links:
        metadata["selected_episode"] = {"audio_url": audio_links[0], "title": "direct_media"}
        return audio_links[0], None, metadata

    raise PipelineError(
        "Could not resolve an audio file from the provided URL. "
        "Try a podcast RSS URL, Apple Podcasts show URL, or a direct episode page."
    )


def download_file(url: str, destination: Path) -> None:
    with requests.get(url, stream=True, timeout=60, headers={"User-Agent": USER_AGENT}) as response:
        response.raise_for_status()
        with destination.open("wb") as handle:
            for chunk in response.iter_content(chunk_size=1024 * 1024):
                if chunk:
                    handle.write(chunk)


def transcribe_audio(audio_path: Path, model_name: str, language: str | None) -> dict[str, Any]:
    model = whisper.load_model(model_name)
    options: dict[str, Any] = {"verbose": False}
    if language:
        options["language"] = language
    return model.transcribe(str(audio_path), **options)


def write_outputs(
    output_dir: Path,
    transcript: dict[str, Any],
    metadata: dict[str, Any],
) -> None:
    output_dir.mkdir(parents=True, exist_ok=True)

    transcript_path = output_dir / "transcript.txt"
    segments_path = output_dir / "segments.json"
    metadata_path = output_dir / "metadata.json"

    transcript_path.write_text(transcript.get("text", "").strip() + "\n", encoding="utf-8")
    segments_path.write_text(
        json.dumps(transcript.get("segments", []), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    metadata_path.write_text(json.dumps(metadata, ensure_ascii=False, indent=2), encoding="utf-8")


def ensure_ffmpeg() -> None:
    try:
        result = subprocess.run(
            ["ffmpeg", "-version"],
            check=True,
            capture_output=True,
            text=True,
        )
    except Exception as exc:
        raise PipelineError("ffmpeg is required but was not found in PATH.") from exc

    if "ffmpeg version" not in result.stdout.lower():
        raise PipelineError("ffmpeg is installed but did not respond as expected.")


def build_argument_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Resolve a podcast URL to audio, download it, and transcribe it with Whisper.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=textwrap.dedent(
            """
            Examples:
              python podcast_pipeline.py "https://podcasts.apple.com/jp/podcast/..." 
              python podcast_pipeline.py "https://example.com/feed.xml" --output-dir outputs/my-show
              python podcast_pipeline.py "https://example.com/episode-page" --model small
            """
        ).strip(),
    )
    parser.add_argument("url", help="Podcast URL, RSS URL, episode page, or direct media URL")
    parser.add_argument(
        "--output-dir",
        default="outputs/latest_run",
        help="Directory where audio, transcript, and metadata will be stored",
    )
    parser.add_argument(
        "--model",
        default="small",
        help="Whisper model name. Typical values: tiny, base, small, medium, large",
    )
    parser.add_argument(
        "--language",
        default="ja",
        help="Language hint for Whisper. Use auto to disable the hint.",
    )
    return parser


def main() -> int:
    parser = build_argument_parser()
    args = parser.parse_args()

    ensure_ffmpeg()

    output_dir = Path(args.output_dir).resolve()
    output_dir.mkdir(parents=True, exist_ok=True)

    try:
        audio_url, show_name, metadata = resolve_source(args.url)
    except Exception as exc:
        print(f"[resolve] failed: {exc}", file=sys.stderr)
        return 1

    parsed_audio = urllib.parse.urlparse(audio_url)
    extension = Path(parsed_audio.path).suffix or ".mp3"
    show_slug = safe_filename(show_name or metadata.get("collection_name") or "podcast")
    audio_path = output_dir / f"{show_slug}{extension}"

    try:
        print(f"[download] {audio_url}")
        download_file(audio_url, audio_path)
    except Exception as exc:
        print(f"[download] failed: {exc}", file=sys.stderr)
        return 1

    language = None if args.language == "auto" else args.language

    try:
        print(f"[transcribe] model={args.model} language={args.language}")
        transcript = transcribe_audio(audio_path, args.model, language)
    except Exception as exc:
        print(f"[transcribe] failed: {exc}", file=sys.stderr)
        return 1

    metadata["resolved_audio_url"] = audio_url
    metadata["audio_path"] = str(audio_path)
    metadata["model"] = args.model
    metadata["language"] = args.language
    write_outputs(output_dir, transcript, metadata)

    print(f"[done] output_dir={output_dir}")
    print(f"[done] transcript={output_dir / 'transcript.txt'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
