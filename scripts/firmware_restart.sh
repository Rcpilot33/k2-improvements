#!/bin/ash
set -e

# Request Klipper's firmware restart through Moonraker. This reloads printer
# configuration and resets connected MCUs, but it does not start a fresh
# Python process or reload modules that are already present in sys.modules.
# Full setup workflows set K2_DEFER_FIRMWARE_RESTART while installing their
# individual components, then invoke this script once without that flag after
# every component and setup prompt has completed.
if [ "${K2_DEFER_FIRMWARE_RESTART:-0}" = "1" ]; then
    echo "I: deferring FIRMWARE_RESTART until the full setup is complete"
    exit 0
fi

API_URL="${MOONRAKER_URL:-http://127.0.0.1:7125}"
ATTEMPTS="${K2_FIRMWARE_RESTART_ATTEMPTS:-1}"
WAIT_FOR_STARTUP="${K2_WAIT_FOR_KLIPPY_STARTUP:-0}"
MOTOR_READY_TIMEOUT="${K2_MOTOR_READY_TIMEOUT:-60}"
SWITCH_RECOVERY=0
if [ "${1:-}" = "--switch-recovery" ]; then
    SWITCH_RECOVERY=1
    ATTEMPTS=1
    WAIT_FOR_STARTUP=0
fi

case "$ATTEMPTS" in
    ''|*[!0-9]*|0)
        echo "E: K2_FIRMWARE_RESTART_ATTEMPTS must be a positive integer" >&2
        exit 1
        ;;
esac

case "$MOTOR_READY_TIMEOUT" in
    ''|*[!0-9]*|0)
        echo "E: K2_MOTOR_READY_TIMEOUT must be a positive integer" >&2
        exit 1
        ;;
esac

if [ -n "${K2_CURL:-}" ]; then
    CURL=$K2_CURL
elif [ -x /opt/bin/curl ]; then
    CURL=/opt/bin/curl
elif command -v curl >/dev/null 2>&1; then
    CURL=$(command -v curl)
else
    echo "E: curl is required to request FIRMWARE_RESTART through Moonraker" >&2
    echo "E: changes were installed, but a full printer power cycle is required" >&2
    exit 1
fi

motors_ready() {
    local info
    info=$("$CURL" -fsS --max-time 2 \
        "$API_URL/printer/objects/query?motor_control=motor_ready" \
        2>/dev/null || true)
    printf '%s' "$info" | grep -qE '"motor_ready"[[:space:]]*:[[:space:]]*true'
}

# Report actual checks. The duration of an API request varies during startup.
restart_progress() {
    if [ "$(($2 % 5))" -eq 0 ]; then
        printf 'I: Waiting for %s (check %s of %s)\n' "$1" "$2" "$3"
    fi
}

wait_for_motor_ready() {
    MOTOR_COUNT=0
    while [ "$MOTOR_COUNT" -lt "$MOTOR_READY_TIMEOUT" ]; do
        if motors_ready; then
            return 0
        fi
        MOTOR_COUNT=$((MOTOR_COUNT + 1))
        restart_progress 'K2 motor initialization' "$MOTOR_COUNT" "$MOTOR_READY_TIMEOUT"
        sleep 1
    done
    return 1
}

# Klippy can briefly report an error just before its service replaces the
# process. Confirm a persistent fault before using the initial recovery reset.
# After a rejected POST we require full readiness before trying again.
wait_for_startup() {
    local mode count info state previous_fault extended
    mode=$1
    count=0
    previous_fault=
    extended=0
    STARTUP_OUTCOME=timeout
    while [ "$count" -lt "$MOTOR_READY_TIMEOUT" ]; do
        info=$("$CURL" -fsS --max-time 2 "$API_URL/printer/info" 2>/dev/null || true)
        state=$(printf '%s' "$info" | sed -n 's/.*"state"[[:space:]]*:[[:space:]]*"\([a-z]*\)".*/\1/p')
        if [ "$state" = ready ] && motors_ready; then
            STARTUP_OUTCOME=motors-ready
            return
        fi
        count=$((count + 1))
        restart_progress 'Klippy and the K2 motor controller' "$count" "$MOTOR_READY_TIMEOUT"
        case "$mode:$state" in
            initial:error|initial:shutdown)
                if [ -n "$previous_fault" ]; then
                    STARTUP_OUTCOME=$state
                    return
                fi
                previous_fault=$state
                # A late fault can leave only seconds for the new process.
                # Give it a fresh polling window at most once.
                if [ "$extended" = 0 ]; then
                    echo "I: Klippy reported $state during startup, checking for automatic recovery"
                    count=0
                    extended=1
                fi
                ;;
            *) previous_fault= ;;
        esac
        sleep 1
    done
}

