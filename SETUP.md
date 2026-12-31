# Set up your own copy

Cashflow runs on your own computer and keeps your data there. It is developed on macOS.
Linux is untested, the background service is macOS only, and Windows is not supported as written.

## You need

- Python 3.9 or newer
- Node.js 18 or newer
- Git

## Install

    git clone https://github.com/travhow99/cashflow.git
    cd cashflow
    (cd backend && python3 -m venv .venv && .venv/bin/pip install -r requirements.txt)
    ./run.sh

`run.sh` installs and builds the web UI, then starts the app. Open http://localhost:8000.
The database is created on first start in `data/`. Press Ctrl-C to stop.

## First steps in the app

1. **Accounts**: add your checking, savings, cards and loans with their current balances.
2. **Import**: export a CSV, OFX or QFX file from your bank and drop it in.
3. **Plan**: add your paychecks and bills so the forecast has something to work with.
4. **Budget** and **Goals**: optional.

## Optional

- **Run in the background (macOS):** `service/install-service.sh`. Remove it with `service/uninstall-service.sh`.
- **Use from a phone on the same Wi-Fi:** set a passcode in **Settings**, then open the address `run.sh` prints.
  It is plain HTTP, so don't expose it to the internet.
- **Two people:** give each a passcode and name in **Settings**, then set *Belongs to* on each account.
- **Automatic bank sync:** get a [SimpleFIN Bridge](https://beta-bridge.simplefin.org/) setup token
  (a paid service) and paste it in **Banks**. Check that your banks are listed before paying.
- **AI features:** install and sign in to the `claude` or `codex` CLI, or run Ollama. Then pick it in the **AI** tab.
  Payee names, amounts and dates are sent to whichever provider you choose; Ollama stays on your machine.

## Your data

`data/` holds your database and encryption key, and `backups/` holds copies of the database.
Both are in `.gitignore`. Never commit or share them.
