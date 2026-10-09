#include "StereoVideoManager.h"

#include "LogUtils.h"

StereoVideoManager::StereoVideoManager() {
    PLOGI("StereoVideoManager created");
}

StereoVideoManager::~StereoVideoManager() {
    Stop();
}

void StereoVideoManager::StartMono(const std::string& host, int port, ANativeWindow* window) {
    Stop();
    stereo_mode_ = false;
    PLOGI("Starting RealSense mono stream: %s:%d", host.c_str(), port);
    client_ = std::make_unique<VideoStreamClient>();
    client_->SetExpectedStreamLayout(VideoStreamClient::StreamLayout::Mono);
    client_->SetEndpoint(host, port);
    client_->SetOutputWindow(window);
    client_->Start();
}

void StereoVideoManager::StartSideBySideStereo(const std::string& host, int port,
                                               ANativeWindow* window) {
    Stop();
    stereo_mode_ = true;
    PLOGI("Starting USB side-by-side stereo stream: %s:%d", host.c_str(), port);
    client_ = std::make_unique<VideoStreamClient>();
    client_->SetExpectedStreamLayout(VideoStreamClient::StreamLayout::SideBySide);
    client_->SetEndpoint(host, port);
    client_->SetOutputWindow(window);
    client_->Start();
}

void StereoVideoManager::Stop() {
    if (client_) {
        client_->Stop();
        client_.reset();
        PLOGI("Video stream stopped");
    }
    stereo_mode_ = false;
}

bool StereoVideoManager::IsRunning() const {
    return client_ != nullptr;
}

VideoStreamClient::Stats StereoVideoManager::GetStats() const {
    return client_ ? client_->GetStats() : VideoStreamClient::Stats{};
}

bool StereoVideoManager::ConsumeFrameAvailable() {
    return client_ && client_->ConsumeFrameAvailable();
}

void StereoVideoManager::StartAuto(const std::string& host, int left_port, int right_port,
                                   ANativeWindow* left_window, ANativeWindow* right_window) {
    (void)right_port;
    (void)right_window;
    // The competition protocol uses one stream and declares its layout in the
    // OAR3 header. Keep the old entry point as a mono fallback for callers
    // that have not yet switched to explicit mode selection.
    StartMono(host, left_port, left_window);
}
