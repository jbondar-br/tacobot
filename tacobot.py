#!/usr/bin/env python3
"""tacobot: spend the tontine's daily HeyTaco tacos on each other, evenly.

HeyTaco rules this is built around:
  * each person gets N tacos/day (default 5); unused ones vanish at midnight
    in that person's own timezone
  * a taco is "<@user> ... :taco:" posted BY the giver, so the bot posts with
    each giver's own Slack *user* token (xoxp-...), never a bot token
  * one message with k mentions and c tacos costs the giver k*c tacos
  * edited messages are ignored, so we never edit

Allocation: members are sorted by Slack ID into a ring. On a given day every
giver uses the same list of ring offsets (1..n-1), so every member receives
exactly as many tacos as each giver sends. The offsets advance each day, so
over n-1 slots every pair of members trades the same number of tacos.

Default behaviour is "sweep leftovers": before posting, the bot searches the
giver's messages since local midnight, counts tacos already given (by hand,
anywhere), and only spends what's left. Running it twice is a no-op.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import random
import re
import sys
import time
import tomllib
import urllib.parse
import urllib.request
from collections import Counter, defaultdict
from dataclasses import dataclass
from zoneinfo import ZoneInfo

SLACK_API = "https://slack.com/api/"
ROTATION_EPOCH = dt.date(2026, 1, 1)
MENTION_RE = re.compile(r"<@([UW][A-Z0-9]+)(?:\|[^>]*)?>")


# --------------------------------------------------------------------------- config


@dataclass(frozen=True)
class Member:
    name: str
    slack_id: str
    timezone: str
    daily_limit: int


@dataclass(frozen=True)
class Config:
    channel: str
    emoji: str
    default_limit: int
    members: tuple[Member, ...]
    thanks: tuple[str, ...]

    def member(self, slack_id: str) -> Member:
        for m in self.members:
            if m.slack_id == slack_id:
                return m
        raise SystemExit(f"{slack_id} is not an active member in the config")


def load_config(path: str) -> Config:
    with open(path, "rb") as f:
        raw = tomllib.load(f)

    emoji = raw.get("emoji", "taco").strip(":")
    default_limit = int(raw.get("daily_limit", 5))
    default_tz = raw.get("timezone", "America/Los_Angeles")

    members = []
    for m in raw["members"]:
        if not m.get("active", True):
            continue  # dropped out of the tontine; survivors split their share
        members.append(
            Member(
                name=m["name"],
                slack_id=m["slack_id"],
                timezone=m.get("timezone", default_tz),
                daily_limit=int(m.get("daily_limit", default_limit)),
            )
        )
    ids = [m.slack_id for m in members]
    if len(set(ids)) != len(ids):
        raise SystemExit("duplicate slack_id in members")
    for m in members:
        ZoneInfo(m.timezone)  # fail fast on typos

    thanks = tuple(raw.get("thanks", ["thanks for being in the tontine"]))
    for line in thanks:
        if f":{emoji}:" in line or MENTION_RE.search(line):
            raise SystemExit(f"thanks line must not contain :{emoji}: or mentions: {line!r}")

    return Config(
        channel=raw["channel"],
        emoji=emoji,
        default_limit=default_limit,
        members=tuple(members),
        thanks=thanks,
    )


# ----------------------------------------------------------------------- allocation


def allocate(
    member_ids: list[str], giver: str, day: dt.date, budget: int, slots_per_day: int
) -> Counter[str]:
    """Return {recipient_id: tacos} for one giver on one day.

    Every giver with the same budget uses the same offsets, so recipients
    receive exactly `budget` each. `slots_per_day` (the group's default
    limit) advances the starting offset daily so pairings rotate.
    """
    ring = sorted(member_ids)
    n = len(ring)
    out: Counter[str] = Counter()
    if n < 2 or budget <= 0:
        return out
    me = ring.index(giver)
    start = ((day - ROTATION_EPOCH).days * slots_per_day) % (n - 1)
    for k in range(budget):
        offset = (start + k) % (n - 1) + 1  # 1..n-1, never self
        out[ring[(me + offset) % n]] += 1
    return out


def build_messages(cfg: Config, giver: str, alloc: Counter[str], day: dt.date) -> list[str]:
    """One message per distinct taco count, since each mention gets the full count."""
    by_count: dict[int, list[str]] = defaultdict(list)
    for rid, c in sorted(alloc.items()):
        by_count[c].append(rid)
    rng = random.Random(f"{day.isoformat()}:{giver}")
    msgs = []
    for count in sorted(by_count, reverse=True):
        mentions = " ".join(f"<@{r}>" for r in by_count[count])
        tacos = " ".join([f":{cfg.emoji}:"] * count)
        msgs.append(f"{mentions} {rng.choice(cfg.thanks)} {tacos}")
    return msgs


def message_cost(text: str, giver: str, emoji: str) -> int:
    """Tacos a message spends under HeyTaco rules: (#taco emoji) x (#people mentioned)."""
    n_tacos = text.count(f":{emoji}:")
    recipients = set(MENTION_RE.findall(text)) - {giver}
    return n_tacos * len(recipients) if n_tacos and recipients else 0


# ---------------------------------------------------------------------------- slack


class SlackError(RuntimeError):
    pass


def slack(token: str, method: str, **params) -> dict:
    data = urllib.parse.urlencode({k: v for k, v in params.items() if v is not None}).encode()
    req = urllib.request.Request(
        SLACK_API + method, data=data, headers={"Authorization": f"Bearer {token}"}
    )
    for attempt in range(5):
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                body = json.load(resp)
        except urllib.error.HTTPError as e:
            if e.code == 429:
                time.sleep(int(e.headers.get("Retry-After", "5")))
                continue
            raise
        if body.get("ok"):
            return body
        if body.get("error") == "ratelimited":
            time.sleep(5 * (attempt + 1))
            continue
        raise SlackError(f"{method}: {body.get('error')}")
    raise SlackError(f"{method}: still rate limited after retries")


def tacos_given_today(token: str, member: Member, emoji: str) -> int:
    """Sum taco cost of everything the member posted since local midnight."""
    tz = ZoneInfo(member.timezone)
    now = dt.datetime.now(tz)
    midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
    # Slack's after: is exclusive and date-only; go back 2 days and filter by ts.
    after = (now.date() - dt.timedelta(days=2)).isoformat()
    spent, page = 0, 1
    while True:
        res = slack(
            token,
            "search.messages",
            query=f"from:<@{member.slack_id}> after:{after}",
            sort="timestamp",
            sort_dir="desc",
            count=100,
            page=page,
        )
        matches = res["messages"]["matches"]
        for msg in matches:
            if float(msg["ts"]) < midnight.timestamp():
                return spent  # sorted newest first, so we're done
            spent += message_cost(msg.get("text", ""), member.slack_id, emoji)
        paging = res["messages"].get("paging", {})
        if not matches or page >= paging.get("pages", 1) or page >= 10:
            return spent
        page += 1


# ------------------------------------------------------------------------- commands


def local_today(member: Member) -> dt.date:
    return dt.datetime.now(ZoneInfo(member.timezone)).date()


def resolve_token(slack_id: str) -> str | None:
    blob = os.environ.get("TACOBOT_TOKENS")
    if blob:
        tok = json.loads(blob).get(slack_id)
        if tok:
            return tok
    return os.environ.get(f"TACOBOT_TOKEN_{slack_id}") or None


def give_for(cfg: Config, member: Member, token: str, args) -> None:
    tag = f"[{member.name}]"
    now = dt.datetime.now(ZoneInfo(member.timezone))
    if args.not_before and now.strftime("%H:%M") < args.not_before:
        print(f"{tag} {now:%H:%M} local is before {args.not_before}; skipping")
        return

    if not args.dry_run:
        who = slack(token, "auth.test")["user_id"]
        if who != member.slack_id:
            raise SystemExit(f"{tag} token belongs to {who}, not {member.slack_id}; refusing")

    day = args.date or local_today(member)
    if args.no_check:
        budget = member.daily_limit
    else:
        spent = tacos_given_today(token, member, cfg.emoji)
        budget = max(0, member.daily_limit - spent)
        print(f"{tag} already gave {spent} today, {budget} left")
    if budget == 0:
        return

    alloc = allocate([m.slack_id for m in cfg.members], member.slack_id, day, budget, cfg.default_limit)
    for text in build_messages(cfg, member.slack_id, alloc, day):
        print(f"{tag} {'(dry run) ' if args.dry_run else ''}{text}")
        if not args.dry_run:
            slack(token, "chat.postMessage", channel=cfg.channel, text=text, unfurl_links="false")
            time.sleep(1.2)  # stay under chat.postMessage's ~1/sec limit


def cmd_give(cfg: Config, args) -> None:
    if args.all:
        targets = list(cfg.members)
    else:
        targets = [cfg.member(args.as_id)]

    failures = 0
    for m in targets:
        token = resolve_token(m.slack_id) or (os.environ.get("TACOBOT_TOKEN") if not args.all else None)
        if not token and not args.dry_run:
            print(f"[{m.name}] no token (TACOBOT_TOKEN_{m.slack_id} / TACOBOT_TOKENS); skipping")
            continue
        try:
            if args.dry_run and not token:
                args.no_check = True
            give_for(cfg, m, token or "", args)
        except SlackError as e:
            failures += 1
            print(f"[{m.name}] slack error: {e}", file=sys.stderr)
    if failures:
        sys.exit(1)


def cmd_plan(cfg: Config, args) -> None:
    ids = [m.slack_id for m in cfg.members]
    names = {m.slack_id: m.name for m in cfg.members}
    received: Counter[str] = Counter()
    for m in cfg.members:
        day = args.date or local_today(m)
        alloc = allocate(ids, m.slack_id, day, m.daily_limit, cfg.default_limit)
        received.update(alloc)
        gives = ", ".join(f"{names[r]} x{c}" for r, c in sorted(alloc.items(), key=lambda x: names[x[0]]))
        print(f"{m.name:>16} -> {gives}")
    print("\nreceived:", ", ".join(f"{names[i]} {received[i]}" for i in ids))


def parse_date(s: str) -> dt.date:
    return dt.date.fromisoformat(s)


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--config", default=os.environ.get("TACOBOT_CONFIG", "tacobot.toml"))
    sub = p.add_subparsers(dest="cmd", required=True)

    plan = sub.add_parser("plan", help="print who gives whom today (no Slack calls)")
    plan.add_argument("--date", type=parse_date)

    give = sub.add_parser("give", help="post the tacos")
    who = give.add_mutually_exclusive_group(required=True)
    who.add_argument("--as", dest="as_id", metavar="SLACK_ID", help="give as one member")
    who.add_argument("--all", action="store_true", help="give for every member with a token")
    give.add_argument("--dry-run", action="store_true", help="print, don't post")
    give.add_argument("--no-check", action="store_true",
                      help="skip the already-given search and spend the full limit")
    give.add_argument("--not-before", metavar="HH:MM",
                      help="do nothing until this local time (lets you hand out tacos manually first)")
    give.add_argument("--date", type=parse_date, help="override rotation day (testing)")

    args = p.parse_args(argv)
    cfg = load_config(args.config)
    {"plan": cmd_plan, "give": cmd_give}[args.cmd](cfg, args)


if __name__ == "__main__":
    main()
