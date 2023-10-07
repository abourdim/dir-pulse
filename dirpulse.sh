#!/usr/bin/env bash
# ═══════════════════════════════════════════════════════════════════════════════
#  DirPulse v1.6 — Launch Script
#  The heartbeat of your directories
# ═══════════════════════════════════════════════════════════════════════════════

set -e

# ─── Config ────────────────────────────────────────────────────────────────────

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BACKEND_DIR="$SCRIPT_DIR/backend"
FRONTEND_DIR="$SCRIPT_DIR/frontend"
DOCS_DIR="$SCRIPT_DIR/docs"
REQUIREMENTS="$BACKEND_DIR/requirements.txt"
SERVER="$BACKEND_DIR/server.py"
VENV_DIR="$SCRIPT_DIR/.venv"
PID_FILE="$SCRIPT_DIR/.dirpulse.pid"
LOG_FILE="$SCRIPT_DIR/.dirpulse.log"
DEFAULT_PORT=8000

# ─── Colors ────────────────────────────────────────────────────────────────────

RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
BLUE='\033[0;34m'
CYAN='\033[0;36m'
BOLD='\033[1m'
DIM='\033[2m'
NC='\033[0m' # No Color

# ─── Helpers ───────────────────────────────────────────────────────────────────

print_header() {
    clear
    echo -e "${CYAN}"
    echo "  ╔══════════════════════════════════════════════╗"
    echo "  ║                                              ║"
    echo "  ║        بسم الله الرحمن الرحيم                ║"
    echo "  ║                                              ║"
    echo "  ║   ░█▀▄░▀█▀░█▀▄░█▀█░█░█░█░░░█▀▀░█▀▀        ║"
    echo "  ║   ░█░█░░█░░█▀▄░█▀▀░█░█░█░░░▀▀█░█▀▀        ║"
    echo "  ║   ░▀▀░░▀▀▀░▀░▀░▀░░░▀▀▀░▀▀▀░▀▀▀░▀▀▀        ║"
    echo "  ║                                              ║"
    echo "  ║   v1.6 — The heartbeat of your directories   ║"
    echo "  ║                                              ║"
    echo "  ╚══════════════════════════════════════════════╝"
    echo -e "${NC}"
}

ok()   { echo -e "  ${GREEN}✔${NC} $1"; }
fail() { echo -e "  ${RED}✘${NC} $1"; }
warn() { echo -e "  ${YELLOW}⚠${NC} $1"; }
info() { echo -e "  ${BLUE}ℹ${NC} $1"; }
dim()  { echo -e "  ${DIM}$1${NC}"; }

press_enter() {
    echo ""
    echo -ne "  ${DIM}Press Enter to continue...${NC}"
    read -r
}

get_port() {
    local port
    echo -ne "  ${CYAN}Port${NC} [${DEFAULT_PORT}]: "
    read -r port
    port="${port:-$DEFAULT_PORT}"
    echo "$port"
}

get_python() {
    # Check for venv first
    if [ -f "$VENV_DIR/bin/python" ]; then
        echo "$VENV_DIR/bin/python"
        return
    fi
    # Then system python
    for cmd in python3 python; do
        if command -v "$cmd" &>/dev/null; then
            local ver
            ver=$("$cmd" --version 2>&1 | grep -oP '\d+\.\d+' | head -1)
            local major minor
            major=$(echo "$ver" | cut -d. -f1)
            minor=$(echo "$ver" | cut -d. -f2)
            if [ "$major" -ge 3 ] && [ "$minor" -ge 9 ]; then
                echo "$cmd"
                return
            fi
        fi
    done
    echo ""
}

get_pip() {
    if [ -f "$VENV_DIR/bin/pip" ]; then
        echo "$VENV_DIR/bin/pip"
        return
    fi
    for cmd in pip3 pip; do
        if command -v "$cmd" &>/dev/null; then
            echo "$cmd"
            return
        fi
    done
    echo ""
}

is_running() {
    if [ -f "$PID_FILE" ]; then
        local pid
        pid=$(cat "$PID_FILE")
        if kill -0 "$pid" 2>/dev/null; then
            return 0
        else
            rm -f "$PID_FILE"
        fi
    fi
    return 1
}

