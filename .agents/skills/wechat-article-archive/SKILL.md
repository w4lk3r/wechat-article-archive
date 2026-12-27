---
name: wechat-article-archive
description: Archive a WeChat official account article (mp.weixin.qq.com) into the w4lk3r/wechat-article-archive GitHub repository as Markdown with localized images, or list/read already archived articles. Use when the user shares a mp.weixin.qq.com link and wants it saved, converted to Markdown, archived, or summarized, or asks to browse/read articles in the archive.
---

# WeChat Article Archive

Archive WeChat official account articles (`mp.weixin.qq.com`) into `w4lk3r/wechat-article-archive` by triggering the existing GitHub Actions workflow (`wechat_article_archive.yml`). The workflow converts the article to Markdown with localized images, sanitizes parentheses in paths, injects YAML front matter, and updates both `README.md` (`.md` links) and `index.md` (`.html` links for GitHub Pages).

## Target Repository

- **Repository**: `w4lk3r/wechat-article-archive` (branch: `main`, **public**)
- **Workflow**: `.github/workflows/wechat_article_archive.yml`
- **Workflow input**: `article_url` (required string, must be a `mp.weixin.qq.com` URL)
- **GitHub Pages**: `https://w4lk3r.github.io/wechat-article-archive/`
- **Raw README**: `https://raw.githubusercontent.com/w4lk3r/wechat-article-archive/main/README.md`

## Safety & Credentials

- Never ask the user to paste a GitHub token directly into plain chat.
  - In terminal / coding agents (Antigravity, Codex, OpenCode, Muse Code): use `gh auth login`, or set `GITHUB_TOKEN` / `GH_TOKEN` in the environment.
  - In Meta Muse (`muse.ai`): store the token via Muse's secure credential prompt / Custom Connector auth flow, never in ordinary chat messages.
- Required minimum fine-grained PAT permissions on `w4lk3r/wechat-article-archive`:
  - **Actions**: Read and write (to dispatch the workflow and check run status)
  - (Repo is public, so reading `README.md`, commits, and archived `.md` files needs no extra permission.)
- Because `w4lk3r/wechat-article-archive` is a **public** repository, warn the user before archiving if they mention private, internal, or paid/restricted content.

## Workflow 1: Archive a New Article

1. Validate that the URL starts with `https://mp.weixin.qq.com/` (or `http://mp.weixin.qq.com/`). If not, ask the user for a valid WeChat article link.
2. **Preferred (when `scripts/archive_article.py` is available locally)**:
   ```bash
   python3 scripts/archive_article.py "<article_url>" --json
   ```
   - Automatically uses `GITHUB_TOKEN`/`GH_TOKEN` via GitHub REST API if set, otherwise falls back to an authenticated `gh` CLI.
   - Records the previous latest run ID, dispatches the workflow, waits for completion (~1 minute), locates the archived `.md` file from the resulting commit, and prints JSON containing `title`, `date`, `source`, `github_url`, `raw_url`, `pages_url`, and `run_url`.
   - Useful flags: `--no-wait` (return immediately after dispatch), `--wait-pages` (also wait until the GitHub Pages `.html` URL returns HTTP 200), `--timeout 300`.
3. **Fallback (when only this `SKILL.md` is available, e.g. pasted into Meta Muse chat without the local script)**:
   - Using `gh` CLI:
     ```bash
     gh workflow run wechat_article_archive.yml \
       --repo w4lk3r/wechat-article-archive \
       -f article_url="<article_url>"
     ```
     Then poll `gh run list --repo w4lk3r/wechat-article-archive --workflow wechat_article_archive.yml --limit 3` and watch the new run until `status == "completed"`.
   - Or using GitHub REST API directly (`Authorization: Bearer <TOKEN>`, `Accept: application/vnd.github+json`, `X-GitHub-Api-Version: 2022-11-28`):
     - Dispatch: `POST https://api.github.com/repos/w4lk3r/wechat-article-archive/actions/workflows/wechat_article_archive.yml/dispatches`
       with JSON body: `{"ref":"main","inputs":{"article_url":"<article_url>"}}` (expects HTTP `204`).
     - Poll runs: `GET https://api.github.com/repos/w4lk3r/wechat-article-archive/actions/workflows/wechat_article_archive.yml/runs?branch=main&event=workflow_dispatch&per_page=5`
       until the newly created run has `status == "completed"`.
     - If `conclusion != "success"`, report failure with the run's `html_url` and stop.
     - After success, read `GET https://api.github.com/repos/w4lk3r/wechat-article-archive/commits?sha=main&per_page=5` (and the commit detail for the latest `"Archive: New WeChat article"` commit) to find the newly added `articles/.../*.md` path, and verify its link in `README.md` / `index.md`.
   - **Meta Muse Custom Connector option**: If Muse does not have a GitHub token in its VM terminal, create a Custom Connector using `references/muse-github-actions-openapi.json` (raw URL: `https://raw.githubusercontent.com/w4lk3r/wechat-article-archive/main/.agents/skills/wechat-article-archive/references/muse-github-actions-openapi.json`), storing the fine-grained PAT (`Actions: Read and write`) in Muse's secure credential flow.
4. **Report back concisely**:
   - Article title and publish date (`YYYY-MM-DD`)
   - GitHub Pages reading link (`https://w4lk3r.github.io/wechat-article-archive/<url-encoded-path>.html`, noting Pages may take ~1 minute after the Action finishes to deploy unless `--wait-pages` confirmed HTTP 200)
   - GitHub Markdown link (`https://github.com/w4lk3r/wechat-article-archive/blob/main/<url-encoded-path>.md`)
   - If the user also asked to read or summarize the article, fetch the raw `.md` file from `raw.githubusercontent.com` and answer based on its contents.

## Workflow 2: List or Read Archived Articles

No token is needed for reading this public repository:

- With the helper script:
  ```bash
  python3 scripts/archive_article.py --list
  ```
- Without the script: fetch `https://raw.githubusercontent.com/w4lk3r/wechat-article-archive/main/README.md` to browse all articles grouped by `YYYY-MM`, then fetch the specific raw `.md` URL when the user wants to read or summarize one.

## Error Handling

- **Invalid URL**: Do not trigger the workflow; explain that only `mp.weixin.qq.com` URLs are supported.
- **Missing or expired credentials (`401` / `403` / `gh` not logged in)**: Stop and instruct the user to authenticate `gh` or configure a fine-grained GitHub PAT with `Actions: Read and write` in their environment or Muse's secure credential store.
- **Workflow failed (`conclusion != "success"`)**: Share the `html_url` of the failed Actions run so the user can inspect logs (common causes: WeChat anti-bot check or expired/deleted article).
- **No new commit after success**: Mention that the workflow completed without committing new changes (the article may already exist with identical content) and return the archive homepage URL.
- **Timeout**: Share the `html_url` of the still-running Actions run and suggest checking back in a minute.
