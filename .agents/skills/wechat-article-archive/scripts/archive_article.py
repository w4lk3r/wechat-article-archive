#!/usr/bin/env python3
"""Trigger and inspect the w4lk3r/wechat-article-archive GitHub Actions workflow.

Uses only Python 3 standard library. Supports authentication via:
  1. GITHUB_TOKEN / GH_TOKEN environment variable (direct GitHub REST API), or
  2. Authenticated `gh` CLI on PATH (via `gh api`).

Listing archived articles (--list) requires no authentication for public repos.
"""

from __future__ import annotations

import argparse
import html
import json
import os
import re
import shutil
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, quote, urlparse
from urllib.request import Request, urlopen

DEFAULT_REPO = "w4lk3r/wechat-article-archive"
DEFAULT_WORKFLOW = "wechat_article_archive.yml"
DEFAULT_BRANCH = "main"
API_BASE = "https://api.github.com"
API_VERSION = "2022-11-28"
PAGES_WORKFLOW_PATH = "dynamic/pages/pages-build-deployment"
PAGES_WORKFLOW_NAME = "pages build and deployment"
ACTIVE_RUN_STATUSES = {"queued", "in_progress", "waiting", "pending", "requested"}

# Strict HTTPS WeChat official account article URL pattern:
#   - https://mp.weixin.qq.com/s/<slug>[?query][#fragment]
#   - https://mp.weixin.qq.com/s?<query>[#fragment]
WECHAT_ARTICLE_URL_RE = re.compile(
    r"^https://mp\.weixin\.qq\.com/s"
    r"(?:/[A-Za-z0-9_-]+(?:\?[A-Za-z0-9_=&.%+-]+)?|\?[A-Za-z0-9_=&.%+-]+)"
    r"(?:#[A-Za-z0-9_.-]+)?\Z"
)


def parse_iso_utc(ts: str) -> datetime:
    return datetime.fromisoformat(ts.replace("Z", "+00:00")).astimezone(timezone.utc)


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


def wechat_article_identity(url: str) -> tuple[str, ...]:
    """Return a canonical identity tuple for comparing two WeChat article URLs."""
    cleaned = url.strip()
    parsed = urlparse(cleaned)
    if parsed.path.startswith("/s/") and len(parsed.path) > 3:
        slug = parsed.path[3:].rstrip("/")
        return ("slug", slug)
    if parsed.path == "/s" and parsed.query:
        qs = parse_qs(parsed.query)
        biz = qs.get("__biz", [""])[0]
        mid = qs.get("mid", [""])[0]
        idx = qs.get("idx", [""])[0]
        sn = qs.get("sn", [""])[0]
        if biz and mid and sn:
            return ("query", biz, mid, idx, sn)
    base = cleaned.split("#", 1)[0]
    return ("raw", base)


def urls_match(candidate_url: str, expected_url: str) -> bool:
    """Check whether a committed article's source URL matches the requested URL."""
    cand = candidate_url.strip()
    exp = expected_url.strip()
    if not cand or not exp:
        return False
    if cand == exp or cand.split("#", 1)[0] == exp.split("#", 1)[0]:
        return True
    return wechat_article_identity(cand) == wechat_article_identity(exp)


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


def unescape_markdown_link_text(text: str) -> str:
    """Reverse escape_markdown_link_text for clean JSON output in --list."""
    unescaped = re.sub(r"\\([\\[\]*_`|])", r"\1", text)
    return html.unescape(unescaped)


