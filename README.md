# PatchCrab Catalog

[English](README.en.md)

[PatchCrab](https://github.com/ForUltraplayer/PatchCrab) 0.3.0의 Discover 탭이 읽는, GitHub 릴리스로 배포되는 Windows · Linux 앱 목록

- GitHub Actions가 매일 06:17 UTC에 목록을 다시 만들며, GitHub 사정에 따라 실행이 늦어질 수 있음
- 별도 서버 없이 정적 JSON 파일 하나를 제공하므로, 목록을 읽는 사용자의 GitHub API 한도를 쓰지 않음
- **목록에 있다는 사실은 안전성이나 신뢰성을 확인했다는 뜻이 아님**
- 설치할 파일과 해시는 목록에 싣지 않으며, PatchCrab이 설치 직전에 GitHub에서 다시 확인함

## 사용 방법

1. 아래 주소를 `GET`으로 요청함(인증 불필요)
2. `schema_version`이 `"1"`인지 확인함
3. `expires_at`이 지났으면 갱신이 멈춘 목록이므로, 사용자에게 오래된 목록임을 알림
4. `feeds`의 `repo_id` 순서대로 `entries`에서 항목을 찾아 표시함

```sh
curl -fsSL https://raw.githubusercontent.com/ForUltraplayer/patchcrab-catalog/main/catalog/v1/catalog.json
```

응답 형식(값은 예시임)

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

전체 형식은 [schemas/catalog-v1.schema.json](schemas/catalog-v1.schema.json)에 있음

## 피드

| 피드 | 대상 | 정렬 | 최대 개수 |
|---|---|---|---|
| `trending` | 별 100개 이상, 최신 릴리스 90일 이내<br>별 이력이 없는 저장소는 생성 365일 이내만 | 하루 평균 별 증가 수 | 100 |
| `new_releases` | 별 500개 이상, 최신 릴리스 14일 이내 | 릴리스 시각(최신순) | 150 |
| `popular` | 별 1,000개 이상, 최신 릴리스 730일 이내 | 별 수 | 300 |

- 하루 평균 별 증가 수는 최근 8일의 별 이력으로 계산함
- 이력이 없으면 `별 수 ÷ 생성 뒤 일수`(최소 14일)로 계산함

## 필드

| 필드 | 값 |
|---|---|
| `description` | 저장소 설명 원문(제어 문자 제거, 300자 이하), 검증하지 않은 외부 글 |
| `blurbs` | 사람이 쓴 `en` · `ko` · `ja` 한 줄 설명, 없으면 `{}` |
| `category` | `productivity` · `developer` · `media` · `utilities` · `system` · `network` · `security` · `other` |
| `kind` | `app` · `cli`(토픽, 설명, 파일 이름으로 추정) |
| `name` | 저장소 이름, `desktop`처럼 흔하거나 겹치면 소유자를 함께 표시 |
| `stars_delta_7d` | 7일 전(없으면 6일 또는 8일 전) 기록과의 차이, 기록이 없으면 `null` |
| `license` · `homepage` | 값이 없으면 `null`<br>`license`가 `null`인 저장소는 오픈소스가 아닐 수 있음 |
| `platforms` | `windows-x64` · `windows-arm64` · `linux-x64` · `linux-arm64` |
| `forms` | `installer`(.exe, .msi) · `portable`(Windows .zip) · `appimage` · `deb` |
| `has_digest` | 설치 가능한 배포 파일 전부에 GitHub SHA-256이 있으면 `true` |
| `localized_readmes` | 저장소 루트나 `docs/`에서 찾은 `en` · `ko` · `ja` README 경로 |
| `removed` | 이전 목록에 있었으나 더는 실을 수 없게 된 저장소, 30일간 유지 |
| `removed[].reason` | `archived_or_removed` · `blocked` · `no_installable_asset` |

## 등록 기준

- 정식 최신 릴리스에 Windows `.exe` · `.msi` · 이름에 Windows가 적힌 `.zip`, 또는 Linux `.AppImage` · `.deb`가 하나 이상 있음
- 소스 압축, 서명, 체크섬, 디버그 기호, SDK, 플러그인 파일은 배포 파일로 보지 않음
- macOS, 32비트 ARM, 32비트 Linux 파일은 제외함
- 보관 · 비활성 저장소와 별 1,000개 미만의 포크는 제외함
- 라이선스 파일이 없어도 설치 파일을 배포하면 실음(예: Obsidian, Claude Code)
- 라이브러리, 프레임워크, 게임 핵, 크랙 · 활성화 도구, 불법 복제 도구, 암호화폐 지갑 · 거래 봇, 커널 드라이버, Windows 디블로트 도구, 성인 콘텐츠 앱은 [config/blocklist.json](config/blocklist.json)으로 제외함
- 성인 콘텐츠 판정 용어는 [Komi Store](https://github.com/komi-store/komi-store-backend-data)의 `BLOCKED_TOPICS`를 따름(토픽은 완전 일치, 설명은 낱말 단위 일치)
- 다음 종류도 제외함

| 종류 | 기준 | 예 |
|---|---|---|
| 서버 기반 시설 | 다른 서비스가 뒤에서 쓰는 데이터베이스 · 검색 엔진 · 객체 저장소 · 웹 서버 · 클러스터 도구(사람이 직접 쓰는 자가 호스팅 앱은 유지) | etcd, Prometheus, Traefik |
| AI 계정 · 무료 등급 중계 | 구독 계정이나 무료 등급을 모아 API로 중계, 계정을 돌려 씀(자기 API 키를 쓰는 게이트웨이는 유지) | |
| 콘텐츠 무단 이용 | 무단 출처의 영상 · 만화를 모아 보는 앱, DRM 해제 도구 | |
| 현세대 콘솔 | Switch · Switch 2 · PS5 · Xbox Series의 에뮬레이터, 게임 이식, 탈옥 도구(이전 세대 에뮬레이터는 유지) | |
| 탐지 회피 | 안티 디텍트 브라우저, 비밀번호 추출 · 해독 도구 | |

- 저장소를 만든 지 얼마 안 됐다는 이유로는 제외하지 않으며, `created_at`으로 새 저장소를 구분할 수 있음

## 한계

| 항목 | 내용 |
|---|---|
| 악성 코드 검사 | 미수행 |
| 별 조작 판별 | 미수행 |
| 차단 규칙 | 토픽 · 설명 · 이름 기반, 누락과 오탐 가능 |
| `kind` · `category` | 추정값, [config/overrides.json](config/overrides.json)으로 수정 |
| 후보 범위 | 인기 · 생성 시기 · 토픽 · 언어로 GitHub을 검색한 결과(최대 10,000개), 전체 저장소 아님<br>`new_releases`와 `popular`도 이 후보 안에서 정렬 |
| Linux `.tar.gz` | 배포 파일로 세지 않음 |

## 수정 요청

- 잘못 실렸거나 빠진 저장소는 이슈로 알림
- 차단은 `blocklist.json`의 `repos`에 `"owner/name": "사유"`를 추가함
- 규칙이 정상 앱을 거른 경우 `allow`에 `"owner/name"`을 추가함
- 분류 · 설명은 `overrides.json`의 `repos`에 `category` · `kind` · `name` · `blurbs`를 지정함

## 직접 실행

Python 3.12 이상이 필요하며 추가 패키지는 없음

1. `GITHUB_TOKEN` 환경 변수를 설정하거나 `gh auth login`으로 로그인함
2. 시험을 실행함
3. 목록을 생성함(30분 넘게 걸릴 수 있음)
4. 생성한 목록을 검증함

```sh
python -m unittest discover -s tests
python scripts/generate_catalog.py
python scripts/generate_catalog.py --validate-only
```

- `star-history.json`은 설치 가능한 저장소 전체의 별 수를 8일치 담은 생성기용 상태 파일이며, 목록을 읽는 쪽은 사용하지 않음
- 결과는 `catalog/v1/catalog.json`과 `catalog/v1/star-history.json`에 저장함
- 규칙을 고치며 반복 실행할 때는 `--cache-dir <폴더>`로 API 응답을 재사용함
- 항목이 50개 미만이거나, 이전의 절반 미만이거나, 비어 있는 피드가 있으면 파일을 쓰지 않고 종료 코드 1을 반환함

## 라이선스

코드는 [MIT](LICENSE)이며, 목록의 저장소 이름과 설명은 각 저장소 소유자의 것임
