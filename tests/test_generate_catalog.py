# @file test_generate_catalog.py
# @brief 배포 파일 판정 · 차단 목록 · 피드 순위 · 스키마 검증 · README 감지 · 제거 처리 단위 시험

import copy
import json
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import generate_catalog as gc  # noqa: E402

NOW = datetime(2026, 12, 29, 7, 0, 0, tzinfo=timezone.utc)
SCHEMA = gc.read_json(ROOT / "schemas" / "catalog-v1.schema.json")
BLOCKLIST = gc.read_json(ROOT / "config" / "blocklist.json")


def ago(days):
    return gc.format_time(NOW - timedelta(days=days))


def repo(name="owner/app", repo_id=1, assets=("App-x64-setup.exe",), stars=5000, description="A desktop app",
         topics=(), created=800, published=3, **extra):
    return {
        "databaseId": repo_id,
        "nameWithOwner": name,
        "name": name.split("/")[1],
        "description": description,
        "createdAt": ago(created),
        "stargazerCount": stars,
        "homepageUrl": "https://example.com",
        "isArchived": False, "isDisabled": False, "isPrivate": False, "isFork": False,
        "licenseInfo": {"spdxId": "MIT"},
        "repositoryTopics": {"nodes": [{"topic": {"name": t}} for t in topics]},
        "latestRelease": {
            "tagName": "v1.0.0", "publishedAt": ago(published), "isPrerelease": False,
            "releaseAssets": {"totalCount": len(assets), "pageInfo": {"hasNextPage": False, "endCursor": None},
                              "nodes": [{"name": a, "size": 1000, "digest": "sha256:" + "a" * 64} for a in assets]},
        },
        **extra,
    }


def entries(*repos):
    return [gc.build_entry(r, {}) for r in repos]


class AssetTests(unittest.TestCase):
    def check(self, expected, *names):
        for name in names:
            with self.subTest(name=name):
                self.assertEqual(gc.classify_asset(name), expected)

    def test_windows_installers(self):
        self.check(("installer", ["windows-x64"]), "Sample-1.2-setup-x64.exe", "Sample-1.2-x64.msi", "tool.exe",
                   "App-x86-setup.exe", "PowerToysSetup-0.9-x64.exe")
        self.check(("installer", ["windows-arm64"]), "Demo-2.0.0-win-arm64-setup.exe")

    def test_windows_portable_zip_needs_windows_name(self):
        self.check(("portable", ["windows-x64"]), "zizmor-x86_64-pc-windows-msvc.zip", "Sample-1.2-win-x64.zip",
                   "OBS-Studio-31.0-Windows-x64.zip", "tool_win64.zip")
        self.check(("portable", ["windows-arm64"]), "fd-v10-aarch64-pc-windows-msvc.zip")
        self.check(None, "Subtitle.Edit-5.5.0.zip", "source.zip", "app-darwin-x64.zip", "app-linux-x64.zip",
                   "app-macos.zip")

    def test_linux(self):
        self.check(("appimage", ["linux-x64"]), "Sample-1.2-linux.AppImage", "App-x86_64.AppImage")
        self.check(("appimage", ["linux-arm64"]), "App-aarch64.AppImage")
        self.check(("deb", ["linux-x64"]), "bat_0.26.0_amd64.deb")
        self.check(("deb", ["linux-arm64"]), "bat_0.26.0_arm64.deb")
        self.check(("deb", ["linux-x64", "linux-arm64"]), "tool_1.0_all.deb")

    def test_rejects_non_installable(self):
        self.check(None, "app-setup.exe.sig", "app.AppImage.asc", "app-setup.exe.blockmap", "SHA256SUMS.txt",
                   "app-windows-x64-symbols.zip", "app-windows-sdk.zip", "app.pdb", "app_armhf.deb", "app_i386.deb",
                   "libfoo-dev_1.0_amd64.deb", "app-windows-armv7.zip", "app-x86_64-unknown-linux-gnu.tar.gz",
                   "app.dmg", "app.apk", "app.rpm", "obs-thing-plugin-windows-x64.zip", "lib-1.0.jar")

    def test_summary(self):
        summary = gc.summarize_assets([
            {"name": "a-x64-setup.exe", "size": 1, "digest": "sha256:x"},
            {"name": "a-arm64.AppImage", "size": 1, "digest": None},
            {"name": "a.zip", "size": 1, "digest": "sha256:x"},
        ])
        self.assertEqual(summary, {"platforms": ["windows-x64", "linux-arm64"],
                                   "forms": ["installer", "appimage"], "has_digest": False})
        self.assertIsNone(gc.summarize_assets([{"name": "source.tar.gz", "size": 1}]))
        self.assertIsNone(gc.summarize_assets([{"name": "a.exe", "size": 0}]))


