#!/usr/bin/env bash
# AFC Spool Suite installer
#
#   ./install.sh                 interactive menu
#   ./install.sh --defaults      install everything with default settings, no questions
#   ./install.sh --config FILE   use the answers saved in FILE (suite.conf format)
#   ./install.sh --rebuild-theme regenerate the KlipperScreen theme (after changing colors)
#   ./install.sh --uninstall     remove everything this installer added
#
# Other options:
#   --printer-data DIR   printer_data folder (default: ~/printer_data)
#   --no-restart         do not restart Klipper / Moonraker / KlipperScreen
#   --yes                answer yes to confirmations (with --uninstall)
#
# Copyright (C) 2026 AFC Spool Suite contributors - GNU GPLv3

set -u

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SUITE_NAME="AFC Spool Suite"
CFGTOOL="python3 ${REPO_DIR}/scripts/cfgtool.py"
MOONRAKER_URL="${MOONRAKER_URL:-http://127.0.0.1:7125}"

PRINTER_DATA="${HOME}/printer_data"
KLIPPER_DIR="${KLIPPER_DIR:-${HOME}/klipper}"
KS_DIR="${KS_DIR:-${HOME}/KlipperScreen}"
FLUIDD_DIR="${FLUIDD_DIR:-${HOME}/fluidd}"
AFC_DIR="${AFC_DIR:-${HOME}/AFC-Klipper-Add-On}"

MODE="interactive"
SETTINGS_IN=""
RESTART=1
ASSUME_YES=0

# ---------------------------------------------------------------- output
if [ -t 1 ]; then
    C_CYAN=$'\e[96m'; C_MAG=$'\e[95m'; C_GRN=$'\e[92m'; C_YEL=$'\e[93m'; C_RED=$'\e[91m'
    C_DIM=$'\e[2m'; C_OFF=$'\e[0m'
else
    C_CYAN=""; C_MAG=""; C_GRN=""; C_YEL=""; C_RED=""; C_DIM=""; C_OFF=""
fi
WARNINGS=()
info()  { echo "${C_CYAN}::${C_OFF} $*"; }
ok()    { echo "${C_GRN}ok${C_OFF} $*"; }
warn()  { echo "${C_YEL}!!${C_OFF} $*"; WARNINGS+=("$*"); }
fail()  { echo "${C_RED}error:${C_OFF} $*" >&2; exit 1; }
banner() {
    echo "${C_MAG}"
    echo "   ___   ___ ___   ___               _   ___      _ _       "
    echo "  / _ \\ | __/ __| / __|_ __  ___  __| | / __|_  _(_) |_ ___ "
    echo " | (_) || _| (__  \\__ \\ '_ \\/ _ \\/ _\` | \\__ \\ || | |  _/ -_)"
    echo "  \\__,_||_| \\___| |___/ .__/\\___/\\___,_| |___/\\_,_|_|\\__\\___|"
    echo "                      |_|              ${C_CYAN}for Armored Turtle AFC${C_OFF}"
    echo
}

# --------------------------------------------------------------- dialogs
HAVE_WHIPTAIL=0
command -v whiptail >/dev/null 2>&1 && [ -t 0 ] && HAVE_WHIPTAIL=1
TITLE="${SUITE_NAME}"

ask_yesno() {  # ask_yesno "question" default(1/0) -> returns 0 for yes
    local q def="${2:-1}"
    q=$(printf '%b' "$1")
    if [ "$MODE" != "interactive" ]; then [ "$def" = 1 ]; return; fi
    if [ $HAVE_WHIPTAIL = 1 ]; then
        if [ "$def" = 1 ]; then whiptail --title "$TITLE" --yesno "$q" 12 70; return
        else whiptail --title "$TITLE" --defaultno --yesno "$q" 12 70; return; fi
    fi
    local hint="[Y/n]"; [ "$def" = 1 ] || hint="[y/N]"
    read -r -p "$q $hint " ans
    case "${ans,,}" in y|yes) return 0;; n|no) return 1;; *) [ "$def" = 1 ];; esac
}

ask_input() {  # ask_input "question" default -> prints answer
    local q="$1" def="$2" ans
    if [ "$MODE" != "interactive" ]; then echo "$def"; return; fi
    if [ $HAVE_WHIPTAIL = 1 ]; then
        ans=$(whiptail --title "$TITLE" --inputbox "$q" 10 70 "$def" 3>&1 1>&2 2>&3) || ans="$def"
    else
        read -r -p "$q [$def] " ans; ans="${ans:-$def}"
    fi
    echo "$ans"
}

