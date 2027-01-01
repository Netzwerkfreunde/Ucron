# Handoff 2027-01-01: GitHub releases with installation file and image

## Goal
Ucron 1.2.0 as the first GitHub release: installation file `ucron.tar.gz`
attached to the release, plus a ready-made image
`ghcr.io/netzwerkfreunde/ucron` for amd64 and arm64.

## Done
- `.github/workflows/release.yml`: for a published release (or by hand with a
  tag, or every Monday for the latest release): checks tag = `VERSION` in
  `app/server.py`, unit tests, amd64 build with content check and start
  with the compose rights, then amd64+arm64 push as `:<version>` and
  `:latest`, then `ucron.tar.gz` + `.sha256` attached to the release (not on
  the Monday rebuild).
- `docker-compose.yml` uses the ready-made image; `docker-compose.build.yml`
  builds from the source (`-f docker-compose.yml -f docker-compose.build.yml`).
- README: installation from the latest release, update with
  `docker compose pull`, note for installs before 1.2.0, "Build it yourself".

- Pushed to main, tag `v1.2.0`, draft release created.
- First workflow run failed: `test_monitoring_and_run_now` wrote a `.running`
  file with a fixed start (2026-12-31). On a machine booted later the run
  counts as interrupted (`runner.results`), so the test failed on GitHub's
  fresh runner. The test now uses the current time; tag `v1.2.0` moved to
  the fix (the release was still a draft).

## Open
- Run the workflow by hand again, publish the draft once green (that starts
  a second run).
- After that: make sure the ghcr package is public (check anonymously), and
  download the tarball without signing in and check its checksum.
- Not tested on a real NAS yet.
- `.upk`: UGOS Pro has developer docs (`project.yaml`, `ugcli`), but
  installing a self-made package needs developer authorization from UGREEN
  support. Not started.
