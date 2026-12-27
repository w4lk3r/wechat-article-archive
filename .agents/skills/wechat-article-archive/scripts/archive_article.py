#!/usr/bin/env python3
"""Trigger and inspect the w4lk3r/wechat-article-archive GitHub Actions workflow.

Uses only Python 3 standard library. Supports authentication via:
  1. GITHUB_TOKEN / GH_TOKEN environment variable (direct GitHub REST API), or
  2. Authenticated `gh` CLI on PATH (via `gh api`).

Listing archived articles (--list) requires no authentication for public repos.
"""

from __future__ import annotations

import argparse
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
from urllib.parse import quote, urlparse
from urllib.request import Request, urlopen

DEFAULT_REPO = "w4lk3r/wechat-article-archive"
DEFAULT_WORKFLOW = "wechat_article_archive.yml"
DEFAULT_BRANCH = "main"
API_BASE = "https://api.github.com"
API_VERSION = "2022-11-28"
ALLOWED_HOSTS = {"mp.weixin.qq.com"}


def parse_iso_utc(ts: str) -> datetime:
    return datetime.fromisoformat(ts.replace("Z", "+00:00")).astimezone(timezone.utc)


def validate_wechat_url(url: str) -> None:
    parsed = urlparse(url.strip())
    if parsed.scheme not in {"http", "https"} or parsed.hostname not in ALLOWED_HOSTS:
        raise ValueError(
            f"Unsupported URL: {url!r}. Only http(s)://mp.weixin.qq.com/... links are supported."
        )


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