class BlocklistTests(unittest.TestCase):
    def reason(self, name="owner/app", description="", topics=()):
        return gc.block_reason(repo(name, description=description, topics=topics), BLOCKLIST)

    def test_listed_repositories(self):
        self.assertEqual(self.reason("tailwindlabs/tailwindcss"), "library_or_framework")
        self.assertEqual(self.reason("Linkerd/Linkerd2"), "server_infrastructure")

    def test_high_risk(self):
        cases = {
            "game_cheat": "Aimbot for some shooter",
            "crack_activator_piracy": "Windows and Office activator",
            "crypto_wallet_or_trading": "Automated trading bot",
            "kernel_driver": "An unsigned kernel driver",
            "windows_debloat": "Script to debloat Windows 11",
            "abuse_tool": "Discord token grabber",
            "library_or_framework": "A library for parsing things",
        }
        for expected, description in cases.items():
            with self.subTest(description=description):
                self.assertEqual(self.reason(description=description), expected)

    def test_normal_apps_pass(self):
        for description in ("A crackling fast file manager", "Terminal emulator with voice activation",
                            "Manage your photo library", "Password manager", "A cross-platform git client",
                            "Ebook library manager for your desktop"):
            with self.subTest(description=description):
                self.assertIsNone(self.reason(description=description))

    def test_library_topic_keeps_declared_apps(self):
        self.assertEqual(self.reason(topics=("library",)), "library_or_framework")
        self.assertIsNone(self.reason(topics=("library", "desktop-app")))


    def test_adult_abuse_and_license(self):
        self.assertEqual(self.reason(description="Hentai gallery client"), "adult_content")
        self.assertEqual(self.reason(description="Decrypt and export passwords from browsers"), "abuse_tool")
        self.assertEqual(self.reason(description=":electron: Build cross-platform desktop apps with JavaScript"),
                         "library_or_framework")
        self.assertEqual(self.reason(description="Rust GUI components for desktop"), "library_or_framework")
        self.assertIsNone(gc.block_reason(repo(licenseInfo=None), BLOCKLIST))
        self.assertIsNone(gc.build_entry(repo(licenseInfo=None), {})["license"])

    def test_adult_terms_follow_komi_as_whole_words(self):
        for description in ("Browse booru images", "A waifu companion", "Sex education game", "Viewer (18+)",
                            "18+ games launcher"):
            with self.subTest(description=description):
                self.assertEqual(self.reason(description=description), "adult_content")
        self.assertEqual(self.reason(topics=("ecchi",)), "adult_content")
        for description in ("Tools for Essex schools", "Sexagesimal calculator", "waifu2x image upscaler",
                            "Requires Java 18+", "Node.js 18+ required", "Uncensored local chat"):
            with self.subTest(description=description):
                self.assertIsNone(self.reason(description=description))


class ReadmeTests(unittest.TestCase):
    def test_root_and_docs(self):
        found = gc.localized_readmes(["README.md", "README_KO.md", "README.ja-JP.md", "README.zh.md"],
                                     ["README.ko.md", "README.en.md", "guide.md"])
        self.assertEqual(found, {"en": "docs/README.en.md", "ja": "README.ja-JP.md", "ko": "README_KO.md"})


class EntryTests(unittest.TestCase):
    def test_build_entry_cleans_upstream_text(self):
        source = repo(description="bad\u202etext\n\x00here " + "x" * 400,
                      homepageUrl="https://github.com/o/a/releases/download/v1/a.exe")
        entry = gc.build_entry(source, {})
        self.assertEqual(entry["description"][:13], "bad text here")
        self.assertLessEqual(len(entry["description"]), 300)
        self.assertIsNone(entry["homepage"])

    def test_homepage(self):
        self.assertEqual(gc.clean_homepage("https://example.com/a"), "https://example.com/a")
        for bad in ("javascript:alert(1)", "https://user@evil.example", "https://example.com/app.msi", ""):
            self.assertIsNone(gc.clean_homepage(bad))

    def test_no_entry_without_installable_stable_release(self):
        self.assertIsNone(gc.build_entry(repo(assets=("source.tar.gz",)), {}))
        self.assertIsNone(gc.build_entry(repo(latestRelease=None), {}))

    def test_overrides_and_kind(self):
        entry = gc.build_entry(repo(), {"owner/app": {"category": "media", "kind": "cli", "blurbs": {"ko": "설명"}}})
        self.assertEqual((entry["category"], entry["kind"], entry["blurbs"]), ("media", "cli", {"ko": "설명"}))
        self.assertEqual(gc.kind_of(repo(topics=("cli",)), ["portable"]), "cli")
        self.assertEqual(gc.kind_of(repo(topics=("cli", "gui")), ["portable"]), "app")
        self.assertEqual(gc.kind_of(repo(), ["portable"], ["rg-15-x86_64-pc-windows-msvc.zip"]), "cli")
        self.assertEqual(gc.kind_of(repo(), ["installer"], ["App_1.0_windows_amd64-setup.exe"]), "app")


