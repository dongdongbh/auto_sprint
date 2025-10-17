# Auto Sprint Rotation Guide

This repository ships `manage_sprint_transition.py`, a helper that closes the current active sprint on your Jira board and immediately starts the next sprint. Follow the steps below before enrolling it in automation.

## 1. Prerequisites
- Python 3.10+ with `requests` installed (see project `requirements.txt` or `pip install requests` inside your venv).
- Jira Software project with an active Scrum board and at least one sprint already created.
- Personal Jira API token: open https://id.atlassian.com/manage-profile/security/api-tokens, click **Create API token**, name it, and copy the generated value. Store it somewhere secure—you cannot retrieve it again.

## 2. Environment Configuration
1. Activate your virtual environment and export credentials:
   ```bash
   export JIRA_EMAIL="netid@syr.edu"
   export JIRA_API_KEY="paste-your-api-token"
   # optional quality-of-life overrides:
   export JIRA_BOARD_ID="1"                 # board id from the URL .../boards/1
   export JIRA_PROJECT_KEY="SCRUM"          # defaults to SCRUM
   export SPRINT_DURATION_DAYS="7"          # defaults to one week
   ```
2. Run a dry test:
   ```bash
   python manage_sprint_transition.py
   ```
   The script prints the detected active sprint, closes it (keeping the existing start/end dates when possible), creates the next sprint if missing, and starts the new sprint with the configured duration.

## 3. Scheduling With Cron
1. Create a wrapper so the cron environment loads your venv and env vars. Example `~/bin/run_sprint_rotation.sh`:
   ```bash
   #!/usr/bin/env bash
   source /home/you/grading/.venv/bin/activate
   export JIRA_EMAIL="netid@syr.edu"
   export JIRA_API_KEY="paste-your-api-token"
   export JIRA_BOARD_ID="1"
   python /home/you/grading/manage_sprint_transition.py >> /home/you/grading/logs/sprint_rotation.log 2>&1
   ```
   `chmod +x` the script and keep the API key in a secure location (for example `pass` or `aws secretsmanager`).
2. Add a cron entry (close every Tuesday at 11:55 PM):
   ```
   55 23 * * TUE /home/you/bin/run_sprint_rotation.sh
   ```
   Confirm with `crontab -l`. The log file lets you monitor successful runs.

## 4. Operational Tips
- Rotate the API token if someone leaves the team.
- Update `SPRINT_DURATION_DAYS` when your cadence changes.
- If the script ever reports “No active sprint detected,” manually start Sprint 1 in Jira and re-run the command—automation assumes one active sprint exists.
- Keep the repository up to date so bug fixes (such as board discovery tweaks) propagate to your automation job.