def resolve_auth_mode() -> tuple[str, str | None]:
    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    if token:
        return "token", token
    if shutil.which("gh"):
        check = subprocess.run(
            ["gh", "auth", "status"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        )
        if check.returncode == 0:
            return "gh", None
    raise RuntimeError(
        "No GitHub credentials found. Set GITHUB_TOKEN (with Actions: Read & write) "
        "in the environment, or run `gh auth login`."
    )


def github_api(
    method: str,
    path: str,
    auth_mode: str,
    token: str | None,
    payload: dict[str, Any] | None = None,
) -> tuple[int, Any]:
    """Perform a GitHub REST API call and return (status_code, parsed_json_or_none)."""
    if auth_mode == "token":
        url = f"{API_BASE}{path}"
        headers = {
            "Accept": "application/vnd.github+json",
            "Authorization": f"Bearer {token}",
            "X-GitHub-Api-Version": API_VERSION,
            "User-Agent": "wechat-article-archive-skill",
        }
        data = None
        if payload is not None:
            data = json.dumps(payload).encode("utf-8")
            headers["Content-Type"] = "application/json"
        req = Request(url, data=data, headers=headers, method=method)
        try:
            with urlopen(req, timeout=30) as resp:
                raw = resp.read().decode("utf-8").strip()
                return resp.status, (json.loads(raw) if raw else None)
        except HTTPError as exc:
            err_body = exc.read().decode("utf-8", errors="replace").strip()
            raise RuntimeError(
                f"GitHub API {method} {path} failed with HTTP {exc.code}: {err_body}"
            ) from exc
        except URLError as exc:
            raise RuntimeError(f"Network error calling GitHub API: {exc}") from exc

    cmd = [
        "gh",
        "api",
        "-X",
        method,
        "-H",
        "Accept: application/vnd.github+json",
        "-H",
        f"X-GitHub-Api-Version: {API_VERSION}",
        path,
    ]
    input_bytes = None
    if payload is not None:
        cmd.extend(["--input", "-"])
        input_bytes = json.dumps(payload).encode("utf-8")
    proc = subprocess.run(
        cmd,
        input=input_bytes,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=False,
    )
    if proc.returncode != 0:
        err = proc.stderr.decode("utf-8", errors="replace").strip()
        raise RuntimeError(f"`gh api {method} {path}` failed: {err}")
    raw = proc.stdout.decode("utf-8").strip()
    return (200 if raw else 204), (json.loads(raw) if raw else None)


def fetch_raw_text(repo: str, branch: str, rel_path: str) -> str:
    url = f"https://raw.githubusercontent.com/{repo}/{branch}/{quote(rel_path, safe='/')}"
    req = Request(url, headers={"User-Agent": "wechat-article-archive-skill"})
    with urlopen(req, timeout=30) as resp:
        return resp.read().decode("utf-8")


def parse_front_matter(md_text: str) -> dict[str, Any]:
    lines = md_text.splitlines()
    if not lines or lines[0].strip() != "---":
        return {}
    meta: dict[str, Any] = {}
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


def list_workflow_runs(
    repo: str, workflow: str, branch: str, auth_mode: str, token: str | None, per_page: int = 10
) -> list[dict[str, Any]]:
    path = (
        f"/repos/{repo}/actions/workflows/{workflow}/runs"
        f"?branch={quote(branch, safe='')}&event=workflow_dispatch&per_page={per_page}"
    )
    _, data = github_api("GET", path, auth_mode, token)
    return (data or {}).get("workflow_runs", [])


def find_archived_article(
    repo: str,
    branch: str,
    run_created_at: datetime,
    auth_mode: str,
    token: str | None,
    expected_url: str | None = None,
) -> dict[str, Any] | None:
    """Locate the markdown article added/updated by the completed workflow run.

    When expected_url is provided, only returns an article whose YAML `source` matches
    expected_url so overlapping runs can never misreport a different article.
    """
    _, commits = github_api(
        "GET",
        f"/repos/{repo}/commits?sha={quote(branch, safe='')}&per_page=10",
        auth_mode,
        token,
    )
    if not isinstance(commits, list):
        return None

    owner, repo_name = repo.split("/", 1)
    for entry in commits:
        sha = entry.get("sha")
        commit_info = entry.get("commit") or {}
        message = (commit_info.get("message") or "").strip()
        date_str = (commit_info.get("committer") or {}).get("date")
        if not sha or not date_str:
            continue
        commit_dt = parse_iso_utc(date_str)
        if commit_dt < run_created_at - timedelta(seconds=5):
            continue
        if not message.startswith("Archive:"):
            continue

        _, detail = github_api("GET", f"/repos/{repo}/commits/{sha}", auth_mode, token)
        files = (detail or {}).get("files", [])
        added_md = [
            f["filename"]
            for f in files
            if f.get("filename", "").startswith("articles/")
            and f.get("filename", "").endswith(".md")
            and f.get("status") == "added"
        ]
        other_md = [
            f["filename"]
            for f in files
            if f.get("filename", "").startswith("articles/")
            and f.get("filename", "").endswith(".md")
            and f.get("status") in {"modified", "renamed"}
        ]
        candidate_mds = added_md + other_md
        if not candidate_mds:
            continue

        for target_md in candidate_mds:
            meta: dict[str, Any] = {}
            try:
                meta = parse_front_matter(fetch_raw_text(repo, sha, target_md))
            except Exception:
                meta = {}

            source = meta.get("source", "")
            if expected_url is not None and not urls_match(source, expected_url):
                continue

            quoted_md = quote(target_md, safe="/")
            quoted_html = quote(target_md[:-3] + ".html", safe="/")
            return {
                "commit_sha": sha,
                "path": target_md,
                "title": meta.get("title") or os.path.splitext(os.path.basename(target_md))[0],
                "author": meta.get("author", ""),
                "date": meta.get("date", ""),
                "source": source,
                "tags": normalize_tags(meta.get("tags")),
                "github_url": f"https://github.com/{repo}/blob/{branch}/{quoted_md}",
                "raw_url": f"https://raw.githubusercontent.com/{repo}/{branch}/{quoted_md}",
                "pages_url": f"https://{owner}.github.io/{repo_name}/{quoted_html}",
            }
    return None


def head_http_status(url: str) -> int | None:
    req = Request(
        url,
        method="HEAD",
        headers={
            "User-Agent": "wechat-article-archive-skill",
            "Cache-Control": "no-cache",
        },
    )
    try:
        with urlopen(req, timeout=15) as resp:
            return resp.status
    except HTTPError as exc:
        return exc.code
    except Exception:
        return None


def wait_for_pages_deployment(
    repo: str,
    commit_sha: str,
    pages_url: str,
    auth_mode: str,
    token: str | None,
    timeout_s: int = 120,
) -> dict[str, Any]:
    """Wait for GitHub Pages' pages-build-deployment for commit_sha, then verify HTTP 200."""
    deadline = time.monotonic() + timeout_s
    pages_run: dict[str, Any] | None = None

    while time.monotonic() < deadline:
        _, data = github_api(
            "GET",
            f"/repos/{repo}/actions/runs?head_sha={quote(commit_sha, safe='')}&per_page=10",
            auth_mode,
            token,
        )
        runs = (data or {}).get("workflow_runs", [])
        matching = [
            r
            for r in runs
            if r.get("path") == PAGES_WORKFLOW_PATH or r.get("name") == PAGES_WORKFLOW_NAME
        ]
        if matching:
            pages_run = matching[0]
            if pages_run.get("status") == "completed":
                break
        time.sleep(5)

    if pages_run is None or pages_run.get("status") != "completed":
        return {
            "ready": False,
            "deployment_status": "timeout",
            "run_id": pages_run.get("id") if pages_run else None,
            "run_url": pages_run.get("html_url") if pages_run else None,
            "http_status": None,
        }

    conclusion = pages_run.get("conclusion")
    run_id = pages_run.get("id")
    run_url = pages_run.get("html_url")
    if conclusion != "success":
        return {
            "ready": False,
            "deployment_status": conclusion or "unknown",
            "run_id": run_id,
            "run_url": run_url,
            "http_status": None,
        }

    # Confirm the deployed HTML URL is actually reachable (handles brief CDN propagation).
    http_status = None
    while time.monotonic() < deadline:
        http_status = head_http_status(pages_url)
        if http_status == 200:
            break
        time.sleep(3)

    return {
        "ready": http_status == 200,
        "deployment_status": "success",
        "run_id": run_id,
        "run_url": run_url,
        "http_status": http_status,
    }


def parse_readme_index(text: str, repo: str, branch: str) -> list[dict[str, str]]:
    """Parse archived article entries from README.md."""
    owner, repo_name = repo.split("/", 1)
    items: list[dict[str, str]] = []
    current_section = ""
    for line in text.splitlines():
        if line.startswith("### "):
            current_section = line[4:].strip()
            continue
        m = re.match(r"^- \*\*([^*]+)\*\*\s+[·|]\s+\[(.*)\]\(([^)\s]+)\)$", line.strip())
        if m:
            date, raw_title, rel_quoted = m.groups()
            html_rel = rel_quoted[:-3] + ".html" if rel_quoted.endswith(".md") else rel_quoted
            items.append(
                {
                    "section": current_section,
                    "date": unescape_markdown_link_text(date),
                    "title": unescape_markdown_link_text(raw_title),
                    "github_url": f"https://github.com/{repo}/blob/{branch}/{rel_quoted}",
                    "raw_url": f"https://raw.githubusercontent.com/{repo}/{branch}/{rel_quoted}",
                    "pages_url": f"https://{owner}.github.io/{repo_name}/{html_rel}",
                }
            )
    return items


def cmd_list(args: argparse.Namespace) -> int:
    text = fetch_raw_text(args.repo, args.branch, "README.md")
    if args.json:
        items = parse_readme_index(text, args.repo, args.branch)
        print(
            json.dumps(
                {"repo": args.repo, "count": len(items), "articles": items},
                ensure_ascii=False,
                indent=2,
            )
        )
    else:
        print(text.rstrip())
    return 0


def cmd_archive(args: argparse.Namespace) -> int:
    cleaned_url = validate_wechat_url(args.article_url)
    tags = normalize_tags(args.tags)
    auth_mode, token = resolve_auth_mode()

    previous_runs = list_workflow_runs(
        args.repo, args.workflow, args.branch, auth_mode, token, per_page=10
    )
    active_runs = [r for r in previous_runs if r.get("status") in ACTIVE_RUN_STATUSES]
    if active_runs and not args.allow_concurrent:
        active = active_runs[0]
        raise RuntimeError(
            "Another archive workflow run is currently active "
            f"(id={active.get('id')}, status={active.get('status')}, url={active.get('html_url')}). "
            "Wait for it to complete before starting another archive, or pass --allow-concurrent."
        )

    previous_ids = {r.get("id") for r in previous_runs if r.get("id") is not None}
    dispatch_time = datetime.now(timezone.utc)

    workflow_inputs = {"article_url": cleaned_url}
    if tags:
        workflow_inputs["tags"] = ",".join(tags)

    github_api(
        "POST",
        f"/repos/{args.repo}/actions/workflows/{args.workflow}/dispatches",
        auth_mode,
        token,
        payload={"ref": args.branch, "inputs": workflow_inputs},
    )

    owner, repo_name = args.repo.split("/", 1)
    homepage_url = f"https://{owner}.github.io/{repo_name}/"

    if args.no_wait:
        result = {
            "status": "dispatched",
            "repo": args.repo,
            "workflow": args.workflow,
            "branch": args.branch,
            "article_url": cleaned_url,
            "tags": tags,
            "homepage_url": homepage_url,
            "actions_url": f"https://github.com/{args.repo}/actions/workflows/{args.workflow}",
        }
        if args.json:
            print(json.dumps(result, ensure_ascii=False, indent=2))
        else:
            print(f"Dispatched {args.workflow} for {cleaned_url}")
            if tags:
                print(f"Tags:       {', '.join(tags)}")
            print(f"Track progress: {result['actions_url']}")
        return 0

    deadline = time.monotonic() + args.timeout
    matched_run: dict[str, Any] | None = None

    while time.monotonic() < deadline:
        runs = list_workflow_runs(args.repo, args.workflow, args.branch, auth_mode, token, per_page=10)
        candidates = []
        for run in runs:
            run_id = run.get("id")
            created_str = run.get("created_at")
            if run_id in previous_ids or not created_str:
                continue
            if parse_iso_utc(created_str) >= dispatch_time - timedelta(seconds=10):
                candidates.append(run)
        if candidates:
            matched_run = min(candidates, key=lambda r: parse_iso_utc(r["created_at"]))
            break
        time.sleep(3)

    if matched_run is None:
        raise RuntimeError(
            "Workflow was dispatched, but the new run did not appear before timeout. "
            f"Check https://github.com/{args.repo}/actions/workflows/{args.workflow}"
        )

    run_id = matched_run["id"]
    run_url = matched_run.get("html_url", "")
    run_created_at = parse_iso_utc(matched_run["created_at"])

    while matched_run.get("status") != "completed":
        if time.monotonic() >= deadline:
            raise RuntimeError(f"Timed out waiting for workflow run {run_id}: {run_url}")
        time.sleep(5)
        _, matched_run = github_api(
            "GET", f"/repos/{args.repo}/actions/runs/{run_id}", auth_mode, token
        )

    conclusion = matched_run.get("conclusion")
    if conclusion != "success":
        result = {
            "status": "failed",
            "conclusion": conclusion,
            "run_id": run_id,
            "run_url": run_url,
            "article_url": cleaned_url,
            "tags": tags,
        }
        if args.json:
            print(json.dumps(result, ensure_ascii=False, indent=2))
        else:
            print(f"Workflow failed ({conclusion}): {run_url}", file=sys.stderr)
        return 1

    article = find_archived_article(
        args.repo,
        args.branch,
        run_created_at,
        auth_mode,
        token,
        expected_url=cleaned_url,
    )
    pages_deployment: dict[str, Any] | None = None
    pages_ready: bool | None = None
    if article and args.wait_pages:
        pages_deployment = wait_for_pages_deployment(
            args.repo,
            article["commit_sha"],
            article["pages_url"],
            auth_mode,
            token,
            timeout_s=120,
        )
        pages_ready = bool(pages_deployment["ready"])

    result = {
        "status": "success",
        "conclusion": conclusion,
        "run_id": run_id,
        "run_url": run_url,
        "article_url": cleaned_url,
        "tags": article.get("tags", []) if article else [],
        "homepage_url": homepage_url,
        "article": article,
        "pages_ready": pages_ready,
        "pages_deployment": pages_deployment,
    }
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print(f"Archived successfully (run: {run_url})")
        if article:
            print(f"Title:      {article['title']}")
            if article["date"]:
                print(f"Date:       {article['date']}")
            if article.get("tags"):
                print(f"Tags:       {', '.join(article['tags'])}")
            print(f"Pages URL:  {article['pages_url']}")
            print(f"GitHub URL: {article['github_url']}")
            print(f"Raw MD URL: {article['raw_url']}")
            if pages_deployment is not None:
                if pages_deployment["ready"]:
                    print(
                        f"Pages:      Deployed & live (HTTP {pages_deployment['http_status']}, "
                        f"run: {pages_deployment['run_url']})"
                    )
                else:
                    print(
                        f"Pages:      Not verified ready (status={pages_deployment['deployment_status']}, "
                        f"http={pages_deployment['http_status']}, run={pages_deployment['run_url']})"
                    )
        else:
            print(
                "No new commit matching the requested source URL was found "
                f"(article may already be archived unchanged). Homepage: {homepage_url}"
            )
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Archive WeChat official account articles via GitHub Actions or list archived articles."
    )
    parser.add_argument(
        "article_url",
        nargs="?",
        help="HTTPS https://mp.weixin.qq.com/s/... URL to archive",
    )
    parser.add_argument(
        "--list",
        action="store_true",
        help="List archived articles from README.md (no auth needed)",
    )
    parser.add_argument("--repo", default=os.environ.get("WECHAT_ARCHIVE_REPO", DEFAULT_REPO))
    parser.add_argument("--workflow", default=os.environ.get("WECHAT_ARCHIVE_WORKFLOW", DEFAULT_WORKFLOW))
    parser.add_argument("--branch", default=os.environ.get("WECHAT_ARCHIVE_BRANCH", DEFAULT_BRANCH))
    parser.add_argument(
        "--tags",
        default="",
        help="Comma-separated tags to store with the archived article",
    )
    parser.add_argument("--timeout", type=int, default=300, help="Max seconds to wait for workflow completion")
    parser.add_argument("--no-wait", action="store_true", help="Return immediately after dispatching workflow")
    parser.add_argument(
        "--allow-concurrent",
        action="store_true",
        help="Allow dispatching even if another archive workflow run is already active",
    )
    parser.add_argument(
        "--wait-pages",
        action="store_true",
        help=(
            "Wait up to 120s after workflow success for GitHub Pages' pages-build-deployment "
            "matching the new commit_sha to succeed and verify HTTP 200 on the .html URL"
        ),
    )
    parser.add_argument("--json", action="store_true", help="Emit structured JSON output")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.list:
            return cmd_list(args)
        if not args.article_url:
            parser.error("Provide a https://mp.weixin.qq.com/s/... article_url, or pass --list.")
        return cmd_archive(args)
    except Exception as exc:
        if args.json:
            print(json.dumps({"status": "error", "error": str(exc)}, ensure_ascii=False, indent=2))
        else:
            print(f"Error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