# ─── Menu Actions ──────────────────────────────────────────────────────────────

check_system() {
    print_header
    echo -e "  ${BOLD}System Diagnostics${NC}"
    echo "  ─────────────────────────────────────"
    echo ""

    # Python
    local py
    py=$(get_python)
    if [ -n "$py" ]; then
        local pyver
        pyver=$("$py" --version 2>&1)
        ok "Python: $pyver ($py)"
    else
        fail "Python 3.9+ not found"
    fi

    # Pip
    local pip_cmd
    pip_cmd=$(get_pip)
    if [ -n "$pip_cmd" ]; then
        local pipver
        pipver=$("$pip_cmd" --version 2>&1 | head -1)
        ok "pip: $pipver"
    else
        fail "pip not found"
    fi

    # Virtual environment
    if [ -d "$VENV_DIR" ]; then
        ok "Virtual environment: $VENV_DIR"
    else
        dim "Virtual environment: not created (optional)"
    fi

    # Dependencies
    echo ""
    echo -e "  ${BOLD}Python Packages${NC}"
    echo "  ─────────────────────────────────────"
    
    local all_ok=true
    while IFS= read -r line; do
        # Skip empty lines
        [ -z "$line" ] && continue
        # Extract package name (before >= or ==)
        local pkg
        pkg=$(echo "$line" | sed 's/[>=<\[].*//;s/\s//g')
        [ -z "$pkg" ] && continue
        if [ -n "$py" ]; then
            if "$py" -c "import $pkg" 2>/dev/null; then
                local ver
                ver=$("$py" -c "import $pkg; print(getattr($pkg, '__version__', '?'))" 2>/dev/null || echo "?")
                ok "$pkg ($ver)"
            else
                fail "$pkg — NOT INSTALLED"
                all_ok=false
            fi
        fi
    done < "$REQUIREMENTS"

    # paramiko special check (optional)
    if [ -n "$py" ]; then
        if "$py" -c "import paramiko" 2>/dev/null; then
            local pver
            pver=$("$py" -c "import paramiko; print(paramiko.__version__)" 2>/dev/null)
            ok "paramiko ($pver) — SSH support enabled"
        else
            warn "paramiko — not installed (SSH features disabled, optional)"
        fi
    fi

    # Files
    echo ""
    echo -e "  ${BOLD}Project Files${NC}"
    echo "  ─────────────────────────────────────"
    
    [ -f "$SERVER" ] && ok "Backend: server.py ($(wc -l < "$SERVER") lines)" || fail "Backend: server.py missing"
    [ -f "$FRONTEND_DIR/index.html" ] && ok "Frontend: index.html ($(du -h "$FRONTEND_DIR/index.html" | cut -f1))" || fail "Frontend: index.html missing"
    [ -f "$REQUIREMENTS" ] && ok "Requirements: requirements.txt" || fail "Requirements: missing"
    [ -d "$DOCS_DIR" ] && ok "Docs: $(ls "$DOCS_DIR"/*.html 2>/dev/null | wc -l) HTML files" || warn "Docs: directory missing"

    # Network
    echo ""
    echo -e "  ${BOLD}Network${NC}"
    echo "  ─────────────────────────────────────"
    
    if is_running; then
        local pid
        pid=$(cat "$PID_FILE")
        ok "DirPulse is RUNNING (PID: $pid)"
    else
        dim "DirPulse is not running"
    fi

    local port_check=${DEFAULT_PORT}
    if ss -tlnp 2>/dev/null | grep -q ":${port_check} " || netstat -tlnp 2>/dev/null | grep -q ":${port_check} "; then
        warn "Port $port_check is in use"
    else
        ok "Port $port_check is available"
    fi

    echo ""
    if [ "$all_ok" = true ] && [ -n "$py" ]; then
        echo -e "  ${GREEN}${BOLD}✔ System is ready to run DirPulse${NC}"
    else
        echo -e "  ${YELLOW}${BOLD}⚠ Some dependencies need to be installed (use option 2)${NC}"
    fi

    press_enter
}

