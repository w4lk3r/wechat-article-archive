#!/usr/bin/env python3
"""URL validation, metadata front-matter injection, and index generation for wechat-article-archive.

Uses only Python 3 standard library so it runs directly in GitHub Actions and local environments.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import tempfile
from collections import defaultdict
from pathlib import Path
from urllib.parse import quote, urlparse

# Strict HTTPS WeChat official account article URL pattern:
#   - https://mp.weixin.qq.com/s/<slug>[?query][#fragment]
#   - https://mp.weixin.qq.com/s?<query>[#fragment]
# Disallows http://, non-article paths (/login, /), whitespace, quotes, and shell metacharacters.
WECHAT_ARTICLE_URL_RE = re.compile(
    r"^https://mp\.weixin\.qq\.com/s"
    r"(?:/[A-Za-z0-9_-]+(?:\?[A-Za-z0-9_=&.%+-]+)?|\?[A-Za-z0-9_=&.%+-]+)"
    r"(?:#[A-Za-z0-9_.-]+)?\Z"
)

DATE_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})(?:[ T]+(\d{2}:\d{2})(?::(\d{2}))?)?")


def validate_wechat_url(url: str) -> str:
    """Validate and return a normalized HTTPS WeChat official account article URL."""
    if not isinstance(url, str):
        raise ValueError("Article URL must be a string.")
    if any(ch in url for ch in ("\r", "\n", "\x00")):
        raise ValueError("Article URL must not contain newlines or NUL bytes.")

    cleaned = url.strip(" \t")
    if not cleaned or not WECHAT_ARTICLE_URL_RE.fullmatch(cleaned):
        raise ValueError(
            f"Unsupported URL: {url!r}. Only HTTPS WeChat article links "
            "(https://mp.weixin.qq.com/s/<id> or https://mp.weixin.qq.com/s?...) are supported."
        )

    parsed = urlparse(cleaned)
    if (
        parsed.scheme != "https"
        or parsed.hostname != "mp.weixin.qq.com"
        or parsed.port is not None
        or parsed.username is not None
        or parsed.password is not None
    ):
        raise ValueError(f"Unsupported URL host or authority: {url!r}.")
    if parsed.path == "/s":
        if not parsed.query:
            raise ValueError(f"WeChat /s URL requires query parameters: {url!r}.")
    elif not parsed.path.startswith("/s/") or len(parsed.path) <= 3:
        raise ValueError(f"Unsupported WeChat path: {url!r}.")

    return cleaned


def yaml_quote(value: str) -> str:
    """Serialize a string as a safe YAML 1.2 / 1.1 double-quoted scalar using JSON encoding."""
    return json.dumps(str(value), ensure_ascii=False)


def normalize_tags(raw_tags: str | list[str] | tuple[str, ...] | None) -> list[str]:
    """Normalize comma-separated or list-form tags while preserving order."""
    if raw_tags is None:
        return []
    if isinstance(raw_tags, str):
        if any(ch in raw_tags for ch in ("\r", "\n", "\x00")):
            raise ValueError("Tags must not contain newlines or NUL bytes.")
        values = raw_tags.split(",")
    elif isinstance(raw_tags, (list, tuple)):
        values = list(raw_tags)
    else:
        raise ValueError("Tags must be a comma-separated string or a list of strings.")

    normalized: list[str] = []
    seen: set[str] = set()
    for value in values:
        if not isinstance(value, str):
            raise ValueError("Each tag must be a string.")
        if any(ch in value for ch in ("\r", "\n", "\x00")):
            raise ValueError("Tags must not contain newlines or NUL bytes.")
        tag = value.strip()
        if not tag:
            continue
        if len(tag) > 64:
            raise ValueError("Each tag must be at most 64 characters.")
        if tag not in seen:
            normalized.append(tag)
            seen.add(tag)
    return normalized


def unquote_yaml_scalar(raw_val: str) -> str:
    """Decode a single-line YAML scalar (supports JSON/YAML double quotes and YAML single quotes)."""
    val = raw_val.strip()
    if len(val) >= 2 and val[0] == '"' and val[-1] == '"':
        try:
            decoded = json.loads(val)
            if isinstance(decoded, str):
                return decoded
        except json.JSONDecodeError:
            pass
        return val[1:-1].strip()
    if len(val) >= 2 and val[0] == "'" and val[-1] == "'":
        return val[1:-1].replace("''", "'")
    return val


def sanitize_article_paths(articles_dir: Path) -> list[tuple[Path, Path]]:
    """Normalize article paths before indexing without changing display titles."""
    renamed: list[tuple[Path, Path]] = []
    if not articles_dir.exists():
        return renamed

    for current_root, dirs, files in os.walk(articles_dir, topdown=False):
        base = Path(current_root)
        for name in files + dirs:
            new_name = name.replace("(", "（").replace(")", "）")
            # Jekyll rewrites "./" and ".." in URLs, including "Title./Title..html".
            is_dir = name in dirs
            if (is_dir and base == articles_dir) or (not is_dir and name.endswith(".md")):
                title = new_name if is_dir else new_name[:-3]
                title = re.sub(r"[.\s]+\Z", "", title)
                if not title:
                    raise ValueError(f"Empty article name after normalization: {base / name}")
                new_name = title if is_dir else f"{title}.md"
            if new_name != name:
                src = base / name
                dst = base / new_name
                if dst.exists():
                    raise FileExistsError(f"Cannot rename {src}: {dst} already exists")
                src.rename(dst)
                renamed.append((src, dst))
    return renamed


def extract_body_metadata(body_text: str, fallback_title: str) -> dict[str, str]:
    """Extract title, author, date, and source from raw converted article Markdown."""
    title = ""
    author = ""
    date = ""
    source = ""

    for line in body_text.splitlines():
        if not title:
            m = re.match(r"^# (.+)$", line)
            if m:
                title = m.group(1).strip()
                continue
        if not author:
            m = re.match(r"^>\s*公众号:\s*(.*)$", line)
            if m:
                author = m.group(1).strip()
                continue
        if not date:
            m = re.match(r"^>\s*发布时间:\s*(.*)$", line)
            if m:
                date = m.group(1).strip()
                continue
        if not source:
            m = re.match(r"^>\s*原文链接:\s*(.*)$", line)
            if m:
                source = m.group(1).strip()
                continue

    if not title:
        title = fallback_title

    return {
        "title": title,
        "author": author,
        "date": date,
        "source": source,
    }


def format_front_matter(meta: dict[str, object]) -> str:
    """Render safe YAML front matter block for an archived article."""
    lines = [
        "---",
        f"title: {yaml_quote(meta.get('title', ''))}",
        f"author: {yaml_quote(meta.get('author', ''))}",
        f"date: {yaml_quote(meta.get('date', ''))}",
        f"source: {yaml_quote(meta.get('source', ''))}",
        f"tags: {json.dumps(normalize_tags(meta.get('tags')), ensure_ascii=False)}",
        "---",
        "",
        "",
    ]
    return "\n".join(lines)


def inject_front_matter(md_path: Path, tags: list[str] | None = None) -> bool:
    """Inject YAML front matter into a Markdown file if not already present."""
    text = md_path.read_text(encoding="utf-8")
    first_line = text.splitlines()[0].strip() if text else ""
    if first_line == "---":
        return False

    meta = extract_body_metadata(text, fallback_title=md_path.stem)
    meta["tags"] = normalize_tags(tags)
    updated = format_front_matter(meta) + text

    fd, tmp_name = tempfile.mkstemp(prefix=f".{md_path.name}.", suffix=".tmp", dir=md_path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as tmp_f:
            tmp_f.write(updated)
        os.replace(tmp_name, md_path)
    except Exception:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)
        raise
    return True


def parse_front_matter(text: str) -> dict[str, object]:
    """Parse leading YAML front matter fields from an archived Markdown article."""
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return {}
    meta: dict[str, object] = {}
    for line in lines[1:]:
        if line.strip() == "---":
            break
        m = re.match(r"^([A-Za-z_][A-Za-z0-9_-]*):\s*(.*)$", line)
        if m:
            key = m.group(1).lower()
            if key not in meta:
                if key == "tags":
                    raw_tags = m.group(2).strip()
                    try:
                        parsed_tags = json.loads(raw_tags)
                    except json.JSONDecodeError:
                        parsed_tags = None
                    if not isinstance(parsed_tags, list):
                        meta[key] = []
                    else:
                        try:
                            meta[key] = normalize_tags(parsed_tags)
                        except ValueError:
                            meta[key] = []
                else:
                    meta[key] = unquote_yaml_scalar(m.group(2))
    return meta


def escape_markdown_link_text(text: str) -> str:
    """Escape characters that could break Markdown link text or trigger HTML/table parsing."""
    single_line = re.sub(r"[\r\n]+", " ", text).strip()
    single_line = single_line.replace("\\", "\\\\")
    for ch in ("[", "]", "*", "_", "`", "|"):
        single_line = single_line.replace(ch, f"\\{ch}")
    single_line = single_line.replace("<", "&lt;").replace(">", "&gt;")
    return single_line


def build_index_content(articles_dir: Path, ext: str) -> str:
    """Generate README.md (ext='.md') or index.md (ext='.html') grouped by YYYY-MM ascending."""
    entries = []
    if articles_dir.exists():
        for md_path in articles_dir.rglob("*.md"):
            if not md_path.is_file():
                continue
            rel_path = md_path.as_posix()
            meta = parse_front_matter(md_path.read_text(encoding="utf-8"))
            title = meta.get("title") or md_path.stem
            raw_date = meta.get("date", "")
            m = DATE_RE.match(raw_date)
            if m:
                day = m.group(1)
                hhmm = m.group(2) or "00:00"
                ss = m.group(3) or "00"
                section = day[:7]
                disp_date = day
                sort_key = (0, day, hhmm, ss, rel_path)
            else:
                section = "未分类"
                disp_date = raw_date or "未分类"
                sort_key = (1, raw_date, "", "", rel_path)
            entries.append((sort_key, section, disp_date, title, rel_path))

    entries.sort(key=lambda item: item[0])

    grouped: dict[str, list[tuple[str, str, str]]] = defaultdict(list)
    for _, section, disp_date, title, rel_path in entries:
        grouped[section].append((disp_date, title, rel_path))

    section_keys = sorted(grouped.keys(), key=lambda s: (1, s) if s == "未分类" else (0, s))

    out_lines = [
        "# 微信公众号文章归档库",
        "",
        "本项目通过 GitHub Actions 自动抓取并转换微信文章为 Markdown，方便 AI 阅读。",
        "",
        "## 文章列表",
    ]
    for section in section_keys:
        out_lines.append("")
        out_lines.append(f"### {section}")
        for disp_date, title, rel_path in grouped[section]:
            target_path = rel_path[:-3] + ext if rel_path.endswith(".md") else rel_path
            link_path = quote(target_path, safe="/")
            safe_title = escape_markdown_link_text(title)
            safe_date = escape_markdown_link_text(disp_date)
            out_lines.append(f"- **{safe_date}** · [{safe_title}]({link_path})")

    return "\n".join(out_lines) + "\n"


def process_archive(repo_root: Path, tags: list[str] | None = None) -> None:
    """Run path sanitization, YAML front-matter injection, and index regeneration."""
    articles_dir = repo_root / "articles"
    articles_dir.mkdir(parents=True, exist_ok=True)

    for src, dst in sanitize_article_paths(articles_dir):
        print(f">>> 规范化归档路径: {src} -> {dst}")

    for md_path in sorted(articles_dir.rglob("*.md")):
        if not md_path.is_file():
            continue
        rel = md_path.relative_to(repo_root).as_posix()
        print(f">>> 正在处理文件: {rel}")
        if inject_front_matter(md_path, tags=tags):
            print(f">>> 已为 {rel} 注入 YAML Front Matter。")

    cwd = os.getcwd()
    try:
        os.chdir(repo_root)
        readme_text = build_index_content(Path("articles"), ".md")
        index_text = build_index_content(Path("articles"), ".html")
        Path("README.md").write_text(readme_text, encoding="utf-8")
        Path("index.md").write_text(index_text, encoding="utf-8")
    finally:
        os.chdir(cwd)

    print(">>> 索引更新完成。当前 README.md 内容预览：")
    print((repo_root / "README.md").read_text(encoding="utf-8"), end="")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Validate WeChat URLs and post-process archived articles.")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument(
        "--validate-url",
        nargs="?",
        const="",
        help="Validate a WeChat article URL (or ARTICLE_URL env var if omitted).",
    )
    group.add_argument(
        "--process",
        action="store_true",
        help="Sanitize article paths, inject YAML front matter, and regenerate README.md and index.md.",
    )
    parser.add_argument(
        "--tags",
        default=None,
        help="Comma-separated tags to store in newly injected article front matter (or ARTICLE_TAGS).",
    )
    parser.add_argument(
        "--root",
        type=Path,
        default=Path("."),
        help="Repository root directory (default: current directory).",
    )
    args = parser.parse_args(argv)

    if args.validate_url is not None:
        raw_url = args.validate_url if args.validate_url != "" else os.environ.get("ARTICLE_URL", "")
        try:
            cleaned = validate_wechat_url(raw_url)
        except ValueError as exc:
            print(f"Error: {exc}", file=sys.stderr)
            return 1
        print(f"Validated WeChat article URL: {cleaned}")
        return 0

    raw_tags = args.tags if args.tags is not None else os.environ.get("ARTICLE_TAGS", "")
    process_archive(args.root.resolve(), tags=normalize_tags(raw_tags))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
