#include "VideoStreamClient.h"

#include "LogUtils.h"

#include <android/native_window.h>
#include <media/NdkImage.h>
#include <media/NdkImageReader.h>
#include <media/NdkMediaCodec.h>
#include <media/NdkMediaError.h>
#include <media/NdkMediaFormat.h>

#include <arpa/inet.h>
#include <cerrno>
#include <chrono>
#include <cstring>
#include <dlfcn.h>
#include <netinet/in.h>
#include <sys/socket.h>
#include <thread>
#include <unistd.h>

namespace {
    constexpr char kHelloMagic[] = {'O', 'A', 'R', 'H'};
    constexpr char kChunkMagic[] = {'O', 'A', 'R', '3'};
    constexpr char kFeedbackMagic[] = {'O', 'A', 'R', 'F'};  // 新增：反馈包标识
    constexpr uint8_t kProtocolVersion = 1;
    constexpr std::size_t kRtpHeaderSize = 12;
    constexpr std::size_t kChunkHeaderSize = 32;
    constexpr std::size_t kMaxUdpPacketSize = 2048;
    constexpr std::size_t kHostMaxDatagramSize = 1200;
    constexpr std::size_t kMaxChunkPayloadSize =
            kHostMaxDatagramSize - kRtpHeaderSize - kChunkHeaderSize;
    constexpr std::size_t kMaxPayloadSize = 8 * 1024 * 1024;
    constexpr std::size_t kFeedbackPacketSize = 32;  // 反馈包大小
    constexpr std::size_t kMaxPacketsPerRead = 64;
    constexpr std::size_t kMaxPendingAccessUnits = 1;
    constexpr auto kReconnectDelay = std::chrono::milliseconds(1000);
    constexpr auto kHelloInterval = std::chrono::milliseconds(500);
    constexpr auto kFeedbackInterval = std::chrono::milliseconds(1000);  // 反馈间隔
    constexpr auto kStatsLogInterval = std::chrono::milliseconds(5000);
    constexpr auto kPendingAccessUnitTimeout = std::chrono::milliseconds(80);
    constexpr uint8_t kCodecH264 = 1;
    constexpr uint8_t kCodecHevc = 2;
    constexpr uint8_t kCodecAv1 = 3;
    constexpr char kH264MimeType[] = "video/avc";
    constexpr char kAv1MimeType[] = "video/av01";
    constexpr char kHevcMimeType[] = "video/hevc";
    constexpr uint8_t kFlagKeyframe = 1U << 0;

    VideoStreamClient::CodecType CodecTypeFromWire(uint8_t codec) {
        if (codec == kCodecH264) {
            return VideoStreamClient::CodecType::H264;
        }
        if (codec == kCodecHevc) {
            return VideoStreamClient::CodecType::Hevc;
        }
        if (codec == kCodecAv1) {
            return VideoStreamClient::CodecType::Av1;
        }
        return VideoStreamClient::CodecType::Unknown;
    }

    const char* CodecName(VideoStreamClient::CodecType codec_type) {
        switch (codec_type) {
            case VideoStreamClient::CodecType::H264:
                return "H264";
            case VideoStreamClient::CodecType::Hevc:
                return "HEVC";
            case VideoStreamClient::CodecType::Av1:
                return "AV1";
            case VideoStreamClient::CodecType::Unknown:
            default:
                return "Unknown";
        }
    }

    const char* MimeTypeForCodec(VideoStreamClient::CodecType codec_type) {
        switch (codec_type) {
            case VideoStreamClient::CodecType::H264:
                return kH264MimeType;
            case VideoStreamClient::CodecType::Hevc:
                return kHevcMimeType;
            case VideoStreamClient::CodecType::Av1:
                return kAv1MimeType;
            case VideoStreamClient::CodecType::Unknown:
            default:
                return nullptr;
        }
    }

    uint16_t ReadBigEndian16(const uint8_t* buffer) {
        return static_cast<uint16_t>((static_cast<uint16_t>(buffer[0]) << 8) |
                                     static_cast<uint16_t>(buffer[1]));
    }

    uint32_t ReadBigEndian32(const uint8_t* buffer) {
        return (static_cast<uint32_t>(buffer[0]) << 24) |
               (static_cast<uint32_t>(buffer[1]) << 16) |
               (static_cast<uint32_t>(buffer[2]) << 8) |
               static_cast<uint32_t>(buffer[3]);
    }

    uint64_t ReadBigEndian64(const uint8_t* buffer) {
        return (static_cast<uint64_t>(buffer[0]) << 56) |
               (static_cast<uint64_t>(buffer[1]) << 48) |
               (static_cast<uint64_t>(buffer[2]) << 40) |
               (static_cast<uint64_t>(buffer[3]) << 32) |
               (static_cast<uint64_t>(buffer[4]) << 24) |
               (static_cast<uint64_t>(buffer[5]) << 16) |
               (static_cast<uint64_t>(buffer[6]) << 8) |
               static_cast<uint64_t>(buffer[7]);
    }

    std::size_t ExpectedChunkCount(std::uint32_t frame_size) {
        return (static_cast<std::size_t>(frame_size) + kMaxChunkPayloadSize - 1U) /
               kMaxChunkPayloadSize;
    }

    inline uint8_t ClampToByte(int value) {
        if (value < 0) {
            return 0;
        }
        if (value > 255) {
            return 255;
        }
        return static_cast<uint8_t>(value);
    }

    bool ShouldLogDetailedConversionFailure() {
        static int remaining_logs = 20;
        if (remaining_logs <= 0) {
            return false;
        }
        --remaining_logs;
        return true;
    }

    using LockPlanesFn = int (*)(AHardwareBuffer*, uint64_t, int32_t, const ARect*, AHardwareBuffer_Planes*);

    int LockHardwareBufferPlanesCompat(AHardwareBuffer* buffer,
                                       uint64_t usage,
                                       int32_t fence,
                                       const ARect* rect,
                                       AHardwareBuffer_Planes* out_planes) {
        static LockPlanesFn lock_planes_fn = []() -> LockPlanesFn {
            void* symbol = dlsym(RTLD_DEFAULT, "AHardwareBuffer_lockPlanes");
            return reinterpret_cast<LockPlanesFn>(symbol);
        }();

        if (lock_planes_fn == nullptr) {
            return -38;
        }
        return lock_planes_fn(buffer, usage, fence, rect, out_planes);
    }

