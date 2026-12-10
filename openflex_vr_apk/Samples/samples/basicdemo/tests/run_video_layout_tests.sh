#!/usr/bin/env bash
set -euo pipefail

test_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
basic_demo="${test_dir}/../cpp/BasicDemo.cpp"

expect() {
    local pattern="$1"
    local message="$2"
    if ! rg -q --fixed-strings "${pattern}" "${basic_demo}"; then
        echo "FAIL: ${message}" >&2
        exit 1
    fi
}

expect 'static constexpr float kVideoPanelDistance = 1.55f;' 'competition video distance is missing'
expect 'static constexpr float kMainVideoPanelWidth = 1.18f;' 'enlarged 2D main-video width is missing'
expect 'static constexpr float kMainVideoPanelHeight = 0.66375f;' 'enlarged 2D main-video height is missing'
expect 'static constexpr float kHandVideoPanelWidth = 0.78f;' 'enlarged 2D hand-video width is missing'
expect 'static constexpr float kHandVideoPanelHeight = 0.43875f;' 'enlarged 2D hand-video height is missing'
expect 'video_plane_->SetScale(MainVideoPanelScale());' 'main video plane does not use the compact 2D scale'
expect 'video_plane_->SetRenderDepthable(false);' 'main video plane remains depthable'
expect '{0.0f, kHeadPanelOffsetY, -kVideoPanelDistance}' 'main video plane does not use competition pose'
expect 'gui_scene.AddObject(left_hand_video_plane_);' 'left hand plane is not in GUI scene'
expect 'gui_scene.AddObject(right_hand_video_plane_);' 'right hand plane is not in GUI scene'
expect 'left_hand_video_plane_->SetScale({kHandVideoPanelWidth, kHandVideoPanelHeight, 1.0f});' 'left hand plane does not use compact 2D scale'
expect 'right_hand_video_plane_->SetScale({kHandVideoPanelWidth, kHandVideoPanelHeight, 1.0f});' 'right hand plane does not use compact 2D scale'
expect 'CreateHandVideoStatusWindow(' 'hand title-bar windows are missing'
expect 'AttachHandVideoStatusWindow(' 'hand title bars are not attached to their video planes'
expect 'head_video_flip_vertical_button_id_' 'head vertical-flip button is missing'
expect 'head_video_flip_horizontal_button_id_' 'head horizontal-flip button is missing'
expect 'left_hand_flip_vertical_button_id_' 'left hand vertical-flip button is missing'
expect 'left_hand_flip_horizontal_button_id_' 'left hand horizontal-flip button is missing'
expect 'right_hand_flip_vertical_button_id_' 'right hand vertical-flip button is missing'
expect 'right_hand_flip_horizontal_button_id_' 'right hand horizontal-flip button is missing'
expect 'XrVector3f MainVideoPanelScale() const' 'main video aspect-ratio helper is missing'
expect 'const float aspect_ratio = static_cast<float>(video_texture_width_) /' 'main video aspect ratio is not derived from decoded dimensions'
expect 'video_plane_->SetStereoMode(false);' '2D panel can still be configured as stereo'
expect 'stereo_video_manager_.StartMono(' '2D mode does not explicitly start the mono receiver'
expect 'stereo_video_manager_.StartSideBySideStereo(' '3D mode does not explicitly start the side-by-side receiver'
expect 'SetHandVideoDisplayEnabled(false);' '3D mode does not disable hand video'
expect 'constexpr int width = 432;' 'hand decoder width is not macroblock-aligned'
expect 'constexpr int height = 240;' 'hand decoder height is not macroblock-aligned'
expect 'kMainVideoPanelHeight * 0.5f + 0.16f' 'video header is not aligned to the enlarged panel'
expect 'XrVector3f header_scale = {kMainVideoPanelWidth, 0.28f, 1.0f};' 'video header width is not aligned to the enlarged panel'
expect 'float chassis_linear_speed_setting_ = 0.3f;' 'default chassis linear speed is not 0.3 m/s'
expect 'float chassis_angular_speed_setting_ = 0.3f;' 'default chassis angular speed is not 0.3 rad/s'

echo 'PASS: video layout checks'