if [ "$WAIT_FOR_STARTUP" = "1" ]; then
    # Only an explicitly undelivered request may be retried after a host reload.
    ATTEMPTS=1
    echo "I: waiting for the fresh Klippy host and K2 motor controller"
    # Allow Moonraker to observe the replacement of the old Klippy process.
    sleep 3
    wait_for_startup initial

    case "$STARTUP_OUTCOME" in
        motors-ready)
            echo "I: fresh Klippy host and K2 motor controller are ready; continuing with one protected firmware reset"
            ;;
        shutdown|error)
            echo "W: fresh Klippy host entered $STARTUP_OUTCOME before K2 motors became ready" >&2
            echo "I: continuing with one firmware restart to recover the motor controller"
            ;;
        *)
            echo "W: fresh Klippy host and K2 motors did not become ready within ${MOTOR_READY_TIMEOUT} seconds" >&2
            echo "I: continuing with one firmware restart to recover the motor controller"
            ;;
    esac
fi

SCRIPT_DIR=$(dirname "$(readlink -f "$0")")
. "$SCRIPT_DIR/stock_nozzle_camera.sh"

# Moonraker rejects "Klippy Host not connected" before writing the command.
# Other 503s and transport errors can occur after delivery. Never replay those.
post_restart() {
    local response
    response=$("$CURL" -sS --max-time 10 -w '\n%{http_code}' -X POST \
        "$API_URL/printer/firmware_restart") || return 1
    printf '%s' "$response" | python3 -c '
import json, sys
body, _, status = sys.stdin.read().rpartition("\n")
try:
    reply = json.loads(body)
except ValueError:
    reply = None
if status == "200" and isinstance(reply, dict) and reply.get("result") == "ok":
    sys.exit(0)
print("W: Moonraker firmware restart was not confirmed (HTTP %s)" % status, file=sys.stderr)
error = reply.get("error") if isinstance(reply, dict) else None
if (status == "503" and isinstance(error, dict) and error.get("code") == 503
        and error.get("message") == "Klippy Host not connected"):
    sys.exit(75)
sys.exit(1)
'
}

request_restart() {
    if [ "$SWITCH_RECOVERY" = 1 ]; then
        # A motor shutdown can take over 20 seconds to disconnect. Never
        # replay a POST, even if the response is lost or Klippy disconnects.
        "$CURL" -fsS --max-time 45 -X POST "$API_URL/printer/firmware_restart" >/dev/null
        return
    fi
    if [ "$WAIT_FOR_STARTUP" != 1 ]; then
        "$CURL" -fsS --max-time 10 -X POST "$API_URL/printer/firmware_restart" >/dev/null
        return
    fi
    if post_restart; then
        return 0
    elif [ "$?" -ne 75 ]; then
        return 1
    fi
    echo "I: Klippy was disconnected before reset delivery, waiting for automatic recovery"
    wait_for_startup reconnect
    if [ "$STARTUP_OUTCOME" != motors-ready ]; then
        echo "E: Klippy and K2 motors did not recover, skipping reset retry" >&2
        return 1
    fi
    if ! stock_nozzle_camera_require_idle; then
        echo "E: cannot confirm printer is idle after reconnect, skipping reset retry" >&2
        return 1
    fi
    echo "I: Klippy and K2 motors recovered, retrying the undelivered firmware restart once"
    post_restart
}

