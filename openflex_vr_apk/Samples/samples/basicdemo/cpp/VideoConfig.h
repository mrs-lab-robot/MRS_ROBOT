#ifndef VIDEO_CONFIG_H
#define VIDEO_CONFIG_H

#include <string>

struct VideoConfig {
    bool enable_stereo = false;
    std::string ros_host = "192.168.0.110";
    int mono_port = 5600;
    int side_by_side_port = 5603;
    // Legacy fields kept while BasicDemo transitions from dual-stream mode.
    int left_port = 5600;
    int right_port = 5601;
    std::string stereo_transport = "side_by_side";
    float stereo_fullscreen_scale_x = 0.70f;
    float stereo_fullscreen_scale_y = 0.70f;
    float stereo_fullscreen_offset_x = 0.0f;
    float stereo_fullscreen_offset_y = 0.0f;
    bool stereo_fullscreen_preserve_aspect = true;
    bool stereo_fullscreen_debug_border = false;

    static VideoConfig LoadFromFile(const std::string& file_path);
    static VideoConfig LoadFromAssets(struct AAssetManager* asset_manager, const char* filename);
    static VideoConfig Default();
};

#endif  // VIDEO_CONFIG_H
