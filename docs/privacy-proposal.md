# Proposed privacy policy edits

The [published policy](https://therealbcs.com/privacy) dated 13 August 2026
is served by a separate website. This checkout contains the API and bot.
Apply the following wording when this version is running. Update the date
on publication. Keep sections 1, 2.4, 8, 9 and 10 subject to confirmation
by the website operator.

## 2.1 Discord account and membership data

Our bot receives the server membership list and updates when people join,
leave or change their profile or roles. We use Discord IDs, usernames,
membership status and server roles to manage linked handles, rankings,
university affiliations, permissions and rewards. We may create a league
record based on your university role even if you never run a command.
We do not request your presence, activity status or direct messages.

## 2.2 Competitive programming and rewards

You can link Codeforces and VJudge handles. Authorized staff can also set
or remove links. We cache public Codeforces information including name,
handle, location, organization, photo URL, rating, maximum rating and
contest activity. We keep challenge history, duel results, virtual contest
registrations and ratings, league results, server reminder settings and
role subscriptions. We read MEE6 levels and YAGPDB reputation, keep level
records and daily Bytecoin balance snapshots, and assign tier roles.
Payout records contain an event reference, title, recipient IDs, adjustments,
requester and operator IDs, timestamps, status and prize winners’ handles
and ranks. When staff reopen a cancelled request, we keep the staff IDs
and timestamps of both actions. Authorized staff carry out reputation
changes in YAGPDB.

## 2.3 Commands and messages

We receive the slash commands and button clicks you submit to the bot,
including the selected options, your Discord account, the server and the
channel. We use these inputs to answer requests and update the records
described above. Some responses, standings, role mentions and prize
announcements are visible to other members. The bot does not subscribe
to chat messages, read YAGPDB replies, monitor reactions for highlights
or copy new posts to a starboard. Old highlights and message IDs may still
exist. The bot does not forward your original command text or a message
link when reporting a command failure.

## 3. Why we collect it

We use this information to link accounts, restore current rank roles on
rejoin, keep active handle lists accurate, recommend problems and contests,
deliver reminders, run competitions, calculate standings, manage XP and
Bytecoin roles, coordinate staff payouts and prevent duplicate requests.
We also publish community and university standings and diagnose failures.

## 4. Storage and visibility

BCS uses Google Firestore and volunteer-operated servers. Local files
include SQLite databases, settings, caches, operational logs and daily
reputation backups. Logs may contain identifiers, public handles and
service errors. A private Discord log channel may receive error categories
and command names. Staff also receive payout notifications. The website
and its public API can display Discord IDs, usernames, university
affiliations, linked handles, ratings, standings and competition history.
A university role alone can put you on a published list.

## 5. Third parties

We do not sell or rent your data. Discord provides server and interaction
data and hosts messages and roles. Google Firestore hosts competition,
handle and level records. We query Codeforces using public handles and
contest IDs, read VJudge contest results, and obtain contest schedules
from CLIST. We use MEE6 and YAGPDB leaderboard data for levels,
reputation and rewards. Authorized staff use YAGPDB to change reputation.
These services apply their own privacy and retention policies.

## 6. Your choices and deletion

You can choose whether to link a handle or use slash commands. Membership,
role changes, public leaderboards and contest results may still be
processed if you never use a command. Ask a moderator to unlink a handle
or remove a historical highlight. Leaving marks your linked handle
inactive on current server lists. It does not erase previous results,
league profiles, backups or third-party data.

For full deletion, open a ticket or contact a moderator through the
channels in section 10. We will delete your stored BCS records, including
leaderboard and league entries, within 30 days. We may need to confirm
your identity and resolve outstanding payout requests. For data held
independently by third-party services, contact those services directly.

## 7. Retention

We keep records for continuity of roles, competition history and reward
reconciliation until deletion is requested. The bot rotates its local
daily log and retains up to three rotated files. Database records, daily
reputation snapshots, reminder backups and historical Discord posts do
not have an automatic expiry in the bot. We handle deletion requests
manually.

## Operator checks before publication

The 30-day commitment above comes from the existing policy. The bot has
no comprehensive deletion command or automatic backup purge. Confirm that
staff can meet that deadline across SQLite, Firestore, published API
caches, payout records, backups and Discord posts. Address repopulation
from upstream leaderboards, restore procedures and reconciliation of
outstanding claims. If that process is unavailable, agree on the actual
deadline and procedure before publishing. The existing API also exposes
a separate reporting and apology feature. Confirm its live use, moderation
records, publication and deletion process with the website operator.