install_deps() {
    print_header
    echo -e "  ${BOLD}Install Dependencies${NC}"
    echo "  ─────────────────────────────────────"
    echo ""

    # Ask about venv
    echo -ne "  ${CYAN}Create virtual environment?${NC} [Y/n]: "
    read -r use_venv
    use_venv="${use_venv:-Y}"

    if [[ "$use_venv" =~ ^[Yy] ]]; then
        local py
        py=$(get_python)
        if [ -z "$py" ]; then
            fail "Python 3.9+ not found. Please install Python first."
            press_enter
            return
        fi

        if [ -d "$VENV_DIR" ]; then
            warn "Virtual environment already exists at $VENV_DIR"
            echo -ne "  ${CYAN}Recreate?${NC} [y/N]: "
            read -r recreate
            if [[ "$recreate" =~ ^[Yy] ]]; then
                rm -rf "$VENV_DIR"
                info "Creating virtual environment..."
                "$py" -m venv "$VENV_DIR"
                ok "Virtual environment created"
            fi
        else
            info "Creating virtual environment..."
            "$py" -m venv "$VENV_DIR"
            ok "Virtual environment created"
        fi

        info "Installing packages in venv..."
        "$VENV_DIR/bin/pip" install --upgrade pip -q
        "$VENV_DIR/bin/pip" install -r "$REQUIREMENTS" 2>&1 | while IFS= read -r line; do
            if echo "$line" | grep -q "Successfully installed"; then
                ok "$line"
            fi
        done
        ok "All dependencies installed in virtual environment"
    else
        local pip_cmd
        pip_cmd=$(get_pip)
        if [ -z "$pip_cmd" ]; then
            fail "pip not found"
            press_enter
            return
        fi

        info "Installing packages system-wide..."
        "$pip_cmd" install -r "$REQUIREMENTS" --break-system-packages 2>&1 | while IFS= read -r line; do
            if echo "$line" | grep -q "Successfully installed\|already satisfied"; then
                ok "$line"
            fi
        done
        ok "All dependencies installed"
    fi

    echo ""
    ok "Installation complete!"
    press_enter
}

launch_app() {
    print_header
    echo -e "  ${BOLD}Launch DirPulse${NC}"
    echo "  ─────────────────────────────────────"
    echo ""

    if is_running; then
        local pid
        pid=$(cat "$PID_FILE")
        warn "DirPulse is already running (PID: $pid)"
        echo -ne "  ${CYAN}Restart?${NC} [Y/n]: "
        read -r restart
        restart="${restart:-Y}"
        if [[ "$restart" =~ ^[Yy] ]]; then
            stop_app_silent
        else
            press_enter
            return
        fi
    fi

    local port
    port=$(get_port)

    local py
    py=$(get_python)
    if [ -z "$py" ]; then
        fail "Python 3.9+ not found"
        press_enter
        return
    fi

    # Verify imports
    if ! "$py" -c "from backend.server import app" 2>/dev/null; then
        if ! "$py" -c "import sys; sys.path.insert(0,'$BACKEND_DIR'); from server import app" 2>/dev/null; then
            fail "Cannot import DirPulse. Run install first (option 2)"
            press_enter
            return
        fi
    fi

    echo ""
    echo -ne "  ${CYAN}Run in background?${NC} [Y/n]: "
    read -r bg
    bg="${bg:-Y}"

    if [[ "$bg" =~ ^[Yy] ]]; then
        info "Starting DirPulse on port $port (background)..."
        cd "$BACKEND_DIR"
        nohup "$py" server.py "$port" > "$LOG_FILE" 2>&1 &
        local pid=$!
        echo "$pid" > "$PID_FILE"
        sleep 2

        if kill -0 "$pid" 2>/dev/null; then
            echo ""
            ok "DirPulse is running!"
            echo ""
            echo -e "  ${GREEN}${BOLD}→ http://localhost:${port}${NC}"
            echo ""
            dim "PID: $pid"
            dim "Log: $LOG_FILE"
            dim "Stop: use menu option 4, or kill $pid"
        else
            fail "Failed to start. Check $LOG_FILE"
            if [ -f "$LOG_FILE" ]; then
                echo ""
                echo -e "  ${DIM}Last 5 lines of log:${NC}"
                tail -5 "$LOG_FILE" | while IFS= read -r line; do
                    dim "  $line"
                done
            fi
        fi
    else
        info "Starting DirPulse on port $port (foreground)..."
        echo -e "  ${DIM}Press Ctrl+C to stop${NC}"
        echo ""
        cd "$BACKEND_DIR"
        "$py" server.py "$port"
    fi

    press_enter
}