    bool ConvertYuvPlanesToRgba(const uint8_t* y_data,
                                const uint8_t* u_data,
                                const uint8_t* v_data,
                                int y_row_stride,
                                int u_row_stride,
                                int v_row_stride,
                                int y_pixel_stride,
                                int u_pixel_stride,
                                int v_pixel_stride,
                                int width,
                                int height,
                                VideoStreamClient::Frame& frame) {
        if (y_data == nullptr || u_data == nullptr || v_data == nullptr ||
            y_row_stride <= 0 || u_row_stride <= 0 || v_row_stride <= 0 ||
            y_pixel_stride <= 0 || u_pixel_stride <= 0 || v_pixel_stride <= 0 ||
            width <= 0 || height <= 0) {
            return false;
        }

        frame.width = width;
        frame.height = height;
        frame.rgba_pixels.resize(static_cast<std::size_t>(width) * static_cast<std::size_t>(height) * 4U);

        for (int y = 0; y < height; ++y) {
            const uint8_t* y_row = y_data + static_cast<std::size_t>(y) * static_cast<std::size_t>(y_row_stride);
            const uint8_t* u_row = u_data + static_cast<std::size_t>(y / 2) * static_cast<std::size_t>(u_row_stride);
            const uint8_t* v_row = v_data + static_cast<std::size_t>(y / 2) * static_cast<std::size_t>(v_row_stride);

            for (int x = 0; x < width; ++x) {
                const int y_value = static_cast<int>(y_row[static_cast<std::size_t>(x) * static_cast<std::size_t>(y_pixel_stride)]);
                const int u_value = static_cast<int>(u_row[static_cast<std::size_t>(x / 2) * static_cast<std::size_t>(u_pixel_stride)]);
                const int v_value = static_cast<int>(v_row[static_cast<std::size_t>(x / 2) * static_cast<std::size_t>(v_pixel_stride)]);

                const int c = y_value - 16;
                const int d = u_value - 128;
                const int e = v_value - 128;

                const int r = (298 * c + 409 * e + 128) >> 8;
                const int g = (298 * c - 100 * d - 208 * e + 128) >> 8;
                const int b = (298 * c + 516 * d + 128) >> 8;

                const std::size_t out_index =
                        (static_cast<std::size_t>(y) * static_cast<std::size_t>(width) +
                         static_cast<std::size_t>(x)) * 4U;
                frame.rgba_pixels[out_index + 0] = ClampToByte(r);
                frame.rgba_pixels[out_index + 1] = ClampToByte(g);
                frame.rgba_pixels[out_index + 2] = ClampToByte(b);
                frame.rgba_pixels[out_index + 3] = 255;
            }
        }

        return true;
    }

    bool ConvertRgba8888ImageToRgba(AImage* image, VideoStreamClient::Frame& frame) {
        uint8_t* rgba_data = nullptr;
        int rgba_len = 0;
        int row_stride = 0;
        int pixel_stride = 0;
        if (AImage_getPlaneData(image, 0, &rgba_data, &rgba_len) != AMEDIA_OK ||
            AImage_getPlaneRowStride(image, 0, &row_stride) != AMEDIA_OK ||
            AImage_getPlanePixelStride(image, 0, &pixel_stride) != AMEDIA_OK) {
            PLOGW("VideoStreamClient: RGBA image plane query failed");
            return false;
        }

        if (rgba_data == nullptr || rgba_len <= 0 || row_stride <= 0 || pixel_stride < 4 ||
            frame.width <= 0 || frame.height <= 0) {
            PLOGW("VideoStreamClient: invalid RGBA plane data len=%d row_stride=%d pixel_stride=%d size=%dx%d",
                  rgba_len, row_stride, pixel_stride, frame.width, frame.height);
            return false;
        }

        frame.rgba_pixels.resize(static_cast<std::size_t>(frame.width) * static_cast<std::size_t>(frame.height) * 4U);
        const std::size_t dst_row_bytes = static_cast<std::size_t>(frame.width) * 4U;
        for (int y = 0; y < frame.height; ++y) {
            const std::size_t src_row_offset = static_cast<std::size_t>(y) * static_cast<std::size_t>(row_stride);
            if (src_row_offset + dst_row_bytes > static_cast<std::size_t>(rgba_len)) {
                PLOGW("VideoStreamClient: RGBA row out of range row=%d offset=%zu dst_row_bytes=%zu len=%d",
                      y, src_row_offset, dst_row_bytes, rgba_len);
                return false;
            }

            const uint8_t* src = rgba_data + src_row_offset;
            uint8_t* dst = frame.rgba_pixels.data() + static_cast<std::size_t>(y) * dst_row_bytes;
            if (pixel_stride == 4) {
                std::memcpy(dst, src, dst_row_bytes);
                continue;
            }

            for (int x = 0; x < frame.width; ++x) {
                const std::size_t src_index = static_cast<std::size_t>(x) * static_cast<std::size_t>(pixel_stride);
                const std::size_t dst_index = static_cast<std::size_t>(x) * 4U;
                if (src_row_offset + src_index + 3 >= static_cast<std::size_t>(rgba_len)) {
                    PLOGW("VideoStreamClient: RGBA pixel out of range row=%d col=%d src_index=%zu len=%d",
                          y, x, src_row_offset + src_index, rgba_len);
                    return false;
                }
                dst[dst_index + 0] = src[src_index + 0];
                dst[dst_index + 1] = src[src_index + 1];
                dst[dst_index + 2] = src[src_index + 2];
                dst[dst_index + 3] = src[src_index + 3];
            }
        }

        return true;
    }

