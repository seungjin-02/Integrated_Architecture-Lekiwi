#!/usr/bin/env bash
set -eo pipefail

root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
: "${ROS_WORKSPACE_SETUP:?Set the ROS workspace install/setup.bash path}"
source "${ROS_SETUP:-/opt/ros/jazzy/setup.bash}"
source "$ROS_WORKSPACE_SETUP"

export PYTHONPATH="$root/lekiwi_web_operator${PYTHONPATH:+:$PYTHONPATH}"
export ROS_DOMAIN_ID="${ROS_DOMAIN_ID:-42}"
export ROS_LOCALHOST_ONLY="${ROS_LOCALHOST_ONLY:-1}"

args=(--native-source "$root/prepared-native"
      --web-config "${XLEROBOT_WEB_CONFIG:-$root/runtime/mobile.example.json}")
if [[ -n "${XLEROBOT_WHEEL_PROFILE:-}" ]]; then
    args+=(--wheel-only-profile "$XLEROBOT_WHEEL_PROFILE")
fi
if [[ -n "${XLEROBOT_NAVIGATION_PROFILE:-}" ]]; then
    args+=(--navigation-profile "$XLEROBOT_NAVIGATION_PROFILE")
fi
if [[ "${XLEROBOT_ENABLE_NATIVE_CALIBRATION:-0}" == 1 ]]; then
    args+=(--enable-native-calibration)
fi
if [[ -n "${XLEROBOT_MAP_LIBRARY:-}" ]]; then
    args+=(--library "$XLEROBOT_MAP_LIBRARY")
fi

cd "$root"
exec /usr/bin/python3 -m xlerobot_web_operator "${args[@]}" -- \
    --host "${XLEROBOT_HOST:-127.0.0.1}" --port "${XLEROBOT_PORT:-8080}" "$@"
