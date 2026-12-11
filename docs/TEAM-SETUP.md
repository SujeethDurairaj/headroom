# Setting up headroom on your laptop

Hi! We're putting together one team dashboard that shows how much of our Claude plans we're each using. That way we can spot who's about to hit a limit and who has room to spare. Setup takes about 2 minutes.

## What gets shared

**Shared with the team:**
- Your 5-hour and weekly Claude limit usage, as percentages
- When your limits reset
- Token counts and estimated cost (only if you turn on telemetry in step 3)

**Never shared:**
- Your prompts, your code, file names, project names or anything you type

## Steps

You need Python 3, which is already on most Macs and Linux machines. Check with `python3 --version`.

1. **Get these 3 things from Sujeeth:**
   - the `agent` folder (or access to the repo)
   - the server address
   - the team token
2. **Pick your short name:** lowercase, no spaces, e.g. `priya`. Tell Sujeeth so he can add it to the roster.
3. **Run this in a terminal** inside the `agent` folder:

   ```bash
   python3 install.py \
     --server https://SERVER_ADDRESS \
     --token TEAM_TOKEN \
     --member yourname \
     --telemetry https://SERVER_ADDRESS
   ```

   You can leave out the `--telemetry` line if you only want to share limit percentages.
4. **Restart Claude Code.** After Claude's first reply, you'll see something like this at the bottom:

   ```
   5h 24% (resets 1h59m) | week 41% (resets Tue 22:39)
   ```

   Your status line is now on the team dashboard too.

## Good to know

- If you already had a custom status line, it keeps working. headroom's numbers are added after it.
- Your settings file is backed up before anything changes. Look for `~/.claude/settings.json.bak-...`.
- **To remove headroom completely:** run `python3 install.py --uninstall` and restart Claude Code.
- Keep the team token private, and don't commit it to Git.
