"""Unit tests for URL validation, metadata/index processing, workflow safety, and archive_article.py."""

from __future__ import annotations

import importlib.util
import io
import json
import re
import shutil
import subprocess
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
PROCESS_SCRIPT = REPO_ROOT / "scripts" / "process_archive.py"
SKILL_DIR = REPO_ROOT / ".agents" / "skills" / "wechat-article-archive"
HELPER_SCRIPT = SKILL_DIR / "scripts" / "archive_article.py"
OPENAPI_SPEC = SKILL_DIR / "references" / "muse-github-actions-openapi.json"
WORKFLOW_FILE = REPO_ROOT / ".github" / "workflows" / "wechat_article_archive.yml"


def load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


process_archive = load_module("process_archive", PROCESS_SCRIPT)
archive_article = load_module("archive_article", HELPER_SCRIPT)


class UrlValidationTests(unittest.TestCase):
    VALID_URLS = [
        "https://mp.weixin.qq.com/s/vQZ-0uBka9SjqnryKXyYWg",
        "https://mp.weixin.qq.com/s/c_O8NBiYa2HgBO8Tnlaj0A?chksm=12345&scene=21#wechat_redirect",
        "https://mp.weixin.qq.com/s?__biz=MzcwNDQwMjYyMQ==&mid=2247485204&idx=1&sn=a9e7e41cb25fd1e4424b1df47c6cd883&scene=21#wechat_redirect",
    ]

    INVALID_URLS = [
        "",
        "http://mp.weixin.qq.com/s/vQZ-0uBka9SjqnryKXyYWg",
        "https://mp.weixin.qq.com/",
        "https://mp.weixin.qq.com/login",
        "https://mp.weixin.qq.com/s",
        "https://mp.weixin.qq.com/s/",
        "https://mp.weixin.qq.com/s/abc\"$(id)\"",
        "https://mp.weixin.qq.com/s/abc;rm -rf /",
        "https://mp.weixin.qq.com/s/abc|whoami",
        "https://mp.weixin.qq.com/s/abc`id`",
        "https://mp.weixin.qq.com/s/abc' --help",
        "https://mp.weixin.qq.com/s/abc\nwhoami",
        "https://mp.weixin.qq.com/s/abc\r\n",
        "https://mp.weixin.qq.com/s/abc --output /tmp",
        "https://user@mp.weixin.qq.com/s/abc",
        "https://mp.weixin.qq.com:8443/s/abc",
        "https://evil.example.com/s/abc",
    ]

    def test_valid_urls_accepted_across_all_validators(self):
        spec = json.loads(OPENAPI_SPEC.read_text(encoding="utf-8"))
        pattern = spec["paths"][
            "/repos/w4lk3r/wechat-article-archive/actions/workflows/wechat_article_archive.yml/dispatches"
        ]["post"]["requestBody"]["content"]["application/json"]["schema"]["properties"]["inputs"][
            "properties"
        ][
            "article_url"
        ][
            "pattern"
        ]
        openapi_re = re.compile(pattern)

        for url in self.VALID_URLS:
            with self.subTest(url=url):
                self.assertEqual(process_archive.validate_wechat_url(url), url)
                self.assertEqual(archive_article.validate_wechat_url(url), url)
                self.assertIsNotNone(openapi_re.fullmatch(url))

    def test_invalid_urls_rejected_across_all_validators(self):
        spec = json.loads(OPENAPI_SPEC.read_text(encoding="utf-8"))
        pattern = spec["paths"][
            "/repos/w4lk3r/wechat-article-archive/actions/workflows/wechat_article_archive.yml/dispatches"
        ]["post"]["requestBody"]["content"]["application/json"]["schema"]["properties"]["inputs"][
            "properties"
        ][
            "article_url"
        ][
            "pattern"
        ]
        openapi_re = re.compile(pattern)

        for url in self.INVALID_URLS:
            with self.subTest(url=url):
                with self.assertRaises(ValueError):
                    process_archive.validate_wechat_url(url)
                with self.assertRaises(ValueError):
                    archive_article.validate_wechat_url(url)
                if "\n" not in url and "\r" not in url:
                    self.assertIsNone(openapi_re.fullmatch(url))

    def test_cli_validate_url_reads_env_and_rejects_injection(self):
        env_ok = {"ARTICLE_URL": "https://mp.weixin.qq.com/s/vQZ-0uBka9SjqnryKXyYWg"}
        with mock.patch.dict("os.environ", env_ok, clear=False):
            self.assertEqual(process_archive.main(["--validate-url"]), 0)

        env_bad = {"ARTICLE_URL": 'https://mp.weixin.qq.com/s/abc"$(id)"'}
        with mock.patch.dict("os.environ", env_bad, clear=False):
            self.assertEqual(process_archive.main(["--validate-url"]), 1)