ask_choice() {  # ask_choice "question" default tag1 "desc1" tag2 "desc2" ... -> prints tag
    local q="$1" def="$2"; shift 2
    if [ "$MODE" != "interactive" ]; then echo "$def"; return; fi
    if [ $HAVE_WHIPTAIL = 1 ]; then
        local args=() tag desc
        while [ $# -gt 0 ]; do
            tag="$1"; desc="$2"; shift 2
            if [ "$tag" = "$def" ]; then args+=("$tag" "$desc" ON); else args+=("$tag" "$desc" OFF); fi
        done
        whiptail --title "$TITLE" --radiolist "$q" 18 76 8 "${args[@]}" 3>&1 1>&2 2>&3 || echo "$def"
        return
    fi
    echo "$q" >&2
    local tags=() i=1
    while [ $# -gt 0 ]; do
        echo "  $i) $1 - $2$( [ "$1" = "$def" ] && echo ' (default)')" >&2
        tags+=("$1"); shift 2; i=$((i+1))
    done
    read -r -p "Choice: " ans
    if [[ "$ans" =~ ^[0-9]+$ ]] && [ "$ans" -ge 1 ] && [ "$ans" -le ${#tags[@]} ]; then
        echo "${tags[$((ans-1))]}"
    else
        echo "$def"
    fi
}

ask_checklist() {  # ask_checklist "question" tag "desc" on/off ... -> prints chosen tags
    local q="$1"; shift
    if [ "$MODE" != "interactive" ]; then
        while [ $# -gt 0 ]; do [ "$3" = ON ] && echo "$1"; shift 3; done
        return
    fi
    if [ $HAVE_WHIPTAIL = 1 ]; then
        whiptail --title "$TITLE" --separate-output --checklist "$q" 20 78 10 "$@" 3>&1 1>&2 2>&3
        return  # non-zero when the user pressed Cancel
    fi
    echo "$q" >&2
    while [ $# -gt 0 ]; do
        local def=1; [ "$3" = ON ] || def=0
        if ask_yesno "  - $2?" "$def"; then echo "$1"; fi
        shift 3
    done
}

# -------------------------------------------------------------- settings
CONFIG_DIR=""; SUITE_DIR=""; SETTINGS_FILE=""; BACKUP_DIR=""

set_defaults() {
    INSTALL_KLIPPER=1; INSTALL_KS_PANEL=1; INSTALL_KS_THEME=1; INSTALL_FLUIDD_UPDATES=1
    INSTALL_FLUIDD_THEME=1; AFC_LED_FILAMENT_COLOR=1; INSTALL_UPDATE_MANAGER=1
    OPT_TAILOUT=True; OPT_BACKUP_AUTO=material_color; OPT_SPOOL_PROMPT=True
    OPT_LOW_WEIGHT=100; OPT_PRINT_CHECK=prompt
    NEON_PRESET=cyan_magenta; NEON_GLOW=0.6; FLUIDD_COLOR=""
    apply_palette "$NEON_PRESET"
}

apply_palette() {
    NEON_BG="#07080d"; NEON_SURFACE="#0f1220"; NEON_SURFACE2="#171b30"; NEON_TEXT="#e6f7ff"
    NEON_DIM="#7f8aa3"; NEON_WARN="#ffb300"; NEON_ERROR="#ff3355"
    case "$1" in
        synthwave) NEON_ACCENT="#ff2bd6"; NEON_ACCENT2="#00f0ff"; NEON_ACCENT3="#ffb300"
                   NEON_ACCENT4="#b14dff"; NEON_BG="#0d0221"; NEON_SURFACE="#1a0638"
                   NEON_SURFACE2="#26094f";;
        matrix)    NEON_ACCENT="#39ff88"; NEON_ACCENT2="#b6ff00"; NEON_ACCENT3="#00c9a7"
                   NEON_ACCENT4="#00f0ff"; NEON_BG="#020805"; NEON_SURFACE="#06140c"
                   NEON_SURFACE2="#0b2215"; NEON_TEXT="#d6ffe6"; NEON_DIM="#5f8f72";;
        outrun)    NEON_ACCENT="#ff7a00"; NEON_ACCENT2="#2bd9ff"; NEON_ACCENT3="#ff2b6d"
                   NEON_ACCENT4="#ffd400"; NEON_BG="#0a0614"; NEON_SURFACE="#160c26"
                   NEON_SURFACE2="#221338";;
        *)         NEON_ACCENT="#00f0ff"; NEON_ACCENT2="#ff2bd6"; NEON_ACCENT3="#b14dff"
                   NEON_ACCENT4="#39ff88";;
    esac
    NEON_ICON="$NEON_ACCENT"
}

load_settings() {
    local file="$1"
    [ -f "$file" ] || return 1
    # shellcheck disable=SC1090
    . "$file"
    return 0
}

save_settings() {
    mkdir -p "$SUITE_DIR"
    cat > "$SETTINGS_FILE" <<EOF
# ${SUITE_NAME} installer settings - written by install.sh.
# Edit and run ./install.sh --config ${SETTINGS_FILE} (or --rebuild-theme for colors).
INSTALL_KLIPPER=${INSTALL_KLIPPER}
INSTALL_KS_PANEL=${INSTALL_KS_PANEL}
INSTALL_KS_THEME=${INSTALL_KS_THEME}
INSTALL_FLUIDD_UPDATES=${INSTALL_FLUIDD_UPDATES}
INSTALL_FLUIDD_THEME=${INSTALL_FLUIDD_THEME}
AFC_LED_FILAMENT_COLOR=${AFC_LED_FILAMENT_COLOR}
INSTALL_UPDATE_MANAGER=${INSTALL_UPDATE_MANAGER}
OPT_TAILOUT=${OPT_TAILOUT}
OPT_BACKUP_AUTO=${OPT_BACKUP_AUTO}
OPT_SPOOL_PROMPT=${OPT_SPOOL_PROMPT}
OPT_LOW_WEIGHT=${OPT_LOW_WEIGHT}
OPT_PRINT_CHECK=${OPT_PRINT_CHECK}
NEON_PRESET=${NEON_PRESET}
NEON_BG="${NEON_BG}"
NEON_SURFACE="${NEON_SURFACE}"
NEON_SURFACE2="${NEON_SURFACE2}"
NEON_ACCENT="${NEON_ACCENT}"
NEON_ACCENT2="${NEON_ACCENT2}"
NEON_ACCENT3="${NEON_ACCENT3}"
NEON_ACCENT4="${NEON_ACCENT4}"
NEON_WARN="${NEON_WARN}"
NEON_ERROR="${NEON_ERROR}"
NEON_TEXT="${NEON_TEXT}"
NEON_DIM="${NEON_DIM}"
NEON_ICON="${NEON_ICON}"
NEON_GLOW=${NEON_GLOW}
FLUIDD_COLOR="${FLUIDD_COLOR}"
EOF
}

# --------------------------------------------------------------- helpers
backup_file() {
    local file="$1"
    [ -f "$file" ] || return 0
    mkdir -p "$BACKUP_DIR"
    local rel="${file#"$CONFIG_DIR"/}"
    mkdir -p "$BACKUP_DIR/$(dirname "$rel")"
    [ -f "$BACKUP_DIR/$rel" ] || cp -p "$file" "$BACKUP_DIR/$rel"
}

git_exclude() {  # git_exclude <repo dir> <path relative to repo>
    local repo="$1" path="$2" ex="$1/.git/info/exclude"
    [ -d "$repo/.git" ] || return 0
    mkdir -p "$repo/.git/info"
    grep -qxF "$path" "$ex" 2>/dev/null || echo "$path" >> "$ex"
}

git_unexclude() {
    local ex="$1/.git/info/exclude"
    [ -f "$ex" ] || return 0
    grep -vxF "$2" "$ex" > "$ex.afcs" || true
    mv "$ex.afcs" "$ex"
}

link() {  # link <target> <link name>
    local target="$1" name="$2"
    if [ -e "$name" ] && [ ! -L "$name" ]; then
        mv "$name" "$name.afcs-old"
        warn "Moved an existing $(basename "$name") aside to $name.afcs-old"
    fi
    ln -sfn "$target" "$name"
}

moonraker_api() {  # moonraker_api METHOD PATH [JSON]
    local method="$1" path="$2" body="${3:-}"
    command -v curl >/dev/null 2>&1 || return 1
    if [ -n "$body" ]; then
        curl -fsS -m 8 -X "$method" -H "Content-Type: application/json" -d "$body" \
            "${MOONRAKER_URL}${path}" 2>/dev/null
    else
        curl -fsS -m 8 -X "$method" "${MOONRAKER_URL}${path}" 2>/dev/null
    fi
}

restart_service() {
    local svc="$1"
    if moonraker_api POST "/machine/services/restart?service=${svc}" >/dev/null; then
        ok "restarted ${svc}"
    elif command -v systemctl >/dev/null 2>&1 && sudo -n true 2>/dev/null; then
        sudo systemctl restart "$svc" && ok "restarted ${svc}"
    else
        warn "Could not restart ${svc}; restart it yourself (or reboot)."
    fi
}

# ------------------------------------------------------------- detection
detect() {
    info "Looking at this printer..."
    [ "$(id -u)" = 0 ] && [ -z "${AFCS_ALLOW_ROOT:-}" ] && fail "Run this as your normal user, not root/sudo."
    command -v python3 >/dev/null 2>&1 || fail "python3 is required."

    if [ ! -d "$PRINTER_DATA" ]; then
        local found=()
        for d in "${HOME}"/printer_data "${HOME}"/printer_*_data; do [ -d "$d" ] && found+=("$d"); done
        [ ${#found[@]} -eq 0 ] && fail "No printer_data folder found. Use --printer-data DIR."
        PRINTER_DATA="${found[0]}"
    fi
    CONFIG_DIR="${PRINTER_DATA}/config"
    SUITE_DIR="${CONFIG_DIR}/afc_suite"
    SETTINGS_FILE="${SUITE_DIR}/suite.conf"
    BACKUP_DIR="${SUITE_DIR}/backups/$(date +%Y%m%d-%H%M%S)"
    [ -f "${CONFIG_DIR}/printer.cfg" ] || fail "No printer.cfg in ${CONFIG_DIR}"
    ok "printer_data: ${PRINTER_DATA}"

    HAVE_KLIPPER=0; [ -d "${KLIPPER_DIR}/klippy/extras" ] && HAVE_KLIPPER=1
    [ $HAVE_KLIPPER = 1 ] && ok "Klipper: ${KLIPPER_DIR}" || warn "Klipper not found at ${KLIPPER_DIR}"

    HAVE_AFC=0
    if [ -f "${KLIPPER_DIR}/klippy/extras/AFC.py" ] || [ -d "${AFC_DIR}" ]; then
        HAVE_AFC=1
        local ver=""
        [ -d "${AFC_DIR}/.git" ] && ver=$(git -C "${AFC_DIR}" log -1 --format=%cd --date=short 2>/dev/null)
        ok "AFC-Klipper-Add-On found${ver:+ (last update ${ver})}"
        if [ -n "$ver" ]; then
            local age=$(( ( $(date +%s) - $(date -d "$ver" +%s 2>/dev/null || date +%s) ) / 86400 ))
            [ "$age" -gt 30 ] && warn "AFC was last updated ${age} days ago. Update it (Fluidd > Software updates > afc-software) if Klipper errors appear after updating Klipper."
        fi
    else
        warn "AFC-Klipper-Add-On not found. The Klipper module stays inactive until AFC is installed."
    fi

    HAVE_KS=0; [ -d "${KS_DIR}/panels" ] && HAVE_KS=1
    [ $HAVE_KS = 1 ] && ok "KlipperScreen: ${KS_DIR}" || info "KlipperScreen not installed - skipping its parts"
    KS_CONF="${CONFIG_DIR}/KlipperScreen.conf"
    [ -f "$KS_CONF" ] || { [ -f "${HOME}/KlipperScreen.conf" ] && KS_CONF="${HOME}/KlipperScreen.conf"; }

    HAVE_FLUIDD=0; [ -d "$FLUIDD_DIR" ] && HAVE_FLUIDD=1
    [ $HAVE_FLUIDD = 1 ] && ok "Fluidd: ${FLUIDD_DIR}"
    MOONRAKER_CONF="${CONFIG_DIR}/moonraker.conf"
    HAVE_MOONRAKER_API=0
    moonraker_api GET /server/info >/dev/null && HAVE_MOONRAKER_API=1
    [ $HAVE_MOONRAKER_API = 1 ] && ok "Moonraker API: ${MOONRAKER_URL}" || \
        warn "Moonraker API not reachable at ${MOONRAKER_URL} (Fluidd theme and service restarts skipped)"
    if [ -f "$MOONRAKER_CONF" ] && $CFGTOOL has-section "$MOONRAKER_CONF" spoolman; then
        ok "Spoolman is configured in moonraker.conf"
    else
        warn "No [spoolman] section in moonraker.conf - spool prompts need Spoolman."
    fi
    if [ $HAVE_FLUIDD = 1 ] && ! $CFGTOOL has-section "$MOONRAKER_CONF" "update_manager fluidd"; then
        info "Fluidd is not set up for updates (that hides Fluidd's built-in AFC card on old versions)."
    fi
}

# ---------------------------------------------------------------- menus
interactive_menu() {
    local chosen old_accent="$NEON_ACCENT"
    chosen=$(ask_checklist "Pick what to install (space to toggle, enter to confirm):" \
        klipper "Klipper module: finish-the-spool runout, backups, prompts, checks" \
            $([ "$INSTALL_KLIPPER" = 1 ] && echo ON || echo OFF) \
        ks_panel "KlipperScreen: AFC spool panel" \
            $([ "$INSTALL_KS_PANEL" = 1 ] && [ $HAVE_KS = 1 ] && echo ON || echo OFF) \
        ks_theme "KlipperScreen: neon theme" \
            $([ "$INSTALL_KS_THEME" = 1 ] && [ $HAVE_KS = 1 ] && echo ON || echo OFF) \
        fluidd_updates "Fluidd: get updates (Fluidd's AFC card needs a recent Fluidd)" \
            $([ "$INSTALL_FLUIDD_UPDATES" = 1 ] && [ $HAVE_FLUIDD = 1 ] && echo ON || echo OFF) \
        fluidd_theme "Fluidd: neon accent color, dark mode" \
            $([ "$INSTALL_FLUIDD_THEME" = 1 ] && echo ON || echo OFF) \
        afc_led "AFC: lane LEDs show the spool's color" \
            $([ "$AFC_LED_FILAMENT_COLOR" = 1 ] && echo ON || echo OFF) \
        updates "Update ${SUITE_NAME} from Fluidd/Mainsail's update manager" \
            $([ "$INSTALL_UPDATE_MANAGER" = 1 ] && echo ON || echo OFF)) || {
        echo "Cancelled - nothing was changed."; exit 0; }
    INSTALL_KLIPPER=0; INSTALL_KS_PANEL=0; INSTALL_KS_THEME=0; INSTALL_FLUIDD_UPDATES=0
    INSTALL_FLUIDD_THEME=0; AFC_LED_FILAMENT_COLOR=0; INSTALL_UPDATE_MANAGER=0
    for c in $chosen; do
        case "$c" in
            klipper) INSTALL_KLIPPER=1;; ks_panel) INSTALL_KS_PANEL=1;; ks_theme) INSTALL_KS_THEME=1;;
            fluidd_updates) INSTALL_FLUIDD_UPDATES=1;; fluidd_theme) INSTALL_FLUIDD_THEME=1;;
            afc_led) AFC_LED_FILAMENT_COLOR=1;; updates) INSTALL_UPDATE_MANAGER=1;;
        esac
    done

    if [ "$INSTALL_KLIPPER" = 1 ]; then
        ask_yesno "Finish the spool on runout?\n\nPrint the filament left in the lane and bowden, then switch to the backup lane when the end reaches the toolhead (instead of cutting it and pulling it back out)." \
            "$([ "$OPT_TAILOUT" = True ] && echo 1 || echo 0)" && OPT_TAILOUT=True || OPT_TAILOUT=False
        OPT_BACKUP_AUTO=$(ask_choice "When a lane has no backup lane set, pick one automatically?" "$OPT_BACKUP_AUTO" \
            material_color "Same material and a similar color" \
            material "Same material, any color" \
            off "No - only use backup lanes I set")
        ask_yesno "Ask which Spoolman spool it is when a spool is inserted?" \
            "$([ "$OPT_SPOOL_PROMPT" = True ] && echo 1 || echo 0)" && OPT_SPOOL_PROMPT=True || OPT_SPOOL_PROMPT=False
        OPT_LOW_WEIGHT=$(ask_input "Warn when the lane in use has less than this many grams left (0 = off):" "$OPT_LOW_WEIGHT")
        OPT_PRINT_CHECK=$(ask_choice "At print start, compare the slicer's filament use with what the lanes hold:" "$OPT_PRINT_CHECK" \
            prompt "Pause before the first layer and ask if something is short" \
            notify "Only show a console message" \
            pause "Pause before the first layer" \
            off "Don't check")
    fi

    if [ "$INSTALL_KS_THEME" = 1 ] || [ "$INSTALL_FLUIDD_THEME" = 1 ]; then
        local preset
        preset=$(ask_choice "Neon color scheme:" "$NEON_PRESET" \
            cyan_magenta "Cyan + magenta on black (default)" \
            synthwave "Hot pink + cyan on deep purple" \
            matrix "Green on black" \
            outrun "Orange + blue on dark violet" \
            custom "Pick your own accent colors")
        if [ "$preset" = custom ]; then
            [ "$NEON_PRESET" = custom ] || apply_palette cyan_magenta
            NEON_ACCENT=$(ask_input "Main accent color (#RRGGBB):" "$NEON_ACCENT")
            NEON_ACCENT2=$(ask_input "Second accent color (#RRGGBB):" "$NEON_ACCENT2")
            NEON_BG=$(ask_input "Background color (#RRGGBB):" "$NEON_BG")
            NEON_ICON="$NEON_ACCENT"
        else
            apply_palette "$preset"
        fi
        NEON_PRESET="$preset"
        NEON_GLOW=$(ask_choice "Icon glow on the touchscreen:" "$NEON_GLOW" \
            0.6 "Soft glow" 1.2 "Strong glow" 0 "No glow")
    fi
    # Fluidd follows the scheme, unless suite.conf gives it a color of its own
    if [ -z "$FLUIDD_COLOR" ] || [ "$FLUIDD_COLOR" = "$old_accent" ]; then FLUIDD_COLOR="$NEON_ACCENT"; fi
}

