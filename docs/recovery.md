# BCS bot recovery

## Gateway configuration

The previous bot used discord.py 1.7.3. Its [default flags](https://github.com/Rapptz/discord.py/blob/v1.7.3/discord/flags.py)
included bits 0–14 except members and presences. Adding members gave 32511.
There was no Message Content bit. The bot requested only Guild Members
among privileged intents but still relied on incoming message content.

The migrated bot requests Guilds and Guild Members (mask 3). If Discord
returns [4014](https://docs.discord.com/developers/events/gateway), verify
the deployed revision and application ID, then check the Guild Members
toggle and approval status in the Developer Portal.

The launcher runs the prepared revision and preserves the exit-42 restart
convention. The image includes the bot, launcher, font configuration and
dependency manifests. The vendored selfcord directory stays outside the image.

## Suggested Guild Members application

> BCS is a private competitive programming community. Our bot automatically
> restores linked Codeforces members and their rank roles on join, marks
> departing members inactive in current handle lists, and updates league
> affiliation when moderators change university roles. These changes often
> occur when the member never runs a command. We also reconcile the server
> roster after downtime and periodically discover league contestants,
> including members with a university role and no linked handle. We need
> member add, remove and update events and complete member enumeration.
> Interaction payloads cover only participants in that interaction. Lookup
> by ID cannot discover unlinked members or inform us of departures and role
> changes. We use individual lookups for known IDs when appropriate. We
> request only Guild Members among privileged intents. Commands and buttons
> use interactions. We do not subscribe to messages or presence updates.
> We keep Discord IDs, usernames, active handle status, linked handles,
> university affiliation and competition records to operate the service.
> Members can ask moderators for deletion using the published privacy policy.

Evidence for the reviewer, following [Discord's alternatives guide](https://docs.discord.com/developers/gateway/you-might-not-need-a-privileged-intent):

| Behavior | Implementation |
| --- | --- |
| Gateway mask 3, Guilds plus Guild Members | [Bot construction and guild sync](../tle/__main__.py#L44). Updating the bot's own status requires no Presence subscription. |
| Recover a linked handle on join, update its rank, deactivate even an uncached departure by ID | [Handles listeners](../tle/cogs/handles.py#L268). Departure retains history. |
| Reconcile on startup, every six hours and on authorized request | [Reconciliation](../tle/cogs/handles.py#L295), [complete REST enumeration](../tle/util/discord_common.py#L167), [atomic SQLite update](../tle/util/db/user_db_conn.py#L756). Counts must match before and after. Failed or incomplete reads leave status unchanged. |
| Automatic rank role replacement after rating changes when enabled | [Rating listener](../tle/cogs/handles.py#L305), [rank matching](../tle/cogs/handles.py#L616). Known IDs use a REST fallback. Only an Unknown Member response confirms absence on this path. |
| Track university roles, joins and username changes | [BCS listeners](../tle/cogs/bcs.py#L214), [single contestant refresh](../tle/cogs/bcs.py#L689). BCS reads existing university roles. It does not grant them. |
| Discover all eligible non-bot contestants on startup and daily | [League job](../tle/cogs/bcs.py#L650). Full enumeration includes university-only entrants. |
| Match leaderboard IDs to current members and inspect existing tier roles | [Bytecoin and XP jobs](../tle/cogs/bcs.py#L546). Missing cache entries skip work. These lookups alone would not justify the intent. |

## Message and interaction audit

| Previous dependency | Current behavior |
| --- | --- |
| Prefix parser, mention parser, default help | Guild slash commands only. No message events, DM commands or text fallback. Hybrid command wrappers reuse the existing command checks, converters and cog error hooks. Group help moved to `/help command:group`. |
| Codeforces, graphs, handles, duels, contests, cache, reminders and meta | Typed scalar options, users and roles. Lists of filters and handles use a quoted string option. Additional members accept space-separated IDs or mentions. Pagination uses buttons on bot responses. Identification still checks Codeforces submissions. |
| BCS greeting, league confirmation, VJudge and rankings | Interaction responses. Starting a season requires the next internal season number and explicit boolean confirmation. |
| BCS text listener, -rep waits, staff command observation, XP awards and top channels | One validated YAGPDB feed for tiers, top channels, totals and daily backups. MEE6 level reads and staff-operated awards are separate. No bot or user account issues reputation commands. |
| Raw reactions, message deletes, fetching posts, copying text, embeds and attachments | Starboard excluded from extension loading. No history or database cleanup. CSES was already inactive. Outgoing bot embeds and generated image files remain. |
| Command crash text, jump URLs and traceback forwarding | Command errors log the command name and error class. The optional Discord log relay forwards severity, logger name and command name only. Local operational logs can include IDs, handles and provider errors. |

The [regression inventory](../tests/test_migration.py) covers 110 original
callable paths including five aliases and help, excluding starboard. There
are 11 groups and five added paths, giving 115 callable paths. All checks
run on the bot. Visibility in the slash picker does not confer permission.

## Bytecoin operations

[YAGPDB's public routes](https://github.com/botlabs-gg/yagpdb/blob/master/reputation/plugin_web.go)
expose GET for the leaderboard. The [query](https://github.com/botlabs-gg/yagpdb/blob/master/reputation/reputation.go)
uses offset and a maximum page size of 100. The control panel's settings,
role and reset actions are unsuitable for awards. The review found no
supported per-user write API, webhook or delegated bot integration.
[YAGPDB staff commands](https://github.com/botlabs-gg/yagpdb/blob/master/reputation/plugin_bot.go)
are a separate interface. The [command dispatcher](https://github.com/botlabs-gg/yagpdb/blob/master/commands/commands.go)
ignores bot authors, and the [custom command handler](https://github.com/botlabs-gg/yagpdb/blob/master/customcommands/bot.go)
filters them as well. Never supply a [user account token](https://support.discord.com/hc/en-us/articles/115002192352-Automated-User-Accounts-Self-Bots).

* The ten-minute job validates page order, rank, ID uniqueness and types,
  with timeouts, pacing and a hard failure at the page cap. It rejects
  responses marked old, uses no stale fallback, and skips unlisted members.
  Offset pagination cannot guarantee a transactionally consistent view while
  scores change. Absence never means a zero balance. Check the source directly
  for unlisted members. `/bcs balance` is a fresh read with a guild cooldown.
* Each gift needs a stable event reference shared across retries. `gift`
  accepts signed nonzero adjustments through ±100. `giftcc` splits only
  positive prizes among selected recipients with caps of 40/35/30.
  `giftssc` uses 25/20/15. Negative requests require a fresh sufficient
  balance. Staff must check again at execution. A different reference denotes a different request.
* Codeforces payouts use one key per contest and award 30/25/20 or
  35/30/25/20/15 for Global or combined Div. 1 and 2. Rating publication
  triggers the same workflow as `/bcs contest_update`. The listener loads
  before polling starts, which requires READY and an available guild.
  Automatic prizes still require a configured rankup channel and a qualifying
  rankup report. For a missed contest, check payout history first. Supply the
  full Codeforces contest name on manual updates because the division and
  round label affect points and prizes. Use `contest_update2` to update standings
  only. VJudge SSC results update league points separately. XP milestones
  use one key per member and tier with 30/40/50 at levels 10/15/20.
  No historical payouts were imported.
* A moderator or admin reviews `/bcs pending` and claims a request with
  `/bcs claim number`. The SQLite queue enforces exclusive ownership and
  blocks overlapping claims for the same recipient. Only authorized human
  staff should use YAGPDB's own `/rep give` or `/rep take`, subject to the
  server's command settings, limits and cooldowns. Check recipient IDs,
  history and balances before each adjustment. Never copy a calculated
  absolute balance into a later write.
* After verifying every adjustment in YAGPDB, the claimant records
  `/bcs settle number paid:True`. Only a completely unpaid claim can be
  cancelled with False. A partial, timed-out or disputed payout stays
  claimed until staff reconcile it against the logs. Do not resubmit under
  another reference. The queue records a human attestation. It cannot
  verify a staff member's external actions or prevent manual duplicates.
  The paid state commits before a prize announcement. A failed notification
  may need manual reposting. Never repay to fix a notification.
* To recover a cancelled gift, contest or XP request, a moderator or admin
  must verify in YAGPDB that **no recipient** received an adjustment.
  Use `/bcs reopen number confirmed_unpaid:True` with the original number.
  The same request returns to pending. Review and claim it again before
  paying. The queue keeps both staff IDs and timestamps in `payout_reopens`.
  Paid requests cannot reopen. XP checkpoints advance when queued, so
  repeating a level check alone will not recover a cancelled request.
* Back up `data/db/payouts-<guild>.db` with the other databases. Keep one
  writer. On an abandoned claim, loss of the queue, restore or historical
  replay, freeze payments and audit YAGPDB history before recovery. A
  first-party ledger would require separate approval, a reconciled import,
  immutable adjustments with unique event keys, reconciliation and rollback.

## Rollout and acceptance

1. Use a dedicated test app and private guild with only Server Members
   enabled. Install with bot and applications.commands scopes. Grant View
   Channel, Send Messages, Embed Links, Attach Files, Manage Roles below
   the bot and Manage Channels for configured counters. Verify staff role
   names, including Bot Mod and Contest Manager. Use dedicated test roles,
   channel IDs, disposable data and a test-only Firestore project. A test
   guild with a production service account would still write production data.
2. Use Python 3.11–3.12, Poetry 2.2.1, the native packages in the
   [Dockerfile](../Dockerfile) and `poetry install --no-root`.
   Run `poetry run python -m pytest tests`. Supply a private
   `environment` from the template and a read-only mount for
   `therealbcs-firebase.json`. Remove obsolete selfbot configuration and
   revoke the old user session. Use a separate application for the test.
3. On that isolated instance run `bash run.sh --sync-guild-commands`.
   This replaces this app's command set in the configured guild. Verify
   READY and mask 3, command discovery, aliases, help, staff denials, command
   errors, buttons, reminders, handle verification and rank role changes.
   Test joins, offline leaves, university role edits and reconnects. Test
   league rankings and graphs with Cairo/Pango, duels and virtual contests.
   Use mock payout recipients and isolated provider data. Check retries,
   partial pages, failures, claim conflicts, channel updates and backups.
   Simulate a rating update at startup and check for one request after a
   reconnect. Cancel an unpaid test request, confirm only staff can reopen
   it, then verify that a paid test request stays closed.
4. [Codeforces now limits public regular standings](https://codeforces.com/apiHelp/methods#contest.standings)
   to official rows. Missing virtual rows pause finalization and leave
   registrations and ratings intact. The watcher warns once per affected
   contest per running session and retries every five minutes. Check with
   a mock feed that restoring the rows finalizes the VC exactly once.
   Do not promise automated rated VC
   results until an authoritative virtual standings source is available.
   Staff can use `/_unregistervc` for a participant after reviewing the case.
5. Before production, confirm the actual app, checkout, service launcher,
   data paths, backup and recovery plan. Review the [policy proposal](privacy-proposal.md).
   Obtain Discord approval for Guild Members, enable only that privileged
   toggle and obtain operator approval for rollout. Stop the previous writer,
   back up SQLite, Firestore and configuration, start the reviewed revision
   with the guild sync option once, then use `bash run.sh` on normal starts.
   Inspect READY, role changes, the pending queue and logs. On failure stop
   the writer and preserve the queue. Do not restart the legacy selfbot
   build or blindly restore over newer transactions.
