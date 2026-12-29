#!/usr/bin/env python3
# @file generate_catalog.py
# @brief GitHub에서 Windows · Linux용 오픈소스 앱을 모아 catalog/v1/catalog.json을 만듦

"""PatchCrab Discover 탭의 카탈로그 생성기 (Python 3.12 이상, 표준 라이브러리만 사용).

저장소 설명 · 토픽 · 배포 파일 이름은 외부에서 정한 값이므로 데이터로만 다룬다.
"""

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

FEED_LIMITS = {"trending": 100, "new_releases": 150, "popular": 250}
FEED_MIN_STARS = {"trending": 100, "new_releases": 500, "popular": 1000}
NEW_RELEASE_DAYS = 14
TRENDING_MAX_AGE_DAYS = 365  # 별 증가 이력이 없는 저장소는 이 기간 안에 만든 것만 trending 대상
TRENDING_MAX_RELEASE_DAYS = 90
POPULAR_MAX_RELEASE_DAYS = 730
EXPIRES_DAYS = 7
REMOVED_KEEP_DAYS = 30
HISTORY_KEEP_DAYS = 8
MIN_ENTRIES = 50
MAX_CATALOG_BYTES = 1_500_000
MAX_CANDIDATES = 9000
# GraphQL 비용은 질의 하나에 1점이므로 한 번에 묶는 수가 곧 조회 가능한 후보 수다. 질의가 너무 크면 반으로 나눠 다시 보낸다.
REPO_BATCH = 25

# 저장소 이름만으로는 어떤 프로그램인지 알 수 없는 이름
GENERIC_NAMES = {"app", "browser", "cli", "client", "core", "desktop", "server"}
# 카탈로그에 실으면 안 되는 내려받기 주소와 해시
FORBIDDEN_TEXT = r"/releases/download/|sha256:[0-9a-fA-F]{16}"

PLATFORMS = ["windows-x64", "windows-arm64", "linux-x64", "linux-arm64"]
FORMS = ["installer", "portable", "appimage", "deb"]

# ---------------------------------------------------------------------------
# 배포 파일 판정 (PatchCrab의 update/asset.rs, update/asset/linux.rs 규칙에 맞춤)
# ---------------------------------------------------------------------------

_WORDS = re.compile(r"x86[_-]64|linux(?:32|64)?|darwin|macos|musl|[a-z]+\d*[a-z]*\d*[a-z]*|\d+[a-z]*")
_NOT_APP_WORDS = {
    "sdk", "src", "source", "sources", "symbols", "debug", "dbg", "dbgsym", "pdb", "headers",
    "docs", "plugin", "plugins", "extension", "theme", "themes", "font", "fonts", "firmware",
    "chrome", "firefox", "vsix", "sbom", "completions", "manpages", "uninstall", "uninstaller",
}
_OTHER_OS_WORDS = {
    "darwin", "macos", "osx", "mac", "mac64", "macarm64", "macx64", "apple", "android", "ios",
    "freebsd", "openbsd", "netbsd", "solaris", "wasm", "wasm32",
}
_ARM64_WORDS = {"arm64", "aarch64", "armv8"}
_ARM32_WORDS = {"arm", "arm32", "armv6", "armv6l", "armv7", "armv7l", "armv7hf", "armhf", "armel"}
_X86_WORDS = {"i386", "i486", "i586", "i686", "x86", "386", "ia32", "linux32"}
_OTHER_CPU_WORDS = {"riscv", "riscv64", "ppc64", "ppc64le", "ppc64el", "powerpc64le", "s390x", "loong64",
                    "loongarch64", "mips", "mipsel", "mips64", "mips64el"}
_WINDOWS_WORD = re.compile(r"^(?:windows\w*|win(?:32|64|x64|x86|arm64|7|10|11)?|msvc|mingw(?:32|64)?)$")


def classify_asset(name: str):
    """배포 파일 이름을 (형태, 플랫폼 목록)으로 판정하고, 설치할 수 있는 파일이 아니면 None."""
    lower = name.lower()
    words = _WORDS.findall(lower)
    found = set(words)
    if found & _NOT_APP_WORDS:
        return None
    has_arm64 = bool(found & _ARM64_WORDS) or "arm64" in lower or "aarch64" in lower
    x86_64 = bool(found & {"x86_64", "x86-64", "x64", "amd64", "win64", "linux64"}) or "x86_64" in lower

    if lower.endswith((".exe", ".msi", ".zip")):
        is_zip = lower.endswith(".zip")
        # ZIP은 이름에 Windows라고 적힌 것만 받는다. 표시가 없으면 소스 · 자료 묶음일 수 있다.
        if is_zip and not any(_WINDOWS_WORD.match(w) for w in words):
            return None
        if found & (_OTHER_OS_WORDS | {"linux", "linux32", "linux64", "appimage"}):
            return None
        if has_arm64:
            arch = "arm64"
        elif x86_64:
            arch = "x64"
        elif found & (_ARM32_WORDS | _OTHER_CPU_WORDS):
            return None
        else:
            arch = "x64"  # 표시가 없거나 x86이면 x64 Windows에서 실행됨
        return ("portable" if is_zip else "installer", [f"windows-{arch}"])

    if lower.endswith((".appimage", ".deb")):
        is_deb = lower.endswith(".deb")
        if found & (_OTHER_OS_WORDS | {"windows", "win32", "win64"}):
            return None
        if is_deb and (re.search(r"-dev[_.-]", lower) or re.search(r"[-_]doc[_.]", lower)):
            return None
        form = "deb" if is_deb else "appimage"
        if has_arm64:
            return (form, ["linux-arm64"])
        if x86_64:
            return (form, ["linux-x64"])
        if found & (_ARM32_WORDS | _X86_WORDS | _OTHER_CPU_WORDS):
            return None
        if is_deb and "all" in found:
            return (form, ["linux-x64", "linux-arm64"])
        return (form, ["linux-x64"])

    return None


