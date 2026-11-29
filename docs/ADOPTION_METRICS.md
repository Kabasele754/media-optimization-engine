# Adoption and download metrics

Media Optimization Engine (MOE) is available as a Python package on PyPI and as a container image on GitHub Container Registry (GHCR). These are **separate distribution channels** and should be monitored separately.

## Where to check activity

| Channel | Dashboard | What it shows |
| --- | --- | --- |
| PyPI downloads | [pepy.tech](https://pepy.tech/projects/media-optimization-engine) | Estimated Python package downloads; view daily, weekly, monthly and total counts |
| PyPI published versions | [PyPI project page](https://pypi.org/project/media-optimization-engine/) | Published versions, files, metadata and release dates |
| GHCR image downloads | [GitHub package page](https://github.com/Kabasele754/media-optimization-engine/pkgs/container/media-optimization-engine) | Download counter displayed for the container package; inspect this page manually |
| GitHub CI | [Validate workflow](https://github.com/Kabasele754/media-optimization-engine/actions/workflows/validate.yml) | Build and test results, not installation activity |
| GitHub repository traffic | [Traffic insights](https://github.com/Kabasele754/media-optimization-engine/graphs/traffic) | Recent views, clones and unique visitors/cloners when available to maintainers |
| GitHub community signals | [Repository](https://github.com/Kabasele754/media-optimization-engine) | Stars, forks, issues and contributions |

The README includes a **monthly PyPI downloads badge** provided by [pepy.tech's documented public SVG endpoint](https://pepy.tech/pepy-api). The badge requires no API key; its value may be delayed by caching or data processing. It is **not** a GHCR pull counter.

## What the numbers can and cannot tell you

- **A GHCR count of 25 downloads is not evidence of 25 different users.** A single developer, server or CI workflow can download an image more than once.
- PyPI downloads are also requests or installations, not unique developers or production deployments. Automated environments can produce downloads.
- A repository clone does not necessarily mean either package was installed. Stars and forks are interest signals, not usage metrics.
- Do not add PyPI downloads and GHCR downloads together to estimate user count.
- GitHub does not provide a dependable public download-total API for GHCR packages. For the number shown on the package page, use the GitHub UI rather than an undocumented screen scraper.
- Avoid inserting background tracking or personally identifiable telemetry in the published package. If product telemetry is ever introduced, document it explicitly and make it opt-in.

## Simple monthly tracking

Once a month, record the **date in UTC** and these figures:

| Date (UTC) | PyPI last 30 days | GHCR displayed cumulative downloads | GitHub stars | GitHub forks | Notes |
| --- | ---: | ---: | ---: | ---: | --- |
| YYYY-MM-DD | — | — | — | — | Release, marketing, CI changes or known test installations |

When comparing two snapshots, subtract *cumulative* GHCR totals to estimate new download events between snapshots. Do **not** interpret the difference as new unique users.

## Useful links

- [Published PyPI package](https://pypi.org/project/media-optimization-engine/)
- [Python download statistics](https://pepy.tech/projects/media-optimization-engine)
- [GHCR container package](https://github.com/Kabasele754/media-optimization-engine/pkgs/container/media-optimization-engine)
- [Release and publication process](PUBLISHING.md)
- [GitHub Actions](https://github.com/Kabasele754/media-optimization-engine/actions)
