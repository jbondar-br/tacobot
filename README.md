# tacobot

Makes sure nobody in the tontine wastes a taco. Late each day it checks how many of your 5 HeyTaco tacos you've already given, then splits the rest across the other members on a rotating schedule. Everyone gives the same number and gets the same number back, and every pair trades the same amount over time.

Python 3.11+, standard library only.

## How it works

- **Tacos come from your own account.** HeyTaco only credits a taco to whoever posts the message, so the bot posts with each member's own Slack user token (`xoxp-…`). A bot token would just give the bot's tacos, and bots don't get any.
- **It only spends leftovers.** Before it posts, it searches your messages since local midnight and adds up what you've already spent (taco emoji × people mentioned, which is how HeyTaco charges you). If you're already at 5, it does nothing, so you can run it as often as you like.
- **It balances everyone.** Members sit in a ring sorted by Slack ID. Each day every giver uses the same ring offsets, so receipts come out exactly even, and the offsets move forward daily. With 6 members you tip everyone once a day. With 3, each person gets 2 or 3, and that flips the next day.
- **Dropping out works like a tontine.** Set `active = false` on a member and the survivors split that person's share.

## Setup

1. **Create the Slack app.** Go to api.slack.com/apps, choose *Create New App → From a manifest*, and paste `slack-app-manifest.yaml`. Your workspace admin may have to approve it.
2. **Get each member's token.** Under *Collaborators*, add each member. Each one opens *OAuth & Permissions*, clicks *Install to Workspace*, and copies the **User OAuth Token** shown there, which is theirs.
3. **Make sure HeyTaco is in the channel:** run `/invite @heytaco` in the tontine channel.
4. **Configure:** `cp tacobot.example.toml tacobot.toml`, then fill in the channel ID and each member's ID (Profile → ⋯ → Copy member ID). Also set a timezone for anyone who isn't on Pacific time.
5. **Check it:**
   ```sh
   python tacobot.py plan                                            # today's matrix, no Slack calls
   TACOBOT_TOKEN=xoxp-... python tacobot.py give --as U123 --dry-run
   TACOBOT_TOKEN=xoxp-... python tacobot.py give --as U123          # one real run, then check HeyTaco credited it
   ```

## Running it daily

Choose one of these:

- **Each person runs it for themselves (recommended).** Nobody has to hand over their token. Add a cron line on any machine that's always on:
  ```
  45 16 * * 1-5  cd ~/tacobot && TACOBOT_TOKEN=xoxp-... python3 tacobot.py give --as U123
  ```
- **One runner for everyone.** Put all the tokens in one secret, `TACOBOT_TOKENS='{"U123":"xoxp-...", ...}'`, and run `give --all --not-before 17:00` every hour. `examples/github-actions-tacobot.yml` is a GitHub Actions version of this (copy it into `.github/workflows/` and commit a filled-in `tacobot.toml`). The catch is that one place now holds everyone's user token, and each token can post as that person and search their messages.

`--not-before 17:00` gives you the workday to hand out tacos yourself, and the bot spends what's left. `--no-check` skips the search and spends the full limit; use it if you didn't grant `search:read`.

## Caveats

- **Taco reactions aren't counted.** The leftover check only reads messages. If you also gave tacos by emoji reaction, the bot may go over your limit. HeyTaco would then refuse the extra tacos and tell you you're out, which is noisy but harmless.
- **Search can lag.** Slack's search index can be a minute or two behind, so don't schedule the bot right after you give tacos by hand.
- **Messages show the app name.** Slack adds a small "sent using tacobot" note under messages posted with a user token. As far as I know, HeyTaco reads them like any other message. Do the single real run in step 5 to confirm before you automate it.
- **HeyTaco limits are per person.** If an admin changed someone's daily limit, set `daily_limit` for that member.
