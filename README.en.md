# PatchCrab Catalog

[한국어](README.md)

The list of Windows and Linux apps released on GitHub, read by the Discover tab of [PatchCrab](https://github.com/ForUltraplayer/PatchCrab) 0.3.0.

- GitHub Actions rebuilds it daily at 06:17 UTC. GitHub may delay scheduled runs.
- It is a single static JSON file with no server, so browsing it does not consume your GitHub API quota.
- **Being listed does not mean an app has been checked for safety or trustworthiness.**
- The list carries no download files or hashes. PatchCrab resolves them from GitHub right before installing.

## Usage

1. Send a `GET` request to the URL below. No authentication is needed.
2. Check that `schema_version` is `"1"`.
3. If `expires_at` has passed, updates have stopped. Tell the user the list is stale.
4. Look up each `repo_id` in `feeds`, in order, in `entries`.

```sh
curl -fsSL https://raw.githubusercontent.com/ForUltraplayer/patchcrab-catalog/main/catalog/v1/catalog.json
```

Response shape (values are examples):

```json
{
  "schema_version": "1",
  "generated_at": "2026-12-29T07:00:00Z",
  "expires_at": "2027-01-05T07:00:00Z",
  "feeds": { "trending": [123456789], "new_releases": [123456789], "popular": [123456789] },
  "removed": [],
  "entries": [
    {
      "repo_id": 123456789,
      "repo": "owner/name",
      "name": "name",
      "description": "Upstream description",
      "blurbs": {},
      "category": "utilities",
      "kind": "app",
      "stars": 12345,
      "stars_delta_7d": null,
      "created_at": "2024-03-10T12:00:00Z",
      "latest_tag": "v1.2.3",
      "latest_published_at": "2026-12-27T08:00:00Z",
      "license": "MIT",
      "platforms": ["windows-x64", "linux-x64"],
      "forms": ["installer", "appimage"],
      "has_digest": true,
      "localized_readmes": { "ko": "README.ko.md" },
      "homepage": "https://example.com"
    }
  ]
}
```

The full format is in [schemas/catalog-v1.schema.json](schemas/catalog-v1.schema.json).

## Feeds

| Feed | Includes | Sorted by | Limit |
|---|---|---|---|
| `trending` | 100+ stars, latest release within 90 days<br>without star history, only repos created within 365 days | average stars gained per day | 100 |
| `new_releases` | 500+ stars, latest release within 14 days | release time, newest first | 150 |
| `popular` | 1,000+ stars, latest release within 730 days | stars | 300 |

- The daily average comes from up to 8 days of star history.
- Without history it is `stars / days since creation` (at least 14 days).

## Fields

| Field | Value |
|---|---|
| `description` | Upstream repository description (control characters removed, up to 300 characters). Untrusted text. |
| `blurbs` | Hand-written `en`, `ko`, `ja` one-liners, or `{}` |
| `category` | `productivity`, `developer`, `media`, `utilities`, `system`, `network`, `security`, `other` |
| `kind` | `app` or `cli`, inferred from topics, description and file names |
| `name` | Repository name, with the owner added when it is generic (`desktop`) or duplicated |
| `stars_delta_7d` | Difference from the record 7 days ago (else 6 or 8), or `null` when there is none |
| `license`, `homepage` | `null` when absent. A repository with a `null` license may not be open source. |
| `platforms` | `windows-x64`, `windows-arm64`, `linux-x64`, `linux-arm64` |
| `forms` | `installer` (.exe, .msi), `portable` (Windows .zip), `appimage`, `deb` |
| `has_digest` | `true` when every installable file has a GitHub SHA-256 |
| `localized_readmes` | `en`, `ko`, `ja` README paths found in the repository root or `docs/` |
| `removed` | Previously listed repositories that can no longer be listed, kept for 30 days |
| `removed[].reason` | `archived_or_removed`, `blocked`, `no_installable_asset` |

## Inclusion rules

- The latest stable release has at least one Windows `.exe`, `.msi` or Windows-named `.zip`, or a Linux `.AppImage` or `.deb`.
- Source archives, signatures, checksums, debug symbols, SDKs and plugin files do not count.
- macOS, 32-bit ARM and 32-bit Linux files are excluded.
- Archived or disabled repositories and forks under 1,000 stars are excluded.
- A license file is not required: repositories that publish installers are listed without one (Obsidian, Claude Code).
- [config/blocklist.json](config/blocklist.json) excludes libraries, frameworks, game cheats, cracks and activators, piracy tools, crypto wallets and trading bots, kernel drivers, Windows debloat tools and adult content apps.
- Adult terms follow `BLOCKED_TOPICS` of [Komi Store](https://github.com/komi-store/komi-store-backend-data): topics match exactly, descriptions match whole words.
- These classes are excluded too:

| Class | Rule | Examples |
|---|---|---|
| Server infrastructure | Databases, search engines, object stores, web servers and cluster tools that other services run on. Self-hosted apps that people use directly stay. | etcd, Prometheus, Traefik |
| AI account or free-tier relay | Relays subscription accounts or pooled free tiers as an API, or rotates accounts. Gateways for your own API keys stay. | |
| Unauthorized content | Apps that aggregate video or comics from unauthorized sources, DRM removal tools | |
| Current consoles | Emulators, game ports and jailbreak tools for Switch, Switch 2, PS5 and Xbox Series. Older-generation emulators stay. | |
| Detection evasion | Anti-detect browsers, password extraction and cracking tools | |

- A repository is never excluded for being new. Use `created_at` to mark new ones.

## Limitations

| Item | Detail |
|---|---|
| Malware scanning | Not performed |
| Fake star detection | Not performed |
| Blocklist rules | Based on topics, description and name; misses and false positives are possible |
| `kind`, `category` | Inferred; fix in [config/overrides.json](config/overrides.json) |
| Candidates | Results of GitHub searches by popularity, creation date, topic and language (up to 10,000), not all of GitHub. `new_releases` and `popular` are ranked within them. |
| Linux `.tar.gz` | Not counted as an installable file |

## Corrections

- Open an issue for a wrongly listed or missing repository.
- To block one, add `"owner/name": "reason"` to `repos` in `blocklist.json`.
- If a rule drops a normal app, add `"owner/name"` to `allow`.
- To fix classification or text, set `category`, `kind`, `name` or `blurbs` under `repos` in `overrides.json`.

## Running it yourself

Requires Python 3.12 or later, with no extra packages.

1. Set the `GITHUB_TOKEN` environment variable, or sign in with `gh auth login`.
2. Run the tests.
3. Generate the catalog. This can take more than 30 minutes.
4. Validate the result.

```sh
python -m unittest discover -s tests
python scripts/generate_catalog.py
python scripts/generate_catalog.py --validate-only
```

- `star-history.json` is generator state holding 8 days of star counts for every installable repository. Catalog readers do not need it.
- Output goes to `catalog/v1/catalog.json` and `catalog/v1/star-history.json`.
- While editing rules, `--cache-dir <folder>` reuses API responses.
- Nothing is written, and the exit code is 1, if there are fewer than 50 entries, fewer than half the previous count, or an empty feed.

## License

The code is [MIT](LICENSE). Repository names and descriptions in the list belong to their owners.
