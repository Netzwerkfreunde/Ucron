# Ucron – scheduled tasks for UGREEN NAS

Ucron is a web interface for the cron jobs of a UGREEN NAS running UGOS
(Docker). Instead of SSH and `crontab -e`, Ucron shows every user's crontab
in the browser: every task, when it runs next, what it did last time and whether
it worked.

Ucron does **not** bring its own scheduler. It edits the same crontabs UGOS uses
itself (`/var/spool/cron/crontabs/<user>`), and the NAS's own `cron` runs the
tasks. If you remove Ucron, every task keeps running exactly as before.

The sign-in and the look come from our
[iCloud Sync fork for UGREEN NAS](https://github.com/Netzwerkfreunde/iCloudSync):
NAS administrators sign in with their UGOS account and 2FA code, or with an
app password.

![Task with a failed last run](docs/task-failed.png)

| | |
|---|---|
| ![Sign-in](docs/login.png) | ![Output and runs of a monitored task](docs/task-log.png) |
| Sign-in | Runs, exit codes and output of a monitored task |
| ![Task editor with plain-text schedule](docs/editor.png) | ![Crontab of root with a UGOS-managed line](docs/crontab-root.png) |
| Editor with plain-text schedule and next runs | Crontab of root; the UGOS power schedule line is protected |
| ![System tasks](docs/system-tasks.png) | ![German interface](docs/task-de.png) |
| System tasks from `/etc/crontab` and `/etc/cron.d` (read only) | German interface |

## Intended use

Ucron is meant for the owner or administrator of a UGREEN NAS who runs
scripts on a schedule: database dumps, backups with `rsync`, clean-up jobs,
media indexing, reports. It answers three questions without SSH:

1. Which tasks exist on this NAS, for which user, and when do they run next?
2. Did the last run work, and what did it print?
3. How do I add, change, pause or copy a task without breaking the crontab?

Ucron is a local admin tool for one NAS. It is not a job scheduler for a
cluster, not a monitoring system with alerts, and not meant to be reachable
from the internet.

## Features

### Tasks

- Lists the tasks of **all NAS users and root**, grouped by user, with name,
  schedule, next run, last start and last result.
- **Create, edit, enable/disable, copy and delete** tasks. A copy starts
  disabled, so it never runs twice by accident.
- **Search** across names and commands of all users.
- **Schedule editor**: minutes, hourly, daily, weekly, monthly, at system start
  (`@reboot`), or any cron expression. Every schedule is shown in **plain text**
  ("Every 10 minutes in the hours 0 to 6 and 21 to 23") together with the
  **next five runs** in the time zone of the NAS.
- Only valid lines are written. One broken line makes Debian's cron ignore the
  whole crontab, so Ucron checks every line before saving and warns about broken
  lines that are already there.
- Warns about an unescaped `%` in a command: cron cuts the command there and
  passes the rest as input.

### Result monitoring (per task, optional)

- Records **exit code, start, duration and the last 64 KB of output** of every
  run (the last 30 runs per task).
- Failed tasks are marked red in the task tree, and the status bar counts them.
- Runs that were cut off (e.g. by a reboot) are shown as interrupted, not as
  running forever.
- **Run now**: starts a monitored task at the next full minute through cron
  itself, with the same user, environment and shell as a scheduled run. The
  one-time line carries a token, runs exactly once and is removed afterwards.

How it works: the command stays in the crontab, wrapped in a short call of
`/var/lib/ucron/ucron-run`:

```sh
0 3 * * * c='/volume1/docker/app/backup.sh >> /volume1/docker/app/backup.log 2>&1'; R=/var/lib/ucron/ucron-run; [ -r $R ] && exec /bin/sh $R 5e6f7a8b "$c"; exec "${SHELL:-/bin/sh}" -c "$c"
```

If the runner is missing, for example after a UGOS update, the command still
runs as before, just without monitoring. The interface always shows the plain
command, never the wrapper. See [`app/runner.py`](app/runner.py).

### Logs

- **Per-task log**: the task's starts from `/var/log/cron.log` and
  `cron.log.1`, and the tail of its **log file**. The log file is taken from the
  redirect in the command (`>> file 2>&1`, `| tee -a file`) or set in Ucron for
  scripts that write their own log. Ucron matches cron's log lines exactly,
  including its escaping of `%`, control characters and non-ASCII bytes.
- **Global log** of all starts of all tasks.
- **Audit log** of every change made through Ucron (`config/audit.log`).

### Backups

- Before every change Ucron saves a copy of the crontab (the last 50 per user).
  Each backup can be viewed and **restored**.

![Current crontab and backups](docs/backups.png)

### System tasks

- Shows the tasks from `/etc/crontab` and `/etc/cron.d` (read only). They belong
  to UGOS and Debian and may be replaced by any UGOS update.

### Sign-in, settings, languages

- Sign-in with the **NAS account** (UGOS checks the password and the **2FA
  code**) or with the **app password** set on first start. Only NAS
  **administrators** get in.
- **Change the app password** in the settings. All sessions signed in with the
  old password end.
- **German and English**, following the browser's language. `LANG_UI=de` or
  `en` in `.env` fixes the language.
- Usable on a phone.

## How UGOS uses cron – and how Ucron respects it

UGOS is based on Debian 12 and uses Debian's `cron` package. Each user's tasks
are in `/var/spool/cron/crontabs/<user>`, owned by the user, group root,
mode 600. UGOS itself edits these files with `crontab -l | … | crontab -`, for
example for the power schedule (`/usr/sbin/OffSched` writes
`/sbin/TimedShutdown` into root's crontab).

- Ucron changes **only the lines you edit**. Comments, variables (`MAILTO=`,
  `PATH=`) and lines Ucron does not understand stay byte for byte.
- A task's **name** is the comment line directly above it. A **disabled** task
  is the job line behind `#ucron:off `. Both stay readable with `crontab -l`.
- Files are written **atomically** (temporary file in the same folder, then
  rename) with the owner, group and mode cron expects. cron notices the change
  within a minute; no restart is needed.
- If a crontab changed since it was loaded (`crontab -e`, UGOS), Ucron does not
  overwrite it and reloads instead.
- Tasks managed by UGOS (`/sbin/TimedShutdown`, `/sbin/shutdown` in root's
  crontab) are shown but **never changed**. `OffSched` deletes every line that
  contains one of them, so Ucron refuses such commands for root, and a restore
  keeps the current UGOS lines.

## Security

**Ucron is worth as much as root access to the NAS.** Whoever can edit a
crontab can run commands on the NAS, in root's crontab with full rights; cron
even runs tasks for users that may not sign in via SSH. Therefore:

- Only NAS administrators can sign in.
- **Do not expose the port to the internet.** Use it in the LAN or through a
  VPN such as Tailscale or WireGuard.
- Sign-in attempts are rate limited; sessions are signed `HttpOnly`,
  `SameSite=Strict` cookies; a strict Content Security Policy is set.
- The container runs as root (crontabs must be written with their user as
  owner), but with only two capabilities (`CHOWN`, `DAC_OVERRIDE`), a read-only
  file system, `no-new-privileges`, and memory and process limits.
- The runner lives in `/var/lib/ucron` (root, mode 755), **not** on `/volume1`:
  `/volume1/docker` is writable for everyone, and root's cron executes the
  runner script. Each user's state folder `status/<uid>` belongs to that user
  (mode 700).

## Installation (Docker on the NAS)

Requirements: UGREEN NAS with UGOS and Docker, SSH access with `sudo` for the
installation. There is a ready-made image for amd64 and arm64:
`ghcr.io/netzwerkfreunde/ucron`. The installation file `ucron.tar.gz` of the
[latest release](https://github.com/Netzwerkfreunde/Ucron/releases/latest)
holds the compose file, `.env.example` and the source:

```sh
sudo mkdir -p /volume1/docker/ucron && cd /volume1/docker/ucron
curl -L https://github.com/Netzwerkfreunde/Ucron/releases/latest/download/ucron.tar.gz \
  | sudo tar xz --strip-components=1
sudo cp .env.example .env        # port and time zone of the NAS
sudo docker compose up -d
sudo docker logs ucron           # shows the setup code for the first start
```

The checksum of each release is in `ucron.tar.gz.sha256` next to the file.
There is no `.upk` for the UGOS App Center.

Then open `https://<NAS>:8766`, enter the setup code and choose an app
password. After that, NAS administrators can also sign in with their UGOS
account.

The certificate is self-signed. To use your own, place `config/tls/cert.pem`
and `config/tls/key.pem`, or set `TLS=off` behind a reverse proxy that does
HTTPS.

### Configuration (`.env`)

| Variable | Default | Meaning |
|---|---|---|
| `PORT` | `8766` | Port of the web interface |
| `TZ` | `Europe/Berlin` | Time zone of the NAS (UGOS: Control panel > Time). cron uses it, next runs are computed in it |
| `UGOS_URL` | `https://host.docker.internal:9443` | Address of UGOS for the NAS sign-in; `off` for the app password only |
| `ADMIN_USER` | `admin` | Name shown for the app password sign-in |
| `TLS` | on | `off` for plain HTTP behind a reverse proxy |
| `LANG_UI` | browser | `de` or `en` to fix the language |

### Mounts

| Host | Container | Access | Why |
|---|---|---|---|
| `./config` | `/config` | read/write | sign-in data, certificate, crontab backups, audit log |
| `/var/spool/cron/crontabs` | `/host/spool` | read/write | the crontabs (the folder, so files can be replaced atomically) |
| `/var/lib/ucron` | `/host/runner` | read/write | runner script and per-user state folders for result monitoring |
| `/etc/passwd`, `/etc/crontab`, `/etc/cron.d`, `/var/log` | `/host/…` | read only | users, system tasks, cron's log |
| `/home`, `/volume1` | `/host/home`, `/host/volume1` | read only | the log files the tasks write |

If log files are on another volume, mount it in `docker-compose.yml` and add it
to `UCRON_READ_MOUNTS`.

`/etc/passwd` is mounted as a single file. If UGOS replaces it when a new NAS
user is created, Ucron sees the new user after `docker restart ucron`.

### Update

```sh
cd /volume1/docker/ucron
sudo docker compose pull && sudo docker compose up -d
```

This fetches the newest image. If a release changes `docker-compose.yml`, its
notes say so; then fetch the installation file again as above.

Installed before 1.2.0 (from `main.tar.gz`, built on the NAS)? Then your
`docker-compose.yml` still builds the image itself, and `docker compose pull`
does not switch to the ready-made one. Fetch `ucron.tar.gz` once as in
"Installation" and run `sudo docker compose up -d`. This replaces your
`docker-compose.yml`: note your own changes first (e.g. extra mounts) and add
them again.
`config/` and `.env` are not part of it and stay as they are.

### Build it yourself

`docker-compose.build.yml` builds the image from the source in the folder
instead of using the ready-made one (for example from a branch):

```sh
cd /volume1/docker/ucron
curl -L https://github.com/Netzwerkfreunde/Ucron/archive/refs/heads/main.tar.gz \
  | sudo tar xz --strip-components=1
sudo docker compose -f docker-compose.yml -f docker-compose.build.yml up -d --build
```

Each release tag `vX.Y.Z` is built, tested and published by
`.github/workflows/release.yml`, which also attaches `ucron.tar.gz`. The image
of the latest release is built again every Monday for Debian's security updates.

## Limits

- Result monitoring only sees the **exit code**. A script that swallows errors
  (e.g. `pg_dump … | gzip > file` without `set -o pipefail`) counts as
  successful. Start scripts with `set -eo pipefail` so that errors reach the
  exit code.
- There are **no notifications** (mail, push). Failed tasks are shown in the
  interface.
- Run now works for monitored tasks and starts at the next full minute, because
  cron itself starts the task.
- The language setting of the UGOS user profile is not read; UGOS offers no
  interface for it that Ucron knows.

## Development

Only the Python standard library, no dependencies.

```sh
python3 -m unittest discover -s tests   # unit tests
sudo tests/cron_real.sh                 # against real Debian cron, only in a throwaway container
sudo tests/cron_runner_real.sh          # result monitoring and run now with real cron (about 4 min)
```

Run locally without Docker:

```sh
UCRON_CONFIG=/tmp/ucron UCRON_SPOOL=/tmp/spool UCRON_TLS=off UCRON_UGOS_URL=off python3 app/server.py
```

| File | Content |
|---|---|
| `app/server.py` | web server, sign-in, API |
| `app/crontab.py` | read, change and write crontabs; backups; system tasks; cron log |
| `app/schedule.py` | check schedules, next runs, plain text |
| `app/runner.py` | result monitoring and run now: wrapper, runner script, state files |
| `app/ugos.py` | sign-in through UGOS (from iCloud Sync for UGREEN NAS) |
| `app/i18n.py` | server texts (errors, plain-text schedules), German and English |
| `app/web/` | interface; texts in `app/web/texts.js` |

## Related

- [iCloud Sync for UGREEN NAS](https://github.com/Netzwerkfreunde/iCloudSync) –
  our fork for syncing iCloud Photos and iCloud Drive to a UGREEN NAS, with the
  same sign-in and design.

## License

MIT, see [LICENSE](LICENSE).

## Disclaimer

Ucron is an independent project and is not affiliated with, endorsed by or
supported by UGREEN. UGREEN and UGOS are trademarks of their respective owners.
Editing crontabs runs commands on your NAS; use at your own risk.
