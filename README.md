# TLE

TLE is a Discord bot centered around Competitive Programming.

## Features

The features of the bot are split into a number of cogs, each handling their own set of commands.

### Codeforces cogs

- **Codeforces** Commands that can recommend problems or contests to users, taking their rating into account.
- **Contests** Shows details of upcoming/running contests.
- **Graphs** Plots various data gathered from Codeforces, e.g. rating distributions and user problem statistics.
- **Handles** Gets or sets information about a specific user's Codeforces handle, or shows a list of Codeforces handles.

### BCS commands

Use `/help` for the command list and `/help command:handle` for a group.
Use Discord's slash picker for typed users, roles and numbers. Enter lists in
a single option separated by spaces. Quote multi-word countries or tags.
Use `others` for additional member IDs or mentions and `additional` for
extra reminder times in minutes.

## Installation

For a local run with synthetic data and no credentials, use
[Docker staging](Docker.md#local-staging).

Read the [recovery and rollout checklist](docs/recovery.md) before connecting.
Use a dedicated bot application, Python 3.11 or 3.12 and Poetry 2.2.1.
The [container](Docker.md) includes native Cairo, Pango and font dependencies.
On Debian, install the system packages listed in the Dockerfile plus Python
development headers, then run `poetry install --no-root`. Copy
`environment.template` to `environment`, configure the guild and mount a
matching Firestore credential. Register this guild's commands once with
`bash run.sh --sync-guild-commands`. Use `bash run.sh` for subsequent starts.

### Notes

- In order to run admin-only commands, you need to have the `Admin` role, which needs to be created in your Discord server and assign it to yourself/other administrators.
- In order to prevent the bot suggesting an author's problems to the author, a python file needs to be run (since this can not be done through the Codeforces API) which will save the authors for specific contests to a file. To do this run `python extra/scrape_cf_contest_writers.py` which will generate a JSON file that should be placed in the `data/misc/` folder.
- In order to display CJK (East Asian) characters for usernames, we need appropriate fonts. Their size is ~36MB, so we don't keep in the repo itself and it is gitignored. They will be downloaded automatically when the bot is run if not already present.
- One of the bot's features is to assign roles to users based on their rating on Codeforces. In order for this functionality to work properly, the following roles need to exist in your Discord server
  - Newbie
  - Pupil
  - Specialist
  - Expert
  - Candidate Master
  - Master
  - International Master
  - Grandmaster
  - International Grandmaster
  - Legendary Grandmaster
- One of the bot's commands require problemsets to be cached. Run `/cache problemsets contest_id:all` at the very first time the bot is used. The command may take around 10 minutes to run.

## Contributing

Pull requests are welcome. For major changes please open an issue first to discuss what you would like to change.

Before submitting your PR, consider running some code formatter on the lines you touched or added. This will help reduce the time spent on fixing small styling issues in code review. Good options are [yapf](https://github.com/google/yapf) or [autopep8](https://github.com/hhatto/autopep8) which likely can be integrated into your favorite editor.

Please refrain from formatting the whole file if you just change some small part of it. If you feel the need to tidy up some particularly egregious code, then do that in a separate PR.

## License

[MIT](https://choosealicense.com/licenses/mit/)
