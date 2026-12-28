# Operator notes

- One cycle per run: `python3 python/main.py` (dry-run unless LIVE=1).
- Required env for live runs: CT_API_KEY, RACE_COMMIT8. Optional:
  STATE_PATH, PREDICTED_API_URL.
- Cron every 6 hours during the race window; the bot itself decides
  whether a new set may open (max two sets, none after 2027-01-03 UTC).
- Hard stop at $97,000 equity flattens and halts; delete the state file's
  halted flag only by hand, never automatically.
- Never commit the agent API key or the claim code.
