#!/usr/bin/env bash
set -euo pipefail

test_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
demo_dir="$(cd "${test_dir}/.." && pwd)"
cpp_dir="${demo_dir}/cpp"
basic_demo="${cpp_dir}/BasicDemo.cpp"

if rg -q 'ros_pc_ip_ == "192\.168\.1\.100"' "${basic_demo}"; then
    echo "FAIL: stored IP selection is still gated by the obsolete default IP" >&2
    exit 1
fi

apply_ip_configuration="$({
    awk '
        /^[[:space:]]*bool ApplyRosPcIpConfiguration\(/ { capture = 1 }
        capture { print }
        capture && /^[[:space:]]*\/\/ ========================================$/ { exit }
    ' "${basic_demo}"
})"

if ! rg -q 'RequestVideoClientRestart\(requested_video_width_, requested_video_height_\)' \
        <<<"${apply_ip_configuration}"; then
    echo "FAIL: ApplyRosPcIpConfiguration does not schedule the actual main video restart" >&2
    exit 1
fi

video_start="$({
    awk '
        /^[[:space:]]*void ProcessPendingVideoClientAction\(/ { capture = 1 }
        capture { print }
        capture && /^[[:space:]]*void Apply2DVideoPlaneLayout\(/ { exit }
    ' "${basic_demo}"
})"

if ! rg -q 'StartMono\(' <<<"${video_start}" || \
        ! rg -q 'ros_pc_ip_, video_mono_port_, video_decoder_window_' <<<"${video_start}"; then
    echo "FAIL: 2D video startup does not use the configured mono port" >&2
    exit 1
fi

surface_release="$({
    awk '
        /^[[:space:]]*void ReleaseVideoSurfaceBridge\(/ { capture = 1 }
        capture { print }
        capture && /^[[:space:]]*const char\* VideoPanelButtonText\(/ { exit }
    ' "${basic_demo}"
})"

for required_resource in \
    video_surface_texture_obj_right_ \
    video_surface_obj_right_ \
    video_decoder_window_right_ \
    video_surface_texture_id_right_; do
    if ! rg -q "${required_resource}" <<<"${surface_release}"; then
        echo "FAIL: ReleaseVideoSurfaceBridge does not release ${required_resource}" >&2
        exit 1
    fi
done

binary="${TMPDIR:-/tmp}/ros_ip_configuration_test"
g++ -std=c++17 -Wall -Wextra -Werror \
    -I"${cpp_dir}" \
    "${test_dir}/ros_ip_configuration_test.cpp" \
    "${cpp_dir}/RosIpConfiguration.cpp" \
    -o "${binary}"
"${binary}"