stop_app() {
    print_header
    echo -e "  ${BOLD}Stop DirPulse${NC}"
    echo "  ─────────────────────────────────────"
    echo ""

    if is_running; then
        stop_app_silent
        ok "DirPulse stopped"
    else
        dim "DirPulse is not running"
    fi

    press_enter
}

stop_app_silent() {
    if [ -f "$PID_FILE" ]; then
        local pid
        pid=$(cat "$PID_FILE")
        if kill -0 "$pid" 2>/dev/null; then
            kill "$pid" 2>/dev/null
            sleep 1
            # Force kill if still running
            if kill -0 "$pid" 2>/dev/null; then
                kill -9 "$pid" 2>/dev/null
            fi
            info "Stopped PID $pid"
        fi
        rm -f "$PID_FILE"
    fi
}

show_status() {
    print_header
    echo -e "  ${BOLD}Status${NC}"
    echo "  ─────────────────────────────────────"
    echo ""

    if is_running; then
        local pid
        pid=$(cat "$PID_FILE")
        ok "DirPulse is ${GREEN}RUNNING${NC} (PID: $pid)"

        # Try to get status from API
        local port=$DEFAULT_PORT
        local status
        status=$(curl -s "http://localhost:${port}/api/status" 2>/dev/null || echo "")
        if [ -n "$status" ]; then
            echo ""
            echo -e "  ${BOLD}Server Info${NC}"
            echo "$status" | python3 -m json.tool 2>/dev/null | while IFS= read -r line; do
                dim "  $line"
            done
        fi

        # Process info
        echo ""
        echo -e "  ${BOLD}Process${NC}"
        ps -p "$pid" -o pid,user,%cpu,%mem,etime,command --no-headers 2>/dev/null | while IFS= read -r line; do
            dim "  $line"
        done

        # Log tail
        if [ -f "$LOG_FILE" ]; then
            echo ""
            echo -e "  ${BOLD}Recent Log${NC}"
            tail -5 "$LOG_FILE" 2>/dev/null | while IFS= read -r line; do
                dim "  $line"
            done
        fi
    else
        echo -e "  ${RED}DirPulse is NOT running${NC}"
    fi

    press_enter
}

open_browser() {
    local port=$DEFAULT_PORT
    local url="http://localhost:${port}"

    if ! is_running; then
        warn "DirPulse is not running. Start it first (option 3)."
        press_enter
        return
    fi

    info "Opening $url ..."

    if command -v xdg-open &>/dev/null; then
        xdg-open "$url" 2>/dev/null &
    elif command -v open &>/dev/null; then
        open "$url" 2>/dev/null &
    elif command -v start &>/dev/null; then
        start "$url" 2>/dev/null &
    else
        warn "Cannot detect browser. Open manually: $url"
    fi

    press_enter
}

