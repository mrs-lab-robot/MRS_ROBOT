#include "VideoConfig.h"

#include "LogUtils.h"
#include "../../../3rdParty/tinygltf/json.hpp"

#include <android/asset_manager.h>
#include <fstream>

using json = nlohmann::json;

namespace {
void ApplyJson(VideoConfig& config, const json& value) {
    if (value.contains("enable_stereo")) config.enable_stereo = value["enable_stereo"].get<bool>();
    if (value.contains("ros_host")) config.ros_host = value["ros_host"].get<std::string>();
    if (value.contains("mono_port")) config.mono_port = value["mono_port"].get<int>();
    if (value.contains("side_by_side_port")) config.side_by_side_port = value["side_by_side_port"].get<int>();
    if (value.contains("left_port")) config.left_port = value["left_port"].get<int>();
    if (value.contains("right_port")) config.right_port = value["right_port"].get<int>();
    if (value.contains("stereo_transport")) config.stereo_transport = value["stereo_transport"].get<std::string>();
    if (value.contains("stereo_fullscreen_scale_x")) config.stereo_fullscreen_scale_x = value["stereo_fullscreen_scale_x"].get<float>();
    if (value.contains("stereo_fullscreen_scale_y")) config.stereo_fullscreen_scale_y = value["stereo_fullscreen_scale_y"].get<float>();
    if (value.contains("stereo_fullscreen_offset_x")) config.stereo_fullscreen_offset_x = value["stereo_fullscreen_offset_x"].get<float>();
    if (value.contains("stereo_fullscreen_offset_y")) config.stereo_fullscreen_offset_y = value["stereo_fullscreen_offset_y"].get<float>();
    if (value.contains("stereo_fullscreen_preserve_aspect")) config.stereo_fullscreen_preserve_aspect = value["stereo_fullscreen_preserve_aspect"].get<bool>();
    if (value.contains("stereo_fullscreen_debug_border")) config.stereo_fullscreen_debug_border = value["stereo_fullscreen_debug_border"].get<bool>();
}

void LogConfig(const VideoConfig& config, const char* source) {
    PLOGI("VideoConfig loaded from %s", source);
    PLOGI("  mode: %s", config.enable_stereo ? "side_by_side" : "mono");
    PLOGI("  ROS host: %s", config.ros_host.c_str());
    PLOGI("  mono port: %d, SBS port: %d", config.mono_port, config.side_by_side_port);
}
}  // namespace

VideoConfig VideoConfig::LoadFromFile(const std::string& file_path) {
    VideoConfig config = Default();
    try {
        std::ifstream file(file_path);
        if (!file.is_open()) {
            PLOGW("VideoConfig: cannot open %s, using defaults", file_path.c_str());
            return config;
        }
        json value;
        file >> value;
        ApplyJson(config, value);
        LogConfig(config, file_path.c_str());
    } catch (const std::exception& error) {
        PLOGE("VideoConfig: failed to parse JSON: %s", error.what());
    }
    return config;
}

VideoConfig VideoConfig::LoadFromAssets(AAssetManager* asset_manager, const char* filename) {
    VideoConfig config = Default();
    if (!asset_manager) {
        PLOGW("VideoConfig: asset manager is null, using defaults");
        return config;
    }
    AAsset* asset = AAssetManager_open(asset_manager, filename, AASSET_MODE_BUFFER);
    if (!asset) {
        PLOGW("VideoConfig: cannot open asset %s, using defaults", filename);
        return config;
    }
    try {
        const char* buffer = static_cast<const char*>(AAsset_getBuffer(asset));
        const off_t length = AAsset_getLength(asset);
        if (buffer && length > 0) {
            ApplyJson(config, json::parse(std::string(buffer, length)));
            LogConfig(config, filename);
        }
    } catch (const std::exception& error) {
        PLOGE("VideoConfig: failed to parse asset JSON: %s", error.what());
    }
    AAsset_close(asset);
    return config;
}

VideoConfig VideoConfig::Default() {
    VideoConfig config;
    config.left_port = config.mono_port;
    config.right_port = 5601;
    config.stereo_transport = "side_by_side";
    return config;
}