def parse_front_matter(md_text: str) -> dict[str, str]:
    lines = md_text.splitlines()
    if not lines or lines[0].strip() != "---":
        return {}
    meta: dict[str, str] = {}
    for line in lines[1:]:
        if line.strip() == "---":
            break
        m = re.match(r"^([A-Za-z_][A-Za-z0-9_-]*):\s*(.*)$", line)
        if m:
            val = m.group(2).strip()
            if len(val) >= 2 and val[0] == val[-1] and val[0] in ('"', "'"):
                val = val[1:-1].strip()
            meta[m.group(1).lower()] = val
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
) -> dict[str, str] | None:
    """Locate the markdown article added/updated by the completed workflow run."""
    _, commits = github_api(
        "GET",
        f"/repos/{repo}/commits?sha={quote(branch, safe='')}&per_page=8",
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
        md_files = [
            f["filename"]
            for f in files
            if f.get("filename", "").startswith("articles/")
            and f.get("filename", "").endswith(".md")
            and f.get("status") in {"added", "modified", "renamed"}
        ]
        # Prefer newly added article files when a commit touches multiple .md files.
        added_md = [
            f["filename"]
            for f in files
            if f.get("filename", "").startswith("articles/")
            and f.get("filename", "").endswith(".md")
            and f.get("status") == "added"
        ]
        target_md = added_md[0] if added_md else (md_files[0] if md_files else None)
        if not target_md:
            continue

        meta: dict[str, str] = {}
        try:
            meta = parse_front_matter(fetch_raw_text(repo, sha, target_md))
        except Exception:
            meta = {}

        quoted_md = quote(target_md, safe="/")
        quoted_html = quote(target_md[:-3] + ".html", safe="/")
        return {
            "commit_sha": sha,
            "path": target_md,
            "title": meta.get("title") or os.path.splitext(os.path.basename(target_md))[0],
            "author": meta.get("author", ""),
            "date": meta.get("date", ""),
            "source": meta.get("source", ""),
            "github_url": f"https://github.com/{repo}/blob/{branch}/{quoted_md}",
            "raw_url": f"https://raw.githubusercontent.com/{repo}/{branch}/{quoted_md}",
            "pages_url": f"https://{owner}.github.io/{repo_name}/{quoted_html}",
        }
    return None


def wait_for_pages_url(url: str, timeout_s: int = 90) -> bool:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        try:
            req = Request(url, method="HEAD", headers={"User-Agent": "wechat-article-archive-skill"})
            with urlopen(req, timeout=15) as resp:
                if resp.status == 200:
                    return True
        except Exception:
            pass
        time.sleep(5)
    return False


def cmd_list(args: argparse.Namespace) -> int:
    text = fetch_raw_text(args.repo, args.branch, "README.md")
    if args.json:
        owner, repo_name = args.repo.split("/", 1)
        items = []
        current_section = ""
        for line in text.splitlines():
            if line.startswith("### "):
                current_section = line[4:].strip()
                continue
            m = re.match(r"^- \*\*([^*]+)\*\*\s+[·|]\s+\[(.+)\]\(([^)]+)\)$", line.strip())
            if m:
                date, title, rel_quoted = m.groups()
                html_rel = rel_quoted[:-3] + ".html" if rel_quoted.endswith(".md") else rel_quoted
                items.append(
                    {
                        "section": current_section,
                        "date": date,
                        "title": title,
                        "github_url": f"https://github.com/{args.repo}/blob/{args.branch}/{rel_quoted}",
                        "raw_url": f"https://raw.githubusercontent.com/{args.repo}/{args.branch}/{rel_quoted}",
                        "pages_url": f"https://{owner}.github.io/{repo_name}/{html_rel}",
                    }
                )
        print(json.dumps({"repo": args.repo, "count": len(items), "articles": items}, ensure_ascii=False, indent=2))
    else:
        print(text.rstrip())
    return 0


def cmd_archive(args: argparse.Namespace) -> int:
    validate_wechat_url(args.article_url)
    auth_mode, token = resolve_auth_mode()

    previous_runs = list_workflow_runs(args.repo, args.workflow, args.branch, auth_mode, token, per_page=5)
    previous_ids = {r.get("id") for r in previous_runs if r.get("id") is not None}
    dispatch_time = datetime.now(timezone.utc)

    github_api(
        "POST",
        f"/repos/{args.repo}/actions/workflows/{args.workflow}/dispatches",
        auth_mode,
        token,
        payload={"ref": args.branch, "inputs": {"article_url": args.article_url.strip()}},
    )

    owner, repo_name = args.repo.split("/", 1)
    homepage_url = f"https://{owner}.github.io/{repo_name}/"

    if args.no_wait:
        result = {
            "status": "dispatched",
            "repo": args.repo,
            "workflow": args.workflow,
            "branch": args.branch,
            "article_url": args.article_url.strip(),
            "homepage_url": homepage_url,
            "actions_url": f"https://github.com/{args.repo}/actions/workflows/{args.workflow}",
        }
        if args.json:
            print(json.dumps(result, ensure_ascii=False, indent=2))
        else:
            print(f"Dispatched {args.workflow} for {args.article_url}")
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
            # Prefer the earliest newly created run right after dispatch.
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
            "article_url": args.article_url.strip(),
        }
        if args.json:
            print(json.dumps(result, ensure_ascii=False, indent=2))
        else:
            print(f"Workflow failed ({conclusion}): {run_url}", file=sys.stderr)
        return 1

    article = find_archived_article(args.repo, args.branch, run_created_at, auth_mode, token)
    pages_ready = None
    if article and args.wait_pages:
        pages_ready = wait_for_pages_url(article["pages_url"], timeout_s=90)

    result = {
        "status": "success",
        "conclusion": conclusion,
        "run_id": run_id,
        "run_url": run_url,
        "homepage_url": homepage_url,
        "article": article,
        "pages_ready": pages_ready,
    }
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print(f"Archived successfully (run: {run_url})")
        if article:
            print(f"Title:      {article['title']}")
            if article["date"]:
                print(f"Date:       {article['date']}")
            print(f"Pages URL:  {article['pages_url']}")
            print(f"GitHub URL: {article['github_url']}")
            print(f"Raw MD URL: {article['raw_url']}")
            if pages_ready is True:
                print("Pages:      Live (HTTP 200)")
            elif pages_ready is False:
                print("Pages:      Still deploying; retry the Pages URL in ~1 minute.")
        else:
            print(f"No new commit was found (article may already be archived). Homepage: {homepage_url}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Archive WeChat official account articles via GitHub Actions or list archived articles."
    )
    parser.add_argument("article_url", nargs="?", help="https://mp.weixin.qq.com/s/... URL to archive")
    parser.add_argument("--list", action="store_true", help="List archived articles from README.md (no auth needed)")
    parser.add_argument("--repo", default=os.environ.get("WECHAT_ARCHIVE_REPO", DEFAULT_REPO))
    parser.add_argument("--workflow", default=os.environ.get("WECHAT_ARCHIVE_WORKFLOW", DEFAULT_WORKFLOW))
    parser.add_argument("--branch", default=os.environ.get("WECHAT_ARCHIVE_BRANCH", DEFAULT_BRANCH))
    parser.add_argument("--timeout", type=int, default=300, help="Max seconds to wait for workflow completion")
    parser.add_argument("--no-wait", action="store_true", help="Return immediately after dispatching workflow")
    parser.add_argument(
        "--wait-pages",
        action="store_true",
        help="Wait up to 90s after workflow success until the GitHub Pages .html URL returns HTTP 200",
    )
    parser.add_argument("--json", action="store_true", help="Emit structured JSON output")
    return parser


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    try:
        if args.list:
            return cmd_list(args)
        if not args.article_url:
            parser.error("Provide a mp.weixin.qq.com article_url, or pass --list.")
        return cmd_archive(args)
    except Exception as exc:
        if args.json:
            print(json.dumps({"status": "error", "error": str(exc)}, ensure_ascii=False, indent=2))
        else:
            print(f"Error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