# ------------------------------------------------------------ components
install_klipper_module() {
    info "Klipper module"
    if [ $HAVE_KLIPPER = 0 ]; then warn "Klipper not found - skipped"; return; fi
    link "${REPO_DIR}/klipper/afc_suite.py" "${KLIPPER_DIR}/klippy/extras/afc_suite.py"
    git_exclude "$KLIPPER_DIR" "klippy/extras/afc_suite.py"
    mkdir -p "$SUITE_DIR"

    local cfg="${SUITE_DIR}/afc_suite.cfg"
    if [ ! -f "$cfg" ]; then
        cp "${REPO_DIR}/config/afc_suite.cfg" "$cfg"
    fi
    local check_on=True check_action="$OPT_PRINT_CHECK"
    if [ "$OPT_PRINT_CHECK" = off ]; then check_on=False; check_action=notify; fi
    $CFGTOOL set "$cfg" afc_suite tailout "$OPT_TAILOUT"
    $CFGTOOL set "$cfg" afc_suite backup_auto "$OPT_BACKUP_AUTO"
    $CFGTOOL set "$cfg" afc_suite spool_prompt "$OPT_SPOOL_PROMPT"
    $CFGTOOL set "$cfg" afc_suite low_weight_warning "$OPT_LOW_WEIGHT"
    $CFGTOOL set "$cfg" afc_suite print_start_check "$check_on"
    $CFGTOOL set "$cfg" afc_suite print_start_check_action "$check_action"
    $CFGTOOL set "$cfg" afc_suite moonraker_url "$MOONRAKER_URL"
    cp "${REPO_DIR}/config/afc_suite_macros.cfg" "${SUITE_DIR}/afc_suite_macros.cfg"

    local printer_cfg="${CONFIG_DIR}/printer.cfg"
    backup_file "$printer_cfg"
    $CFGTOOL ensure-line "$printer_cfg" "[include afc_suite/*.cfg]" --after '^\[include AFC/'
    ok "afc_suite module linked, settings in afc_suite/afc_suite.cfg, included from printer.cfg"
}

