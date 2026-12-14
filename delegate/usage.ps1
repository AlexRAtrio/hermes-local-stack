# Token-savings report for delegated tasks (they run, and are recorded, inside hermes-box).
#   .\usage.ps1            every task
#   .\usage.ps1 --days 7   last 7 days
docker exec hermes-box /app/.venv/bin/python /app/usage.py @args
