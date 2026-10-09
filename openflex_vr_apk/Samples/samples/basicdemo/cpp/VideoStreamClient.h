#ifndef PICONATIVEOPENXRSAMPLES_VIDEOSTREAMCLIENT_H
#define PICONATIVEOPENXRSAMPLES_VIDEOSTREAMCLIENT_H

#include <atomic>
#include <chrono>
#include <cstdint>
#include <deque>
#include <mutex>
#include <string>
#include <thread>
#include <vector>

struct AMediaCodec;
struct AMediaFormat;
struct ANativeWindow;

class VideoStreamClient {
public:
    enum class CodecType {
        Unknown = 0,
        H264,
        Hevc,
        Av1,
    };

    enum class StreamLayout : uint8_t {
        Unknown = 0,
        Mono = 1,
        SideBySide = 2,
    };

    struct Frame {
        int width = 0;
        int height = 0;
        int64_t timestamp_ns = 0;
        std::vector<uint8_t> rgba_pixels;
    };

    struct Stats {
        bool connected = false;
        uint64_t frames_received = 0;
        uint64_t frames_decoded = 0;
        uint64_t chunks_received = 0;
        uint64_t chunks_lost = 0;
        uint64_t stale_chunks_dropped = 0;
        uint64_t incomplete_frames_dropped = 0;
        uint64_t frames_presented = 0;
        int width = 0;
        int height = 0;
        int64_t last_timestamp_ns = 0;
        std::string endpoint;
        std::string codec;
        std::string last_error;
    };

    VideoStreamClient();
    ~VideoStreamClient();

    void Start();
    void Stop();
    void SetEndpoint(const std::string& host, int port);
    void SetOutputWindow(ANativeWindow* window);
    void SetExpectedStreamLayout(StreamLayout layout);
    void RequestReconnect();

    bool ConsumeLatestFrame(Frame& out_frame);
    bool ConsumeFrameAvailable();
    Stats GetStats() const;

private:
    struct PendingAccessUnit {
        CodecType codec_type = CodecType::Unknown;
        uint8_t flags = 0;
        uint32_t frame_index = 0;
        uint32_t frame_size = 0;
        uint16_t chunk_count = 0;
        uint16_t chunks_received = 0;
        int width = 0;
        int height = 0;
        int64_t timestamp_ns = 0;
        std::chrono::steady_clock::time_point first_seen_time;
        std::vector<uint8_t> payload;
        std::vector<uint8_t> chunk_received;
    };

    void WorkerLoop();
    bool ConnectOnce(const std::string& host, int port);
    bool ReadFrameFromSocket(int socket_fd);
    bool SendHello(int socket_fd);
    bool SendFeedback(int socket_fd);  // 新增：发送反馈包
    bool ProcessPacket(const uint8_t* data, std::size_t size);
    bool QueueCompletedAccessUnit(PendingAccessUnit&& access_unit);
    bool EnsureDecoder(int width, int height, CodecType codec_type);
    bool QueueAccessUnit(const uint8_t* data, std::size_t size, int64_t timestamp_ns, bool keyframe);
    void DrainDecoder();
    void AccountPendingAccessUnitLoss(const PendingAccessUnit& access_unit, const char* reason);
    void AccountStaleChunkDrop();
    void DropPendingAccessUnitsOlderThan(uint32_t frame_index);
    PendingAccessUnit* FindPendingAccessUnit(uint32_t frame_index);
    PendingAccessUnit* CreatePendingAccessUnit(CodecType codec_type, uint8_t flags,
                                               uint32_t frame_index, uint32_t frame_size,
                                               uint16_t chunk_count, int width, int height,
                                               int64_t timestamp_ns);
    void DropExpiredPendingAccessUnits();
    void PrunePendingAccessUnits(std::size_t max_pending_units);
    void ResetDecoder();
    void ResetPendingAccessUnit();
    void CloseSocket();

    mutable std::mutex endpoint_mutex_;
    std::string host_;
    int port_ = 0;

    mutable std::mutex frame_mutex_;
    Frame latest_frame_;
    bool has_pending_frame_ = false;

    mutable std::mutex stats_mutex_;
    Stats stats_;

    // 反馈统计（用于自适应码率）
    uint32_t frames_received_last_second_ = 0;
    uint32_t frames_decoded_last_second_ = 0;
    uint32_t chunks_received_last_second_ = 0;
    uint32_t chunks_lost_last_second_ = 0;
    std::chrono::steady_clock::time_point last_feedback_time_;
    std::chrono::steady_clock::time_point last_stats_log_time_;

    mutable std::mutex socket_mutex_;
    int socket_fd_ = -1;

    mutable std::mutex output_mutex_;
    ANativeWindow* configured_output_window_ = nullptr;

    AMediaCodec* decoder_ = nullptr;
    AMediaFormat* decoder_format_ = nullptr;
    int decoder_width_ = 0;
    int decoder_height_ = 0;
    CodecType decoder_codec_type_ = CodecType::Unknown;
    bool waiting_for_keyframe_ = true;
    std::atomic<bool> frame_available_{false};
    std::chrono::steady_clock::time_point last_hello_sent_{};
    std::atomic<uint8_t> expected_stream_layout_{static_cast<uint8_t>(StreamLayout::Unknown)};
    std::deque<PendingAccessUnit> pending_access_units_;
    bool has_last_queued_frame_index_ = false;
    uint32_t last_queued_frame_index_ = 0;
    int64_t last_queued_timestamp_ns_ = 0;
    bool has_latest_seen_frame_index_ = false;
    uint32_t latest_seen_frame_index_ = 0;

    std::atomic<bool> running_{false};
    std::thread worker_thread_;
};

#endif  // PICONATIVEOPENXRSAMPLES_VIDEOSTREAMCLIENT_H