def summarize_assets(assets):
    """릴리스의 배포 파일에서 플랫폼 · 설치 형태 · 해시 유무를 뽑는다. 설치할 파일이 없으면 None."""
    platforms, forms, digests = set(), set(), []
    for asset in assets:
        if (asset.get("size") or 0) <= 0:
            continue
        result = classify_asset(asset["name"])
        if not result:
            continue
        forms.add(result[0])
        platforms.update(result[1])
        digests.append(bool(asset.get("digest")))
    if not forms:
        return None
    return {
        "platforms": [p for p in PLATFORMS if p in platforms],
        "forms": [f for f in FORMS if f in forms],
        "has_digest": all(digests),
    }


# ---------------------------------------------------------------------------
# 저장소 정보 정리: 차단 · 분류 · README
# ---------------------------------------------------------------------------

_CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f\u200b-\u200f\u2028-\u202e\u2066-\u2069\ufeff\ud800-\udfff]+")


def clean_text(value, limit):
    text = " ".join(_CONTROL.sub(" ", value or "").split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def clean_homepage(value):
    url = (value or "").strip()
    if not url or len(url) > 200 or _CONTROL.search(url) or any(c.isspace() for c in url):
        return None
    parsed = urllib.parse.urlsplit(url)
    if not url.startswith(("http://", "https://")) or not parsed.netloc or "@" in parsed.netloc:
        return None
    # 카탈로그에는 설치 파일 주소를 싣지 않는다.
    if "/releases/download/" in parsed.path or classify_asset(parsed.path.rsplit("/", 1)[-1]):
        return None
    return url


def topics_of(repo):
    return [n["topic"]["name"].lower() for n in (repo.get("repositoryTopics") or {}).get("nodes", [])]


def block_reason(repo, blocklist):
    """차단 사유를 돌려주고, 차단 대상이 아니면 None."""
    full = repo["nameWithOwner"].lower()
    listed = {k.lower(): v for k, v in blocklist.get("repos", {}).items()}
    if full in listed:
        return listed[full]
    if full in {r.lower() for r in blocklist.get("allow", [])}:
        return None
    owner = full.split("/")[0]
    if owner in {o.lower() for o in blocklist.get("owners", [])}:
        return "blocked_owner"
    # 라이선스 파일이 없는 저장소는 오픈소스로 볼 수 없다.
    if not repo.get("licenseInfo"):
        return "no_license"
    topics = set(topics_of(repo))
    name = full.split("/", 1)[1]
    text = f"{name} {repo.get('description') or ''} {' '.join(sorted(topics))}"
    for rule in blocklist.get("rules", []):
        if topics & {t.lower() for t in rule.get("topics", [])}:
            # 라이브러리 토픽이 있어도 앱이라고 밝힌 저장소는 남긴다.
            if not topics & {t.lower() for t in rule.get("unless_topics", [])}:
                return rule["reason"]
        for pattern in rule.get("patterns", []):
            if re.search(pattern, text, re.IGNORECASE):
                return rule["reason"]
        for pattern in rule.get("description_patterns", []):
            if re.search(pattern, repo.get("description") or "", re.IGNORECASE):
                return rule["reason"]
    return None


# 순서가 동점일 때의 우선순위
_CATEGORY_WORDS = {
    "security": "security privacy password password-manager encryption antivirus firewall authentication 2fa totp otp "
                "cybersecurity pentest reverse-engineering vulnerability secrets malware",
    "media": "media video audio music player media-player image photo ffmpeg streaming subtitle subtitles recorder "
             "screen-recorder youtube youtube-downloader video-editor image-viewer podcast anime manga comic ebook "
             "graphics design drawing painting 3d",
    "network": "network networking proxy vpn dns download-manager downloader torrent bittorrent ssh sftp ftp http "
               "wireguard tunnel file-sharing file-transfer remote-desktop remote-control browser chat messaging email",
    "developer": "developer developer-tools devtools programming ide code-editor git database sql api api-client "
                 "docker kubernetes compiler debugger terminal terminal-emulator shell devops json rest-client llm "
                 "ai-agent coding-agent agent agents ai-agents llm codex claude-code mcp runtime linter formatter "
               "package-manager self-hosted-git",
    "system": "system monitor monitoring hardware driver drivers disk partition backup windows-tweaks system-tool "
              "sysadmin process cleaner virtualization virtual-machine emulator gpu cpu fan-control battery boot usb",
    "productivity": "productivity notes note-taking markdown editor office todo task calendar pdf knowledge-base "
                    "time-tracking writing mind-map whiteboard clipboard flashcards finance",
    "utilities": "utility utilities tool tools launcher file-manager screenshot window-manager tray hotkey keyboard "
                 "mouse wallpaper customization search archive converter ocr translator",
}
_CATEGORY_SETS = {code: set(words.split()) for code, words in _CATEGORY_WORDS.items()}


def categorize(repo):
    topics = set(topics_of(repo))
    text = set(re.findall(r"[a-z0-9]+(?:-[a-z0-9]+)*", (repo.get("description") or "").lower()))
    scores = {code: 3 * len(words & topics) + len(words & text) for code, words in _CATEGORY_SETS.items()}
    best = max(scores, key=scores.get)  # 동점이면 먼저 적은 분류
    return best if scores[best] else "other"


# Rust · Go 도구가 쓰는 배포 파일 이름. 설치 파일 없이 이런 압축만 올리면 명령줄 도구로 본다.
_TOOL_BUILD = re.compile(r"pc-windows-|windows[_-](?:amd64|x86_64|arm64|aarch64)", re.IGNORECASE)


def kind_of(repo, forms, names=()):
    topics = set(topics_of(repo))
    if topics & {"gui", "desktop", "desktop-app", "desktop-application", "electron", "tauri", "qt", "gtk", "wpf", "winui"}:
        return "app"
    if "appimage" in forms:
        return "app"
    description = repo.get("description") or ""
    if topics & {"cli", "command-line", "command-line-tool", "tui", "cli-app"} or re.search(
        r"\b(command[- ]line|CLI|TUI|in (?:your|the) terminal|terminal (?:UI|user interface))\b", description, re.IGNORECASE
    ):
        return "cli"
    windows = [n for n in names if (classify_asset(n) or ("", [""]))[1][0].startswith("windows")]
    if windows and all(_TOOL_BUILD.search(n) and not re.search(r"setup|installer|\.msi$", n, re.IGNORECASE)
                       for n in windows):
        return "cli"
    return "app"


_README = re.compile(r"^readme[._-](ko|kr|ko[-_]kr|ja|jp|ja[-_]jp|en|en[-_]us)\.(?:md|markdown|rst)$", re.IGNORECASE)


def localized_readmes(root_names, docs_names):
    """저장소 루트와 docs/의 파일 이름에서 언어별 README 경로를 찾는다. 루트가 우선."""
    found = {}
    for prefix, names in (("", root_names), ("docs/", docs_names)):
        for name in sorted(names):
            match = _README.match(name)
            if match:
                locale = {"kr": "ko", "jp": "ja"}.get(match[1].lower()[:2], match[1].lower()[:2])
                found.setdefault(locale, prefix + name)
    return dict(sorted(found.items()))


# ---------------------------------------------------------------------------
# 항목 · 순위 · 제거 목록
# ---------------------------------------------------------------------------


def parse_time(value):
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def format_time(value):
    return value.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def build_entry(repo, overrides):
    """GraphQL 저장소 정보를 카탈로그 항목으로 바꾼다. 실을 수 없으면 None."""
    release = repo.get("latestRelease")
    if not release or release.get("isPrerelease") or not release.get("publishedAt"):
        return None
    summary = summarize_assets(release["releaseAssets"]["nodes"])
    if not summary:
        return None
    full = repo["nameWithOwner"]
    over = overrides.get(full.lower(), {})
    license_id = (repo.get("licenseInfo") or {}).get("spdxId")
    return {
        "repo_id": repo["databaseId"],
        "repo": full,
        "name": clean_text(over.get("name") or repo["name"], 80),
        "description": clean_text(re.sub(r"\S*(?:%s)\S*" % FORBIDDEN_TEXT, " ", repo.get("description") or ""), 300),
        "blurbs": over.get("blurbs", {}),
        "category": over.get("category") or categorize(repo),
        "kind": over.get("kind") or kind_of(repo, summary["forms"], [a["name"] for a in release["releaseAssets"]["nodes"]]),
        "stars": repo["stargazerCount"],
        "stars_delta_7d": None,
        "created_at": format_time(parse_time(repo["createdAt"])),
        "latest_tag": clean_text(release["tagName"], 100),
        "latest_published_at": format_time(parse_time(release["publishedAt"])),
        "license": None if license_id in (None, "NOASSERTION") else license_id,
        **summary,
        "localized_readmes": {},
        "homepage": clean_homepage(repo.get("homepageUrl")),
    }


def history_baseline(history, repo_id, today, minimum, maximum, target):
    """minimum~maximum일 전 기록 중 target일에 가장 가까운 (경과일, 별 수)."""
    best = None
    for snapshot in history:
        age = (today - datetime.fromisoformat(snapshot["date"]).date()).days
        if minimum <= age <= maximum and str(repo_id) in snapshot["stars"] and (best is None or abs(age - target) < abs(best[0] - target)):
            best = (age, snapshot["stars"][str(repo_id)])
    return best


def update_history(history, entries, today):
    kept = [s for s in history
            if 0 < (today - datetime.fromisoformat(s["date"]).date()).days <= HISTORY_KEEP_DAYS]
    kept.append({"date": today.isoformat(), "stars": {str(e["repo_id"]): e["stars"] for e in entries}})
    return sorted(kept, key=lambda s: s["date"])


def rank_feeds(entries, history, now):
    """세 피드의 repo_id 순서를 정한다. 같은 점수는 repo_id 순."""
    today = now.date()

    def days_since(value):
        return (now - parse_time(value)).total_seconds() / 86400

    trending = []
    for entry in entries:
        if entry["stars"] < FEED_MIN_STARS["trending"] or days_since(entry["latest_published_at"]) > TRENDING_MAX_RELEASE_DAYS:
            continue
        baseline = history_baseline(history, entry["repo_id"], today, 1, HISTORY_KEEP_DAYS, HISTORY_KEEP_DAYS)
        if baseline:
            rate = (entry["stars"] - baseline[1]) / baseline[0]
        elif days_since(entry["created_at"]) <= TRENDING_MAX_AGE_DAYS:
            rate = entry["stars"] / max(days_since(entry["created_at"]), 14)
        else:
            continue
        if rate > 0:
            trending.append((-rate, entry["repo_id"]))

    new_releases = [
        (-parse_time(e["latest_published_at"]).timestamp(), e["repo_id"]) for e in entries
        if e["stars"] >= FEED_MIN_STARS["new_releases"] and days_since(e["latest_published_at"]) <= NEW_RELEASE_DAYS
    ]
    popular = [
        (-e["stars"], e["repo_id"]) for e in entries
        if e["stars"] >= FEED_MIN_STARS["popular"] and days_since(e["latest_published_at"]) <= POPULAR_MAX_RELEASE_DAYS
    ]
    scored = {"trending": trending, "new_releases": new_releases, "popular": popular}
    return {name: [repo_id for _, repo_id in sorted(items)[: FEED_LIMITS[name]]] for name, items in scored.items()}


def merge_removed(previous, gone, present_ids, now):
    """이전 removed에 이번에 확인한 제거 항목을 합친다. 다시 실린 저장소와 오래된 기록은 뺀다."""
    records = {r["repo_id"]: r for r in (previous or {}).get("removed", [])
               if (now - parse_time(r["removed_at"])).days < REMOVED_KEEP_DAYS}
    for repo_id, (repo, reason) in gone.items():
        records.setdefault(repo_id, {"repo_id": repo_id, "repo": repo, "reason": reason, "removed_at": format_time(now)})
    return [records[k] for k in sorted(records) if k not in present_ids]


def distinguish_names(entries):
    """흔한 이름이나 겹치는 이름에는 소유자를 붙인다. overrides로 정한 이름은 건드리지 않는다."""
    counts = Counter(e["name"].lower() for e in entries)
    for entry in entries:
        owner, repo = entry["repo"].split("/", 1)
        if entry["name"] != repo:
            continue
        if repo.lower() in GENERIC_NAMES:
            entry["name"] = clean_text(f"{owner} {repo}", 80)
        elif counts[repo.lower()] > 1:
            entry["name"] = clean_text(f"{repo} ({owner})", 80)


def build_catalog(entries, previous, gone, history, now):
    """항목 · 피드 · 제거 목록을 합쳐 카탈로그를 만든다."""
    feeds = rank_feeds(entries, history, now)
    used = {repo_id for ids in feeds.values() for repo_id in ids}
    selected = sorted((e for e in entries if e["repo_id"] in used), key=lambda e: e["repo_id"])
    distinguish_names(selected)
    for entry in selected:
        # 7일 증가량은 6~8일 전 기록이 있을 때만 낸다. 더 짧은 기간의 차이를 7일 값으로 내지 않는다.
        baseline = history_baseline(history, entry["repo_id"], now.date(), 6, HISTORY_KEEP_DAYS, 7)
        entry["stars_delta_7d"] = entry["stars"] - baseline[1] if baseline else None
    return {
        "schema_version": "1",
        "generated_at": format_time(now),
        "expires_at": format_time(now + timedelta(days=EXPIRES_DAYS)),
        "feeds": feeds,
        "removed": merge_removed(previous, gone, {e["repo_id"] for e in selected}, now),
        "entries": selected,
    }


# ---------------------------------------------------------------------------
# 검증
# ---------------------------------------------------------------------------

_SCHEMA_KEYWORDS = {
    "$schema", "$id", "$defs", "$ref", "title", "description", "type", "required", "properties",
    "additionalProperties", "items", "enum", "const", "pattern", "minimum", "maxLength", "minItems",
    "maxItems", "uniqueItems", "anyOf",
}
_JSON_TYPES = {"object": dict, "array": list, "string": str, "integer": int, "boolean": bool, "null": type(None)}


def schema_errors(value, schema, root=None, path="$"):
    """이 저장소의 스키마가 쓰는 JSON Schema 키워드만 해석한다. 모르는 키워드는 조용히 넘기지 않고 실패."""
    root = root or schema
    unknown = set(schema) - _SCHEMA_KEYWORDS
    if unknown:
        raise ValueError(f"unsupported schema keywords at {path}: {sorted(unknown)}")
    if "$ref" in schema:
        return schema_errors(value, root["$defs"][schema["$ref"].rsplit("/", 1)[-1]], root, path)
    if "anyOf" in schema:
        if any(not schema_errors(value, option, root, path) for option in schema["anyOf"]):
            return []
        return [f"{path}: no anyOf option matches"]
    errors = []
    if "type" in schema:
        expected = _JSON_TYPES[schema["type"]]
        if not isinstance(value, expected) or (expected is int and isinstance(value, bool)):
            return [f"{path}: expected {schema['type']}"]
    if "const" in schema and value != schema["const"]:
        errors.append(f"{path}: expected {schema['const']!r}")
    if "enum" in schema and value not in schema["enum"]:
        errors.append(f"{path}: {value!r} not in enum")
    if isinstance(value, str):
        if "pattern" in schema and not re.search(schema["pattern"], value):
            errors.append(f"{path}: pattern mismatch")
        if "maxLength" in schema and len(value) > schema["maxLength"]:
            errors.append(f"{path}: too long")
    if isinstance(value, int) and "minimum" in schema and value < schema["minimum"]:
        errors.append(f"{path}: below minimum")
    if isinstance(value, list):
        if len(value) < schema.get("minItems", 0) or len(value) > schema.get("maxItems", len(value)):
            errors.append(f"{path}: item count {len(value)}")
        if schema.get("uniqueItems") and len({json.dumps(v, sort_keys=True) for v in value}) != len(value):
            errors.append(f"{path}: duplicate items")
        for index, item in enumerate(value):
            errors += schema_errors(item, schema.get("items", {}), root, f"{path}[{index}]")
    if isinstance(value, dict):
        errors += [f"{path}: missing {key}" for key in schema.get("required", []) if key not in value]
        properties = schema.get("properties", {})
        extra = schema.get("additionalProperties", True)
        for key, item in value.items():
            if key in properties:
                errors += schema_errors(item, properties[key], root, f"{path}.{key}")
            elif extra is False:
                errors.append(f"{path}: unexpected key {key}")
            elif isinstance(extra, dict):
                errors += schema_errors(item, extra, root, f"{path}.{key}")
    return errors


def encode(data):
    return (json.dumps(data, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")


def entry_errors(entry, schema):
    """항목 하나의 문제. 외부에서 정한 값 하나 때문에 그날 갱신 전체가 멈추지 않도록 만들 때 확인한다."""
    errors = schema_errors(entry, schema["$defs"]["entry"], schema)
    if re.search(FORBIDDEN_TEXT, json.dumps(entry, ensure_ascii=False)):
        errors.append("$: download URL or digest")
    return errors


def validate_catalog(catalog, schema, min_entries=MIN_ENTRIES, previous_count=0):
    """문제 목록을 돌려준다. 비어 있어야 게시할 수 있다."""
    errors = schema_errors(catalog, schema)
    if errors:
        return errors[:20]
    ids = [e["repo_id"] for e in catalog["entries"]]
    if len(ids) != len(set(ids)):
        errors.append("duplicate repo_id in entries")
    for name, feed in catalog["feeds"].items():
        if not feed:
            errors.append(f"feed {name} is empty")
        if set(feed) - set(ids):
            errors.append(f"feed {name} references unknown repo_id")
    if set(ids) & {r["repo_id"] for r in catalog["removed"]}:
        errors.append("removed overlaps entries")
    if len(ids) < min_entries:
        errors.append(f"only {len(ids)} entries (minimum {min_entries})")
    if len(ids) < previous_count // 2:
        errors.append(f"entries dropped from {previous_count} to {len(ids)}")
    raw = encode(catalog)
    if len(raw) > MAX_CATALOG_BYTES:
        errors.append(f"catalog is {len(raw)} bytes (limit {MAX_CATALOG_BYTES})")
    if re.search(FORBIDDEN_TEXT.encode(), raw):
        errors.append("catalog contains a download URL or digest")
    return errors


def write_atomic(path: Path, data: bytes):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + ".tmp")
    temp.write_bytes(data)
    os.replace(temp, path)


def read_json(path: Path, default=None):
    if not path.exists():
        return default
    return json.loads(path.read_text(encoding="utf-8"))


# ---------------------------------------------------------------------------
# GitHub API
# ---------------------------------------------------------------------------


class ResourceLimit(Exception):
    """GraphQL 질의가 너무 커서 나눠야 함."""


def github_token():
    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    if token:
        return token
    result = subprocess.run(["gh", "auth", "token"], capture_output=True, text=True, check=True)
    return result.stdout.strip()


class GitHub:
    """REST 검색과 GraphQL 호출. cache_dir은 로컬에서 규칙을 고치며 다시 실행할 때만 쓴다."""

    def __init__(self, token, cache_dir=None):
        self._token = token
        self.cache_dir = cache_dir
        self.search_calls = 0
        self.graphql_calls = 0
        self.graphql_cost = 0
        self.remaining = None
        self._last_search = 0.0

    def _cached(self, key, fetch):
        if not self.cache_dir:
            return fetch()
        path = self.cache_dir / (hashlib.sha256(key.encode()).hexdigest() + ".json")
        if path.exists():
            return json.loads(path.read_text(encoding="utf-8"))
        value = fetch()
        write_atomic(path, encode(value))
        return value

    def _request(self, url, body=None):
        headers = {
            "Authorization": f"Bearer {self._token}",
            "Accept": "application/vnd.github+json",
            "User-Agent": "patchcrab-catalog",
            "X-GitHub-Api-Version": "2022-11-28",
        }
        for attempt in range(5):
            try:
                with urllib.request.urlopen(urllib.request.Request(url, body, headers), timeout=60) as response:
                    return json.load(response)
            except urllib.error.HTTPError as error:
                limited = error.code == 429 or (error.code == 403 and (
                    error.headers.get("Retry-After") or error.headers.get("X-RateLimit-Remaining") == "0"))
                if limited:
                    reset = float(error.headers.get("X-RateLimit-Reset") or 0) - time.time()
                    wait = float(error.headers.get("Retry-After") or max(reset, 60))
                    if wait > 900:
                        raise RuntimeError(f"rate limit resets in {int(wait)}s") from error
                elif error.code in (500, 502, 503, 504):
                    if body and error.code in (502, 504) and attempt >= 1:
                        raise ResourceLimit() from error
                    wait = 5 * (attempt + 1)
                else:
                    raise
            except (urllib.error.URLError, TimeoutError, ConnectionError):
                wait = 5 * (attempt + 1)
            print(f"retrying in {int(wait)}s", file=sys.stderr)
            time.sleep(wait)
        raise RuntimeError("GitHub request failed after retries")

    def search(self, query, page):
        url = "https://api.github.com/search/repositories?" + urllib.parse.urlencode(
            {"q": query, "sort": "stars", "order": "desc", "per_page": 100, "page": page})

        def fetch():
            # 검색 API는 분당 30회
            time.sleep(max(0.0, self._last_search + 2.1 - time.time()))
            self._last_search = time.time()
            self.search_calls += 1
            data = self._request(url)
            return {"total": data["total_count"],
                    "items": [{"full_name": i["full_name"], "stars": i["stargazers_count"],
                               "archived": i["archived"], "fork": i["fork"], "licensed": bool(i["license"]),
                               "language": i["language"], "topics": i.get("topics", []),
                               "description": i["description"], "created_at": i["created_at"],
                               "pushed_at": i["pushed_at"]} for i in data["items"]]}

        return self._cached(url, fetch)

    def graphql(self, query, variables):
        def fetch():
            self.graphql_calls += 1
            payload = self._request("https://api.github.com/graphql",
                                    json.dumps({"query": query, "variables": variables}).encode())
            errors = payload.get("errors", [])
            fatal = [e for e in errors if e.get("type") != "NOT_FOUND"]
            if fatal:
                text = json.dumps(fatal)[:500]
                if re.search(r"RESOURCE_LIMITS|MAX_NODE_LIMIT|timeout|Something went wrong", text, re.IGNORECASE):
                    raise ResourceLimit(text)
                raise RuntimeError(f"GraphQL error: {text}")
            data = payload["data"]
            rate = data.pop("rateLimit", None)
            if rate:
                self.graphql_cost += rate["cost"]
                self.remaining = rate["remaining"]
            return data

        return self._cached(json.dumps([query, variables], sort_keys=True), fetch)

    def repositories(self, names, selection, size):
        """저장소를 size개씩 묶어 조회한다. 없는 저장소는 None. 질의가 너무 크면 반으로 나눈다."""
        result = {}

        def run(batch):
            declared = ",".join(f"$o{i}:String!,$n{i}:String!" for i in range(len(batch)))
            body = " ".join(f"r{i}:repository(owner:$o{i},name:$n{i}){{{selection}}}" for i in range(len(batch)))
            variables = {}
            for i, full in enumerate(batch):
                variables[f"o{i}"], variables[f"n{i}"] = full.split("/", 1)
            try:
                data = self.graphql(f"query({declared}){{ {body} rateLimit{{cost remaining}} }}", variables)
            except ResourceLimit:
                if len(batch) == 1:
                    raise
                run(batch[: len(batch) // 2])
                run(batch[len(batch) // 2:])
                return
            result.update({full: data.get(f"r{i}") for i, full in enumerate(batch)})

        for start in range(0, len(names), size):
            run(names[start: start + size])
        return result


_ASSETS = "releaseAssets(first:%d%s){totalCount pageInfo{hasNextPage endCursor} nodes{name size digest}}"
_REPO_FIELDS = (
    "databaseId nameWithOwner name description createdAt stargazerCount homepageUrl isArchived isDisabled "
    "isPrivate isFork licenseInfo{spdxId} repositoryTopics(first:20){nodes{topic{name}}} "
    "latestRelease{tagName publishedAt isPrerelease " + _ASSETS % (25, "") + "}"
)
_MORE_ASSETS = "latestRelease{tagName " + _ASSETS % (100, "") + "}"
_TREES = 'root:object(expression:"HEAD:"){... on Tree{entries{name type}}} docs:object(expression:"HEAD:docs"){... on Tree{entries{name type}}}'

_POPULAR_TOPICS = (
    "windows desktop desktop-app desktop-application electron tauri linux cli command-line-tool terminal tui appimage "
    "windows-app gui cross-platform productivity qt winui wpf gtk media-player video music downloader emulator "
    "note-taking screenshot file-manager backup privacy vpn proxy editor ide git database launcher utility "
    "monitoring pdf markdown torrent remote-desktop password-manager image-viewer video-editor ffmpeg"
).split()
_FRESH_TOPICS = "windows linux desktop-app electron tauri cli tui rust go ai productivity".split()


def discovery_queries(now):
    """(검색어, 최대 페이지). 인기 · 새 저장소 · 최근 활동 순으로 모은다."""
    def day(n):
        return (now - timedelta(days=n)).date().isoformat()

    queries = [
        (f"stars:>15000 pushed:>{day(365)}", 10),
        (f"created:>{day(60)} stars:>100", 6),
        (f"created:{day(180)}..{day(61)} stars:>300", 5),
        (f"created:{day(365)}..{day(181)} stars:>700", 4),
    ]
    queries += [(f"language:{lang} stars:3000..15000 pushed:>{day(120)}", 3)
                for lang in ("C#", "C++", "C", "Rust", "Go", "TypeScript", "Python", "Java", "Kotlin", "Dart")]
    queries += [(f"topic:{t} stars:>1000 pushed:>{day(365)}", 2) for t in _POPULAR_TOPICS]
    queries += [(f"topic:{t} stars:>100 created:>{day(365)}", 2) for t in _FRESH_TOPICS]
    queries += [(f"topic:{t} stars:500..3000 pushed:>{day(NEW_RELEASE_DAYS)}", 1)
                for t in ("windows", "linux", "desktop-app", "electron", "tauri", "cli")]
    return queries


def discover(api, now):
    """검색 결과의 저장소 이름과 저장소 정보."""
    found = {}
    for query, pages in discovery_queries(now):
        for page in range(1, pages + 1):
            data = api.search(query, page)
            for item in data["items"]:
                if not item["archived"] and (not item["fork"] or item["stars"] >= 1000):
                    found[item["full_name"]] = item
            if page * 100 >= min(data["total"], 1000):
                break
    return found


def worth_fetching(item, blocklist, now):
    """검색 결과만으로 실릴 수 없다고 알 수 있는 저장소는 GraphQL로 조회하지 않는다."""
    if item["language"] is None:  # 코드가 없는 목록 · 문서 저장소
        return False
    if (now - parse_time(item["pushed_at"])).days > POPULAR_MAX_RELEASE_DAYS:
        return False
    return not block_reason({
        "nameWithOwner": item["full_name"],
        "description": item["description"],
        "licenseInfo": item["licensed"] or None,
        "repositoryTopics": {"nodes": [{"topic": {"name": t}} for t in item["topics"]]},
    }, blocklist)


def order_candidates(found, before, blocklist, now):
    """이전 항목(제거 여부를 항상 확인), 최근 1년에 만든 저장소, 나머지 순. 각각 별이 많은 순.

    상한을 넘으면 뒤에서 잘리므로, 별이 적어도 trending 대상인 새 저장소를 앞에 둔다.
    """
    def rank(item):
        fresh = (now - parse_time(item["created_at"])).days <= TRENDING_MAX_AGE_DAYS
        return (not fresh, -item["stars"], item["full_name"])

    others = sorted((i for n, i in found.items() if n not in before and worth_fetching(i, blocklist, now)), key=rank)
    ordered = list(before) + [i["full_name"] for i in others]
    cut = others[max(0, MAX_CANDIDATES - len(before)):]
    print(f"found {len(found)}, worth fetching {len(ordered)}, cut by cap {len(cut)}"
          + (f" (up to {max(i['stars'] for i in cut)} stars)" if cut else ""), file=sys.stderr)
    return ordered[:MAX_CANDIDATES]


def usable_repo(repo):
    return (repo and not repo["isArchived"] and not repo["isDisabled"] and not repo["isPrivate"]
            and (not repo["isFork"] or repo["stargazerCount"] >= 1000))


def fill_assets(api, repos):
    """배포 파일이 25개를 넘는 릴리스는 전부 다시 읽는다."""
    large = [name for name, repo in repos.items()
             if repo["latestRelease"] and repo["latestRelease"]["releaseAssets"]["pageInfo"]["hasNextPage"]]
    for name, more in api.repositories(large, _MORE_ASSETS, 10).items():
        release = (more or {}).get("latestRelease")
        if not release:
            raise RuntimeError(f"release disappeared while reading assets: {name}")
        assets = release["releaseAssets"]
        nodes, page = list(assets["nodes"]), assets["pageInfo"]
        while page["hasNextPage"] and len(nodes) < 1000:
            selection = "latestRelease{" + _ASSETS % (100, ",after:" + json.dumps(page["endCursor"])) + "}"
            assets = api.repositories([name], selection, 1)[name]["latestRelease"]["releaseAssets"]
            nodes += assets["nodes"]
            page = assets["pageInfo"]
        repos[name]["latestRelease"]["releaseAssets"]["nodes"] = nodes


def fill_readmes(api, entries):
    trees = api.repositories([e["repo"] for e in entries], _TREES, 10)
    for entry in entries:
        repo = trees.get(entry["repo"]) or {}
        names = {key: [x["name"] for x in (repo.get(key) or {}).get("entries", []) if x["type"] == "blob"]
                 for key in ("root", "docs")}
        entry["localized_readmes"] = localized_readmes(names["root"], names["docs"])


def collect(api, previous, blocklist, overrides, now):
    """후보를 조회해 실을 수 있는 항목과, 이전 항목 중 더는 실을 수 없는 것을 돌려준다."""
    before = {e["repo"]: e["repo_id"] for e in (previous or {}).get("entries", [])}
    found = discover(api, now)
    candidates = order_candidates(found, before, blocklist, now)
    print(f"candidates: {len(candidates)} (search calls {api.search_calls})", file=sys.stderr)

    fetched = api.repositories(candidates, _REPO_FIELDS, REPO_BATCH)
    gone, usable = {}, {}
    for name, repo in fetched.items():
        old_id = before.get(name)
        if old_id and (not repo or repo["databaseId"] != old_id or repo["isArchived"]
                       or repo["isDisabled"] or repo["isPrivate"]):
            gone[old_id] = (name, "archived_or_removed")
        if not usable_repo(repo):
            continue
        reason = block_reason(repo, blocklist)
        if reason:
            # 잘못 걸러낸 것이 없는지 실행 기록에서 확인한다. 저장소 이름은 GitHub이 허용한 문자로만 되어 있다.
            if repo["stargazerCount"] >= FEED_MIN_STARS["popular"] and build_entry(repo, overrides):
                print(f"excluded: {repo['nameWithOwner']} ({reason})", file=sys.stderr)
            if old_id == repo["databaseId"]:
                gone[old_id] = (name, "blocked")
            continue
        usable[repo["nameWithOwner"]] = repo

    fill_assets(api, usable)
    entries = {}
    for repo in usable.values():
        entry = build_entry(repo, overrides)
        if entry:
            entries[entry["repo_id"]] = entry
    checked = {r["databaseId"] for r in usable.values()}
    for name, old_id in before.items():
        if old_id in checked and old_id not in entries and old_id not in gone:
            gone[old_id] = (name, "no_installable_asset")
    print(f"installable repositories: {len(entries)}", file=sys.stderr)
    return list(entries.values()), gone


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--output", type=Path, default=ROOT / "catalog" / "v1", help="출력 폴더")
    parser.add_argument("--cache-dir", type=Path, help="API 응답 캐시 (로컬 반복 실행용)")
    parser.add_argument("--validate-only", action="store_true", help="기존 catalog.json 검증만 수행")
    args = parser.parse_args(argv)

    schema = read_json(ROOT / "schemas" / "catalog-v1.schema.json")
    catalog_path = args.output / "catalog.json"
    if args.validate_only:
        errors = validate_catalog(read_json(catalog_path), schema)
        print("\n".join(errors) if errors else "catalog is valid")
        return 1 if errors else 0

    now = datetime.now(timezone.utc).replace(microsecond=0)
    previous = read_json(catalog_path)
    history_path = args.output / "star-history.json"
    history = read_json(history_path, {"snapshots": []})["snapshots"]
    blocklist = read_json(ROOT / "config" / "blocklist.json")
    overrides = {k.lower(): v for k, v in read_json(ROOT / "config" / "overrides.json")["repos"].items()}

    api = GitHub(github_token(), args.cache_dir)
    collected, gone = collect(api, previous, blocklist, overrides, now)
    entries = []
    for entry in collected:
        problems = entry_errors(entry, schema)
        if problems:
            print(f"dropped: {entry['repo_id']} {problems[:3]}", file=sys.stderr)
        else:
            entries.append(entry)
    catalog = build_catalog(entries, previous, gone, history, now)
    fill_readmes(api, catalog["entries"])

    previous_count = len((previous or {}).get("entries", []))
    errors = validate_catalog(catalog, schema, previous_count=previous_count)
    print(f"GraphQL calls {api.graphql_calls}, cost {api.graphql_cost}, remaining {api.remaining}", file=sys.stderr)
    if errors:
        print("refusing to write:\n" + "\n".join(errors), file=sys.stderr)
        return 1
    write_atomic(catalog_path, encode(catalog))
    # 이번에 실리지 않은 저장소도 다음 순위에서 같은 기준(하루 증가 수)으로 비교하도록 모두 기록한다.
    write_atomic(history_path, encode({"snapshots": update_history(history, entries, now.date())}))
    counts = ", ".join(f"{name} {len(ids)}" for name, ids in catalog["feeds"].items())
    print(f"wrote {len(catalog['entries'])} entries ({counts}), {len(encode(catalog))} bytes")
    return 0


if __name__ == "__main__":
    sys.exit(main())
