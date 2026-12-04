#!/bin/zsh
# Double-click to scan an area. Asks where and how far, then opens the report.
# The first run sets everything up (takes a few minutes).
cd "$(dirname "$0")"

echo "Restaurant site scanner"
echo "-----------------------"

if [[ ! -x .venv/bin/python ]]; then
  echo "First run: installing what the scanner needs..."
  python3 -m venv .venv || { echo "Python 3 is required: install it from python.org"; read "?Press Enter to close."; exit 1; }
  .venv/bin/pip install -q --upgrade pip
  .venv/bin/pip install -q -r requirements.txt && .venv/bin/python -m playwright install chromium
  echo
fi

if [[ ! -f .env ]] || ! grep -q "GOOGLE_PLACES_API_KEY=." .env; then
  read "key?Paste your Google Places API key (or press Enter to use free OpenStreetMap data): "
  [[ -n "$key" ]] && echo "GOOGLE_PLACES_API_KEY=$key" > .env
fi

read "where?Area to scan (e.g. Arcadia, CA): "
read "miles?Radius in miles [1]: "
miles=${miles:-1}
read "only?Only show restaurants with NO website? (y/N): "

args=(--location "$where" --radius "$miles")
[[ "$only" == [yY]* ]] && args+=(--only no-site)

slug=$(echo "$where" | tr '[:upper:]' '[:lower:]' | sed -E 's/[^a-z0-9]+/-/g; s/^-|-$//g' | cut -c1-50)
out="reports/${slug}-$(date +%Y%m%d)"

.venv/bin/python -W ignore scan.py "${args[@]}" --out "$out"
[[ -f "$out/report.html" ]] && open "$out/report.html"
echo
read "?Press Enter to close."
