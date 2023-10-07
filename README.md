# DirPulse v1.6

**بسم الله الرحمن الرحيم**

*The heartbeat of your directories.*

DirPulse is a real-time local and remote directory monitoring dashboard. Built with Python (FastAPI) and a single-page web frontend, it provides live filesystem event tracking, D3.js visualizations, anomaly detection, automation triggers, SSH remote browsing, and 6 Islamic-inspired themes.

---

## Features

### Core Monitoring
- Watch multiple local directories simultaneously with `watchdog`
- Pin individual files for force-monitoring
- Real-time WebSocket push — changes appear instantly
- Auto-refresh with configurable interval (5s to 5m)
- Toast notifications for every filesystem event

### Views (9 tabs per directory)
- **Tree** — collapsible nested directory tree, double-click files to diff
- **Table** — sortable flat file list with search/filter
- **Log** — per-directory event history with type filters (add/del/mod/mov)
- **Diff** — side-by-side text file comparison with color-coded changes
- **Tail** — live file content streaming via WebSocket (like `tail -f`)
- **🕔 Time-Travel** — scrub through directory snapshots, auto-taken every 60s
- **🔥 Heatmap** — activity frequency grid per subdirectory
- **💾 Disk Usage** — interactive D3.js sunburst chart of space consumption
- **📈 Lifecycle** — stacked bar timeline of events + most active files ranking

### Intelligence
- **Anomaly detection** — large files, rapid deletions, event storms, binary in text dirs, suspicious extensions
- **Real-time alerts** — severity levels (critical/warning/info), badge count, toast notifications
- **Configurable thresholds** — adjust sensitivity via API

### Automation
- **Triggers** — glob pattern rules with shell commands
- **Environment variables** — `$DIRPULSE_FILE`, `$DIRPULSE_EVENT`, `$DIRPULSE_FILENAME`
- **Toggle on/off**, delete, fire logging

### Remote (SSH)
- **SSH connection manager** — password or SSH key authentication
- **Remote filesystem browsing** — navigate via SFTP
- **Remote file tail** — view last N lines of remote files
- **Remote disk usage** — query via `du`
- **Monitored remote directories** — pinned to sidebar

### UI
- 6 Islamic-inspired themes (2 light, 4 dark)
- Bismillah (بسم الله الرحمن الرحيم) always centered at top
- Clean, modern, minimal — no ornamental decorations
- Collapsible sidebar (Ctrl+B)
- Global search (press /)
- Manual refresh (press R)
- Loading indicators
- Responsive layout

---

## Quick Start

```bash
# Interactive menu (recommended)
chmod +x dirpulse.sh
./dirpulse.sh

# Or CLI mode
./dirpulse.sh --install      # Install dependencies
./dirpulse.sh --start        # Start on port 8000
./dirpulse.sh --start 9000   # Start on custom port
./dirpulse.sh --status       # Check status
./dirpulse.sh --stop         # Stop server

# Or manually
cd backend
pip install -r requirements.txt
python server.py
```

Open **http://localhost:8000** in your browser.

### Launch Script Menu

Run `./dirpulse.sh` with no arguments for the interactive menu:

```
1) Check system & dependencies
2) Install dependencies
3) Launch DirPulse
4) Stop DirPulse
5) Status & info
6) Open in browser
7) Documentation
8) Configuration
9) Uninstall / cleanup
0) Exit
```

---

## Project Structure

```
DirPulse/
├── dirpulse.sh              # Launch script with interactive menu
├── backend/
│   ├── server.py           # FastAPI server (1,500+ lines)
│   └── requirements.txt    # Python dependencies
├── frontend/
│   └── index.html          # Single-page web app (90KB)
├── docs/
│   ├── FAQ.html            # Frequently asked questions
│   ├── TUTORIAL.html       # Step-by-step guide
│   └── HELP.html           # Feature reference & API docs
├── README.md
└── plan.md
```

---

## Themes

| Theme | Style |
|-------|-------|
| Alhambra Sand | Light — warm cream, soft gold, terracotta |
| Andalus Sky | Light — off-white, light blue, teal |
| Medina Night | Dark — deep navy, gold highlights |
| Kaaba Black | Dark — pure black, emerald green |
| Cordoba Dusk | Dark — dark plum, warm amber |
| Fez Twilight | Dark — charcoal, burnt orange, copper |

---

## Keyboard Shortcuts

| Key | Action |
|-----|--------|
| / | Focus search bar |
| R | Refresh all |
| Ctrl+B | Toggle sidebar |
| Escape | Close modals |
| Enter | Submit modal forms |

---

## Requirements

- Python 3.9+
- `paramiko` (optional, for SSH features)
- Modern web browser
- D3.js v7 (loaded from CDN for visualizations)

---

## Version History

| Version | Phase | Description |
|---------|-------|-------------|
| v1.0 | 1 | Foundation — backend, UI shell, tree/table, themes |
| v1.1 | 2 | Real-time WebSocket, auto-refresh, search, toasts |
| v1.2 | 3 | Diff panel, live tail, time-travel snapshots |
| v1.3 | 4 | D3.js heatmap, sunburst chart, lifecycle timeline |
| v1.4 | 5 | Anomaly detection, alerts, automation triggers |
| v1.5 | 6 | SSH remote monitoring, SFTP browsing |
| v1.6 | 7 | Polish, keyboard shortcuts, loading states, final docs |

---

## License

MIT

---

*DirPulse — The heartbeat of your directories.*
