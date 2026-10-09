#ifndef STEREO_VIDEO_MANAGER_H
#define STEREO_VIDEO_MANAGER_H

#include "VideoStreamClient.h"

#include <memory>
#include <string>

// Both supported video modes use exactly one OAR3 stream. The mode only
// changes how the complete decoded frame is presented to the two eyes.
class StereoVideoManager {
public:
    StereoVideoManager();
    ~StereoVideoManager();

    void StartMono(const std::string& host, int port, ANativeWindow* window);
    void StartSideBySideStereo(const std::string& host, int port, ANativeWindow* window);
    void Stop();

    bool IsRunning() const;
    VideoStreamClient::Stats GetStats() const;
    bool ConsumeFrameAvailable();

    // Compatibility shims for the old test-version BasicDemo. They all map
    // to the single competition-version OAR3 stream.
    void StartAuto(const std::string& host, int left_port, int right_port,
                   ANativeWindow* left_window, ANativeWindow* right_window);
    bool IsStereoMode() const { return stereo_mode_; }
    VideoStreamClient::Stats GetMonoStats() const { return GetStats(); }
    VideoStreamClient::Stats GetLeftStats() const { return GetStats(); }
    VideoStreamClient::Stats GetRightStats() const { return GetStats(); }
    bool ConsumeMonoFrameAvailable() { return ConsumeFrameAvailable(); }
    bool ConsumeLeftFrameAvailable() { return ConsumeFrameAvailable(); }
    bool ConsumeRightFrameAvailable() { return false; }

private:
    std::unique_ptr<VideoStreamClient> client_;
    bool stereo_mode_ = false;
};

#endif  // STEREO_VIDEO_MANAGER_H
