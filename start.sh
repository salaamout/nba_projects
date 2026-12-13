#!/usr/bin/env bash
# start.sh — one-step setup & launch for K.Y.L.E. NBA Stats
set -e

VENV_DIR=".venv"
PORT=5000

# 0. Kill any process already using port 5000
if lsof -ti ":$PORT" &>/dev/null; then
    echo "Stopping existing process on port $PORT..."
    lsof -ti ":$PORT" | xargs kill -9
    sleep 1
fi

# 1. Create virtual environment if it doesn't exist
if [ ! -d "$VENV_DIR" ]; then
    echo "Creating virtual environment..."
    python3 -m venv "$VENV_DIR"
fi

# 2. Install / update dependencies
echo "Installing dependencies..."
"$VENV_DIR/bin/pip" install -q -r requirements.txt

# 3. Back up database to Google Drive (non-blocking — warns loudly on failure)
echo "Running backup..."
if ! "$VENV_DIR/bin/python" scripts/backup.py; then
    echo ""
    echo "⚠️  WARNING: Google Drive backup FAILED. The watch log can't be re-scraped."
    echo "    Diagnose with: $VENV_DIR/bin/python scripts/backup.py --check"
    echo ""
fi

# 4. Start the app (db is initialised automatically inside app.py)
echo "Starting app at http://127.0.0.1:5000"
if command -v tailscale &>/dev/null; then
    TS_URL=$(tailscale serve status 2>/dev/null | grep -o 'https://[^ ]*' | head -1 || true)
    if [ -n "$TS_URL" ]; then echo "Phone access: $TS_URL"; fi
fi
"$VENV_DIR/bin/python" app.py
