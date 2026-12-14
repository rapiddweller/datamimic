# Release Management Guide

## Overview

This document describes the release workflow for DATAMIMIC. We use a streamlined approach where:

- Development happens on the `development` branch
- Releases are tagged on `development`
- Tags on `development` are the release history

## Branch Structure

- `development`: Active development branch, source of truth
- `main`: Frozen at 3.0.0. Releases since 4.0 do not update it.
- `feature/*`: Feature branches for ongoing work

## Development Workflow

1. **Feature Development**

```bash
# Create feature branch from development
git checkout development
git pull origin development
git checkout -b feature/DAT-XXX-description

# Regular commits during development
git commit -m "feat: your changes"
git push origin feature/DAT-XXX-description

# Keep in sync with development
git fetch origin development
git rebase origin/development
```

2. **Feature Completion**

```bash
# Ensure tests pass
pytest

# Merge to development (via PR)
git checkout development
git merge --no-ff feature/DAT-XXX-description
git push origin development
```

## Release Process

### 5.0 gate

Owner decision of 2026-12-14: CE 5.0.0 releases now. The remaining
[architecture work in #915](https://github.com/rapiddweller/datamimic/issues/915) and the query engine
are planned for 6.0. See [the acceptance record](docs/architecture/acceptance-915.md).

Tag 5.0.0 only when all of these are done, in this order:

1. #893 is merged.
2. The release notes are merged.
3. `main.yml` is green on the exact release SHA, including `runtime_determinism_matrix` and `runtime_determinism_ubuntu`.
4. A release-candidate wheel from the exact release SHA passes a smoke test in a fresh environment:
   `init`, `build` and `run-project` through the CLI and through MCP, on Python 3.11 and 3.14.
5. The blind-agent run (#412) passes on that wheel.
6. The owner gives the go.

Then tag, wait for PyPI, install the release in a fresh environment, and publish the plugin (#408).
The new install commands fail in the interval between merging the notes and publishing CE 5.0.0 on PyPI.

### Release steps

1. **Prepare the release on `development` after the gate above**

```bash
# Ensure development is clean
git checkout development
git pull origin development
pytest

# Create the approved release tag
VERSION=X.Y.Z
git tag -a "$VERSION" -m "Release version $VERSION"
git push origin development --tags
```

2. **Prepare the plugin after the package is on PyPI**

Wait for the tag pipeline to publish the package. Download its wheel from
PyPI into a new, empty directory. Use the same `VERSION` as the tag.

```bash
uvx --from pip pip download --index-url https://pypi.org/simple --only-binary=:all: --no-deps \
  --dest release-wheel "datamimic-ce==$VERSION"
.venv/bin/python script/prepare_plugin_release.py prepare release-wheel/*.whl "$VERSION"
.venv/bin/python script/prepare_plugin_release.py verify release-wheel/*.whl "$VERSION"
```

The script checks the wheel metadata and its SHA-256 against PyPI. It updates
both plugin versions and pins the MCP server to that package version. If a
write fails, check all three files and any temporary file before retrying.
Create a PR for the changes. Plugin tests refuse a pinned package version that
differs from either manifest. Check the published plugin and its runtime after
the PR merges.

3. **Publish the GitHub release**

Create the release from the tag. Use the short release text of the version
(for 5.0.0: `docs/releases/5.0-github-release.md`).

```bash
gh release create "$VERSION" --verify-tag --title "DATAMIMIC CE $VERSION" --notes-file <release text> --latest
```

## Version Numbering

We follow semantic versioning (MAJOR.MINOR.PATCH):

- MAJOR: Breaking changes
- MINOR: New features, backward compatible
- PATCH: Bug fixes, backward compatible

## Important Notes

1. **History**
   - Release tags on `development` mark each release
   - `main` is not updated

2. **CI/CD**
   - Primary CI/CD runs on development branch
   - A pushed tag publishes to PyPI after every required job passes

3. **Rollback Process**

A version on PyPI cannot be uploaded again. To withdraw a broken release,
yank it on PyPI and publish a fixed patch version.

## Emergency Hotfix Process

1. **Create Hotfix**

```bash
# Create hotfix branch from latest release tag
git checkout -b hotfix/DAT-XXX-description X.Y.Z

# Make fixes and commit
git commit -m "fix: critical issue"
```

2. **Release Hotfix**

After the hotfix package is on PyPI, run the plugin preparation step in the
release process with the hotfix version. Merge its PR before publishing the
plugin.

```bash
# Tag on development
git checkout development
git merge --no-ff hotfix/DAT-XXX-description
git tag -a X.Y.Z+1 -m "Hotfix release X.Y.Z+1"
git push origin development --tags
```

## Best Practices

1. Always create release tags on development first
2. Maintain detailed release notes for each version
3. Run full test suite before creating release tags

## Release Checklist

- [ ] All tests passing on development
- [ ] 5.0 gate complete
- [ ] Tag name equals the version (no `v` prefix)
- [ ] Documentation updated
- [ ] Release notes prepared
- [ ] Release tag created on development
- [ ] Package installs from PyPI on Python 3.11 and 3.14
- [ ] Plugin points at the published version
- [ ] Release notes published on GitHub