class MetadataAndIndexTests(unittest.TestCase):
    def test_normalize_tags_trims_deduplicates_and_rejects_unsafe_values(self):
        expected = ["国际象棋", "棋局解读", "AI"]
        self.assertEqual(
            process_archive.normalize_tags(" 国际象棋,棋局解读, 国际象棋 ,, AI "),
            expected,
        )
        self.assertEqual(archive_article.normalize_tags(expected), expected)
        self.assertEqual(process_archive.normalize_tags(None), [])

        for bad in ("a\nb", "a\x00b"):
            with self.subTest(value=repr(bad)):
                with self.assertRaises(ValueError):
                    process_archive.normalize_tags(bad)
                with self.assertRaises(ValueError):
                    archive_article.normalize_tags(bad)

        for bad in (["a\nb"], ["a\x00b"]):
            with self.subTest(value=repr(bad)):
                with self.assertRaises(ValueError):
                    process_archive.normalize_tags(bad)
                with self.assertRaises(ValueError):
                    archive_article.normalize_tags(bad)

        with self.assertRaises(ValueError):
            process_archive.normalize_tags("x" * 65)

    def test_tags_are_written_as_yaml_array_and_read_back(self):
        body = (
            "# Tagged article\n\n"
            "> 公众号: Example\n"
            "> 发布时间: 2026-12-30 10:20:30\n"
            "> 原文链接: https://mp.weixin.qq.com/s/tagged123\n\n"
            "正文。\n"
        )

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            art_dir = root / "articles" / "Tagged article"
            art_dir.mkdir(parents=True)
            md_path = art_dir / "Tagged article.md"
            md_path.write_text(body, encoding="utf-8")

            process_archive.process_archive(root, tags=["国际象棋", "棋局解读", "国际象棋"])

            written = md_path.read_text(encoding="utf-8")
            self.assertIn('tags: ["国际象棋", "棋局解读"]', written)
            self.assertEqual(
                process_archive.parse_front_matter(written)["tags"],
                ["国际象棋", "棋局解读"],
            )
            self.assertEqual(
                archive_article.parse_front_matter(written)["tags"],
                ["国际象棋", "棋局解读"],
            )

    def test_new_article_without_tags_gets_empty_array(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            art_dir = root / "articles" / "Unt tagged"
            art_dir.mkdir(parents=True)
            md_path = art_dir / "Unt tagged.md"
            md_path.write_text("# Untagged\n\nBody\n", encoding="utf-8")

            process_archive.process_archive(root)

            written = md_path.read_text(encoding="utf-8")
            self.assertIn("tags: []", written)
            self.assertEqual(process_archive.parse_front_matter(written)["tags"], [])

    def test_malformed_tags_front_matter_falls_back_to_empty_array(self):
        malformed_values = ["null", "false", '"国际象棋"', "[2026]", "[invalid"]
        for raw_tags in malformed_values:
            text = f'---\ntags: {raw_tags}\nsource: "ok"\n---\n'
            with self.subTest(raw_tags=raw_tags):
                self.assertEqual(process_archive.parse_front_matter(text)["tags"], [])
                self.assertEqual(archive_article.parse_front_matter(text)["tags"], [])

    def test_process_cli_reads_article_tags_environment(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            art_dir = root / "articles" / "CLI tagged"
            art_dir.mkdir(parents=True)
            md_path = art_dir / "CLI tagged.md"
            md_path.write_text("# CLI tagged\n\nBody\n", encoding="utf-8")

            with mock.patch.dict("os.environ", {"ARTICLE_TAGS": "国际象棋, 国际象棋"}, clear=False):
                self.assertEqual(process_archive.main(["--process", "--root", str(root)]), 0)

            self.assertEqual(
                process_archive.parse_front_matter(md_path.read_text(encoding="utf-8"))["tags"],
                ["国际象棋"],
            )

    def test_article_paths_trim_trailing_periods_and_spaces_before_indexing(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            folder = root / "articles" / "Lesson 1.2. . "
            folder.mkdir(parents=True)
            (folder / "Lesson 1.2..md").write_text("# Lesson 1.2.\n", encoding="utf-8")
            process_archive.process_archive(root)
            path = "articles/Lesson%201.2/Lesson%201.2"
            self.assertTrue((folder.parent / "Lesson 1.2" / "Lesson 1.2.md").is_file())
            for index, ext in (("README.md", ".md"), ("index.md", ".html")):
                self.assertIn(f"[Lesson 1.2.]({path}{ext})", (root / index).read_text(encoding="utf-8"))
            self.assertEqual(process_archive.sanitize_article_paths(folder.parent), [])

    def test_yaml_front_matter_escaping_and_roundtrip(self):
        tricky_title = 'AI "Agent" [v2] *bold* _under_ `code` | <tag> \\ path: --- #comment'
        tricky_author = 'Author "A" \\ B: #1'
        body = (
            f"# {tricky_title}\n\n"
            f"> 公众号: {tricky_author}\n"
            "> 发布时间: 2026-12-06 20:28:20\n"
            "> 原文链接: https://mp.weixin.qq.com/s/qSCxOe4FJ2IiiGYjus2Pig\n\n"
            "---\n\n正文内容。\n"
        )

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            art_dir = root / "articles" / "Test(1)"
            art_dir.mkdir(parents=True)
            md_path = art_dir / "Test(1).md"
            md_path.write_text(body, encoding="utf-8")

            process_archive.process_archive(root)

            sanitized_md = root / "articles" / "Test（1）" / "Test（1）.md"
            self.assertTrue(sanitized_md.exists())
            self.assertFalse(md_path.exists())

            written = sanitized_md.read_text(encoding="utf-8")
            parsed = process_archive.parse_front_matter(written)
            self.assertEqual(parsed["title"], tricky_title)
            self.assertEqual(parsed["author"], tricky_author)
            self.assertEqual(parsed["date"], "2026-12-06 20:28:20")
            self.assertEqual(parsed["source"], "https://mp.weixin.qq.com/s/qSCxOe4FJ2IiiGYjus2Pig")
            self.assertEqual(parsed["tags"], [])

            # Verify idempotency: running inject_front_matter again does nothing.
            self.assertFalse(process_archive.inject_front_matter(sanitized_md))

            # Verify Ruby Psych (Jekyll's YAML parser) parses the front matter identically.
            if shutil.which("ruby"):
                ruby_out = subprocess.check_output(
                    [
                        "ruby",
                        "-ryaml",
                        "-rjson",
                        "-e",
                        (
                            'txt = File.read(ARGV[0]); '
                            'm = txt.match(/\\A---\\n(.*?)\\n---\\n/m); '
                            'raise "no fm" unless m; '
                            "puts JSON.generate(YAML.safe_load(m[1]))"
                        ),
                        str(sanitized_md),
                    ],
                    text=True,
                )
                ruby_parsed = json.loads(ruby_out)
                self.assertEqual(ruby_parsed["title"], tricky_title)
                self.assertEqual(ruby_parsed["author"], tricky_author)

            # Verify README.md & index.md escaping and round-trip parsing.
            readme = (root / "README.md").read_text(encoding="utf-8")
            index_md = (root / "index.md").read_text(encoding="utf-8")
            self.assertIn("### 2026-12", readme)
            self.assertIn(r"\[v2\]", readme)
            self.assertIn(r"\|", readme)
            self.assertIn("&lt;tag&gt;", readme)
            self.assertIn(".md)", readme)
            self.assertIn(".html)", index_md)

            items = archive_article.parse_readme_index(readme, "w4lk3r/wechat-article-archive", "main")
            self.assertEqual(len(items), 1)
            self.assertEqual(items[0]["title"], tricky_title)
            self.assertEqual(items[0]["date"], "2026-12-06")
            self.assertTrue(items[0]["pages_url"].endswith(".html"))

    def test_chronological_ascending_sort_and_uncategorized_last(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            samples = [
                ("b", "Late Same Day", "2026-04-08 19:00:00"),
                ("a", "Early Same Day", "2026-04-08 08:03"),
                ("c", "March Post", "2026-03-25 23:20:57"),
                ("d", "No Date Post", ""),
            ]
            for folder, title, date_str in samples:
                d = root / "articles" / folder
                d.mkdir(parents=True)
                (d / f"{folder}.md").write_text(
                    f"# {title}\n\n> 发布时间: {date_str}\n\nBody\n",
                    encoding="utf-8",
                )

            process_archive.process_archive(root)
            readme = (root / "README.md").read_text(encoding="utf-8")
            items = archive_article.parse_readme_index(readme, "w4lk3r/wechat-article-archive", "main")
            self.assertEqual(
                [i["title"] for i in items],
                ["March Post", "Early Same Day", "Late Same Day", "No Date Post"],
            )
            self.assertEqual([i["section"] for i in items], ["2026-03", "2026-04", "2026-04", "未分类"])


class ConcurrencyAndPagesTests(unittest.TestCase):
    def test_urls_match_normalizes_query_and_fragment(self):
        self.assertTrue(
            archive_article.urls_match(
                "https://mp.weixin.qq.com/s/vQZ-0uBka9SjqnryKXyYWg",
                "https://mp.weixin.qq.com/s/vQZ-0uBka9SjqnryKXyYWg?chksm=123#wechat_redirect",
            )
        )
        self.assertTrue(
            archive_article.urls_match(
                "https://mp.weixin.qq.com/s?__biz=AAA==&mid=1&idx=1&sn=xyz&scene=21#wechat_redirect",
                "https://mp.weixin.qq.com/s?__biz=AAA==&mid=1&idx=1&sn=xyz",
            )
        )
        self.assertFalse(
            archive_article.urls_match(
                "https://mp.weixin.qq.com/s/articleA",
                "https://mp.weixin.qq.com/s/articleB",
            )
        )

    def test_find_archived_article_rejects_mismatched_source_in_overlapping_commit(self):
        run_created = datetime(2026, 12, 26, 10, 0, 0, tzinfo=timezone.utc)
        commits_payload = [
            {
                "sha": "sha_other",
                "commit": {
                    "message": "Archive: New WeChat article",
                    "committer": {"date": "2026-12-26T10:01:00Z"},
                },
            },
            {
                "sha": "sha_target",
                "commit": {
                    "message": "Archive: New WeChat article",
                    "committer": {"date": "2026-12-26T10:00:30Z"},
                },
            },
        ]
        details = {
            "sha_other": {"files": [{"filename": "articles/Other/Other.md", "status": "added"}]},
            "sha_target": {"files": [{"filename": "articles/Target/Target.md", "status": "added"}]},
        }
        raw_files = {
            ("sha_other", "articles/Other/Other.md"): (
                '---\ntitle: "Other"\ndate: "2026-12-25"\n'
                'source: "https://mp.weixin.qq.com/s/OTHER123"\n---\n'
            ),
            ("sha_target", "articles/Target/Target.md"): (
                '---\ntitle: "Target"\ndate: "2026-12-26"\n'
                'source: "https://mp.weixin.qq.com/s/TARGET999"\n---\n'
            ),
        }

        def fake_api(method, path, auth_mode, token, payload=None):
            if path.startswith("/repos/w4lk3r/wechat-article-archive/commits?"):
                return 200, commits_payload
            if path.endswith("/sha_other"):
                return 200, details["sha_other"]
            if path.endswith("/sha_target"):
                return 200, details["sha_target"]
            raise AssertionError(f"Unexpected path: {path}")

        def fake_raw(repo, ref, rel_path):
            return raw_files[(ref, rel_path)]

        with (
            mock.patch.object(archive_article, "github_api", side_effect=fake_api),
            mock.patch.object(archive_article, "fetch_raw_text", side_effect=fake_raw),
        ):
            matched = archive_article.find_archived_article(
                "w4lk3r/wechat-article-archive",
                "main",
                run_created,
                "token",
                "tok",
                expected_url="https://mp.weixin.qq.com/s/TARGET999",
            )
            self.assertIsNotNone(matched)
            self.assertEqual(matched["commit_sha"], "sha_target")
            self.assertEqual(matched["title"], "Target")

            unmatched = archive_article.find_archived_article(
                "w4lk3r/wechat-article-archive",
                "main",
                run_created,
                "token",
                "tok",
                expected_url="https://mp.weixin.qq.com/s/NOTFOUND",
            )
            self.assertIsNone(unmatched)

    def test_cmd_archive_refuses_when_active_run_exists(self):
        parser = archive_article.build_parser()
        args = parser.parse_args(["https://mp.weixin.qq.com/s/vQZ-0uBka9SjqnryKXyYWg", "--no-wait"])

        with (
            mock.patch.object(archive_article, "resolve_auth_mode", return_value=("token", "tok")),
            mock.patch.object(
                archive_article,
                "list_workflow_runs",
                return_value=[{"id": 42, "status": "in_progress", "html_url": "https://github.com/run/42"}],
            ),
        ):
            with self.assertRaises(RuntimeError) as ctx:
                archive_article.cmd_archive(args)
            self.assertIn("currently active", str(ctx.exception))

    def test_cmd_archive_dispatches_normalized_tags(self):
        parser = archive_article.build_parser()
        args = parser.parse_args(
            [
                "https://mp.weixin.qq.com/s/vQZ-0uBka9SjqnryKXyYWg",
                "--tags",
                " 国际象棋,棋局解读, 国际象棋 ",
                "--no-wait",
                "--json",
            ]
        )

        with (
            mock.patch.object(archive_article, "resolve_auth_mode", return_value=("token", "tok")),
            mock.patch.object(archive_article, "list_workflow_runs", return_value=[]),
            mock.patch.object(archive_article, "github_api", return_value=(204, None)) as mock_api,
        ):
            self.assertEqual(archive_article.cmd_archive(args), 0)

        post_call = mock_api.call_args
        self.assertEqual(post_call.args[0], "POST")
        self.assertEqual(
            post_call.kwargs["payload"]["inputs"],
            {
                "article_url": "https://mp.weixin.qq.com/s/vQZ-0uBka9SjqnryKXyYWg",
                "tags": "国际象棋,棋局解读",
            },
        )

    def test_success_json_uses_tags_from_archived_front_matter(self):
        parser = archive_article.build_parser()
        args = parser.parse_args(
            [
                "https://mp.weixin.qq.com/s/vQZ-0uBka9SjqnryKXyYWg",
                "--tags",
                "请求标签",
                "--json",
                "--timeout",
                "5",
            ]
        )
        run = {
            "id": 123,
            "status": "completed",
            "conclusion": "success",
            "created_at": datetime.now(timezone.utc).isoformat(),
            "html_url": "https://github.com/runs/123",
        }
        article = {
            "title": "Archived",
            "date": "2026-12-30",
            "source": "https://mp.weixin.qq.com/s/vQZ-0uBka9SjqnryKXyYWg",
            "tags": ["实际标签"],
            "commit_sha": "abc123",
            "path": "articles/Archived/Archived.md",
            "github_url": "https://github.com/article",
            "raw_url": "https://raw.githubusercontent.com/article",
            "pages_url": "https://w4lk3r.github.io/article.html",
        }

        with (
            mock.patch.object(archive_article, "resolve_auth_mode", return_value=("token", "tok")),
            mock.patch.object(archive_article, "list_workflow_runs", side_effect=[[], [run]]),
            mock.patch.object(archive_article, "github_api", return_value=(204, None)),
            mock.patch.object(archive_article, "find_archived_article", return_value=article),
            mock.patch.object(archive_article.time, "sleep"),
        ):
            output = io.StringIO()
            with redirect_stdout(output):
                self.assertEqual(archive_article.cmd_archive(args), 0)

        result = json.loads(output.getvalue())
        self.assertEqual(result["tags"], ["实际标签"])
        self.assertEqual(result["article"]["tags"], ["实际标签"])

    def test_wait_for_pages_deployment_checks_commit_run_and_http_status(self):
        # Case 1: Pages build for commit_sha failed -> must return ready=False even without trusting stale 200.
        failed_runs = {
            "workflow_runs": [
                {
                    "id": 99,
                    "name": "pages build and deployment",
                    "path": "dynamic/pages/pages-build-deployment",
                    "status": "completed",
                    "conclusion": "failure",
                    "html_url": "https://github.com/runs/99",
                }
            ]
        }
        with (
            mock.patch.object(archive_article, "github_api", return_value=(200, failed_runs)),
            mock.patch.object(archive_article, "head_http_status", return_value=200) as mock_head,
        ):
            res = archive_article.wait_for_pages_deployment(
                "w4lk3r/wechat-article-archive", "abc123", "https://example.com/p.html", "token", "tok", timeout_s=5
            )
            self.assertFalse(res["ready"])
            self.assertEqual(res["deployment_status"], "failure")
            mock_head.assert_not_called()

        # Case 2: Pages build succeeded and HEAD returns 200 -> ready=True.
        ok_runs = {
            "workflow_runs": [
                {
                    "id": 100,
                    "name": "pages build and deployment",
                    "path": "dynamic/pages/pages-build-deployment",
                    "status": "completed",
                    "conclusion": "success",
                    "html_url": "https://github.com/runs/100",
                }
            ]
        }
        with (
            mock.patch.object(archive_article, "github_api", return_value=(200, ok_runs)),
            mock.patch.object(archive_article, "head_http_status", return_value=200),
        ):
            res = archive_article.wait_for_pages_deployment(
                "w4lk3r/wechat-article-archive", "abc123", "https://example.com/p.html", "token", "tok", timeout_s=5
            )
            self.assertTrue(res["ready"])
            self.assertEqual(res["http_status"], 200)


class WorkflowSecurityTests(unittest.TestCase):
    def test_workflow_has_concurrency_and_no_shell_expression_injection(self):
        if not shutil.which("ruby"):
            self.skipTest("ruby not available for YAML parsing")

        wf_json = subprocess.check_output(
            [
                "ruby",
                "-ryaml",
                "-rjson",
                "-e",
                "puts JSON.generate(YAML.load_file(ARGV[0]))",
                str(WORKFLOW_FILE),
            ],
            text=True,
        )
        wf = json.loads(wf_json)

        self.assertIn("concurrency", wf)
        self.assertIs(wf["concurrency"]["cancel-in-progress"], False)

        steps = wf["jobs"]["convert_and_archive"]["steps"]
        for step in steps:
            run_script = step.get("run", "")
            self.assertNotIn(
                "${{",
                run_script,
                f"Step {step.get('name')!r} interpolates a GitHub Actions expression directly inside `run:`",
            )

        commit_step = next(s for s in steps if s.get("name") == "Commit and Push")
        file_pattern = commit_step["with"]["file_pattern"]
        self.assertNotIn("\n", file_pattern.strip())
        self.assertIn("articles/", file_pattern)
        self.assertIn("README.md", file_pattern)
        self.assertIn("index.md", file_pattern)

        # Ruby Psych/YAML 1.1 parses the unquoted workflow key `on` as boolean true.
        workflow_triggers = wf.get("on") or wf.get(True) or wf.get("true")
        self.assertIsNotNone(workflow_triggers)
        dispatch_inputs = workflow_triggers["workflow_dispatch"]["inputs"]
        self.assertIn("tags", dispatch_inputs)
        self.assertFalse(dispatch_inputs["tags"]["required"])
        metadata_step = next(s for s in steps if s.get("name") == "Process Metadata and Update Index")
        self.assertEqual(metadata_step["env"]["ARTICLE_TAGS"], "${{ inputs.tags }}")

    def test_openapi_exposes_optional_tags_input(self):
        spec = json.loads(OPENAPI_SPEC.read_text(encoding="utf-8"))
        inputs = spec["paths"][
            "/repos/w4lk3r/wechat-article-archive/actions/workflows/wechat_article_archive.yml/dispatches"
        ]["post"]["requestBody"]["content"]["application/json"]["schema"]["properties"]["inputs"][
            "properties"
        ]
        self.assertEqual(inputs["tags"]["type"], "string")
        self.assertEqual(inputs["tags"]["default"], "")
        self.assertIsNotNone(re.fullmatch(inputs["tags"]["pattern"], "国际象棋,棋局解读"))
        self.assertIsNotNone(re.fullmatch(inputs["tags"]["pattern"], "x" * 1024))
        self.assertIsNone(re.fullmatch(inputs["tags"]["pattern"], "国际象棋\n棋局解读"))

    def test_existing_chess_article_has_explicit_tag(self):
        chess_files = list((REPO_ROOT / "articles").glob("国际象棋英文原版书解读：《构建你的棋局》（25）*/*.md"))
        self.assertEqual(len(chess_files), 1)
        meta = process_archive.parse_front_matter(chess_files[0].read_text(encoding="utf-8"))
        self.assertEqual(meta["tags"], ["国际象棋"])


if __name__ == "__main__":
    unittest.main()
