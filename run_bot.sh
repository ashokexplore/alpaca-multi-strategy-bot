#!/bin/zsh
# Called by cron on weekdays, twice in the last 90 minutes before the US close
# (two runs cover daylight-saving changes when your clock is not on ET).
# The bot itself decides whether it's inside the last 35 minutes before the
# close; outside that window it just logs and exits.
cd "$(dirname "$0")" || exit 1
mkdir -p logs
echo "--- cron run $(date '+%Y-%m-%d %H:%M:%S %Z') ---" >> logs/cron.log
.venv/bin/python bot.py "$@" >> logs/cron.log 2>&1
