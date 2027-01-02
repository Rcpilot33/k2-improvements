#!/bin/ash
set -e

cd $(dirname $0)
CURDIR=$(pwd)
REPO_URL="https://github.com/Rcpilot33/k2-improvements.git"
MODEL=$(get_sn_mac.sh model 2>/dev/null) || MODEL=
case "$MODEL" in
    F008|F012|F021) BRANCH="${K2_BRANCH:-main}" ;;
    *) echo "Unsupported printer model: ${MODEL:-unknown}" >&2; exit 1 ;;
esac

EXPECT_BRANCH="no"
for ARG in "$@"; do
    if [ "$EXPECT_BRANCH" = "yes" ]; then
        BRANCH="$ARG"
        EXPECT_BRANCH="no"
        continue
    fi

    case "$ARG" in
        --branch)
            EXPECT_BRANCH="yes"
            ;;
        --branch=*)
            BRANCH="${ARG#--branch=}"
            ;;
    esac
done

if [ "$EXPECT_BRANCH" = "yes" ]; then
    echo "E: --branch requires a branch name." >&2
    exit 2
fi

case "$BRANCH" in
    ""|-*|*[!A-Za-z0-9._/-]*)
        echo "E: invalid branch name: $BRANCH" >&2
        exit 2
        ;;
esac

# Only route each printer to branches with its setup menu.
if [ "$MODEL" = F021 ]; then
    case "$BRANCH" in
        main|integration-testing|development|K2-standard-support|k2-standard-adaptive-mesh) ;;
        *) echo "Unsupported K2 Standard installer branch: $BRANCH. Use main for installation." >&2; exit 1 ;;
    esac
fi
if [ "$MODEL" = F012 ]; then
    case "$BRANCH" in
        main|integration-testing|development|k2-pro-support) ;;
        *) echo "Unsupported K2 Pro installer branch: $BRANCH. Use main for installation." >&2; exit 1 ;;
    esac
fi

if [ "$MODEL" = F021 ]; then
    # The standalone bootstrap downloads this file alongside the script.
    if [ "$CURDIR" != /tmp/bootstrap ] && [ -f "$CURDIR/../installer/detect/printer_fw.sh" ]; then
        . "$CURDIR/../installer/detect/printer_fw.sh"
    elif [ -f "$CURDIR/printer_fw.sh" ]; then
        . "$CURDIR/printer_fw.sh"
    else
        echo 'Missing printer profile check. Download the latest K2 Standard bootstrap.' >&2
        exit 1
    fi
    check_firmware_profile "$MODEL" "$(detect_installed_firmware)" || exit 1
fi

# Run install script from Entware if needed
. "$CURDIR/prerequisites.sh"
if bootstrap_entware_ready "$CURDIR"; then
    echo "I: Entware already installed; skipping Entware install."
else
    echo "I: Installing Entware..."
    sh ./entware/install.sh
    bootstrap_entware_ready "$CURDIR" || { echo 'E: Entware prerequisite verification failed'; exit 1; }
fi

mkdir -p /mnt/UDISK/root
sh "$CURDIR/repository-refresh.sh" \
    "$REPO_URL" \
    "$BRANCH" \
    /mnt/UDISK/root/k2-improvements \
    /mnt/UDISK/root/.k2-improvements/bootstrap-recovery \
    /opt/bin/git
bootstrap_checkout_ready /mnt/UDISK/root/k2-improvements || { echo 'E: installer checkout verification failed'; exit 1; }

START_MENU="no"

for ARG in "$@"; do
    case "$ARG" in
        --menu)
            START_MENU="yes"
            ;;
        --no-menu)
            START_MENU="no"
            ;;
    esac
done

if [ "$START_MENU" = "yes" ]; then
    if [ -t 0 ] || [ -t 1 ]; then
        echo ""
        echo "Start the K2 Improvements installer menu after better-root completes? [y/N]"
        printf "> "
        if read ANSWER </dev/tty; then
            case "$ANSWER" in
                y|Y|yes|YES)
                    START_MENU="yes"
                    ;;
                *)
                    START_MENU="no"
                    ;;
            esac
        else
            echo "W: unable to read menu choice; continuing without the menu."
            START_MENU="no"
        fi
    else
        START_MENU="no"
    fi
fi

if [ "$START_MENU" = "yes" ]; then
    export K2_SKIP_BETTER_ROOT_LOGOUT=1
fi

cd "$CURDIR"

# Run install script from better-root
if ! bootstrap_home_ready; then
    K2_SKIP_BETTER_ROOT_LOGOUT=1 sh ./better-root/install.sh
    bootstrap_home_ready || { echo 'E: persistent root home verification failed'; exit 1; }
    if [ "$START_MENU" != yes ]; then echo 'I: reconnect to use the persistent root home.'; fi
fi

if install_menu_command "$MODEL"; then
    echo 'I: Type k2 from any directory after SSH login to open K2 Improvements.'
else
    echo 'W: Could not install the k2 shortcut. The installer menu is still available by full path.' >&2
fi

if [ "$START_MENU" = "yes" ]; then
    export HOME=/mnt/UDISK/root
    export PATH=/opt/bin:/opt/sbin:/mnt/UDISK/root/bin:$PATH

    cd /mnt/UDISK/root/k2-improvements
    sh ./menu.sh
fi
