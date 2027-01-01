# BCS bot container

## Local staging

Start Docker Desktop in Linux container mode. From the repository root, run
the following command in PowerShell or Bash. The first build downloads the
base image, dependencies and Google's [emulator image](https://github.com/GoogleCloudPlatform/cloud-sdk-docker).

```sh
docker compose -f compose.staging.yaml up --build --abort-on-container-exit --exit-code-from checks
```

The command builds the bot with the regular Dockerfile, waits for Firestore,
runs [integration checks](staging/smoke.py) and the [regression suite](tests/test_migration.py),
then stops both containers. Look for the `PASS` lines, the test count and
`OK`. The command returns the exit code of the checks container. Compose
then interrupts the emulator, which can report exit code 130 on shutdown.

For an interactive shell in a fresh bot container with the emulator running,
use the following command. Inside the shell run `.venv/bin/python -m staging.smoke`
to populate the fixtures and exercise the integrations, or
`.venv/bin/python -m unittest discover -s tests` for the offline tests.

```sh
docker compose -f compose.staging.yaml run --build --rm --entrypoint bash checks -i
```

Exit the shell and remove the staging containers and network when finished.
This also resets any emulator state left by an interactive session.

```sh
docker compose -f compose.staging.yaml down
```

The stack uses an [internal Docker network](https://docs.docker.com/compose/how-tos/networking/#internal-networks)
with no published ports. It mounts only the test and staging directories
read-only. SQLite, logs and [emulated Firestore](https://docs.cloud.google.com/firestore/native/docs/emulator)
are disposable. The emulator runs at `firestore:8080` inside the stack.
Setting `FIRESTORE_EMULATOR_HOST` selects the anonymous `demo-bcs-staging`
project. Leave it unset for normal service-account use. Never mount a
production environment, database or key into staging.

The bot loads its commands without logging in. The checks render both
leaderboards using the installed fonts, write XP and VJudge fixtures, then
correct and retry a contest to verify league scoring and payout deduplication.
Discord events and upstream API data are simulated. A dedicated Discord
application and [private test server](https://docs.discord.com/developers/quick-start/getting-started)
are still needed for gateway login, command sync, real events and permissions.
Follow the [acceptance checklist](docs/recovery.md#rollout-and-acceptance)
for those checks separately.

## Connected bot

Review [the recovery checklist](docs/recovery.md) before starting a writer.
Use an isolated application, guild, service account and data directory for
acceptance testing. Docker Desktop must be running Linux containers.

Build from the reviewed checkout on a machine with Docker.

```sh
docker build -t bcs-bot:review .
```

Create a private `environment` file using `environment.template`.
Provide a matching Firestore service account and persistent data and log
directories. The image excludes local credentials, Git metadata, user
account libraries, databases and logs. The Git history command needs a
source checkout to report history.

For the first authorized guild sync on a Linux host, run from the project
directory with the following mounts. Omit the last argument on later
starts. One instance must own the writable data directory.

```sh
mkdir -p data logs
docker run --rm --name bcs-bot \
  -v "$PWD/environment:/TLE/environment:ro" \
  -v "$PWD/therealbcs-firebase.json:/TLE/therealbcs-firebase.json:ro" \
  -v "$PWD/data:/TLE/data" \
  -v "$PWD/logs:/TLE/logs" \
  bcs-bot:review --sync-guild-commands
```