class FeedTests(unittest.TestCase):
    def test_ranking(self):
        items = entries(
            repo("o/old-big", 1, stars=90000, created=3000, published=40),
            repo("o/fresh-viral", 2, stars=3000, created=10, published=1),
            repo("o/fresh-slow", 3, stars=600, created=100, published=20),
            repo("o/tiny", 4, stars=50, created=5, published=1),
            repo("o/stale", 5, stars=20000, created=3000, published=900),
        )
        feeds = gc.rank_feeds(items, [], NOW)
        self.assertEqual(feeds["trending"], [2, 3])
        self.assertEqual(feeds["new_releases"], [2])
        self.assertEqual(feeds["popular"], [1, 2])

    def test_history_lets_old_repo_trend_and_delta_needs_week(self):
        items = entries(repo("o/old", 1, stars=90000, created=3000, published=5))
        day = lambda n: (NOW - timedelta(days=n)).date().isoformat()
        short = [{"date": day(1), "stars": {"1": 89000}}]
        self.assertEqual(gc.rank_feeds(items, short, NOW)["trending"], [1])
        self.assertIsNone(gc.build_catalog(copy.deepcopy(items), None, {}, short, NOW)["entries"][0]["stars_delta_7d"])
        week = [{"date": day(8), "stars": {"1": 89000}}, {"date": day(7), "stars": {"1": 89580}}] + short
        self.assertEqual(gc.build_catalog(items, None, {}, week, NOW)["entries"][0]["stars_delta_7d"], 420)

    def test_history_is_pruned(self):
        old = [{"date": (NOW - timedelta(days=n)).date().isoformat(), "stars": {}} for n in (30, 8, 1, 0)]
        kept = gc.update_history(old, entries(repo()), NOW.date())
        self.assertEqual([s["date"] for s in kept], ["2026-12-21", "2026-12-28", "2026-12-29"])


class UpstreamTextTests(unittest.TestCase):
    def test_one_bad_value_does_not_reach_the_catalog(self):
        source = repo(description="get https://github.com/o/a/releases/download/v1/a.exe sha256:" + "b" * 64 + " now",
                      homepageUrl="Https://example.com")
        entry = gc.build_entry(source, {})
        self.assertEqual(entry["description"], "get now")
        self.assertIsNone(entry["homepage"])
        self.assertEqual(gc.entry_errors(entry, SCHEMA), [])
        entry["latest_tag"] = "sha256:" + "c" * 64
        self.assertTrue(gc.entry_errors(entry, SCHEMA))

    def test_generic_and_duplicate_names(self):
        items = entries(repo("zen/desktop", 1), repo("a/tool", 2), repo("b/tool", 3), repo("c/other", 4))
        gc.distinguish_names(items)
        self.assertEqual([e["name"] for e in items], ["zen desktop", "tool (a)", "tool (b)", "other"])