open_docs() {
    print_header
    echo -e "  ${BOLD}Documentation${NC}"
    echo "  ─────────────────────────────────────"
    echo ""
    echo -e "  ${CYAN}1${NC}) README.md"
    echo -e "  ${CYAN}2${NC}) FAQ"
    echo -e "  ${CYAN}3${NC}) Tutorial"
    echo -e "  ${CYAN}4${NC}) Help & API Reference"
    echo -e "  ${CYAN}5${NC}) Project Plan"
    echo -e "  ${CYAN}0${NC}) Back"
    echo ""
    echo -ne "  ${BOLD}Choice: ${NC}"
    read -r choice

    local file=""
    case $choice in
        1) file="$SCRIPT_DIR/README.md" ;;
        2) file="$DOCS_DIR/FAQ.html" ;;
        3) file="$DOCS_DIR/TUTORIAL.html" ;;
        4) file="$DOCS_DIR/HELP.html" ;;
        5) file="$SCRIPT_DIR/plan.md" ;;
        *) return ;;
    esac

    if [ -f "$file" ]; then
        if [[ "$file" == *.html ]]; then
            if command -v xdg-open &>/dev/null; then
                xdg-open "$file" 2>/dev/null &
            elif command -v open &>/dev/null; then
                open "$file" 2>/dev/null &
            else
                # Fallback: display in terminal
                cat "$file"
            fi
            ok "Opened $file"
        else
            # Markdown/text — show in terminal
            if command -v less &>/dev/null; then
                less "$file"
            else
                cat "$file"
            fi
        fi
    else
        fail "File not found: $file"
    fi

    press_enter
}

configure() {
    print_header
    echo -e "  ${BOLD}Configuration${NC}"
    echo "  ─────────────────────────────────────"
    echo ""
    echo -e "  ${CYAN}1${NC}) Change default port (current: $DEFAULT_PORT)"
    echo -e "  ${CYAN}2${NC}) View/edit anomaly thresholds"
    echo -e "  ${CYAN}3${NC}) View log file"
    echo -e "  ${CYAN}4${NC}) Clear log file"
    echo -e "  ${CYAN}0${NC}) Back"
    echo ""
    echo -ne "  ${BOLD}Choice: ${NC}"
    read -r choice

    case $choice in
        1)
            echo -ne "  ${CYAN}New default port: ${NC}"
            read -r new_port
            if [[ "$new_port" =~ ^[0-9]+$ ]] && [ "$new_port" -gt 0 ] && [ "$new_port" -lt 65536 ]; then
                DEFAULT_PORT=$new_port
                ok "Default port set to $DEFAULT_PORT (this session only)"
            else
                fail "Invalid port"
            fi
            ;;
        2)
            if is_running; then
                local config
                config=$(curl -s "http://localhost:${DEFAULT_PORT}/api/alerts/config" 2>/dev/null)
                if [ -n "$config" ]; then
                    echo ""
                    echo -e "  ${BOLD}Current Anomaly Thresholds${NC}"
                    echo "$config" | python3 -m json.tool 2>/dev/null | while IFS= read -r line; do
                        info "$line"
                    done
                    echo ""
                    dim "Edit via API: POST /api/alerts/config"
                fi
            else
                warn "DirPulse must be running to view config"
            fi
            ;;
        3)
            if [ -f "$LOG_FILE" ]; then
                if command -v less &>/dev/null; then
                    less "$LOG_FILE"
                else
                    cat "$LOG_FILE"
                fi
            else
                dim "No log file yet"
            fi
            ;;
        4)
            if [ -f "$LOG_FILE" ]; then
                > "$LOG_FILE"
                ok "Log file cleared"
            else
                dim "No log file to clear"
            fi
            ;;
    esac

    press_enter
}

uninstall_app() {
    print_header
    echo -e "  ${BOLD}${RED}Uninstall${NC}"
    echo "  ─────────────────────────────────────"
    echo ""
    echo -e "  ${YELLOW}This will remove:${NC}"
    echo "    - Virtual environment (.venv)"
    echo "    - Log file (.dirpulse.log)"
    echo "    - PID file (.dirpulse.pid)"
    echo ""
    echo -e "  ${DIM}Your project files (backend, frontend, docs) will NOT be deleted.${NC}"
    echo ""
    echo -ne "  ${RED}Are you sure?${NC} [y/N]: "
    read -r confirm

    if [[ "$confirm" =~ ^[Yy] ]]; then
        # Stop if running
        if is_running; then
            stop_app_silent
            ok "Stopped running instance"
        fi

        # Remove venv
        if [ -d "$VENV_DIR" ]; then
            rm -rf "$VENV_DIR"
            ok "Removed virtual environment"
        fi

        # Remove generated files
        rm -f "$PID_FILE" "$LOG_FILE"
        ok "Removed log and PID files"

        # Remove __pycache__
        find "$SCRIPT_DIR" -type d -name "__pycache__" -exec rm -rf {} + 2>/dev/null
        ok "Removed __pycache__ directories"

        echo ""
        ok "Cleanup complete. Project files preserved."
    else
        dim "Cancelled"
    fi

    press_enter
}