    bool ConvertYuv420ImageToRgba(AImage* image, VideoStreamClient::Frame& frame) {
        if (image == nullptr) {
            return false;
        }

        int32_t width = 0;
        int32_t height = 0;
        int32_t format = 0;
        if (AImage_getWidth(image, &width) != AMEDIA_OK ||
            AImage_getHeight(image, &height) != AMEDIA_OK ||
            AImage_getFormat(image, &format) != AMEDIA_OK) {
            PLOGW("VideoStreamClient: failed to query decoded image metadata");
            return false;
        }
        if (width <= 0 || height <= 0) {
            PLOGW("VideoStreamClient: invalid decoded image size %dx%d", width, height);
            return false;
        }

        frame.width = width;
        frame.height = height;

        if (format == AIMAGE_FORMAT_RGBA_8888) {
            return ConvertRgba8888ImageToRgba(image, frame);
        }
        if (format != AIMAGE_FORMAT_YUV_420_888) {
            PLOGW("VideoStreamClient: unsupported decoded image format=%d size=%dx%d", format, width, height);
            return false;
        }

        uint8_t* y_data = nullptr;
        uint8_t* u_data = nullptr;
        uint8_t* v_data = nullptr;
        int y_len = 0;
        int u_len = 0;
        int v_len = 0;
        int y_row_stride = 0;
        int u_row_stride = 0;
        int v_row_stride = 0;
        int y_pixel_stride = 1;
        int u_pixel_stride = 1;
        int v_pixel_stride = 1;

        if (AImage_getPlaneData(image, 0, &y_data, &y_len) != AMEDIA_OK ||
            AImage_getPlaneData(image, 1, &u_data, &u_len) != AMEDIA_OK ||
            AImage_getPlaneData(image, 2, &v_data, &v_len) != AMEDIA_OK ||
            AImage_getPlaneRowStride(image, 0, &y_row_stride) != AMEDIA_OK ||
            AImage_getPlaneRowStride(image, 1, &u_row_stride) != AMEDIA_OK ||
            AImage_getPlaneRowStride(image, 2, &v_row_stride) != AMEDIA_OK ||
            AImage_getPlanePixelStride(image, 0, &y_pixel_stride) != AMEDIA_OK ||
            AImage_getPlanePixelStride(image, 1, &u_pixel_stride) != AMEDIA_OK ||
            AImage_getPlanePixelStride(image, 2, &v_pixel_stride) != AMEDIA_OK) {
            if (ShouldLogDetailedConversionFailure()) {
                PLOGW("VideoStreamClient: failed to query YUV plane metadata for decoded image");
            }
            return false;
        }

        if (y_data == nullptr || u_data == nullptr || v_data == nullptr ||
            y_len <= 0 || u_len <= 0 || v_len <= 0 ||
            y_row_stride <= 0 || u_row_stride <= 0 || v_row_stride <= 0 ||
            y_pixel_stride <= 0 || u_pixel_stride <= 0 || v_pixel_stride <= 0) {
            AHardwareBuffer* hardware_buffer = nullptr;
            if (AImage_getHardwareBuffer(image, &hardware_buffer) == AMEDIA_OK &&
                hardware_buffer != nullptr) {
                AHardwareBuffer_Planes planes{};
                const int lock_result = LockHardwareBufferPlanesCompat(
                        hardware_buffer, AHARDWAREBUFFER_USAGE_CPU_READ_RARELY, -1, nullptr, &planes);
                if (lock_result == 0) {
                    const bool converted =
                            planes.planeCount >= 3 &&
                            ConvertYuvPlanesToRgba(
                                    static_cast<const uint8_t*>(planes.planes[0].data),
                                    static_cast<const uint8_t*>(planes.planes[1].data),
                                    static_cast<const uint8_t*>(planes.planes[2].data),
                                    static_cast<int>(planes.planes[0].rowStride),
                                    static_cast<int>(planes.planes[1].rowStride),
                                    static_cast<int>(planes.planes[2].rowStride),
                                    static_cast<int>(planes.planes[0].pixelStride),
                                    static_cast<int>(planes.planes[1].pixelStride),
                                    static_cast<int>(planes.planes[2].pixelStride),
                                    width,
                                    height,
                                    frame);
                    AHardwareBuffer_unlock(hardware_buffer, nullptr);
                    if (converted) {
                        if (ShouldLogDetailedConversionFailure()) {
                            PLOGI("VideoStreamClient: converted decoded frame via hardware buffer planes fallback");
                        }
                        return true;
                    }
                    if (ShouldLogDetailedConversionFailure()) {
                        PLOGW("VideoStreamClient: hardware buffer planes invalid planeCount=%u y=%p/%u/%u u=%p/%u/%u v=%p/%u/%u",
                              planes.planeCount,
                              planes.planes[0].data,
                              planes.planes[0].rowStride,
                              planes.planes[0].pixelStride,
                              planes.planeCount > 1 ? planes.planes[1].data : nullptr,
                              planes.planeCount > 1 ? planes.planes[1].rowStride : 0,
                              planes.planeCount > 1 ? planes.planes[1].pixelStride : 0,
                              planes.planeCount > 2 ? planes.planes[2].data : nullptr,
                              planes.planeCount > 2 ? planes.planes[2].rowStride : 0,
                              planes.planeCount > 2 ? planes.planes[2].pixelStride : 0);
                    }
                } else if (ShouldLogDetailedConversionFailure()) {
                    PLOGW("VideoStreamClient: AHardwareBuffer_lockPlanes failed result=%d", lock_result);
                }
            }
            if (ShouldLogDetailedConversionFailure()) {
                PLOGW("VideoStreamClient: invalid YUV planes y=%p/%d stride=%d/%d u=%p/%d stride=%d/%d v=%p/%d stride=%d/%d size=%dx%d",
                      static_cast<void*>(y_data), y_len, y_row_stride, y_pixel_stride,
                      static_cast<void*>(u_data), u_len, u_row_stride, u_pixel_stride,
                      static_cast<void*>(v_data), v_len, v_row_stride, v_pixel_stride,
                      width, height);
            }
            return false;
        }

        frame.rgba_pixels.resize(static_cast<std::size_t>(width) * static_cast<std::size_t>(height) * 4U);

        for (int y = 0; y < height; ++y) {
            const std::size_t y_row_offset = static_cast<std::size_t>(y) * static_cast<std::size_t>(y_row_stride);
            const std::size_t uv_row_offset =
                    static_cast<std::size_t>(y / 2) * static_cast<std::size_t>(u_row_stride);
            const std::size_t vv_row_offset =
                    static_cast<std::size_t>(y / 2) * static_cast<std::size_t>(v_row_stride);

            if (y_row_offset >= static_cast<std::size_t>(y_len) ||
                uv_row_offset >= static_cast<std::size_t>(u_len) ||
                vv_row_offset >= static_cast<std::size_t>(v_len)) {
                if (ShouldLogDetailedConversionFailure()) {
                    PLOGW("VideoStreamClient: YUV row offset out of range y=%d y_off=%zu/%d u_off=%zu/%d v_off=%zu/%d",
                          y, y_row_offset, y_len, uv_row_offset, u_len, vv_row_offset, v_len);
                }
                return false;
            }

            const uint8_t* y_row = y_data + y_row_offset;
            const uint8_t* u_row = u_data + uv_row_offset;
            const uint8_t* v_row = v_data + vv_row_offset;

            for (int x = 0; x < width; ++x) {
                const std::size_t y_index =
                        static_cast<std::size_t>(x) * static_cast<std::size_t>(y_pixel_stride);
                const std::size_t u_index =
                        static_cast<std::size_t>(x / 2) * static_cast<std::size_t>(u_pixel_stride);
                const std::size_t v_index =
                        static_cast<std::size_t>(x / 2) * static_cast<std::size_t>(v_pixel_stride);

                if (y_row_offset + y_index >= static_cast<std::size_t>(y_len) ||
                    uv_row_offset + u_index >= static_cast<std::size_t>(u_len) ||
                    vv_row_offset + v_index >= static_cast<std::size_t>(v_len)) {
                    if (ShouldLogDetailedConversionFailure()) {
                        PLOGW("VideoStreamClient: YUV pixel out of range row=%d col=%d y=%zu/%d u=%zu/%d v=%zu/%d",
                              y, x,
                              y_row_offset + y_index, y_len,
                              uv_row_offset + u_index, u_len,
                              vv_row_offset + v_index, v_len);
                    }
                    return false;
                }

                const int y_value = static_cast<int>(y_row[y_index]);
                const int u_value = static_cast<int>(u_row[u_index]);
                const int v_value = static_cast<int>(v_row[v_index]);

                const int c = y_value - 16;
                const int d = u_value - 128;
                const int e = v_value - 128;

                const int r = (298 * c + 409 * e + 128) >> 8;
                const int g = (298 * c - 100 * d - 208 * e + 128) >> 8;
                const int b = (298 * c + 516 * d + 128) >> 8;

                const std::size_t out_index =
                        (static_cast<std::size_t>(y) * static_cast<std::size_t>(width) +
                         static_cast<std::size_t>(x)) * 4U;
                frame.rgba_pixels[out_index + 0] = ClampToByte(r);
                frame.rgba_pixels[out_index + 1] = ClampToByte(g);
                frame.rgba_pixels[out_index + 2] = ClampToByte(b);
                frame.rgba_pixels[out_index + 3] = 255;
            }
        }

        return true;
    }
}  // namespace

