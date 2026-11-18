# Changelog

All notable changes to 2T5 DIT+. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/); versions follow [Semantic Versioning](https://semver.org/). Pre-releases are marked `-pre.N`.

## [Unreleased]

### Added
- First public source release (pre-release line `0.x`). The repository carries the complete history, cleaned of private data.
- `THIRD-PARTY-NOTICES.md`: every bundled component with its licence, what is fetched on request, what is never shipped.

### Notes
- Apple silicon only. The app is signed ad hoc, not notarized: macOS asks you to confirm the first start (see the README).
- The app checks once a day whether a newer version exists and installs it only on your click (see the README).