install_ks_panel() {
    info "KlipperScreen panel"
    if [ $HAVE_KS = 0 ]; then warn "KlipperScreen not found - skipped"; return; fi
    link "${REPO_DIR}/klipperscreen/panels/afc_suite.py" "${KS_DIR}/panels/afc_suite.py"
    git_exclude "$KS_DIR" "panels/afc_suite.py"
    mkdir -p "$SUITE_DIR"
    cp "${REPO_DIR}/klipperscreen/afc_suite_menu.conf" "${SUITE_DIR}/ks_menu.conf"
    ensure_ks_include
    ok "panel linked; 'Spools' button added to KlipperScreen's main and print menus"
}

ensure_ks_include() {
    [ -f "$KS_CONF" ] || { mkdir -p "$(dirname "$KS_CONF")"; : > "$KS_CONF"; }
    backup_file "$KS_CONF"
    local inc="[include afc_suite/ks_*.conf]"
    [ "$(dirname "$KS_CONF")" = "$CONFIG_DIR" ] || inc="[include ${SUITE_DIR}/ks_*.conf]"
    $CFGTOOL ensure-line "$KS_CONF" "$inc"
}

build_theme() {
    mkdir -p "${REPO_DIR}/build"
    python3 "${REPO_DIR}/scripts/build_neon_theme.py" --klipperscreen "$KS_DIR" \
        --out "${REPO_DIR}/build/afc-neon" --settings "$SETTINGS_FILE" || return 1
    link "${REPO_DIR}/build/afc-neon" "${KS_DIR}/styles/afc-neon"
    git_exclude "$KS_DIR" "styles/afc-neon"
}