class RemovedTests(unittest.TestCase):
    def test_merge(self):
        previous = {"removed": [
            {"repo_id": 7, "repo": "o/expired", "reason": "blocked", "removed_at": ago(31)},
            {"repo_id": 8, "repo": "o/kept", "reason": "blocked", "removed_at": ago(2)},
            {"repo_id": 9, "repo": "o/back", "reason": "blocked", "removed_at": ago(2)},
        ]}
        merged = gc.merge_removed(previous, {10: ("o/gone", "archived_or_removed")}, {9}, NOW)
        self.assertEqual([r["repo_id"] for r in merged], [8, 10])
        self.assertEqual(merged[1]["removed_at"], gc.format_time(NOW))

    def test_collect_marks_only_confirmed_removals(self):
        previous = {"entries": [{"repo": f"o/{n}", "repo_id": i} for i, n in
                                enumerate(("missing", "archived", "noasset", "blocked", "unranked"), 1)]}
        answers = {
            "o/missing": None,
            "o/archived": repo("o/archived", 2, isArchived=True),
            "o/noasset": repo("o/noasset", 3, assets=("notes.txt",)),
            "o/blocked": repo("o/blocked", 4, description="Windows activator"),
            "o/unranked": repo("o/unranked", 5, stars=10),
        }

        class Api:
            search_calls = 0

            def search(self, query, page):
                return {"total": 0, "items": []}

            def repositories(self, names, selection, size):
                return {n: answers[n] for n in names}

        found, gone = gc.collect(Api(), previous, BLOCKLIST, {}, NOW)
        self.assertEqual([e["repo_id"] for e in found], [5])
        self.assertEqual({k: v[1] for k, v in gone.items()}, {
            1: "archived_or_removed", 2: "archived_or_removed", 3: "no_installable_asset", 4: "blocked"})


class CandidateTests(unittest.TestCase):
    def item(self, name, stars, created=800, pushed=1, **extra):
        return {"full_name": name, "stars": stars, "topics": [],
                "description": "A desktop app", "created_at": ago(created), "pushed_at": ago(pushed), **extra}

    def test_cap_keeps_previous_and_fresh_repositories(self):
        found = {i["full_name"]: i for i in (
            self.item("o/big", 90000), self.item("o/mid", 9000), self.item("o/fresh", 150, created=30),
            self.item("o/dead", 99999, pushed=900), self.item("o/cheat", 99999, description="Aimbot"))}
        limit, gc.MAX_CANDIDATES = gc.MAX_CANDIDATES, 3
        try:
            ordered = gc.order_candidates(found, {"o/previous": 1}, BLOCKLIST, NOW)
        finally:
            gc.MAX_CANDIDATES = limit
        self.assertEqual(ordered, ["o/previous", "o/fresh", "o/big"])


class SchemaTests(unittest.TestCase):
    def catalog(self):
        items = entries(*(repo(f"o/app{i}", i, stars=2000 + i, created=100) for i in range(1, 4)))
        return gc.build_catalog(items, None, {}, [], NOW)

    def errors(self, mutate, **kwargs):
        catalog = self.catalog()
        mutate(catalog)
        return gc.validate_catalog(catalog, SCHEMA, **{"min_entries": 1, **kwargs})

    def test_valid(self):
        self.assertEqual(self.errors(lambda c: None), [])
        self.assertEqual(self.catalog()["expires_at"], "2027-01-05T07:00:00Z")

    def test_invalid(self):
        mutations = {
            "download url field": lambda c: c["entries"][0].update(download_url="https://x"),
            "bad category": lambda c: c["entries"][0].update(category="games"),
            "bad platform": lambda c: c["entries"][0].update(platforms=["macos-x64"]),
            "bool as integer": lambda c: c["entries"][0].update(stars=True),
            "duplicate entry": lambda c: c["entries"].append(c["entries"][0]),
            "unknown feed id": lambda c: c["feeds"]["popular"].append(999),
            "digest in text": lambda c: c["entries"][0].update(description="sha256:" + "a" * 64),
            "readme traversal": lambda c: c["entries"][0].update(localized_readmes={"ko": "../README.ko.md"}),
        }
        for label, mutate in mutations.items():
            with self.subTest(label):
                self.assertTrue(self.errors(mutate))

    def test_sanity_thresholds(self):
        self.assertTrue(self.errors(lambda c: None, min_entries=50))
        self.assertTrue(self.errors(lambda c: None, previous_count=10))

    def test_unknown_keyword_fails(self):
        with self.assertRaises(ValueError):
            gc.schema_errors("a", {"type": "string", "format": "uri"})

    def test_published_catalog_is_valid(self):
        path = ROOT / "catalog" / "v1" / "catalog.json"
        if not path.exists():
            self.skipTest("catalog not generated yet")
        self.assertEqual(gc.validate_catalog(json.loads(path.read_text(encoding="utf-8")), SCHEMA), [])

    def test_atomic_write(self):
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / "v1" / "catalog.json"
            gc.write_atomic(target, b"{}\n")
            self.assertEqual(target.read_bytes(), b"{}\n")
            self.assertEqual(list(target.parent.iterdir()), [target])


if __name__ == "__main__":
    unittest.main()