# ─── Main Menu ─────────────────────────────────────────────────────────────────

main_menu() {
    while true; do
        print_header

        # Quick status line
        if is_running; then
            local pid
            pid=$(cat "$PID_FILE")
            echo -e "  Status: ${GREEN}● Running${NC} (PID $pid) on port $DEFAULT_PORT"
        else
            echo -e "  Status: ${RED}● Stopped${NC}"
        fi
        echo ""

        echo -e "  ${BOLD}─── Main Menu ───────────────────────${NC}"
        echo ""
        echo -e "  ${CYAN}1${NC})  Check system & dependencies"
        echo -e "  ${CYAN}2${NC})  Install dependencies"
        echo -e "  ${CYAN}3${NC})  Launch DirPulse"
        echo -e "  ${CYAN}4${NC})  Stop DirPulse"
        echo -e "  ${CYAN}5${NC})  Status & info"
        echo -e "  ${CYAN}6${NC})  Open in browser"
        echo -e "  ${CYAN}7${NC})  Documentation"
        echo -e "  ${CYAN}8${NC})  Configuration"
        echo -e "  ${CYAN}9${NC})  Uninstall / cleanup"
        echo -e "  ${CYAN}0${NC})  Exit"
        echo ""
        echo -ne "  ${BOLD}Choice: ${NC}"
        read -r choice

        case $choice in
            1) check_system ;;
            2) install_deps ;;
            3) launch_app ;;
            4) stop_app ;;
            5) show_status ;;
            6) open_browser ;;
            7) open_docs ;;
            8) configure ;;
            9) uninstall_app ;;
            0|q|Q) 
                echo ""
                echo -e "  ${DIM}Ma'a salama! (مع السلامة)${NC}"
                echo ""
                exit 0 
                ;;
            *)
                warn "Invalid choice"
                sleep 1
                ;;
        esac
    done
}

# ─── CLI Arguments ─────────────────────────────────────────────────────────────

case "${1:-}" in
    --start|-s)
        port="${2:-$DEFAULT_PORT}"
        py=$(get_python)
        [ -z "$py" ] && { echo "Python 3.9+ not found"; exit 1; }
        cd "$BACKEND_DIR"
        echo "Starting DirPulse on port $port..."
        nohup "$py" server.py "$port" > "$LOG_FILE" 2>&1 &
        echo $! > "$PID_FILE"
        sleep 2
        echo "DirPulse running → http://localhost:$port (PID: $(cat "$PID_FILE"))"
        ;;
    --stop|-k)
        if [ -f "$PID_FILE" ]; then
            kill "$(cat "$PID_FILE")" 2>/dev/null
            rm -f "$PID_FILE"
            echo "DirPulse stopped"
        else
            echo "DirPulse is not running"
        fi
        ;;
    --status|-t)
        if is_running; then
            echo "DirPulse is running (PID: $(cat "$PID_FILE"))"
            curl -s "http://localhost:${DEFAULT_PORT}/api/status" 2>/dev/null | python3 -m json.tool 2>/dev/null
        else
            echo "DirPulse is not running"
        fi
        ;;
    --check|-c)
        check_system
        ;;
    --install|-i)
        install_deps
        ;;
    --help|-h)
        echo "DirPulse v1.6 — Launch Script"
        echo ""
        echo "Usage: ./dirpulse.sh [OPTION]"
        echo ""
        echo "Interactive mode (no args):  ./dirpulse.sh"
        echo ""
        echo "Options:"
        echo "  --start, -s [PORT]   Start DirPulse (default port: 8000)"
        echo "  --stop, -k           Stop DirPulse"
        echo "  --status, -t         Show status"
        echo "  --check, -c          Check system dependencies"
        echo "  --install, -i        Install dependencies"
        echo "  --help, -h           Show this help"
        echo ""
        ;;
    *)
        main_menu
        ;;
esac