VideoStreamClient::VideoStreamClient() = default;

VideoStreamClient::~VideoStreamClient() {
    Stop();
}

void VideoStreamClient::Start() {
    bool expected = false;
    if (!running_.compare_exchange_strong(expected, true)) {
        return;
    }
    worker_thread_ = std::thread(&VideoStreamClient::WorkerLoop, this);
}

void VideoStreamClient::Stop() {
    bool expected = true;
    if (!running_.compare_exchange_strong(expected, false)) {
        return;
    }
    CloseSocket();
    if (worker_thread_.joinable()) {
        worker_thread_.join();
    }
    ResetDecoder();
}

void VideoStreamClient::SetEndpoint(const std::string& host, int port) {
    {
        std::lock_guard<std::mutex> lock(endpoint_mutex_);
        host_ = host;
        port_ = port;
    }
    {
        std::lock_guard<std::mutex> lock(stats_mutex_);
        stats_.endpoint = host.empty() ? std::string() : host + ":" + std::to_string(port);
        if (host.empty()) {
            stats_.last_error = "video endpoint not configured";
        } else {
            stats_.last_error = "waiting for RTP stream";
        }
    }
    RequestReconnect();
}

void VideoStreamClient::SetOutputWindow(ANativeWindow* window) {
    bool changed = false;
    {
        std::lock_guard<std::mutex> lock(output_mutex_);
        if (configured_output_window_ != window) {
            if (configured_output_window_ != nullptr) {
                ANativeWindow_release(configured_output_window_);
                configured_output_window_ = nullptr;
            }
            if (window != nullptr) {
                ANativeWindow_acquire(window);
                configured_output_window_ = window;
            }
            changed = true;
        }
    }

    if (changed) {
        RequestReconnect();
    }
}

void VideoStreamClient::SetExpectedStreamLayout(StreamLayout layout) {
    expected_stream_layout_.store(static_cast<uint8_t>(layout));
}

void VideoStreamClient::RequestReconnect() {
    CloseSocket();
}

bool VideoStreamClient::ConsumeLatestFrame(Frame& out_frame) {
    std::lock_guard<std::mutex> lock(frame_mutex_);
    if (!has_pending_frame_) {
        return false;
    }
    out_frame = std::move(latest_frame_);
    latest_frame_ = Frame{};
    has_pending_frame_ = false;
    return true;
}

bool VideoStreamClient::ConsumeFrameAvailable() {
    const bool available = frame_available_.exchange(false);
    if (available) {
        std::lock_guard<std::mutex> lock(stats_mutex_);
        stats_.frames_presented++;
    }
    return available;
}

VideoStreamClient::Stats VideoStreamClient::GetStats() const {
    std::lock_guard<std::mutex> lock(stats_mutex_);
    return stats_;
}

void VideoStreamClient::WorkerLoop() {
    while (running_.load()) {
        std::string host;
        int port = 0;
        {
            std::lock_guard<std::mutex> lock(endpoint_mutex_);
            host = host_;
            port = port_;
        }

        if (host.empty() || port <= 0) {
            std::this_thread::sleep_for(kReconnectDelay);
            continue;
        }

        if (!ConnectOnce(host, port)) {
            std::this_thread::sleep_for(kReconnectDelay);
            continue;
        }

        while (running_.load()) {
            int active_socket = -1;
            {
                std::lock_guard<std::mutex> lock(socket_mutex_);
                active_socket = socket_fd_;
            }
            if (active_socket < 0) {
                break;
            }
            const auto now = std::chrono::steady_clock::now();

            // 发送 Hello 包
            if (last_hello_sent_ == std::chrono::steady_clock::time_point{} ||
                now - last_hello_sent_ >= kHelloInterval) {
                if (!SendHello(active_socket)) {
                    break;
                }
                last_hello_sent_ = now;
            }

            // 发送反馈包（自适应码率）
            if (last_feedback_time_ == std::chrono::steady_clock::time_point{} ||
                now - last_feedback_time_ >= kFeedbackInterval) {
                SendFeedback(active_socket);  // 不中断连接
                last_feedback_time_ = now;
            }

            if (!ReadFrameFromSocket(active_socket)) {
                break;
            }
        }

        CloseSocket();
        ResetDecoder();
        ResetPendingAccessUnit();
        {
            std::lock_guard<std::mutex> lock(stats_mutex_);
            stats_.connected = false;
            stats_.codec.clear();
        }
        if (running_.load()) {
            std::this_thread::sleep_for(kReconnectDelay);
        }
    }
}