install_ks_theme() {
    info "KlipperScreen neon theme"
    if [ $HAVE_KS = 0 ]; then warn "KlipperScreen not found - skipped"; return; fi
    build_theme || { warn "Theme build failed"; return; }
    cp "${REPO_DIR}/klipperscreen/afc_suite_theme.conf" "${SUITE_DIR}/ks_theme.conf"
    ensure_ks_include
    if grep -q '^#~# theme' "$KS_CONF" 2>/dev/null; then
        warn "KlipperScreen has a theme saved from its settings screen; pick 'afc-neon' there (Settings > Theme)."
    fi
    ok "afc-neon theme built (${NEON_PRESET})"
}

install_fluidd_updates() {
    info "Fluidd updates"
    if [ $HAVE_FLUIDD = 0 ]; then info "Fluidd not installed - skipped"; return; fi
    if $CFGTOOL has-section "$MOONRAKER_CONF" "update_manager fluidd"; then
        ok "already set up"; return
    fi
    backup_file "$MOONRAKER_CONF"
    local block; block=$(mktemp)
    cat > "$block" <<EOF
# AFC Spool Suite: keeps Fluidd (and its AFC card) up to date
[update_manager fluidd]
type: web
channel: stable
repo: fluidd-core/fluidd
path: ${FLUIDD_DIR}
EOF
    $CFGTOOL add-block "$MOONRAKER_CONF" "update_manager fluidd" "$block"
    rm -f "$block"
    NEED_MOONRAKER_RESTART=1
    ok "added [update_manager fluidd]; update Fluidd from its Software Updates panel"
}