# The installed memory worker also handles resets from the UI. Reserve this
# reset for the final readiness checks below, including protected SAVE_CONFIG.
STATE_DIR="${MIGRATION_STATE_DIR:-/mnt/UDISK/root/.k2-improvements/installer-state/updater}"
RESTART_CLEAR=1
if [ -d "$STATE_DIR/memory-management/selected" ]; then
    GUARD="/tmp/k2-memory-protected.$$"
    if mkdir "$GUARD"; then
        trap 'rmdir "$GUARD" 2>/dev/null || :' EXIT
    else
        echo "W: could not reserve restart clearing, skipping the installer clear" >&2
        RESTART_CLEAR=0
    fi
fi

ATTEMPT=1
while [ "$ATTEMPT" -le "$ATTEMPTS" ]; do
    if [ "$ATTEMPTS" -gt 1 ]; then
        echo "I: requesting FIRMWARE_RESTART through Moonraker (attempt ${ATTEMPT}/${ATTEMPTS})"
    else
        echo "I: requesting FIRMWARE_RESTART through Moonraker"
    fi

    if [ "$SWITCH_RECOVERY" = 1 ]; then
        [ "$(k2_print_activity_state)" = standby ] || {
            echo "E: standby no longer confirmed. Skipping motor recovery." >&2
            exit 1
        }
    else
        k2_require_no_active_job || exit 1
    fi
    ACCEPTED=0
    if request_restart; then
        ACCEPTED=1
    else
        echo "W: could not confirm firmware restart attempt ${ATTEMPT}" >&2
    fi

    READY=0
    if [ "$ACCEPTED" -eq 1 ]; then
        # Give Klipper time to enter its restart before checking readiness.
        sleep 3
        COUNT=0
        while [ "$COUNT" -lt 60 ]; do
            INFO=$("$CURL" -fsS --max-time 2 "$API_URL/printer/info" 2>/dev/null || true)
            if printf '%s' "$INFO" | \
                grep -qE '"state"[[:space:]]*:[[:space:]]*"ready"'; then
                READY=1
                break
            fi
            COUNT=$((COUNT + 1))
            restart_progress 'Klipper after firmware reset' "$COUNT" 60
            sleep 1
        done
    fi

    if [ "$READY" -eq 1 ]; then
        break
    fi

    if [ "$ATTEMPT" -lt "$ATTEMPTS" ]; then
        echo "W: Klipper did not return ready; waiting 5 seconds before one recovery attempt" >&2
        sleep 5
    fi
    ATTEMPT=$((ATTEMPT + 1))
done

if [ "$READY" -ne 1 ]; then
    echo "E: Klipper did not return ready after ${ATTEMPTS} firmware restart attempt(s)" >&2
    echo "E: check Fluidd before continuing; power-cycle before any homing test" >&2
    exit 1
fi

# Moonraker can report Klipper ready before Creality's motor discovery has
# completed. Do not return control until the controller reports motor_ready.
echo "I: Klipper API is ready; waiting for K2 motor initialization"
if ! wait_for_motor_ready; then
    echo "E: K2 motor controller did not report ready within ${MOTOR_READY_TIMEOUT} seconds" >&2
    echo "E: check Fluidd before continuing; power-cycle before any homing test" >&2
    exit 1
fi

INFO=$("$CURL" -fsS --max-time 2 "$API_URL/printer/info" 2>/dev/null || true)
if ! printf '%s' "$INFO" | \
    grep -qE '"state"[[:space:]]*:[[:space:]]*"ready"'; then
    echo "E: Klipper was not ready after K2 motor initialization" >&2
    echo "E: check Fluidd before continuing; power-cycle before any homing test" >&2
    exit 1
fi

echo "I: Klipper ready and K2 motor controller reports ready"

# Only the final successful reset reaches here, including host reloads and
# protected SAVE_CONFIG. Maintenance must never fail a successful recovery.
if [ "$RESTART_CLEAR" = 1 ] && [ -d "$STATE_DIR/clear-page-cache-after-restart" ]; then
    python3 -B "$SCRIPT_DIR/page_cache.py" --protected-restart ||
        echo "W: page-cache clear skipped or unverified. Protected restart succeeded." >&2 || :
fi