bool VideoStreamClient::ConnectOnce(const std::string& host, int port) {
    const int socket_fd = ::socket(AF_INET, SOCK_DGRAM, 0);
    if (socket_fd < 0) {
        std::lock_guard<std::mutex> lock(stats_mutex_);
        stats_.last_error = "socket() failed: " + std::string(std::strerror(errno));
        return false;
    }

    const int rcvbuf_size = 2 * 1024 * 1024;
    ::setsockopt(socket_fd, SOL_SOCKET, SO_RCVBUF, &rcvbuf_size, sizeof(rcvbuf_size));
    const int sndbuf_size = 64 * 1024;
    ::setsockopt(socket_fd, SOL_SOCKET, SO_SNDBUF, &sndbuf_size, sizeof(sndbuf_size));

    timeval timeout{};
    timeout.tv_sec = 0;
    timeout.tv_usec = 100000;
    ::setsockopt(socket_fd, SOL_SOCKET, SO_RCVTIMEO, &timeout, sizeof(timeout));

    sockaddr_in address{};
    address.sin_family = AF_INET;
    address.sin_port = htons(static_cast<uint16_t>(port));
    if (::inet_pton(AF_INET, host.c_str(), &address.sin_addr) != 1) {
        {
            std::lock_guard<std::mutex> lock(stats_mutex_);
            stats_.last_error = "invalid video host: " + host;
        }
        ::close(socket_fd);
        return false;
    }

    if (::connect(socket_fd, reinterpret_cast<const sockaddr*>(&address), sizeof(address)) != 0) {
        {
            std::lock_guard<std::mutex> lock(stats_mutex_);
            stats_.last_error = "connect() failed: " + std::string(std::strerror(errno));
        }
        ::close(socket_fd);
        return false;
    }

    {
        std::lock_guard<std::mutex> lock(socket_mutex_);
        socket_fd_ = socket_fd;
    }
    last_hello_sent_ = std::chrono::steady_clock::time_point{};
    ResetPendingAccessUnit();
    {
        std::lock_guard<std::mutex> lock(stats_mutex_);
        stats_.connected = false;
        stats_.last_error = "waiting for RTP stream";
    }
    PLOGI("VideoStreamClient: UDP endpoint ready for %s:%d", host.c_str(), port);
    return true;
}

bool VideoStreamClient::ReadFrameFromSocket(int socket_fd) {
    bool processed_packet = false;
    for (std::size_t i = 0; i < kMaxPacketsPerRead; ++i) {
        uint8_t packet[kMaxUdpPacketSize];
        const int flags = processed_packet ? MSG_DONTWAIT : 0;
        const ssize_t received = ::recv(socket_fd, packet, sizeof(packet), flags);
        if (received > 0) {
            processed_packet = true;
            if (!ProcessPacket(packet, static_cast<std::size_t>(received))) {
                return false;
            }
            continue;
        }
        if (received == 0) {
            break;
        }
        if (errno == EINTR) {
            continue;
        }
        if (errno == EAGAIN || errno == EWOULDBLOCK) {
            break;
        }

        std::lock_guard<std::mutex> lock(stats_mutex_);
        stats_.last_error = "recv() failed: " + std::string(std::strerror(errno));
        return false;
    }

    DropExpiredPendingAccessUnits();
    return true;
}

bool VideoStreamClient::SendHello(int socket_fd) {
    uint8_t hello_packet[8] = {0};
    std::memcpy(hello_packet, kHelloMagic, sizeof(kHelloMagic));
    hello_packet[4] = kProtocolVersion;

    const ssize_t sent = ::send(socket_fd, hello_packet, sizeof(hello_packet), 0);
    if (sent < 0 || static_cast<std::size_t>(sent) != sizeof(hello_packet)) {
        std::lock_guard<std::mutex> lock(stats_mutex_);
        stats_.last_error = "send(HELLO) failed: " + std::string(std::strerror(errno));
        return false;
    }
    return true;
}

bool VideoStreamClient::SendFeedback(int socket_fd) {
    // 反馈包格式 (32 字节):
    // [0-3]   魔术字 "OARF"
    // [4]     协议版本
    // [5-7]   保留
    // [8-11]  收到的帧数 (uint32_t, big endian)
    // [12-15] 解码的帧数 (uint32_t, big endian)
    // [16-19] 收到的分片数 (uint32_t, big endian)
    // [20-23] 丢失的分片数 (uint32_t, big endian)
    // [24-31] 保留

    uint8_t feedback_packet[kFeedbackPacketSize] = {0};
    std::memcpy(feedback_packet, kFeedbackMagic, sizeof(kFeedbackMagic));
    feedback_packet[4] = kProtocolVersion;

    // 填充统计数据
    uint32_t frames_received, frames_decoded, chunks_received, chunks_lost;
    uint64_t total_frames_received, total_frames_decoded, total_frames_presented;
    uint64_t total_incomplete_frames_dropped, total_stale_chunks_dropped;
    std::string endpoint;
    {
        std::lock_guard<std::mutex> lock(stats_mutex_);
        frames_received = frames_received_last_second_;
        frames_decoded = frames_decoded_last_second_;
        chunks_received = chunks_received_last_second_;
        chunks_lost = chunks_lost_last_second_;
        total_frames_received = stats_.frames_received;
        total_frames_decoded = stats_.frames_decoded;
        total_frames_presented = stats_.frames_presented;
        total_incomplete_frames_dropped = stats_.incomplete_frames_dropped;
        total_stale_chunks_dropped = stats_.stale_chunks_dropped;
        endpoint = stats_.endpoint;

        // 重置计数器
        frames_received_last_second_ = 0;
        frames_decoded_last_second_ = 0;
        chunks_received_last_second_ = 0;
        chunks_lost_last_second_ = 0;
    }

    // Big-endian 写入
    feedback_packet[8]  = (frames_received >> 24) & 0xFF;
    feedback_packet[9]  = (frames_received >> 16) & 0xFF;
    feedback_packet[10] = (frames_received >> 8) & 0xFF;
    feedback_packet[11] = frames_received & 0xFF;

    feedback_packet[12] = (frames_decoded >> 24) & 0xFF;
    feedback_packet[13] = (frames_decoded >> 16) & 0xFF;
    feedback_packet[14] = (frames_decoded >> 8) & 0xFF;
    feedback_packet[15] = frames_decoded & 0xFF;

    feedback_packet[16] = (chunks_received >> 24) & 0xFF;
    feedback_packet[17] = (chunks_received >> 16) & 0xFF;
    feedback_packet[18] = (chunks_received >> 8) & 0xFF;
    feedback_packet[19] = chunks_received & 0xFF;

    feedback_packet[20] = (chunks_lost >> 24) & 0xFF;
    feedback_packet[21] = (chunks_lost >> 16) & 0xFF;
    feedback_packet[22] = (chunks_lost >> 8) & 0xFF;
    feedback_packet[23] = chunks_lost & 0xFF;

    const auto now = std::chrono::steady_clock::now();
    if (last_stats_log_time_ == std::chrono::steady_clock::time_point{} ||
        now - last_stats_log_time_ >= kStatsLogInterval) {
        last_stats_log_time_ = now;
        PLOGI("VideoStreamClient(%s): complete=%u decoded=%u chunks=%u lost=%u | total complete=%llu decoded=%llu presented=%llu incomplete_drop=%llu stale_chunks=%llu",
              endpoint.empty() ? "unknown" : endpoint.c_str(),
              frames_received,
              frames_decoded,
              chunks_received,
              chunks_lost,
              static_cast<unsigned long long>(total_frames_received),
              static_cast<unsigned long long>(total_frames_decoded),
              static_cast<unsigned long long>(total_frames_presented),
              static_cast<unsigned long long>(total_incomplete_frames_dropped),
              static_cast<unsigned long long>(total_stale_chunks_dropped));
    }

    const ssize_t sent = ::send(socket_fd, feedback_packet, sizeof(feedback_packet), 0);
    if (sent < 0 || static_cast<std::size_t>(sent) != sizeof(feedback_packet)) {
        // 发送失败不中断连接，只记录日志
        PLOGW("send(FEEDBACK) failed: %s", std::strerror(errno));
        return false;
    }

    return true;
}