install_fluidd_theme() {
    info "Fluidd theme"
    if [ $HAVE_MOONRAKER_API = 0 ]; then warn "Moonraker API not reachable - Fluidd theme skipped"; return; fi
    mkdir -p "$BACKUP_DIR"
    moonraker_api GET "/server/database/item?namespace=fluidd&key=uiSettings.theme" \
        > "${BACKUP_DIR}/fluidd_theme.json" 2>/dev/null || true
    local color="${FLUIDD_COLOR:-$NEON_ACCENT}"
    if moonraker_api POST /server/database/item \
        "{\"namespace\":\"fluidd\",\"key\":\"uiSettings.theme.color\",\"value\":\"${color}\"}" >/dev/null &&
       moonraker_api POST /server/database/item \
        "{\"namespace\":\"fluidd\",\"key\":\"uiSettings.theme.isDark\",\"value\":true}" >/dev/null; then
        ok "Fluidd accent ${color}, dark mode (reload Fluidd to see it)"
    else
        warn "Could not write Fluidd's theme settings"
    fi
}

install_afc_led() {
    info "AFC lane LED colors"
    local afc_cfg="${CONFIG_DIR}/AFC/AFC.cfg"
    if [ ! -f "$afc_cfg" ]; then warn "AFC/AFC.cfg not found - skipped"; return; fi
    backup_file "$afc_cfg"
    $CFGTOOL set "$afc_cfg" AFC led_use_filament_color True
    ok "AFC lane LEDs now show each spool's color"
}

install_update_manager() {
    info "Update manager entry"
    [ -f "$MOONRAKER_CONF" ] || { warn "moonraker.conf not found - skipped"; return; }
    local origin branch services="klipper"
    origin=$(git -C "$REPO_DIR" remote get-url origin 2>/dev/null || echo "")
    branch=$(git -C "$REPO_DIR" symbolic-ref --short HEAD 2>/dev/null) || branch=main
    if [ -z "$origin" ]; then
        warn "This copy was not cloned with git, so it cannot update itself. Clone it from GitHub instead."
        return
    fi
    # Moonraker only accepts this entry's own name, klipper or moonraker here, so
    # KlipperScreen is restarted by hand (or by a reboot) after an update.
    backup_file "$MOONRAKER_CONF"
    $CFGTOOL remove-section "$MOONRAKER_CONF" "update_manager afc-spool-suite"
    local block; block=$(mktemp)
    cat > "$block" <<EOF
# AFC Spool Suite
[update_manager afc-spool-suite]
type: git_repo
path: ${REPO_DIR}
origin: ${origin}
primary_branch: ${branch}
managed_services: ${services}
is_system_service: False
info_tags:
    desc=AFC Spool Suite
EOF
    $CFGTOOL add-block "$MOONRAKER_CONF" "update_manager afc-spool-suite" "$block"
    rm -f "$block"
    NEED_MOONRAKER_RESTART=1
    ok "updates from ${origin} (${branch})"
}

# --------------------------------------------------------------- uninstall
uninstall() {
    banner
    detect
    ask_yesno "Remove ${SUITE_NAME} from this printer?\n\nYour settings folder (afc_suite/) is kept unless you choose to delete it next." 1 || exit 0
    rm -f "${KLIPPER_DIR}/klippy/extras/afc_suite.py"; git_unexclude "$KLIPPER_DIR" "klippy/extras/afc_suite.py"
    rm -f "${KS_DIR}/panels/afc_suite.py"; git_unexclude "$KS_DIR" "panels/afc_suite.py"
    rm -f "${KS_DIR}/styles/afc-neon"; git_unexclude "$KS_DIR" "styles/afc-neon"
    backup_file "${CONFIG_DIR}/printer.cfg"
    $CFGTOOL remove-line "${CONFIG_DIR}/printer.cfg" "[include afc_suite/*.cfg]"
    if [ -f "$KS_CONF" ]; then
        backup_file "$KS_CONF"
        $CFGTOOL remove-line "$KS_CONF" "[include afc_suite/ks_*.conf]"
        $CFGTOOL remove-line "$KS_CONF" "[include ${SUITE_DIR}/ks_*.conf]"
    fi
    if [ -f "$MOONRAKER_CONF" ]; then
        backup_file "$MOONRAKER_CONF"
        $CFGTOOL remove-section "$MOONRAKER_CONF" "update_manager afc-spool-suite"
    fi
    ok "removed links, includes and the update manager entry"
    info "Left in place: [update_manager fluidd], AFC's led_use_filament_color, Fluidd's color (all harmless)."
    if ask_yesno "Also delete the settings folder ${SUITE_DIR} (includes backups)?" 0; then
        rm -rf "$SUITE_DIR"; ok "deleted ${SUITE_DIR}"
    fi
    if [ $RESTART = 1 ]; then
        restart_service klipper
        [ $HAVE_KS = 1 ] && restart_service KlipperScreen
        restart_service moonraker
    fi
    echo; ok "${SUITE_NAME} removed."
}