bool VideoStreamClient::ProcessPacket(const uint8_t* data, std::size_t size) {
    if (data == nullptr || size < kRtpHeaderSize + kChunkHeaderSize) {
        return true;
    }

    const uint8_t rtp_version = static_cast<uint8_t>((data[0] >> 6) & 0x03);
    if (rtp_version != 2) {
        return true;
    }

    const uint8_t* chunk_header = data + kRtpHeaderSize;
    if (std::memcmp(chunk_header, kChunkMagic, sizeof(kChunkMagic)) != 0 ||
        chunk_header[4] != kProtocolVersion) {
        return true;
    }

    const CodecType codec_type = CodecTypeFromWire(chunk_header[5]);
    const uint8_t flags = chunk_header[6];
    const StreamLayout stream_layout = static_cast<StreamLayout>(chunk_header[7]);
    const uint32_t frame_index = ReadBigEndian32(chunk_header + 8);
    const uint32_t frame_size = ReadBigEndian32(chunk_header + 12);
    const uint16_t chunk_index = ReadBigEndian16(chunk_header + 16);
    const uint16_t chunk_count = ReadBigEndian16(chunk_header + 18);
    const int width = static_cast<int>(ReadBigEndian16(chunk_header + 20));
    const int height = static_cast<int>(ReadBigEndian16(chunk_header + 22));
    const int64_t timestamp_ns = static_cast<int64_t>(ReadBigEndian64(chunk_header + 24));
    const std::size_t chunk_payload_size = size - kRtpHeaderSize - kChunkHeaderSize;

    if (codec_type == CodecType::Unknown) {
        std::lock_guard<std::mutex> lock(stats_mutex_);
        stats_.last_error = "unsupported RTP video codec";
        return true;
    }
    const StreamLayout expected_layout =
            static_cast<StreamLayout>(expected_stream_layout_.load());
    if ((stream_layout != StreamLayout::Mono && stream_layout != StreamLayout::SideBySide) ||
        (expected_layout != StreamLayout::Unknown && stream_layout != expected_layout)) {
        std::lock_guard<std::mutex> lock(stats_mutex_);
        stats_.last_error = "video stream layout does not match selected mode";
        return true;
    }
    if (frame_size == 0 || frame_size > kMaxPayloadSize || width <= 0 || height <= 0 ||
        chunk_count == 0 || chunk_index >= chunk_count) {
        std::lock_guard<std::mutex> lock(stats_mutex_);
        stats_.last_error = "invalid RTP video header";
        return true;
    }
    if (ExpectedChunkCount(frame_size) != chunk_count) {
        std::lock_guard<std::mutex> lock(stats_mutex_);
        stats_.last_error = "invalid RTP chunk count";
        return true;
    }

    const bool keyframe = (flags & kFlagKeyframe) != 0;
    if (has_latest_seen_frame_index_) {
        if (frame_index < latest_seen_frame_index_) {
            AccountStaleChunkDrop();
            return true;
        }
        if (frame_index > latest_seen_frame_index_) {
            DropPendingAccessUnitsOlderThan(frame_index);
            latest_seen_frame_index_ = frame_index;
        }
    } else {
        has_latest_seen_frame_index_ = true;
        latest_seen_frame_index_ = frame_index;
    }

    if (has_last_queued_frame_index_ && frame_index <= last_queued_frame_index_) {
        if (timestamp_ns <= last_queued_timestamp_ns_) {
            AccountStaleChunkDrop();
            return true;
        }
        if (!keyframe) {
            AccountStaleChunkDrop();
            return true;
        }
        ResetPendingAccessUnit();
        waiting_for_keyframe_ = true;
    }

    DropExpiredPendingAccessUnits();

    PendingAccessUnit* access_unit = FindPendingAccessUnit(frame_index);
    if (access_unit != nullptr &&
        (access_unit->frame_size != frame_size ||
         access_unit->chunk_count != chunk_count ||
         access_unit->width != width ||
         access_unit->height != height ||
         access_unit->timestamp_ns != timestamp_ns ||
         access_unit->codec_type != codec_type)) {
        for (auto it = pending_access_units_.begin(); it != pending_access_units_.end(); ++it) {
            if (it->frame_index == frame_index) {
                AccountPendingAccessUnitLoss(*it, "header changed before frame completed");
                pending_access_units_.erase(it);
                break;
            }
        }
        access_unit = nullptr;
    }

    if (access_unit == nullptr) {
        access_unit = CreatePendingAccessUnit(codec_type, flags, frame_index, frame_size,
                                             chunk_count, width, height, timestamp_ns);
        if (access_unit == nullptr) {
            return true;
        }
    }

    const std::size_t payload_offset =
            static_cast<std::size_t>(chunk_index) * kMaxChunkPayloadSize;
    if (payload_offset >= frame_size || payload_offset + chunk_payload_size > frame_size) {
        {
            std::lock_guard<std::mutex> lock(stats_mutex_);
            stats_.last_error = "RTP chunk payload is out of bounds";
        }
        AccountPendingAccessUnitLoss(*access_unit, "invalid chunk payload bounds");
        for (auto it = pending_access_units_.begin(); it != pending_access_units_.end(); ++it) {
            if (it->frame_index == frame_index) {
                pending_access_units_.erase(it);
                break;
            }
        }
        return true;
    }

    if (!access_unit->chunk_received[chunk_index]) {
        std::memcpy(access_unit->payload.data() + payload_offset,
                    data + kRtpHeaderSize + kChunkHeaderSize, chunk_payload_size);
        access_unit->chunk_received[chunk_index] = 1;
        access_unit->chunks_received++;

        // 统计接收的分片数（用于反馈包）
        std::lock_guard<std::mutex> lock(stats_mutex_);
        chunks_received_last_second_++;
        stats_.chunks_received++;
    }

    if (access_unit->chunks_received != access_unit->chunk_count) {
        return true;
    }

    for (auto it = pending_access_units_.begin(); it != pending_access_units_.end(); ++it) {
        if (it->frame_index == frame_index) {
            PendingAccessUnit completed = std::move(*it);
            pending_access_units_.erase(it);
            return QueueCompletedAccessUnit(std::move(completed));
        }
    }

    return true;
}

bool VideoStreamClient::QueueCompletedAccessUnit(PendingAccessUnit&& access_unit) {
    if (has_last_queued_frame_index_ &&
        access_unit.frame_index <= last_queued_frame_index_ &&
        access_unit.timestamp_ns <= last_queued_timestamp_ns_) {
        AccountStaleChunkDrop();
        return true;
    }

    {
        std::lock_guard<std::mutex> lock(stats_mutex_);
        stats_.connected = true;
        stats_.frames_received++;
        frames_received_last_second_++;  // 用于反馈包
        stats_.last_timestamp_ns = access_unit.timestamp_ns;
        stats_.last_error.clear();
    }

    if (!EnsureDecoder(access_unit.width, access_unit.height, access_unit.codec_type)) {
        return false;
    }

    const bool keyframe = (access_unit.flags & kFlagKeyframe) != 0;
    if (!QueueAccessUnit(access_unit.payload.data(), access_unit.payload.size(),
                         access_unit.timestamp_ns, keyframe)) {
        return false;
    }

    has_last_queued_frame_index_ = true;
    last_queued_frame_index_ = access_unit.frame_index;
    last_queued_timestamp_ns_ = access_unit.timestamp_ns;

    DrainDecoder();
    return true;
}

bool VideoStreamClient::EnsureDecoder(int width, int height, CodecType codec_type) {
    if (decoder_ != nullptr && decoder_width_ == width && decoder_height_ == height &&
        decoder_codec_type_ == codec_type) {
        return true;
    }

    ResetDecoder();
    ANativeWindow* output_window = nullptr;
    {
        std::lock_guard<std::mutex> lock(output_mutex_);
        output_window = configured_output_window_;
        if (output_window != nullptr) {
            ANativeWindow_acquire(output_window);
        }
    }
    if (output_window == nullptr) {
        std::lock_guard<std::mutex> lock(stats_mutex_);
        stats_.last_error = "video output window not configured";
        return false;
    }

    const char* mime_type = MimeTypeForCodec(codec_type);
    if (mime_type == nullptr) {
        std::lock_guard<std::mutex> lock(stats_mutex_);
        stats_.last_error = "unknown decoder mime type";
        return false;
    }

    decoder_ = AMediaCodec_createDecoderByType(mime_type);
    if (decoder_ == nullptr) {
        ANativeWindow_release(output_window);
        std::lock_guard<std::mutex> lock(stats_mutex_);
        stats_.last_error = "AMediaCodec_createDecoderByType failed";
        return false;
    }

    decoder_format_ = AMediaFormat_new();
    AMediaFormat_setString(decoder_format_, AMEDIAFORMAT_KEY_MIME, mime_type);
    AMediaFormat_setInt32(decoder_format_, AMEDIAFORMAT_KEY_WIDTH, width);
    AMediaFormat_setInt32(decoder_format_, AMEDIAFORMAT_KEY_HEIGHT, height);
    AMediaFormat_setInt32(decoder_format_, AMEDIAFORMAT_KEY_MAX_INPUT_SIZE, width * height);

    if (AMediaCodec_configure(decoder_, decoder_format_, output_window, nullptr, 0) != AMEDIA_OK) {
        ANativeWindow_release(output_window);
        ResetDecoder();
        std::lock_guard<std::mutex> lock(stats_mutex_);
        stats_.last_error = "AMediaCodec_configure failed";
        return false;
    }
    ANativeWindow_release(output_window);

    if (AMediaCodec_start(decoder_) != AMEDIA_OK) {
        ResetDecoder();
        std::lock_guard<std::mutex> lock(stats_mutex_);
        stats_.last_error = "AMediaCodec_start failed";
        return false;
    }

    decoder_width_ = width;
    decoder_height_ = height;
    decoder_codec_type_ = codec_type;
    waiting_for_keyframe_ = true;
    {
        std::lock_guard<std::mutex> lock(stats_mutex_);
        stats_.codec = CodecName(codec_type);
    }
    PLOGI("VideoStreamClient(%s): decoder ready %dx%d", CodecName(codec_type), width, height);
    return true;
}

bool VideoStreamClient::QueueAccessUnit(const uint8_t* data, std::size_t size, int64_t timestamp_ns, bool keyframe) {
    if (decoder_ == nullptr || data == nullptr || size == 0) {
        return false;
    }

    if (waiting_for_keyframe_) {
        if (!keyframe) {
            return true;
        }
    }

    const ssize_t input_index = AMediaCodec_dequeueInputBuffer(decoder_, 2000);
    if (input_index < 0) {
        return true;
    }

    size_t buffer_size = 0;
    uint8_t* input_buffer = AMediaCodec_getInputBuffer(decoder_, input_index, &buffer_size);
    if (input_buffer == nullptr || buffer_size < size) {
        AMediaCodec_queueInputBuffer(decoder_, input_index, 0, 0, 0, 0);
        std::lock_guard<std::mutex> lock(stats_mutex_);
        stats_.last_error = "video input buffer too small";
        return false;
    }

    std::memcpy(input_buffer, data, size);
    if (AMediaCodec_queueInputBuffer(
                decoder_, input_index, 0, size, timestamp_ns / 1000, 0) != AMEDIA_OK) {
        std::lock_guard<std::mutex> lock(stats_mutex_);
        stats_.last_error = "AMediaCodec_queueInputBuffer failed";
        return false;
    }

    if (keyframe) {
        waiting_for_keyframe_ = false;
    }

    return true;
}