# ------------------------------------------------------------------- main
while [ $# -gt 0 ]; do
    case "$1" in
        --defaults) MODE="defaults";;
        --config) MODE="config"; SETTINGS_IN="$2"; shift;;
        --uninstall) MODE="uninstall";;
        --rebuild-theme) MODE="theme";;
        --printer-data) PRINTER_DATA="$2"; shift;;
        --no-restart) RESTART=0;;
        --yes|-y) ASSUME_YES=1;;
        -h|--help) sed -n '2,15p' "$0"; exit 0;;
        *) fail "Unknown option $1 (see --help)";;
    esac
    shift
done

if [ "$MODE" = uninstall ]; then
    # --yes answers every question with its default (remove: yes, delete settings: no)
    if [ "$ASSUME_YES" = 1 ]; then MODE=defaults; else MODE=interactive; fi
    uninstall
    exit 0
fi

banner
detect
set_defaults
load_settings "$SETTINGS_FILE" && info "Using your previous answers from ${SETTINGS_FILE}"
if [ "$MODE" = config ]; then
    load_settings "$SETTINGS_IN" || fail "Cannot read $SETTINGS_IN"
fi
[ -n "$FLUIDD_COLOR" ] || FLUIDD_COLOR="$NEON_ACCENT"

if [ "$MODE" = theme ]; then
    [ $HAVE_KS = 1 ] || fail "KlipperScreen not found"
    build_theme && ok "theme rebuilt"
    [ $RESTART = 1 ] && restart_service KlipperScreen
    exit 0
fi

if [ "$MODE" = interactive ]; then
    interactive_menu
fi
[ $HAVE_KS = 0 ] && { INSTALL_KS_PANEL=0; INSTALL_KS_THEME=0; }
[ $HAVE_FLUIDD = 0 ] && INSTALL_FLUIDD_UPDATES=0

save_settings
NEED_MOONRAKER_RESTART=0
echo
[ "$INSTALL_KLIPPER" = 1 ] && install_klipper_module
[ "$INSTALL_KS_PANEL" = 1 ] && install_ks_panel
[ "$INSTALL_KS_THEME" = 1 ] && install_ks_theme
[ "$INSTALL_FLUIDD_UPDATES" = 1 ] && install_fluidd_updates
[ "$INSTALL_FLUIDD_THEME" = 1 ] && install_fluidd_theme
[ "$AFC_LED_FILAMENT_COLOR" = 1 ] && install_afc_led
[ "$INSTALL_UPDATE_MANAGER" = 1 ] && install_update_manager

echo
if [ $RESTART = 1 ]; then
    if ask_yesno "Restart Klipper$([ $HAVE_KS = 1 ] && echo ', KlipperScreen')$([ $NEED_MOONRAKER_RESTART = 1 ] && echo ' and Moonraker') now? (Don't do this mid-print.)" 1; then
        restart_service klipper
        [ $HAVE_KS = 1 ] && { [ "$INSTALL_KS_PANEL" = 1 ] || [ "$INSTALL_KS_THEME" = 1 ]; } && restart_service KlipperScreen
        [ $NEED_MOONRAKER_RESTART = 1 ] && restart_service moonraker
    fi
fi

echo
echo "${C_MAG}${SUITE_NAME} installed.${C_OFF}"
[ -d "$BACKUP_DIR" ] && echo "${C_DIM}Backups of changed files: ${BACKUP_DIR}${C_OFF}"
echo "Settings: ${SUITE_DIR}/afc_suite.cfg   Re-run ./install.sh any time to change them."
echo "Try it:   SPOOLS (macro panel) or AFC_SUITE_STATUS in the console."
if [ ${#WARNINGS[@]} -gt 0 ]; then
    echo; echo "${C_YEL}Things to check:${C_OFF}"
    for w in "${WARNINGS[@]}"; do echo "  - $w"; done
fi