void VideoStreamClient::DrainDecoder() {
    if (decoder_ == nullptr) {
        return;
    }

    while (running_.load()) {
        AMediaCodecBufferInfo info{};
        const ssize_t output_index = AMediaCodec_dequeueOutputBuffer(decoder_, &info, 0);
        if (output_index >= 0) {
            AMediaCodec_releaseOutputBuffer(decoder_, output_index, true);
            frame_available_.store(true);
            {
                std::lock_guard<std::mutex> lock(stats_mutex_);
                stats_.frames_decoded++;
                frames_decoded_last_second_++;  // 用于反馈包
                stats_.width = decoder_width_;
                stats_.height = decoder_height_;
                stats_.last_error.clear();
            }
            continue;
        }

        if (output_index == AMEDIACODEC_INFO_TRY_AGAIN_LATER) {
            break;
        }

        if (output_index == AMEDIACODEC_INFO_OUTPUT_FORMAT_CHANGED) {
            AMediaFormat* new_format = AMediaCodec_getOutputFormat(decoder_);
            if (new_format != nullptr) {
                int32_t width = decoder_width_;
                int32_t height = decoder_height_;
                AMediaFormat_getInt32(new_format, AMEDIAFORMAT_KEY_WIDTH, &width);
                AMediaFormat_getInt32(new_format, AMEDIAFORMAT_KEY_HEIGHT, &height);
                decoder_width_ = width;
                decoder_height_ = height;
                AMediaFormat_delete(new_format);
            }
            continue;
        }

        if (output_index == AMEDIACODEC_INFO_OUTPUT_BUFFERS_CHANGED) {
            continue;
        }

        break;
    }
}

void VideoStreamClient::AccountPendingAccessUnitLoss(const PendingAccessUnit& access_unit,
                                                     const char* reason) {
    if (access_unit.chunk_count == 0 ||
        access_unit.chunks_received >= access_unit.chunk_count) {
        return;
    }

    const uint32_t chunks_lost =
            access_unit.chunk_count - access_unit.chunks_received;
    std::lock_guard<std::mutex> lock(stats_mutex_);
    chunks_lost_last_second_ += chunks_lost;
    stats_.chunks_lost += chunks_lost;
    stats_.incomplete_frames_dropped++;
    if (reason != nullptr && reason[0] != '\0') {
        stats_.last_error = reason;
    }
}

void VideoStreamClient::AccountStaleChunkDrop() {
    std::lock_guard<std::mutex> lock(stats_mutex_);
    stats_.stale_chunks_dropped++;
}

void VideoStreamClient::DropPendingAccessUnitsOlderThan(uint32_t frame_index) {
    for (auto it = pending_access_units_.begin(); it != pending_access_units_.end();) {
        if (it->frame_index < frame_index) {
            AccountPendingAccessUnitLoss(*it, "newer frame arrived before frame completed");
            it = pending_access_units_.erase(it);
            continue;
        }
        ++it;
    }
}

VideoStreamClient::PendingAccessUnit*
VideoStreamClient::FindPendingAccessUnit(uint32_t frame_index) {
    for (auto& access_unit : pending_access_units_) {
        if (access_unit.frame_index == frame_index) {
            return &access_unit;
        }
    }
    return nullptr;
}

VideoStreamClient::PendingAccessUnit*
VideoStreamClient::CreatePendingAccessUnit(CodecType codec_type, uint8_t flags,
                                           uint32_t frame_index, uint32_t frame_size,
                                           uint16_t chunk_count, int width, int height,
                                           int64_t timestamp_ns) {
    PendingAccessUnit access_unit;
    access_unit.codec_type = codec_type;
    access_unit.flags = flags;
    access_unit.frame_index = frame_index;
    access_unit.frame_size = frame_size;
    access_unit.chunk_count = chunk_count;
    access_unit.width = width;
    access_unit.height = height;
    access_unit.timestamp_ns = timestamp_ns;
    access_unit.first_seen_time = std::chrono::steady_clock::now();
    access_unit.payload.resize(frame_size);
    access_unit.chunk_received.assign(chunk_count, 0);

    pending_access_units_.push_back(std::move(access_unit));
    PrunePendingAccessUnits(kMaxPendingAccessUnits);
    return FindPendingAccessUnit(frame_index);
}

void VideoStreamClient::DropExpiredPendingAccessUnits() {
    const auto now = std::chrono::steady_clock::now();
    for (auto it = pending_access_units_.begin(); it != pending_access_units_.end();) {
        if (it->first_seen_time != std::chrono::steady_clock::time_point{} &&
            now - it->first_seen_time > kPendingAccessUnitTimeout) {
            AccountPendingAccessUnitLoss(*it, "pending frame timed out");
            it = pending_access_units_.erase(it);
            continue;
        }
        ++it;
    }
}

void VideoStreamClient::PrunePendingAccessUnits(std::size_t max_pending_units) {
    while (pending_access_units_.size() > max_pending_units) {
        AccountPendingAccessUnitLoss(pending_access_units_.front(), "pending frame window overflow");
        pending_access_units_.pop_front();
    }
}

void VideoStreamClient::ResetDecoder() {
    waiting_for_keyframe_ = true;
    decoder_width_ = 0;
    decoder_height_ = 0;
    decoder_codec_type_ = CodecType::Unknown;
    frame_available_.store(false);

    if (decoder_ != nullptr) {
        AMediaCodec_stop(decoder_);
        AMediaCodec_delete(decoder_);
        decoder_ = nullptr;
    }
    if (decoder_format_ != nullptr) {
        AMediaFormat_delete(decoder_format_);
        decoder_format_ = nullptr;
    }
}

void VideoStreamClient::ResetPendingAccessUnit() {
    pending_access_units_.clear();
    has_last_queued_frame_index_ = false;
    last_queued_frame_index_ = 0;
    last_queued_timestamp_ns_ = 0;
    has_latest_seen_frame_index_ = false;
    latest_seen_frame_index_ = 0;
}

void VideoStreamClient::CloseSocket() {
    std::lock_guard<std::mutex> lock(socket_mutex_);
    if (socket_fd_ >= 0) {
        ::close(socket_fd_);
        socket_fd_ = -1;
    }
}
