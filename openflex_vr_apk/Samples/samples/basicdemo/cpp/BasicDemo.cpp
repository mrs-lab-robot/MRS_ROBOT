/*
 * Copyright 2024 - 2024 PICO. All rights reserved.
 *
 * NOTICE: All information contained herein is, and remains the property of PICO.
 * The intellectual and technical concepts contained herein are proprietary to PICO.
 * and may be covered by patents, patents in process, and are protected by trade
 * secret or copyright law. Dissemination of this information or reproduction of
 * this material is strictly forbidden unless prior written permission is obtained
 * from PICO.
 */

// ============================================================================
// 头文件包含 (Header Includes)
// ============================================================================

// PICO OpenXR Framework 相关头文件
#include "AndroidOpenXrProgram.h"
#include "CheckUtils.h"
#include "Cube.h"
#include "SkyBox.h"
#include "imgui_internal.h"
#include "GuiWindow.h"
#include "GuiPlane.h"
#include "CartesianBranch.h"
#include "RandomGenerator.h"
#include "Mesh.h"
#include "GltfModel.h"
#include "LogUtils.h"
#include "Passthrough.h"
#include "BDBodyTracking.h"
#include "VideoPlane.h"
#include "VideoStreamClient.h"
#include "StereoVideoManager.h"
#include "VideoConfig.h"
#include "MonoVideoRenderer.h"
#include "RosIpConfiguration.h"

#include <GLES2/gl2ext.h>
#include <GLES3/gl3.h>
#include <android/native_window_jni.h>
#include <jni.h>

// Linux/Android 系统头文件
#include <arpa/inet.h>
#include <netinet/in.h>
#include <sys/socket.h>
#include <unistd.h>
#include <errno.h>
#include <sys/system_properties.h>

// C++ 标准库头文件
#include <cctype>
#include <atomic>
#include <chrono>
#include <condition_variable>
#include <cmath>
#include <cstring>
#include <deque>
#include <fstream>
#include <functional>
#include <sys/stat.h>
#include <sys/types.h>
#include <memory>
#include <mutex>
#include <sstream>
#include <string>
#include <iomanip>
#include <thread>

using namespace PVRSampleFW;

enum class ChassisSpeedInputTarget {
    LINEAR = 0,
    ANGULAR = 1,
};

enum class ChassisSpeedInputStatus {
    NONE = 0,
    INVALID_VALUE = 1,
};

enum class VideoOpenMode {
    MODE_2D = 0,
    MODE_3D = 1,
};

enum class PoseSourceMode {
    GRIPPER = 0,  ///< 普通夹爪：使用 AIM/指向位姿
    HAND = 1,     ///< 灵巧手：使用 GRIP/握持位姿
};

// ============================================================================
// 匿名命名空间 - UDP 通信模块 (Anonymous Namespace - UDP Communication)
// ============================================================================
namespace {

    // ========================================
    // 常量定义 (Constants)
    // ========================================

    /// ROS PC 端监听的 UDP 端口号
    static const int kRosPcPort = 5100;
    static const int kVideoStreamPort = 5600;
    static const int kLeftHandVideoStreamPort = 5601;
    static const int kRightHandVideoStreamPort = 5602;
    static constexpr float kVideoPanelDistance = 1.55f;
    static constexpr float kMainVideoPanelWidth = 1.18f;
    static constexpr float kMainVideoPanelHeight = 0.66375f;
    static constexpr float kHandVideoPanelWidth = 0.78f;
    static constexpr float kHandVideoPanelHeight = 0.43875f;
    static constexpr float kVideoPanelHorizontalGap = 0.06f;
    static constexpr float kVideoPanelVerticalGap = 0.18f;
    static constexpr float kHandPanelOffsetX =
            (kHandVideoPanelWidth + kVideoPanelHorizontalGap) * 0.5f;
    static constexpr float kHandPanelOffsetY =
            -(kMainVideoPanelHeight * 0.5f + kVideoPanelVerticalGap +
              kHandVideoPanelHeight * 0.5f);
    static constexpr float kHeadPanelOffsetY = 0.293f;

    /// UDP socket 文件描述符
    int g_udp_fd = -1;

    /// UDP 目标地址结构体（ROS PC 的 IP 和端口）
    sockaddr_in g_udp_addr{};

    /// UDP 发送统计
    uint64_t g_udp_sent_count = 0;      ///< 成功发送的包数
    uint64_t g_udp_failed_count = 0;    ///< 发送失败的包数
    int64_t g_udp_last_sent_time = 0;   ///< 最后一次发送时间戳（纳秒）
    std::mutex g_udp_queue_mutex;
    std::condition_variable g_udp_queue_cv;
    std::deque<std::string> g_udp_send_queue;
    std::atomic<bool> g_udp_worker_running{false};
    std::thread g_udp_worker_thread;
    constexpr std::size_t kMaxQueuedUdpPackets = 128;

    int64_t GetTimestampNs();
    void SendUdpPayload(const std::string& payload, int64_t timestamp_ns);

    void StopUdpSenderWorker() {
        g_udp_worker_running.store(false);
        g_udp_queue_cv.notify_all();
        if (g_udp_worker_thread.joinable()) {
            g_udp_worker_thread.join();
        }
        std::lock_guard<std::mutex> lock(g_udp_queue_mutex);
        g_udp_send_queue.clear();
    }

    void StartUdpSenderWorker() {
        StopUdpSenderWorker();
        if (g_udp_fd < 0) {
            return;
        }

        g_udp_worker_running.store(true);
        g_udp_worker_thread = std::thread([]() {
            while (g_udp_worker_running.load()) {
                std::string payload;
                {
                    std::unique_lock<std::mutex> lock(g_udp_queue_mutex);
                    g_udp_queue_cv.wait(lock, []() {
                        return !g_udp_worker_running.load() || !g_udp_send_queue.empty();
                    });
                    if (!g_udp_worker_running.load()) {
                        break;
                    }
                    payload = std::move(g_udp_send_queue.front());
                    g_udp_send_queue.pop_front();
                }

                const int64_t timestamp_ns = GetTimestampNs();
                const ssize_t sent = ::sendto(g_udp_fd,
                                              payload.c_str(),
                                              payload.size(),
                                              0,
                                              reinterpret_cast<const sockaddr*>(&g_udp_addr),
                                              sizeof(g_udp_addr));
                if (sent < 0) {
                    g_udp_failed_count++;
                    PLOGE("UDP_SEND: sendto failed: %s (fd=%d, total_failed=%llu)",
                          strerror(errno), g_udp_fd,
                          static_cast<unsigned long long>(g_udp_failed_count));
                } else {
                    g_udp_sent_count++;
                    g_udp_last_sent_time = timestamp_ns;
                }
            }
        });
    }

    // ========================================
    // UDP 工具函数 (UDP Utility Functions)
    // ========================================

    /**
     * @brief 关闭 UDP 发送器
     *
     * 关闭当前的 UDP socket 并重置文件描述符为 -1
     */
    void CloseUdpSender() {
        StopUdpSenderWorker();
        if (g_udp_fd >= 0) {
            ::close(g_udp_fd);
            g_udp_fd = -1;
        }
    }

    /**
     * @brief 初始化 UDP 发送器
     *
     * @param ip   目标 IP 地址（ROS PC 的 IP）
     * @param port 目标端口号（默认 5100）
     * @return true  初始化成功
     * @return false 初始化失败（IP 格式错误或 socket 创建失败）
     */
    bool InitUdpSender(const std::string& ip, int port) {
        PLOGR("InitUdpSender: Starting initialization to %s:%d", ip.c_str(), port);

        const int candidate_fd = ::socket(AF_INET, SOCK_DGRAM, 0);
        if (candidate_fd < 0) {
            PLOGE("InitUdpSender: Failed to create UDP socket: %s (errno=%d)",
                  strerror(errno), errno);
            return false;
        }
        PLOGR("InitUdpSender: Socket created successfully, fd=%d", candidate_fd);

        sockaddr_in candidate_addr{};
        candidate_addr.sin_family = AF_INET;
        candidate_addr.sin_port = htons(static_cast<uint16_t>(port));

        if (::inet_pton(AF_INET, ip.c_str(), &candidate_addr.sin_addr) != 1) {
            PLOGE("InitUdpSender: Invalid IP address: %s", ip.c_str());
            ::close(candidate_fd);
            return false;
        }

        // Do not disturb the active endpoint until the replacement is valid.
        CloseUdpSender();
        g_udp_fd = candidate_fd;
        g_udp_addr = candidate_addr;
        PLOGR("InitUdpSender: UDP sender initialized successfully: %s:%d (fd=%d)",
              ip.c_str(), port, g_udp_fd);
        StartUdpSenderWorker();
        return true;
    }

    /**
     * @brief 通过 UDP 发送手柄姿态数据到 ROS PC
     *
     * 报文格式：
     * hand delta_px delta_py delta_pz delta_qx delta_qy delta_qz delta_qw trigger grip joystick_x joystick_y rate timestamp
     *
     * @param hand          手柄标识 ('L'=左手, 'R'=右手)
     * @param delta_px,delta_py,delta_pz      相对位置 (XYZ)
     * @param delta_qx,delta_qy,delta_qz,delta_qw   相对四元数旋转
     * @param trigger_value 扳机值 (0.0-1.0)
     * @param grip_value    握把值 (0.0-1.0)
     * A/B/X/Y are deliberately not serialized here. They are sent as edge-triggered
     * BTN datagrams so a continuously streamed pose cannot clear a toggle state.
     * @param joystick_x    摇杆X轴值 (-1.0 到 1.0)
     * @param joystick_y    摇杆Y轴值 (-1.0 到 1.0)
     * @param rate          运行倍率 (0.1 或 1.0)
     */
    void SendPoseSample(char hand,
                        float delta_px, float delta_py, float delta_pz,
                        float delta_qx, float delta_qy, float delta_qz, float delta_qw,
                        float trigger_value, float grip_value,
                        bool button_a, bool button_b, bool button_x, bool button_y,
                        float joystick_x, float joystick_y,
                        float rate) {
        // Button arguments are retained for source compatibility with older callers.
        (void)button_a;
        (void)button_b;
        (void)button_x;
        (void)button_y;
        // UDP socket 未初始化，跳过发送
        if (g_udp_fd < 0) {
            return;
        }

        // 统一使用明确的手柄前缀，避免与桥接端的相对格式冲突
        const char hand_upper = (hand == 'l') ? 'L' : (hand == 'r') ? 'R' : hand;
        const std::string hand_token = (hand_upper == 'L') ? "LEFT" : "RIGHT";

        // 获取当前时间戳（纳秒）
        using clock = std::chrono::steady_clock;
        const int64_t timestamp_ns =
                std::chrono::duration_cast<std::chrono::nanoseconds>(
                        clock::now().time_since_epoch())
                        .count();

        // 构造报文字符串
        std::ostringstream oss;
        oss << hand_token << " "                                               // 手柄标识（明确字符串）
            << delta_px << " " << delta_py << " " << delta_pz << " "           // 相对位置 XYZ
            << delta_qx << " " << delta_qy << " " << delta_qz << " " << delta_qw << " "  // 相对四元数旋转
            << trigger_value << " " << grip_value << " "                        // 扳机和握把值
            << joystick_x << " " << joystick_y << " "                          // 摇杆X/Y轴值
            << rate << " "                                                      // 运行倍率
            << timestamp_ns;                                                    // 时间戳

        SendUdpPayload(oss.str(), timestamp_ns);
    }

    int64_t GetTimestampNs() {
        using clock = std::chrono::steady_clock;
        return std::chrono::duration_cast<std::chrono::nanoseconds>(
                       clock::now().time_since_epoch())
                .count();
    }

    const char* GetHandToken(char hand) {
        const char hand_upper = (hand == 'l') ? 'L' : (hand == 'r') ? 'R' : hand;
        return (hand_upper == 'L') ? "LEFT" : "RIGHT";
    }

    void SendUdpPayload(const std::string& payload, int64_t timestamp_ns) {
        if (g_udp_fd < 0) {
            return;
        }

        {
            std::lock_guard<std::mutex> lock(g_udp_queue_mutex);
            if (g_udp_send_queue.size() >= kMaxQueuedUdpPackets) {
                g_udp_send_queue.pop_front();
                g_udp_failed_count++;
            }
            g_udp_send_queue.push_back(payload);
        }
        g_udp_last_sent_time = timestamp_ns;
        g_udp_queue_cv.notify_one();
    }

    void SendHandSample(char hand,
                        float delta_px, float delta_py, float delta_pz,
                        float delta_qx, float delta_qy, float delta_qz, float delta_qw,
                        float trigger_value, float grip_value,
                        float rate) {
        if (g_udp_fd < 0) {
            return;
        }

        const int64_t timestamp_ns = GetTimestampNs();
        std::ostringstream oss;
        oss << "HAND " << GetHandToken(hand) << " "
            << delta_px << " " << delta_py << " " << delta_pz << " "
            << delta_qx << " " << delta_qy << " " << delta_qz << " " << delta_qw << " "
            << trigger_value << " " << grip_value << " "
            << rate << " "
            << timestamp_ns;
        SendUdpPayload(oss.str(), timestamp_ns);
    }

    void SendReleaseSample(char hand, float trigger_value, float grip_value, float rate) {
        if (g_udp_fd < 0) {
            return;
        }

        const int64_t timestamp_ns = GetTimestampNs();
        std::ostringstream oss;
        oss << "RELEASE " << GetHandToken(hand) << " "
            << trigger_value << " " << grip_value << " "
            << rate << " "
            << timestamp_ns;
        SendUdpPayload(oss.str(), timestamp_ns);
    }

    void SendPoseSourceModeConfig(PoseSourceMode mode) {
        if (g_udp_fd < 0) {
            return;
        }

        const int64_t timestamp_ns = GetTimestampNs();
        std::ostringstream oss;
        oss << "CFG POSE_MODE "
            << (mode == PoseSourceMode::GRIPPER ? 0 : 1) << " "
            << timestamp_ns;
        SendUdpPayload(oss.str(), timestamp_ns);
    }

    void SendButtonState(char hand, char button_name, bool pressed) {
        if (g_udp_fd < 0) {
            return;
        }

        const int64_t timestamp_ns = GetTimestampNs();
        std::ostringstream oss;
        oss << "BTN " << GetHandToken(hand) << " "
            << static_cast<char>(std::toupper(static_cast<unsigned char>(button_name))) << " "
            << (pressed ? 1 : 0) << " "
            << timestamp_ns;
        SendUdpPayload(oss.str(), timestamp_ns);
    }

    /**
     * @brief 仅发送摇杆数据（不依赖握把）
     *
     * 报文格式：JOY hand joystick_x joystick_y timestamp
     *
     * @param hand          手柄标识 ('L'=左手, 'R'=右手)
     * @param joystick_x    摇杆X轴值 (-1.0 到 1.0)
     * @param joystick_y    摇杆Y轴值 (-1.0 到 1.0)
     */
    void SendJoystickOnly(char hand, float joystick_x, float joystick_y) {
        if (g_udp_fd < 0) {
            return;
        }

        const int64_t timestamp_ns = GetTimestampNs();
        std::ostringstream oss;
        oss << "JOY " << GetHandToken(hand) << " "
            << joystick_x << " " << joystick_y << " "
            << timestamp_ns;
        SendUdpPayload(oss.str(), timestamp_ns);
    }

    /**
     * @brief 仅发送按键数据（不依赖握把）
     *
     * 报文格式与SendPoseSample相同，但姿态/摇杆部分填0
     * 用于在握把未按下时独立发送按键状态
     *
     * @param hand          手柄标识 ('L'=左手, 'R'=右手)
     * @param button_a      A 键状态 (true/false)
     * @param button_b      B 键状态 (true/false)
     * @param button_x      X 键状态 (true/false)
     * @param button_y      Y 键状态 (true/false)
     */
    void SendButtonOnly(char hand, bool button_a, bool button_b, bool button_x, bool button_y) {
        // 保留旧 API，但使用独立 BTN 报文，避免伪造一个位姿包。
        SendButtonState(hand, 'A', button_a);
        SendButtonState(hand, 'B', button_b);
        SendButtonState(hand, 'X', button_x);
        SendButtonState(hand, 'Y', button_y);
    }

    /**
     * @brief 仅发送食指扳机数据（不依赖握把）
     *
     * 报文格式与SendPoseSample相同，但姿态/按键/摇杆部分填0
     * 用于在握把未按下时独立发送 trigger 值
     *
     * @param hand          手柄标识 ('L'=左手, 'R'=右手)
     * @param trigger_value 食指扳机值 (0.0-1.0)
     */
    void SendTriggerOnly(char hand, float trigger_value) {
        if (g_udp_fd < 0) {
            return;
        }

        const int64_t timestamp_ns = GetTimestampNs();
        std::ostringstream oss;
        oss << "TRIG " << GetHandToken(hand) << " "
            << trigger_value << " "
            << timestamp_ns;
        SendUdpPayload(oss.str(), timestamp_ns);
    }

    void SendChassisLinearSpeedConfig(float speed_value) {
        if (g_udp_fd < 0) {
            return;
        }

        const int64_t timestamp_ns = GetTimestampNs();
        std::ostringstream oss;
        oss << "CFG LIN " << speed_value << " " << timestamp_ns;
        SendUdpPayload(oss.str(), timestamp_ns);
    }

    void SendChassisAngularSpeedConfig(float speed_value) {
        if (g_udp_fd < 0) {
            return;
        }

        const int64_t timestamp_ns = GetTimestampNs();
        std::ostringstream oss;
        oss << "CFG ANG " << speed_value << " " << timestamp_ns;
        SendUdpPayload(oss.str(), timestamp_ns);
    }

    /**
     * @brief 发送体感追踪器位姿数据（独立报文）
     *
     * 报文格式：TRACKER_NAME px py pz qx qy qz qw timestamp
     * 其中 TRACKER_NAME 为 "WAIST"、"LEFT_FOOT" 或 "RIGHT_FOOT"
     *
     * @param tracker_name  追踪器名称
     * @param px, py, pz    位置 (x, y, z)
     * @param qx, qy, qz, qw 旋转四元数
     */
    void SendTrackerPose(const char* tracker_name,
                         float px, float py, float pz,
                         float qx, float qy, float qz, float qw) {
        if (g_udp_fd < 0) {
            return;
        }

        const int64_t timestamp_ns = GetTimestampNs();

        std::ostringstream oss;
        oss << tracker_name << " "
            << px << " " << py << " " << pz << " "
            << qx << " " << qy << " " << qz << " " << qw << " "
            << timestamp_ns;

        SendUdpPayload(oss.str(), timestamp_ns);
    }

    /**
     * @brief 发送头显位姿数据（独立报文）
     *
     * 报文格式：HEAD px py pz qx qy qz qw timestamp
     * 头显位姿直接来自 current_frame_in_.head_pose（AppSpace 下绝对位姿）
     */
    void SendHeadPose(const XrPosef& head_pose) {
        SendTrackerPose("HEAD",
                        head_pose.position.x, head_pose.position.y, head_pose.position.z,
                        head_pose.orientation.x, head_pose.orientation.y,
                        head_pose.orientation.z, head_pose.orientation.w);
    }

    // ========================================
    // 四元数和姿态工具函数 (Quaternion & Pose Utilities)
    // ========================================

    /**
     * @brief 计算四元数的共轭（对于单位四元数，共轭即为逆）
     *
     * @param q 输入四元数
     * @return XrQuaternionf 共轭四元数
     */
    XrQuaternionf QuaternionConjugate(const XrQuaternionf& q) {
        return {-q.x, -q.y, -q.z, q.w};
    }

    /**
     * @brief 四元数乘法：q1 * q2
     *
     * @param q1 第一个四元数
     * @param q2 第二个四元数
     * @return XrQuaternionf 结果四元数
     */
    XrQuaternionf QuaternionMultiply(const XrQuaternionf& q1, const XrQuaternionf& q2) {
        XrQuaternionf result;
        result.w = q1.w * q2.w - q1.x * q2.x - q1.y * q2.y - q1.z * q2.z;
        result.x = q1.w * q2.x + q1.x * q2.w + q1.y * q2.z - q1.z * q2.y;
        result.y = q1.w * q2.y - q1.x * q2.z + q1.y * q2.w + q1.z * q2.x;
        result.z = q1.w * q2.z + q1.x * q2.y - q1.y * q2.x + q1.z * q2.w;
        return result;
    }

    /**
     * @brief 用四元数旋转向量：v_rot = q * v * q_conj
     *
     * @param q 旋转四元数（单位）
     * @param v 输入向量
     * @return XrVector3f 旋转后的向量
     */
    XrVector3f RotateVectorByQuaternion(const XrQuaternionf& q, const XrVector3f& v) {
        // 把向量当作纯虚四元数 (0, v)
        XrQuaternionf vec_q{v.x, v.y, v.z, 0.0f};
        XrQuaternionf q_conj = QuaternionConjugate(q);
        XrQuaternionf tmp = QuaternionMultiply(q, vec_q);
        XrQuaternionf rotated = QuaternionMultiply(tmp, q_conj);
        return {rotated.x, rotated.y, rotated.z};
    }

    /**
     * @brief 计算从 pose1 到 pose2 的相对变换（增量）
     *
     * @param pose1 上一帧姿态（基准）
     * @param pose2 当前帧姿态
     * @param delta_position 输出：位置增量 (pose2.pos - pose1.pos)
     * @param delta_rotation 输出：旋转增量 (inverse(pose1.rot) * pose2.rot)
     */
    void ComputeRelativePose(const XrPosef& pose1, const XrPosef& pose2,
                             XrVector3f& delta_position, XrQuaternionf& delta_rotation) {
        // 计算位置增量（先世界坐标差，再转换到参考姿态的局部坐标系）
        XrVector3f delta_world{
                pose2.position.x - pose1.position.x,
                pose2.position.y - pose1.position.y,
                pose2.position.z - pose1.position.z
        };
        XrQuaternionf q1_inv = QuaternionConjugate(pose1.orientation);
        delta_position = RotateVectorByQuaternion(q1_inv, delta_world);

        // 计算旋转增量：delta_rot = inverse(pose1.rot) * pose2.rot
        // 对于单位四元数，inverse(q) = conjugate(q)
        delta_rotation = QuaternionMultiply(q1_inv, pose2.orientation);
    }

} // namespace

// ============================================================================
// BasicDemo 类定义 (BasicDemo Class Definition)
// ============================================================================

/**
 * @class BasicDemo
 * @brief OpenArmX VR-ROS 通信演示程序
 *
 * 功能：
 * 1. 读取 VR 手柄姿态并通过 UDP 发送到 ROS PC
 * 2. 提供 VR 内 IP 配置界面（赛博朋克风格）
 * 3. 自动读取 PICO 设备硬件序列号作为设备 ID
 * 4. 启用 Passthrough 视频透视功能
 */
class BasicDemo : public AndroidOpenXrProgram {
public:
    // ========================================
    // 构造函数和析构函数 (Constructors & Destructor)
    // ========================================

    explicit BasicDemo(const std::shared_ptr<PVRSampleFW::Configurations> &appConfigParam)
            : AndroidOpenXrProgram(appConfigParam) {
    }

    BasicDemo() : AndroidOpenXrProgram() {
    }

    virtual ~BasicDemo() override {
        StopHandVideoStreams();
        stereo_video_manager_.Stop();
        video_stream_client_.Stop();
        ReleaseVideoSurfaceBridge();
        CloseUdpSender();
    }

    // ========================================
    // 生命周期回调函数 (Lifecycle Callbacks)
    // ========================================

    /**
     * @brief 应用暂停事件处理
     *
     * @return true 处理成功
     */
    bool OnPause() {
        return true;
    }

    /**
     * @brief 应用恢复事件处理
     *
     * @return true 处理成功
     */
    bool OnResume() {
        if (video_panel_open_) {
            RequestVideoClientRestart(requested_video_width_, requested_video_height_);
            if (hand_video_enabled_) {
                pending_hand_video_stop_ = true;
                pending_hand_video_start_ = true;
            }
        }
        return true;
    }

    // ========================================
    // 应用初始化 (Application Initialization)
    // ========================================

    /**
     * @brief 自定义应用初始化逻辑
     *
     * 初始化流程：
     * 1. 读取 PICO 设备硬件序列号
     * 2. 加载保存的 ROS PC IP 地址
     * 3. 构建 IP 配置窗口
     * 4. 初始化 UDP 发送器
     * 5. 添加场景对象和 GUI
     *
     * @return true 初始化成功
     */
    bool CustomizedAppPostInit() override {
        AndroidOpenXrProgram::CustomizedAppPostInit();

        // 步骤0: 加载视频配置
        VideoConfig video_config = VideoConfig::LoadFromAssets(
            GetAssetManager(), "video_config.json");
        enable_stereo_ = video_config.enable_stereo;
        video_left_port_ = video_config.left_port;
        video_right_port_ = video_config.right_port;
        video_mono_port_ = video_config.mono_port;
        video_side_by_side_port_ = video_config.side_by_side_port;
        stereo_side_by_side_transport_ = (video_config.stereo_transport == "side_by_side");
        ros_pc_ip_ = video_config.ros_host;
        stereo_fullscreen_scale_x_ = video_config.stereo_fullscreen_scale_x;
        stereo_fullscreen_scale_y_ = video_config.stereo_fullscreen_scale_y;
        stereo_fullscreen_offset_x_ = video_config.stereo_fullscreen_offset_x;
        stereo_fullscreen_offset_y_ = video_config.stereo_fullscreen_offset_y;
        stereo_fullscreen_preserve_aspect_ = video_config.stereo_fullscreen_preserve_aspect;
        stereo_fullscreen_debug_border_ = video_config.stereo_fullscreen_debug_border;

        PLOGI("✓ Video configuration loaded:");
        PLOGI("  Mode: %s", enable_stereo_ ? "STEREO (立体)" : "MONO (单目)");
        PLOGI("  Stereo transport: %s", stereo_side_by_side_transport_ ? "side_by_side" : "dual_stream");
        PLOGI("  Stereo fullscreen: scale=(%.2f, %.2f), offset=(%.2f, %.2f), preserve_aspect=%s, debug_border=%s",
              stereo_fullscreen_scale_x_, stereo_fullscreen_scale_y_,
              stereo_fullscreen_offset_x_, stereo_fullscreen_offset_y_,
              stereo_fullscreen_preserve_aspect_ ? "true" : "false",
              stereo_fullscreen_debug_border_ ? "true" : "false");
        PLOGI("  ROS Host: %s", ros_pc_ip_.c_str());
        if (enable_stereo_) {
            PLOGI("  Left Port: %d, Right Port: %d", video_left_port_, video_right_port_);
        } else {
            PLOGI("  Mono Port: %d", video_mono_port_);
        }

        // 步骤1: 获取 PICO 设备的真实硬件序列号
        device_id_ = GetDeviceSerialNumber();
        PLOGI("Device ID (Hardware Serial): %s", device_id_.c_str());

        // 步骤2: 有效的持久化地址优先于 asset 配置
        ip_storage_path_ = GetExternalDataPath() + "/ros_ip.txt";
        const RosIpSelection ip_selection =
                SelectRosPcIp(ros_pc_ip_, LoadIpFromStorage());
        ros_pc_ip_ = ip_selection.ip;
        switch (ip_selection.source) {
            case RosIpSource::Stored:
                PLOGI("ROS PC IP selected from stored ros_ip.txt: %s", ros_pc_ip_.c_str());
                break;
            case RosIpSource::AssetStoredEmpty:
                PLOGI("ROS PC IP selected from video_config.json (no stored IP): %s",
                      ros_pc_ip_.c_str());
                break;
            case RosIpSource::AssetStoredInvalid:
                PLOGW("ROS PC IP selected from video_config.json (stored IP invalid): %s",
                      ros_pc_ip_.c_str());
                break;
        }

        // 步骤3: 构建 IP 配置窗口（默认隐藏）
        BuildIpWindow();
        ip_window_->SetRendered(false);
        BuildChassisSpeedInputWindow();
        speed_input_window_->SetRendered(false);
        BuildVideoModeWindow();
        video_mode_window_->SetRendered(false);

        // 步骤5: 添加场景对象
        AddCubes();              // 手柄方块
        AddCartesianBranch();    // 手柄坐标轴
        AddWorldAxis();          // 世界坐标轴（固定在世界系前方）
        AddGuiPlane();           // 主 GUI 窗口
        left_hand_video_renderer_ = std::make_unique<MonoVideoRenderer>(android_app_);
        right_hand_video_renderer_ = std::make_unique<MonoVideoRenderer>(android_app_);
        AddVideoPlane();         // PC 端视频 2D 面板

        if (ApplyRosPcIpConfiguration(ros_pc_ip_, false, false)) {
            PLOGI("Auto initialized ROS PC endpoint on app startup: %s", ros_pc_ip_.c_str());
        } else {
            PLOGW("Auto initialization of ROS PC endpoint failed, manual reconfigure may be required");
        }

        return true;
    }

    // ========================================
    // 输入处理设置 (Input Handling Setup)
    // ========================================

    /**
     * @brief 设置 OpenXR 输入回调
     *
     * 注册输入处理函数，用于：
     * - 根据扳机值缩放手柄模型
     * - 扳机完全按下时触发震动反馈
     *
     * @return true 设置成功
     */
    bool CustomizedXrInputHandlerSetup() override {
        AndroidOpenXrProgram::CustomizedXrInputHandlerSetup();

        auto handleInputFunc = [](class BasicOpenXrWrapper *openxr, const PVRSampleFW::XrFrameIn &frameIn) {
            auto pOpenXrAppWrapper = dynamic_cast<BasicDemo *>(openxr);
            for (int hand = 0; hand < Side::COUNT; hand++) {
                if (frameIn.controller_actives[hand]) {
                    auto triggerValue = frameIn.controller_trigger_value[hand];

                    // 根据扳机值缩放手柄：1.0（松开）→ 0.5（完全按下）
                    auto input = pOpenXrAppWrapper->GetInputState();
                    auto scale = 1.0f - 0.5f * triggerValue;
                    pOpenXrAppWrapper->SetControllerScale(hand, scale);

                    // 扳机完全按下时触发震动反馈
                    if (triggerValue > 0.9f) {
                        XrHapticVibration vibration{XR_TYPE_HAPTIC_VIBRATION};
                        vibration.amplitude = 0.5;
                        vibration.duration = XR_MIN_HAPTIC_DURATION;
                        vibration.frequency = XR_FREQUENCY_UNSPECIFIED;

                        XrHapticActionInfo hapticActionInfo{XR_TYPE_HAPTIC_ACTION_INFO};
                        hapticActionInfo.action = input.vibrate_action;
                        hapticActionInfo.subactionPath = input.controller_subaction_paths[hand];
                        auto xrSession = pOpenXrAppWrapper->GetXrSession();
                        CHECK_XRCMD(xrApplyHapticFeedback(xrSession, &hapticActionInfo,
                                                          reinterpret_cast<XrHapticBaseHeader *>(&vibration)));
                    }
                }
            }
        };
        RegisterHandleInputFunc(handleInputFunc);
        return true;
    }

    // ========================================
    // 渲染前处理 (Pre-Render Processing)
    // ========================================

    /**
     * @brief 每帧渲染前的自定义处理
     *
     * 主要任务：
     * 1. 启用 Passthrough 视频透视（首次会话聚焦时）
     * 2. 更新手柄姿态并发送 UDP 数据
     * 3. 异步加载 GLTF 模型到 GPU
     *
     * @return true 处理成功
     */
    bool CustomizedPreRenderFrame() override {
        // 任务1: 初始化 Body Tracking 扩展引用（仅执行一次）
        static bool body_tracking_init = false;
        if (!body_tracking_init && IsSessionFocused()) {
            auto bt_ext = extension_features_manager_->GetRegisterExtension(XR_BD_BODY_TRACKING_EXTENSION_NAME);
            bd_body_tracking_ = std::dynamic_pointer_cast<PVRSampleFW::BDBodyTracking>(bt_ext);
            if (bd_body_tracking_ != nullptr) {
                body_tracking_init = true;
                PLOGI("BasicDemo: Body tracking extension ready, tracker=%p",
                      (void*)bd_body_tracking_->body_tracker_);
            } else {
                PLOGE("BasicDemo: Body tracking extension not registered");
            }
        }

        // 任务2: 更新手柄姿态并发送 UDP 数据
        updateControllers();
        UpdateVideoStreaming();

        // 任务3: 异步加载 GLTF 模型到 GPU
        if (gltf_model_obj_ != nullptr) {
            if (!gltf_model_obj_->IsValid() && nullptr != check_and_load_to_gpu_) {
                check_and_load_to_gpu_();
            }
        }

        return true;
    }

    // ========================================
    // 自定义渲染 (Custom Rendering)
    // ========================================

    /**
     * @brief 自定义渲染逻辑（除场景对象外的额外渲染）
     *
     * @return true 使用默认场景渲染
     */
    bool CustomizedRender() override {
        // 当前使用默认场景渲染，无自定义渲染逻辑
        return true;
    }

    // ========================================
    // 扩展和功能初始化 (Extensions & Features Init)
    // ========================================

    /**
     * @brief 注册和激活 OpenXR 扩展
     *
     * 1. 强制启用 ALPHA_BLEND 环境混合模式（透视功能必需）
     * 2. 注册 Passthrough 扩展（如果运行时支持）
     */
    void CustomizedExtensionAndFeaturesInit() override {
        AndroidOpenXrProgram::CustomizedExtensionAndFeaturesInit();

        // 强制使用 Alpha 混合模式，以便显示 Passthrough 视频
        xr_environment_blend_mode_ = XR_ENVIRONMENT_BLEND_MODE_ALPHA_BLEND;
        if (app_config_ != nullptr) {
            app_config_->parsed.environmentblendmode = XR_ENVIRONMENT_BLEND_MODE_ALPHA_BLEND;
        }

        // 注册 Passthrough 扩展
        std::vector<std::string> extensions;
        if (IsExtensionSupported(XR_FB_PASSTHROUGH_EXTENSION_NAME)) {
            extensions.emplace_back(XR_FB_PASSTHROUGH_EXTENSION_NAME);
        } else {
            PLOGE("BasicDemo: XR_FB_passthrough not supported by runtime");
        }

        // 注册 Body Tracking 扩展（体感追踪器）
        if (IsExtensionSupported(XR_BD_BODY_TRACKING_EXTENSION_NAME)) {
            extensions.emplace_back(XR_BD_BODY_TRACKING_EXTENSION_NAME);
        } else {
            PLOGE("BasicDemo: XR_BD_body_tracking not supported by runtime");
        }

        if (!extensions.empty()) {
            extension_features_manager_->RegisterExtensionFeatures(extensions, this);
        }

    }

    /**
     * @brief 获取应用名称
     * @return 应用名称字符串
     */
    std::string GetApplicationName() override {
        return "BasicDemo";
    }

    /**
     * @brief 自定义会话初始化
     * @return true 初始化成功
     */
    bool CustomizedSessionInit() override {
        return AndroidOpenXrProgram::CustomizedSessionInit();
    }

private:
    // ========================================
    // 视频流相关工具函数 (2D Video Streaming Utilities)
    // ========================================

    struct ScopedGlStateRestore {
        GLint current_program = 0;
        GLint active_texture = 0;
        GLint texture_2d = 0;
        GLint texture_external = 0;
        GLint framebuffer = 0;
        GLint renderbuffer = 0;
        GLint vertex_array = 0;
        GLint array_buffer = 0;
        GLint element_array_buffer = 0;
        GLint viewport[4] = {0, 0, 0, 0};
        GLint unpack_alignment = 4;
        GLint pack_alignment = 4;
        GLint blend_src_rgb = GL_ONE;
        GLint blend_dst_rgb = GL_ZERO;
        GLint blend_src_alpha = GL_ONE;
        GLint blend_dst_alpha = GL_ZERO;
        GLint blend_eq_rgb = GL_FUNC_ADD;
        GLint blend_eq_alpha = GL_FUNC_ADD;
        GLint depth_func = GL_LESS;
        GLint cull_face_mode = GL_BACK;
        GLint front_face_mode = GL_CCW;
        GLboolean blend_enabled = GL_FALSE;
        GLboolean cull_enabled = GL_FALSE;
        GLboolean depth_enabled = GL_FALSE;
        GLboolean scissor_enabled = GL_FALSE;
        GLboolean depth_mask = GL_TRUE;
        GLboolean color_mask[4] = {GL_TRUE, GL_TRUE, GL_TRUE, GL_TRUE};

        ScopedGlStateRestore() {
            glGetIntegerv(GL_CURRENT_PROGRAM, &current_program);
            glGetIntegerv(GL_ACTIVE_TEXTURE, &active_texture);
            glGetIntegerv(GL_TEXTURE_BINDING_2D, &texture_2d);
            glGetIntegerv(GL_TEXTURE_BINDING_EXTERNAL_OES, &texture_external);
            glGetIntegerv(GL_FRAMEBUFFER_BINDING, &framebuffer);
            glGetIntegerv(GL_RENDERBUFFER_BINDING, &renderbuffer);
            glGetIntegerv(GL_VERTEX_ARRAY_BINDING, &vertex_array);
            glGetIntegerv(GL_ARRAY_BUFFER_BINDING, &array_buffer);
            glGetIntegerv(GL_ELEMENT_ARRAY_BUFFER_BINDING, &element_array_buffer);
            glGetIntegerv(GL_VIEWPORT, viewport);
            glGetIntegerv(GL_UNPACK_ALIGNMENT, &unpack_alignment);
            glGetIntegerv(GL_PACK_ALIGNMENT, &pack_alignment);
            glGetIntegerv(GL_BLEND_SRC_RGB, &blend_src_rgb);
            glGetIntegerv(GL_BLEND_DST_RGB, &blend_dst_rgb);
            glGetIntegerv(GL_BLEND_SRC_ALPHA, &blend_src_alpha);
            glGetIntegerv(GL_BLEND_DST_ALPHA, &blend_dst_alpha);
            glGetIntegerv(GL_BLEND_EQUATION_RGB, &blend_eq_rgb);
            glGetIntegerv(GL_BLEND_EQUATION_ALPHA, &blend_eq_alpha);
            glGetIntegerv(GL_DEPTH_FUNC, &depth_func);
            glGetIntegerv(GL_CULL_FACE_MODE, &cull_face_mode);
            glGetIntegerv(GL_FRONT_FACE, &front_face_mode);
            glGetBooleanv(GL_BLEND, &blend_enabled);
            glGetBooleanv(GL_CULL_FACE, &cull_enabled);
            glGetBooleanv(GL_DEPTH_TEST, &depth_enabled);
            glGetBooleanv(GL_SCISSOR_TEST, &scissor_enabled);
            glGetBooleanv(GL_DEPTH_WRITEMASK, &depth_mask);
            glGetBooleanv(GL_COLOR_WRITEMASK, color_mask);
        }

        ~ScopedGlStateRestore() {
            glUseProgram(static_cast<GLuint>(current_program));
            glActiveTexture(static_cast<GLenum>(active_texture));
            glBindTexture(GL_TEXTURE_2D, static_cast<GLuint>(texture_2d));
            glBindTexture(GL_TEXTURE_EXTERNAL_OES, static_cast<GLuint>(texture_external));
            glBindFramebuffer(GL_FRAMEBUFFER, static_cast<GLuint>(framebuffer));
            glBindRenderbuffer(GL_RENDERBUFFER, static_cast<GLuint>(renderbuffer));
            glBindVertexArray(static_cast<GLuint>(vertex_array));
            glBindBuffer(GL_ARRAY_BUFFER, static_cast<GLuint>(array_buffer));
            glBindBuffer(GL_ELEMENT_ARRAY_BUFFER, static_cast<GLuint>(element_array_buffer));
            glViewport(viewport[0], viewport[1], viewport[2], viewport[3]);
            glPixelStorei(GL_UNPACK_ALIGNMENT, unpack_alignment);
            glPixelStorei(GL_PACK_ALIGNMENT, pack_alignment);
            blend_enabled ? glEnable(GL_BLEND) : glDisable(GL_BLEND);
            cull_enabled ? glEnable(GL_CULL_FACE) : glDisable(GL_CULL_FACE);
            depth_enabled ? glEnable(GL_DEPTH_TEST) : glDisable(GL_DEPTH_TEST);
            scissor_enabled ? glEnable(GL_SCISSOR_TEST) : glDisable(GL_SCISSOR_TEST);
            glBlendFuncSeparate(blend_src_rgb, blend_dst_rgb, blend_src_alpha, blend_dst_alpha);
            glBlendEquationSeparate(blend_eq_rgb, blend_eq_alpha);
            glDepthFunc(depth_func);
            glCullFace(static_cast<GLenum>(cull_face_mode));
            glFrontFace(static_cast<GLenum>(front_face_mode));
            glDepthMask(depth_mask);
            glColorMask(color_mask[0], color_mask[1], color_mask[2], color_mask[3]);
        }
    };

    static GLuint CompileShader(GLenum type, const char* source) {
        const GLuint shader = glCreateShader(type);
        glShaderSource(shader, 1, &source, nullptr);
        glCompileShader(shader);

        GLint compiled = GL_FALSE;
        glGetShaderiv(shader, GL_COMPILE_STATUS, &compiled);
        if (compiled == GL_TRUE) {
            return shader;
        }

        GLchar log[2048] = {};
        GLsizei log_length = 0;
        glGetShaderInfoLog(shader, sizeof(log), &log_length, log);
        PLOGE("BasicDemo: shader compile failed type=%u log=%s", type, log);
        glDeleteShader(shader);
        return 0;
    }

    bool EnsureVideoBlitProgramInitialized() {
        if (video_blit_program_ != 0) {
            return true;
        }

        static const char* kBlitVertexShader = R"glsl(#version 320 es
precision highp float;
layout(location = 0) in vec2 a_position;
layout(location = 1) in vec2 a_texcoord;
out vec2 v_texcoord;
void main() {
    gl_Position = vec4(a_position, 0.0, 1.0);
    v_texcoord = a_texcoord;
}
)glsl";

        static const char* kBlitFragmentShader = R"glsl(#version 320 es
#extension GL_OES_EGL_image_external_essl3 : require
precision highp float;
in vec2 v_texcoord;
layout(location = 0) out vec4 out_color;
uniform samplerExternalOES u_texture;
void main() {
    out_color = texture(u_texture, v_texcoord);
}
)glsl";

        const GLuint vertex_shader = CompileShader(GL_VERTEX_SHADER, kBlitVertexShader);
        const GLuint fragment_shader = CompileShader(GL_FRAGMENT_SHADER, kBlitFragmentShader);
        if (vertex_shader == 0 || fragment_shader == 0) {
            if (vertex_shader != 0) {
                glDeleteShader(vertex_shader);
            }
            if (fragment_shader != 0) {
                glDeleteShader(fragment_shader);
            }
            return false;
        }

        video_blit_program_ = glCreateProgram();
        glAttachShader(video_blit_program_, vertex_shader);
        glAttachShader(video_blit_program_, fragment_shader);
        glBindAttribLocation(video_blit_program_, 0, "a_position");
        glBindAttribLocation(video_blit_program_, 1, "a_texcoord");
        glLinkProgram(video_blit_program_);
        glDeleteShader(vertex_shader);
        glDeleteShader(fragment_shader);

        GLint linked = GL_FALSE;
        glGetProgramiv(video_blit_program_, GL_LINK_STATUS, &linked);
        if (linked != GL_TRUE) {
            GLchar log[2048] = {};
            GLsizei log_length = 0;
            glGetProgramInfoLog(video_blit_program_, sizeof(log), &log_length, log);
            PLOGE("BasicDemo: video blit program link failed log=%s", log);
            glDeleteProgram(video_blit_program_);
            video_blit_program_ = 0;
            return false;
        }

        static const GLfloat kFullscreenQuad[] = {
                -1.0f, -1.0f, 0.0f, 0.0f,
                 1.0f, -1.0f, 1.0f, 0.0f,
                -1.0f,  1.0f, 0.0f, 1.0f,
                 1.0f,  1.0f, 1.0f, 1.0f,
        };

        glGenVertexArrays(1, &video_blit_vao_);
        glGenBuffers(1, &video_blit_vbo_);
        glBindVertexArray(video_blit_vao_);
        glBindBuffer(GL_ARRAY_BUFFER, video_blit_vbo_);
        glBufferData(GL_ARRAY_BUFFER, sizeof(kFullscreenQuad), kFullscreenQuad, GL_STATIC_DRAW);
        glEnableVertexAttribArray(0);
        glVertexAttribPointer(0, 2, GL_FLOAT, GL_FALSE, sizeof(GLfloat) * 4, reinterpret_cast<void*>(0));
        glEnableVertexAttribArray(1);
        glVertexAttribPointer(1, 2, GL_FLOAT, GL_FALSE, sizeof(GLfloat) * 4,
                              reinterpret_cast<void*>(sizeof(GLfloat) * 2));
        glBindBuffer(GL_ARRAY_BUFFER, 0);
        glBindVertexArray(0);

        glGenFramebuffers(1, &video_blit_fbo_);
        return true;
    }

    void EnsureVideoTextureInitialized() {
        // 创建左眼/单目 OES 纹理
        if (video_surface_texture_id_ == 0) {
            glGenTextures(1, &video_surface_texture_id_);
            glBindTexture(GL_TEXTURE_EXTERNAL_OES, video_surface_texture_id_);
            glTexParameteri(GL_TEXTURE_EXTERNAL_OES, GL_TEXTURE_MIN_FILTER, GL_LINEAR);
            glTexParameteri(GL_TEXTURE_EXTERNAL_OES, GL_TEXTURE_MAG_FILTER, GL_LINEAR);
            glTexParameteri(GL_TEXTURE_EXTERNAL_OES, GL_TEXTURE_WRAP_S, GL_CLAMP_TO_EDGE);
            glTexParameteri(GL_TEXTURE_EXTERNAL_OES, GL_TEXTURE_WRAP_T, GL_CLAMP_TO_EDGE);
            glBindTexture(GL_TEXTURE_EXTERNAL_OES, 0);
        }

        // 创建右眼 OES 纹理（双目模式需要）
        if (enable_stereo_ && video_surface_texture_id_right_ == 0) {
            glGenTextures(1, &video_surface_texture_id_right_);
            glBindTexture(GL_TEXTURE_EXTERNAL_OES, video_surface_texture_id_right_);
            glTexParameteri(GL_TEXTURE_EXTERNAL_OES, GL_TEXTURE_MIN_FILTER, GL_LINEAR);
            glTexParameteri(GL_TEXTURE_EXTERNAL_OES, GL_TEXTURE_MAG_FILTER, GL_LINEAR);
            glTexParameteri(GL_TEXTURE_EXTERNAL_OES, GL_TEXTURE_WRAP_S, GL_CLAMP_TO_EDGE);
            glTexParameteri(GL_TEXTURE_EXTERNAL_OES, GL_TEXTURE_WRAP_T, GL_CLAMP_TO_EDGE);
            glBindTexture(GL_TEXTURE_EXTERNAL_OES, 0);
            PLOGI("✓ Created right eye OES texture (id=%u)", video_surface_texture_id_right_);
        }

        if (video_texture_id_ == 0) {
            glGenTextures(1, &video_texture_id_);
            glBindTexture(GL_TEXTURE_2D, video_texture_id_);
            glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MIN_FILTER, GL_LINEAR);
            glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MAG_FILTER, GL_LINEAR);
            glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_WRAP_S, GL_CLAMP_TO_EDGE);
            glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_WRAP_T, GL_CLAMP_TO_EDGE);
            glTexImage2D(GL_TEXTURE_2D, 0, GL_RGBA, 1, 1, 0, GL_RGBA, GL_UNSIGNED_BYTE, nullptr);
            glBindTexture(GL_TEXTURE_2D, 0);
        }

        if (video_plane_) {
            video_plane_->SetTextureId(video_texture_id_);
        }

        EnsureVideoBlitProgramInitialized();
    }

    bool EnsureVideoBlitTargetSize(int width, int height) {
        EnsureVideoTextureInitialized();
        if (video_texture_width_ == width && video_texture_height_ == height) {
            return true;
        }
        if (video_texture_id_ == 0 || video_blit_fbo_ == 0) {
            return false;
        }

        glBindTexture(GL_TEXTURE_2D, video_texture_id_);
        glTexImage2D(GL_TEXTURE_2D, 0, GL_RGBA, width, height, 0, GL_RGBA, GL_UNSIGNED_BYTE, nullptr);
        glBindTexture(GL_TEXTURE_2D, 0);
        video_texture_width_ = width;
        video_texture_height_ = height;
        PLOGI("BasicDemo: resized video blit target to %dx%d", width, height);
        return true;
    }

    void BlitVideoExternalTextureTo2D() {
        if (video_surface_texture_id_ == 0 || video_texture_id_ == 0 || video_blit_program_ == 0 ||
            video_blit_fbo_ == 0 || video_texture_width_ <= 0 || video_texture_height_ <= 0) {
            return;
        }

        ScopedGlStateRestore restore_gl_state;
        glBindFramebuffer(GL_FRAMEBUFFER, video_blit_fbo_);
        glFramebufferTexture2D(GL_FRAMEBUFFER, GL_COLOR_ATTACHMENT0, GL_TEXTURE_2D, video_texture_id_, 0);
        const GLenum framebuffer_status = glCheckFramebufferStatus(GL_FRAMEBUFFER);
        if (framebuffer_status != GL_FRAMEBUFFER_COMPLETE) {
            PLOGE("BasicDemo: video blit framebuffer incomplete status=%u", framebuffer_status);
            return;
        }

        glViewport(0, 0, video_texture_width_, video_texture_height_);
        glDisable(GL_BLEND);
        glDisable(GL_DEPTH_TEST);
        glDisable(GL_CULL_FACE);
        glDisable(GL_SCISSOR_TEST);
        glColorMask(GL_TRUE, GL_TRUE, GL_TRUE, GL_TRUE);
        glDepthMask(GL_FALSE);

        glUseProgram(video_blit_program_);
        glActiveTexture(GL_TEXTURE0);
        glBindTexture(GL_TEXTURE_EXTERNAL_OES, video_surface_texture_id_);
        const GLint sampler_location = glGetUniformLocation(video_blit_program_, "u_texture");
        glUniform1i(sampler_location, 0);
        glBindVertexArray(video_blit_vao_);
        glDrawArrays(GL_TRIANGLE_STRIP, 0, 4);
        glBindVertexArray(0);
        glBindTexture(GL_TEXTURE_EXTERNAL_OES, 0);
        glFramebufferTexture2D(GL_FRAMEBUFFER, GL_COLOR_ATTACHMENT0, GL_TEXTURE_2D, 0, 0);
    }

    JNIEnv* GetJniEnv(bool* attached_thread = nullptr) {
        if (attached_thread != nullptr) {
            *attached_thread = false;
        }
        if (android_app_ == nullptr || android_app_->activity == nullptr || android_app_->activity->vm == nullptr) {
            return nullptr;
        }

        JNIEnv* env = nullptr;
        const jint get_env_result = android_app_->activity->vm->GetEnv(reinterpret_cast<void**>(&env), JNI_VERSION_1_6);
        if (get_env_result == JNI_OK) {
            return env;
        }
        if (android_app_->activity->vm->AttachCurrentThread(&env, nullptr) != JNI_OK) {
            return nullptr;
        }
        if (attached_thread != nullptr) {
            *attached_thread = true;
        }
        return env;
    }

    void ReleaseJniEnv(bool attached_thread) {
        if (attached_thread && android_app_ != nullptr && android_app_->activity != nullptr &&
            android_app_->activity->vm != nullptr) {
            android_app_->activity->vm->DetachCurrentThread();
        }
    }

    bool CheckAndClearJniException(JNIEnv* env, const char* context) {
        if (env == nullptr || !env->ExceptionCheck()) {
            return false;
        }
        PLOGE("BasicDemo: JNI exception at %s", context);
        env->ExceptionDescribe();
        env->ExceptionClear();
        return true;
    }

    bool EnsureVideoSurfaceBridge(int width, int height) {
        EnsureVideoTextureInitialized();

        // 双路双目模式需要两个 SurfaceTexture；单路 side-by-side 只需要一个。
        if (enable_stereo_ && !stereo_side_by_side_transport_) {
            return EnsureVideoSurfaceBridgeStereo(width, height);
        }

        // 单目模式：只创建左眼/单目 SurfaceTexture
        if (video_surface_texture_obj_ != nullptr && video_surface_obj_ != nullptr &&
            video_decoder_window_ != nullptr && video_surface_texture_attached_) {
            return true;
        }

        return CreateSurfaceTexture(
            video_surface_texture_id_,
            video_surface_texture_obj_,
            video_surface_obj_,
            video_decoder_window_,
            video_surface_texture_attached_,
            width, height, "left/mono");
    }

    bool EnsureVideoSurfaceBridgeStereo(int width, int height) {
        // 检查左眼
        bool left_ready = (video_surface_texture_obj_ != nullptr &&
                          video_surface_obj_ != nullptr &&
                          video_decoder_window_ != nullptr &&
                          video_surface_texture_attached_);

        // 检查右眼
        bool right_ready = (video_surface_texture_obj_right_ != nullptr &&
                           video_surface_obj_right_ != nullptr &&
                           video_decoder_window_right_ != nullptr &&
                           video_surface_texture_attached_right_);

        if (left_ready && right_ready) {
            return true;
        }

        // 创建左眼 SurfaceTexture
        if (!left_ready) {
            if (!CreateSurfaceTexture(
                video_surface_texture_id_,
                video_surface_texture_obj_,
                video_surface_obj_,
                video_decoder_window_,
                video_surface_texture_attached_,
                width, height, "left")) {
                return false;
            }
        }

        // 创建右眼 SurfaceTexture
        if (!right_ready) {
            if (!CreateSurfaceTexture(
                video_surface_texture_id_right_,
                video_surface_texture_obj_right_,
                video_surface_obj_right_,
                video_decoder_window_right_,
                video_surface_texture_attached_right_,
                width, height, "right")) {
                return false;
            }
        }

        return true;
    }

    bool CreateSurfaceTexture(
        uint32_t texture_id,
        jobject& surface_texture_obj,
        jobject& surface_obj,
        ANativeWindow*& decoder_window,
        bool& texture_attached,
        int width, int height,
        const char* label) {

        bool attached_thread = false;
        JNIEnv* env = GetJniEnv(&attached_thread);
        if (env == nullptr) {
            PLOGE("BasicDemo: failed to get JNIEnv for video surface bridge (%s)", label);
            return false;
        }

        jobject activity = android_app_->activity->clazz;
        jclass activity_class = env->GetObjectClass(activity);
        const jmethodID create_surface_texture = env->GetMethodID(
                activity_class, "createDecoderSurfaceTexture", "(II)Landroid/graphics/SurfaceTexture;");
        const jmethodID create_surface = env->GetMethodID(
                activity_class, "createSurfaceFromSurfaceTexture",
                "(Landroid/graphics/SurfaceTexture;)Landroid/view/Surface;");
        if (create_surface_texture == nullptr || create_surface == nullptr) {
            PLOGE("BasicDemo: failed to find MainActivity video surface factory methods (%s)", label);
            env->DeleteLocalRef(activity_class);
            ReleaseJniEnv(attached_thread);
            return false;
        }

        jobject local_surface_texture =
                env->CallObjectMethod(activity, create_surface_texture, static_cast<jint>(width), static_cast<jint>(height));
        if (CheckAndClearJniException(env, "createDecoderSurfaceTexture") || local_surface_texture == nullptr) {
            env->DeleteLocalRef(activity_class);
            ReleaseJniEnv(attached_thread);
            return false;
        }

        jobject local_surface = env->CallObjectMethod(activity, create_surface, local_surface_texture);
        if (CheckAndClearJniException(env, "createSurfaceFromSurfaceTexture") || local_surface == nullptr) {
            env->DeleteLocalRef(local_surface_texture);
            env->DeleteLocalRef(activity_class);
            ReleaseJniEnv(attached_thread);
            return false;
        }

        surface_texture_obj = env->NewGlobalRef(local_surface_texture);
        surface_obj = env->NewGlobalRef(local_surface);
        env->DeleteLocalRef(local_surface_texture);
        env->DeleteLocalRef(local_surface);
        env->DeleteLocalRef(activity_class);

        if (surface_texture_obj == nullptr || surface_obj == nullptr) {
            PLOGE("BasicDemo: failed to promote video SurfaceTexture/Surface to global refs (%s)", label);
            ReleaseJniEnv(attached_thread);
            return false;
        }

        jclass surface_texture_class = env->GetObjectClass(surface_texture_obj);
        const jmethodID attach_to_gl =
                env->GetMethodID(surface_texture_class, "attachToGLContext", "(I)V");
        if (attach_to_gl == nullptr) {
            PLOGE("BasicDemo: failed to find SurfaceTexture.attachToGLContext (%s)", label);
            env->DeleteLocalRef(surface_texture_class);
            ReleaseJniEnv(attached_thread);
            return false;
        }
        {
            ScopedGlStateRestore restore_gl_state;
            env->CallVoidMethod(surface_texture_obj, attach_to_gl, static_cast<jint>(texture_id));
        }
        if (CheckAndClearJniException(env, "SurfaceTexture.attachToGLContext")) {
            env->DeleteLocalRef(surface_texture_class);
            ReleaseJniEnv(attached_thread);
            return false;
        }
        env->DeleteLocalRef(surface_texture_class);

        decoder_window = ANativeWindow_fromSurface(env, surface_obj);
        if (decoder_window == nullptr) {
            PLOGE("BasicDemo: ANativeWindow_fromSurface failed for video decoder surface (%s)", label);
            ReleaseJniEnv(attached_thread);
            return false;
        }

        texture_attached = true;
        PLOGI("✓ Created SurfaceTexture for %s eye (texture_id=%u)", label, texture_id);
        ReleaseJniEnv(attached_thread);
        return true;
    }

    void UpdateVideoExternalTexture() {
        if (enable_stereo_ && !stereo_side_by_side_transport_) {
            // 双目模式：分别更新左右眼纹理
            UpdateVideoExternalTextureStereo();
        } else {
            // 单目或单路 side-by-side 双目：只更新一张纹理
            UpdateVideoExternalTextureMono();
        }
    }

    void UpdateVideoExternalTextureMono() {
        if (video_surface_texture_obj_ == nullptr) {
            return;
        }

        // 检查是否有新帧（单目）
        bool has_frame = stereo_video_manager_.ConsumeMonoFrameAvailable();
        if (!has_frame) {
            return;
        }

        VideoStreamClient::Stats stats = stereo_video_manager_.GetMonoStats();
        if (stats.width > 0 && stats.height > 0) {
            EnsureVideoBlitTargetSize(stats.width, stats.height);
        }

        bool attached_thread = false;
        JNIEnv* env = GetJniEnv(&attached_thread);
        if (env == nullptr) {
            return;
        }

        jclass surface_texture_class = env->GetObjectClass(video_surface_texture_obj_);
        const jmethodID update_tex_image = env->GetMethodID(surface_texture_class, "updateTexImage", "()V");
        if (update_tex_image != nullptr) {
            ScopedGlStateRestore restore_gl_state;
            env->CallVoidMethod(video_surface_texture_obj_, update_tex_image);
            CheckAndClearJniException(env, "SurfaceTexture.updateTexImage");
            BlitVideoExternalTextureTo2D();
        }
        env->DeleteLocalRef(surface_texture_class);
        ReleaseJniEnv(attached_thread);
    }

    void UpdateVideoExternalTextureStereo() {
        if (video_surface_texture_obj_ == nullptr || video_surface_texture_obj_right_ == nullptr) {
            return;
        }

        // 检查是否有新帧
        bool has_left_frame = stereo_video_manager_.ConsumeLeftFrameAvailable();
        bool has_right_frame = stereo_video_manager_.ConsumeRightFrameAvailable();

        if (!has_left_frame && !has_right_frame) {
            return;
        }

        VideoStreamClient::Stats stats = stereo_video_manager_.GetLeftStats();
        if (stats.width > 0 && stats.height > 0) {
            // 双目模式：纹理宽度是单眼的两倍（side-by-side）
            EnsureVideoBlitTargetSize(stats.width * 2, stats.height);
        }

        bool attached_thread = false;
        JNIEnv* env = GetJniEnv(&attached_thread);
        if (env == nullptr) {
            return;
        }

        // 更新左眼纹理
        if (has_left_frame) {
            jclass surface_texture_class = env->GetObjectClass(video_surface_texture_obj_);
            const jmethodID update_tex_image = env->GetMethodID(surface_texture_class, "updateTexImage", "()V");
            if (update_tex_image != nullptr) {
                ScopedGlStateRestore restore_gl_state;
                env->CallVoidMethod(video_surface_texture_obj_, update_tex_image);
                CheckAndClearJniException(env, "SurfaceTexture.updateTexImage (left)");
            }
            env->DeleteLocalRef(surface_texture_class);
        }

        // 更新右眼纹理
        if (has_right_frame) {
            jclass surface_texture_class_right = env->GetObjectClass(video_surface_texture_obj_right_);
            const jmethodID update_tex_image_right = env->GetMethodID(surface_texture_class_right, "updateTexImage", "()V");
            if (update_tex_image_right != nullptr) {
                ScopedGlStateRestore restore_gl_state;
                env->CallVoidMethod(video_surface_texture_obj_right_, update_tex_image_right);
                CheckAndClearJniException(env, "SurfaceTexture.updateTexImage (right)");
            }
            env->DeleteLocalRef(surface_texture_class_right);
        }

        // Blit 左右眼纹理到 side-by-side 2D 纹理
        if (has_left_frame || has_right_frame) {
            BlitStereoTexturesToSideBySide();
        }

        ReleaseJniEnv(attached_thread);
    }

    void BlitStereoTexturesToSideBySide() {
        if (video_surface_texture_id_ == 0 || video_surface_texture_id_right_ == 0 ||
            video_texture_id_ == 0 || video_blit_program_ == 0 || video_blit_fbo_ == 0 ||
            video_texture_width_ <= 0 || video_texture_height_ <= 0) {
            return;
        }

        ScopedGlStateRestore restore_gl_state;
        glBindFramebuffer(GL_FRAMEBUFFER, video_blit_fbo_);
        glFramebufferTexture2D(GL_FRAMEBUFFER, GL_COLOR_ATTACHMENT0, GL_TEXTURE_2D, video_texture_id_, 0);

        const GLenum framebuffer_status = glCheckFramebufferStatus(GL_FRAMEBUFFER);
        if (framebuffer_status != GL_FRAMEBUFFER_COMPLETE) {
            PLOGE("BasicDemo: stereo video blit framebuffer incomplete status=%u", framebuffer_status);
            return;
        }

        glViewport(0, 0, video_texture_width_, video_texture_height_);
        glDisable(GL_BLEND);
        glDisable(GL_DEPTH_TEST);
        glDisable(GL_CULL_FACE);
        glDisable(GL_SCISSOR_TEST);
        glColorMask(GL_TRUE, GL_TRUE, GL_TRUE, GL_TRUE);
        glDepthMask(GL_FALSE);

        glUseProgram(video_blit_program_);
        const GLint sampler_location = glGetUniformLocation(video_blit_program_, "u_texture");

        // Blit 左眼到左半部分 (0, 0, width/2, height)
        glViewport(0, 0, video_texture_width_ / 2, video_texture_height_);
        glActiveTexture(GL_TEXTURE0);
        glBindTexture(GL_TEXTURE_EXTERNAL_OES, video_surface_texture_id_);
        glUniform1i(sampler_location, 0);
        glBindVertexArray(video_blit_vao_);
        glDrawArrays(GL_TRIANGLE_STRIP, 0, 4);

        // Blit 右眼到右半部分 (width/2, 0, width/2, height)
        glViewport(video_texture_width_ / 2, 0, video_texture_width_ / 2, video_texture_height_);
        glBindTexture(GL_TEXTURE_EXTERNAL_OES, video_surface_texture_id_right_);
        glUniform1i(sampler_location, 0);
        glDrawArrays(GL_TRIANGLE_STRIP, 0, 4);

        glBindVertexArray(0);
        glBindTexture(GL_TEXTURE_EXTERNAL_OES, 0);
        glFramebufferTexture2D(GL_FRAMEBUFFER, GL_COLOR_ATTACHMENT0, GL_TEXTURE_2D, 0, 0);
    }

    void ReleaseVideoSurfaceBridge() {
        video_stream_client_.SetOutputWindow(nullptr);

        bool attached_thread = false;
        JNIEnv* env = GetJniEnv(&attached_thread);
        auto release_surface = [this, env](jobject& surface_texture_obj,
                                           jobject& surface_obj,
                                           ANativeWindow*& decoder_window,
                                           bool& texture_attached,
                                           const char* label) {
            if (env != nullptr && surface_texture_obj != nullptr) {
                if (texture_attached) {
                    jclass surface_texture_class = env->GetObjectClass(surface_texture_obj);
                const jmethodID detach_from_gl =
                        env->GetMethodID(surface_texture_class, "detachFromGLContext", "()V");
                if (detach_from_gl != nullptr) {
                    ScopedGlStateRestore restore_gl_state;
                        env->CallVoidMethod(surface_texture_obj, detach_from_gl);
                        CheckAndClearJniException(env, label);
                }
                const jmethodID release_texture =
                        env->GetMethodID(surface_texture_class, "release", "()V");
                if (release_texture != nullptr) {
                        env->CallVoidMethod(surface_texture_obj, release_texture);
                        CheckAndClearJniException(env, label);
                }
                env->DeleteLocalRef(surface_texture_class);
            }

                if (surface_obj != nullptr) {
                    jclass surface_class = env->GetObjectClass(surface_obj);
                const jmethodID release_surface = env->GetMethodID(surface_class, "release", "()V");
                if (release_surface != nullptr) {
                        env->CallVoidMethod(surface_obj, release_surface);
                        CheckAndClearJniException(env, label);
                }
                env->DeleteLocalRef(surface_class);
            }
        }

            if (decoder_window != nullptr) {
                ANativeWindow_release(decoder_window);
                decoder_window = nullptr;
            }
            if (env != nullptr) {
                if (surface_texture_obj != nullptr) {
                    env->DeleteGlobalRef(surface_texture_obj);
                    surface_texture_obj = nullptr;
                }
                if (surface_obj != nullptr) {
                    env->DeleteGlobalRef(surface_obj);
                    surface_obj = nullptr;
                }
            }
            texture_attached = false;
        };

        release_surface(video_surface_texture_obj_, video_surface_obj_, video_decoder_window_,
                        video_surface_texture_attached_, "left/mono SurfaceTexture.release");
        release_surface(video_surface_texture_obj_right_, video_surface_obj_right_,
                        video_decoder_window_right_, video_surface_texture_attached_right_,
                        "right SurfaceTexture.release");
        ReleaseJniEnv(attached_thread);

        if (video_blit_vbo_ != 0) {
            glDeleteBuffers(1, &video_blit_vbo_);
            video_blit_vbo_ = 0;
        }
        if (video_blit_vao_ != 0) {
            glDeleteVertexArrays(1, &video_blit_vao_);
            video_blit_vao_ = 0;
        }
        if (video_blit_fbo_ != 0) {
            glDeleteFramebuffers(1, &video_blit_fbo_);
            video_blit_fbo_ = 0;
        }
        if (video_blit_program_ != 0) {
            glDeleteProgram(video_blit_program_);
            video_blit_program_ = 0;
        }
        if (video_surface_texture_id_ != 0) {
            glDeleteTextures(1, &video_surface_texture_id_);
            video_surface_texture_id_ = 0;
        }
        if (video_surface_texture_id_right_ != 0) {
            glDeleteTextures(1, &video_surface_texture_id_right_);
            video_surface_texture_id_right_ = 0;
        }
        if (video_texture_id_ != 0) {
            glDeleteTextures(1, &video_texture_id_);
            video_texture_id_ = 0;
        }
        video_texture_width_ = 0;
        video_texture_height_ = 0;
    }

    const char* VideoPanelButtonText() const {
        if (video_panel_open_) {
            return use_chinese_ ? "关闭视频" : "Close Video";
        }
        return use_chinese_ ? "打开视频" : "Open Video";
    }

    const char* VideoFollowButtonText() const {
        if (video_follow_head_) {
            return use_chinese_ ? "跟随视野：开" : "Track Center: ON";
        }
        return use_chinese_ ? "跟随视野：关" : "Track Center: OFF";
    }

    const char* FullscreenVideoExitButtonText() const {
        return use_chinese_ ? "退出3D" : "Exit 3D";
    }

    const char* LeftHandVideoButtonText() const {
        return left_hand_video_enabled_ ? (use_chinese_ ? "左手：开" : "Left: ON")
                                        : (use_chinese_ ? "左手：关" : "Left: OFF");
    }

    const char* RightHandVideoButtonText() const {
        return right_hand_video_enabled_ ? (use_chinese_ ? "右手：开" : "Right: ON")
                                         : (use_chinese_ ? "右手：关" : "Right: OFF");
    }

    void StopHandVideoStreams() {
        if (left_hand_video_renderer_) {
            left_hand_video_renderer_->Stop();
        }
        if (right_hand_video_renderer_) {
            right_hand_video_renderer_->Stop();
        }
        if (left_hand_video_plane_) {
            left_hand_video_plane_->SetVisible(false);
            left_hand_video_plane_->SetSolid(false);
        }
        if (right_hand_video_plane_) {
            right_hand_video_plane_->SetVisible(false);
            right_hand_video_plane_->SetSolid(false);
        }
        SetHand2DStatusWindowsVisible(false);
    }

    void StartHandVideoStreams() {
        if (!video_panel_open_ || (!left_hand_video_enabled_ && !right_hand_video_enabled_) ||
            !left_hand_video_renderer_ || !right_hand_video_renderer_) {
            return;
        }
        const std::string host = ros_pc_ip_.empty() ? "192.0.2.1" : ros_pc_ip_;
        // ROS pads the 424x240 wrist stream to the H.264 macroblock size.
        constexpr int width = 432;
        constexpr int height = 240;
        if (left_hand_video_enabled_) {
            left_hand_video_renderer_->Start(host, kLeftHandVideoStreamPort, width, height);
            left_hand_video_plane_->SetTextureId(left_hand_video_renderer_->GetTextureId());
        }
        if (right_hand_video_enabled_) {
            right_hand_video_renderer_->Start(host, kRightHandVideoStreamPort, width, height);
            right_hand_video_plane_->SetTextureId(right_hand_video_renderer_->GetTextureId());
        }
        UpdateHandVideoPlanePoses();
    }

    void SetHandVideoDisplayEnabled(bool enabled) {
        left_hand_video_enabled_ = enabled;
        right_hand_video_enabled_ = enabled;
        hand_video_enabled_ = enabled;
        pending_hand_video_stop_ = true;
        pending_hand_video_start_ = enabled;
        UpdateHandVideoButtonAppearance();
        SetHand2DStatusWindowsVisible(ShouldShowHand2DStatusWindows());
    }

    void ToggleLeftHandVideo() {
        left_hand_video_enabled_ = !left_hand_video_enabled_;
        hand_video_enabled_ = left_hand_video_enabled_ || right_hand_video_enabled_;
        pending_hand_video_stop_ = true;
        pending_hand_video_start_ = hand_video_enabled_;
        UpdateHandVideoButtonAppearance();
    }

    void ToggleRightHandVideo() {
        right_hand_video_enabled_ = !right_hand_video_enabled_;
        hand_video_enabled_ = left_hand_video_enabled_ || right_hand_video_enabled_;
        pending_hand_video_stop_ = true;
        pending_hand_video_start_ = hand_video_enabled_;
        UpdateHandVideoButtonAppearance();
    }

    void UpdateHandVideoButtonAppearance() {
        if (!video_control_window_) {
            return;
        }
        if (left_hand_video_button_id_ >= 0) {
            video_control_window_->UpdateText(left_hand_video_button_id_, LeftHandVideoButtonText());
        }
        if (right_hand_video_button_id_ >= 0) {
            video_control_window_->UpdateText(right_hand_video_button_id_, RightHandVideoButtonText());
        }
    }

    const char* VideoFlipButtonText(bool horizontal, bool enabled) const {
        if (horizontal) {
            return enabled ? (use_chinese_ ? "左右翻转：开" : "Flip H: ON")
                           : (use_chinese_ ? "左右翻转：关" : "Flip H: OFF");
        }
        return enabled ? (use_chinese_ ? "上下翻转：开" : "Flip V: ON")
                       : (use_chinese_ ? "上下翻转：关" : "Flip V: OFF");
    }

    void UpdateVideoFlipButtonAppearance() {
        auto update = [this](const std::shared_ptr<GuiWindow>& window,
                             const std::shared_ptr<VideoPlane>& plane,
                             int vertical_button_id, int horizontal_button_id) {
            if (!window || !plane) {
                return;
            }
            auto update_button = [this, &window](int id, bool horizontal, bool enabled) {
                if (id < 0) {
                    return;
                }
                window->UpdateText(id, VideoFlipButtonText(horizontal, enabled));
                window->SetComponentBgColor(id, enabled ? 0.0f : 0.18f,
                                            enabled ? 0.55f : 0.22f,
                                            0.28f, 1.0f);
            };
            update_button(vertical_button_id, false, plane->IsFlipVertical());
            update_button(horizontal_button_id, true, plane->IsFlipHorizontal());
        };
        update(video_control_window_, video_plane_,
               head_video_flip_vertical_button_id_, head_video_flip_horizontal_button_id_);
        update(left_hand_status_window_, left_hand_video_plane_,
               left_hand_flip_vertical_button_id_, left_hand_flip_horizontal_button_id_);
        update(right_hand_status_window_, right_hand_video_plane_,
               right_hand_flip_vertical_button_id_, right_hand_flip_horizontal_button_id_);
    }

    void AddVideoFlipButtons(const std::shared_ptr<GuiWindow>& window,
                             VideoPlane* plane,
                             int& vertical_button_id, int& horizontal_button_id,
                             int x, int y, int button_width) {
        vertical_button_id = window->AddButton(
                VideoFlipButtonText(false, plane->IsFlipVertical()), x, y, [this, plane]() {
                    plane->SetFlipVertical(!plane->IsFlipVertical());
                    UpdateVideoFlipButtonAppearance();
                });
        horizontal_button_id = window->AddButton(
                VideoFlipButtonText(true, plane->IsFlipHorizontal()),
                x + button_width + 10, y, [this, plane]() {
                    plane->SetFlipHorizontal(!plane->IsFlipHorizontal());
                    UpdateVideoFlipButtonAppearance();
                });
        for (int id : {vertical_button_id, horizontal_button_id}) {
            window->SetComponentSize(id, button_width, 52);
            window->SetComponentTextSize(id, 22);
        }
    }

    bool ShouldShowHand2DStatusWindows() const {
        return hand_video_enabled_ && video_panel_open_ && !UseFullscreenStereoVideo();
    }

    void SetHand2DStatusWindowsVisible(bool visible) {
        if (left_hand_status_window_) {
            left_hand_status_window_->SetRendered(visible);
        }
        if (right_hand_status_window_) {
            right_hand_status_window_->SetRendered(visible);
        }
        if (left_hand_status_plane_) {
            left_hand_status_plane_->SetVisible(visible);
            left_hand_status_plane_->SetSolid(visible);
        }
        if (right_hand_status_plane_) {
            right_hand_status_plane_->SetVisible(visible);
            right_hand_status_plane_->SetSolid(visible);
        }
    }

    void UpdateHandVideoPlanePoses() {
        if (!video_plane_) {
            return;
        }
        const XrPosef main_pose = video_plane_->GetPose();
        const XrVector3f left_offset = RotateVectorByQuaternion(
                main_pose.orientation, {-kHandPanelOffsetX, kHandPanelOffsetY, 0.0f});
        const XrVector3f right_offset = RotateVectorByQuaternion(
                main_pose.orientation, {kHandPanelOffsetX, kHandPanelOffsetY, 0.0f});
        if (left_hand_video_plane_) {
            XrPosef pose = main_pose;
            pose.position.x += left_offset.x;
            pose.position.y += left_offset.y;
            pose.position.z += left_offset.z;
            left_hand_video_plane_->SetPose(pose);
            left_hand_video_plane_->SetScale({kHandVideoPanelWidth, kHandVideoPanelHeight, 1.0f});
        }
        if (right_hand_video_plane_) {
            XrPosef pose = main_pose;
            pose.position.x += right_offset.x;
            pose.position.y += right_offset.y;
            pose.position.z += right_offset.z;
            right_hand_video_plane_->SetPose(pose);
            right_hand_video_plane_->SetScale({kHandVideoPanelWidth, kHandVideoPanelHeight, 1.0f});
        }
        SetHand2DStatusWindowsVisible(ShouldShowHand2DStatusWindows());
    }

    void CloseVideoPanel() {
        SetVideoPanelOpen(false);
        CloseVideoModeWindow();
    }

    void SetFullscreenVideoExitVisible(bool visible) {
        if (fullscreen_video_exit_window_) {
            fullscreen_video_exit_window_->SetRendered(visible);
        }
        if (fullscreen_video_exit_plane_) {
            fullscreen_video_exit_plane_->SetVisible(visible);
            fullscreen_video_exit_plane_->SetSolid(visible);
        }
    }

    void UpdateVideoPanelButtonAppearance() {
        if (!main_window_ || video_panel_button_id_ < 0) {
            return;
        }

        main_window_->UpdateText(video_panel_button_id_, VideoPanelButtonText());
        if (video_panel_open_) {
            main_window_->SetComponentBgColor(video_panel_button_id_, 0.12f, 0.45f, 0.18f, 1.0f);
            main_window_->SetComponentTextColor(video_panel_button_id_, 0.92f, 1.0f, 0.92f, 1.0f);
        } else {
            main_window_->SetComponentBgColor(video_panel_button_id_, 0.12f, 0.22f, 0.46f, 1.0f);
            main_window_->SetComponentTextColor(video_panel_button_id_, 0.88f, 0.94f, 1.0f, 1.0f);
        }
    }

    void PrepareVideoEndpoint() {
        const std::string host = ros_pc_ip_.empty() ? "192.0.2.1" : ros_pc_ip_;
        video_stream_client_.SetEndpoint(host, kVideoStreamPort);
    }

    void RequestVideoClientStart(int width, int height) {
        requested_video_width_ = width;
        requested_video_height_ = height;
        pending_video_client_start_ = true;
        pending_video_client_stop_ = false;
    }

    void RequestVideoClientStop() {
        pending_video_client_stop_ = true;
        pending_video_client_start_ = false;
    }

    void RequestVideoClientRestart(int width, int height) {
        requested_video_width_ = width;
        requested_video_height_ = height;
        pending_video_client_stop_ = true;
        pending_video_client_start_ = true;
    }

    void ProcessPendingVideoClientAction() {
        if (pending_hand_video_stop_) {
            pending_hand_video_stop_ = false;
            StopHandVideoStreams();
        }
        if (pending_hand_video_start_) {
            pending_hand_video_start_ = false;
            if (video_panel_open_ && hand_video_enabled_) {
                StartHandVideoStreams();
            }
        }
        if (pending_video_client_stop_) {
            pending_video_client_stop_ = false;
            if (video_stream_client_started_) {
                stereo_video_manager_.Stop();
                video_stream_client_started_ = false;
                PLOGI("Video streams stopped");
            }
            ReleaseVideoSurfaceBridge();
        }

        if (pending_video_client_start_) {
            pending_video_client_start_ = false;
            PrepareVideoEndpoint();
            if (!EnsureVideoSurfaceBridge(requested_video_width_, requested_video_height_)) {
                PLOGE("BasicDemo: failed to create video surface bridge");
                return;
            }
            EnsureVideoTextureInitialized();
            if (!video_stream_client_started_) {
                if (enable_stereo_) {
                    PLOGI("Starting SIDE-BY-SIDE stereo video mode");
                    stereo_video_manager_.StartSideBySideStereo(
                        ros_pc_ip_,
                        video_side_by_side_port_,
                        video_decoder_window_);
                    enable_stereo_ = true;
                } else {
                    PLOGI("Starting MONO RealSense video mode");
                    stereo_video_manager_.StartMono(
                        ros_pc_ip_, video_mono_port_, video_decoder_window_);
                    enable_stereo_ = false;
                }

                video_stream_client_started_ = true;
            }
        }
    }

    XrVector3f MainVideoPanelScale() const {
        if (video_texture_width_ <= 0 || video_texture_height_ <= 0) {
            return {kMainVideoPanelWidth, kMainVideoPanelHeight, 1.0f};
        }

        const float aspect_ratio = static_cast<float>(video_texture_width_) /
                                   static_cast<float>(video_texture_height_);
        float width = kMainVideoPanelWidth;
        float height = width / aspect_ratio;
        if (height > kMainVideoPanelHeight) {
            height = kMainVideoPanelHeight;
            width = height * aspect_ratio;
        }
        return {width, height, 1.0f};
    }

    void Apply2DVideoPlaneLayout() {
        if (!video_plane_) {
            return;
        }
        video_plane_->SetStereoMode(false);  // 2D panel always receives mono frames
        video_plane_->SetScale(MainVideoPanelScale());
        video_plane_->SetRenderDepthable(false);

        PLOGI("Video plane layout: stereo=%s", enable_stereo_ ? "true" : "false");
    }

    void OnVideoEntryButtonPressed() {
        if (video_panel_open_) {
            SetVideoPanelOpen(false);
            CloseVideoModeWindow();
            return;
        }
        OpenVideoModeWindow();
    }

    void OpenVideoModeWindow() {
        if (!video_mode_window_) {
            return;
        }
        if (video_mode_plane_id_ < 0) {
            Scene &guiScene = scenes_.at(SAMPLE_SCENE_TYPE_GUI);
            XrPosef modePose = {{0.0f, 0.0f, 0.0f, 1.0f}, {0.0f, 0.75f, -2.1f}};
            XrVector3f modeScale = {2.0f, 0.85f, 1.0f};
            auto modePlane = std::make_shared<GuiPlane>(modePose, modeScale, video_mode_window_);
            video_mode_plane_id_ = guiScene.AddObject(modePlane);
        }
        video_mode_window_->SetRendered(true);
    }

    void CloseVideoModeWindow() {
        if (video_mode_window_) {
            video_mode_window_->SetRendered(false);
        }
        if (video_mode_plane_id_ >= 0) {
            Scene &guiScene = scenes_.at(SAMPLE_SCENE_TYPE_GUI);
            guiScene.RemoveObject(video_mode_plane_id_);
            video_mode_plane_id_ = -1;
        }
    }

    void StartVideoWithMode(VideoOpenMode mode) {
        CloseVideoModeWindow();
        if (mode == VideoOpenMode::MODE_3D) {
            enable_stereo_ = true;
            stereo_side_by_side_transport_ = true;
            SetHandVideoDisplayEnabled(false);
            PLOGI("Video open mode selected: 3D side-by-side stereo");
        } else {
            enable_stereo_ = false;
            stereo_side_by_side_transport_ = false;
            PLOGI("Video open mode selected: 2D mono");
        }
        SetVideoPanelOpen(true);
    }

    void UpdateVideoFollowButtonAppearance() {
        if (!video_control_window_ || video_follow_button_id_ < 0) {
            return;
        }

        video_control_window_->UpdateText(video_follow_button_id_, VideoFollowButtonText());
        if (video_follow_head_) {
            video_control_window_->SetComponentBgColor(video_follow_button_id_, 0.12f, 0.52f, 0.22f, 1.0f);
            video_control_window_->SetComponentTextColor(video_follow_button_id_, 0.92f, 1.0f, 0.92f, 1.0f);
        } else {
            video_control_window_->SetComponentBgColor(video_follow_button_id_, 0.18f, 0.22f, 0.28f, 1.0f);
            video_control_window_->SetComponentTextColor(video_follow_button_id_, 0.84f, 0.9f, 1.0f, 1.0f);
        }
    }

    void SetVideoPanelOpen(bool open) {
        video_panel_open_ = open;
        if (open) {
            video_panel_pending_center_snap_ = true;
            Apply2DVideoPlaneLayout();
            RequestVideoClientStart(1280, 720);
            if (hand_video_enabled_) {
                pending_hand_video_start_ = true;
            }
        } else {
            video_follow_head_ = false;
            RequestVideoClientStop();
            pending_hand_video_stop_ = true;
        }

        if (video_plane_) {
            const bool show_plane = open && !UseFullscreenStereoVideo();
            video_plane_->SetVisible(show_plane);
            video_plane_->SetSolid(show_plane);
            video_plane_->SetMovable(show_plane && !video_follow_head_);
        }
        if (video_control_window_) {
            video_control_window_->SetRendered(open && !UseFullscreenStereoVideo());
        }
        SetFullscreenVideoExitVisible(open && UseFullscreenStereoVideo());

        UpdateVideoPanelButtonAppearance();
        UpdateVideoFollowButtonAppearance();
    }

    bool UseFullscreenStereoVideo() const {
        return video_panel_open_ && enable_stereo_ && stereo_side_by_side_transport_;
    }

    void UpdateVideoPanelPoseFromHead() {
        if (!video_plane_ || !video_panel_open_) {
            return;
        }
        if (!video_follow_head_ && !video_panel_pending_center_snap_) {
            return;
        }

        const XrPosef& head_pose = current_frame_in_.head_pose;
        XrPosef video_pose = head_pose;
        const XrVector3f offset = RotateVectorByQuaternion(
                head_pose.orientation, {0.0f, kHeadPanelOffsetY, -kVideoPanelDistance});
        video_pose.position.x += offset.x;
        video_pose.position.y += offset.y;
        video_pose.position.z += offset.z;
        video_plane_->SetPose(video_pose);
        video_panel_pending_center_snap_ = false;
    }

    void UpdateFullscreenVideoExitButtonPoseFromHead() {
        if (!fullscreen_video_exit_plane_ || !UseFullscreenStereoVideo()) {
            return;
        }

        const XrPosef& head_pose = current_frame_in_.head_pose;
        XrPosef exit_pose = head_pose;
        const XrVector3f forward = RotateVectorByQuaternion(head_pose.orientation, {0.0f, 0.0f, -1.35f});
        const XrVector3f right = RotateVectorByQuaternion(head_pose.orientation, {0.0f, 0.0f, 0.0f});
        const XrVector3f up = RotateVectorByQuaternion(head_pose.orientation, {0.0f, 0.62f, 0.0f});
        exit_pose.position.x += forward.x + right.x + up.x;
        exit_pose.position.y += forward.y + right.y + up.y;
        exit_pose.position.z += forward.z + right.z + up.z;
        fullscreen_video_exit_plane_->SetPose(exit_pose);
    }

    VideoStreamClient::Stats CurrentVideoStats() const {
        if (enable_stereo_ && !stereo_side_by_side_transport_) {
            return stereo_video_manager_.GetLeftStats();
        }
        return stereo_video_manager_.GetMonoStats();
    }

    void UpdateVideoStatusText(const VideoStreamClient::Stats& stats) {
        if (!video_control_window_ || video_status_text_id_ < 0) {
            return;
        }

        std::ostringstream oss;
        if (stats.connected && stats.frames_decoded > 0) {
            oss << (use_chinese_ ? "视频：" : "Video: ");
            if (enable_stereo_) {
                oss << "[立体] ";  // 显示立体模式标识
            }
            oss << stats.width << "x" << stats.height;
            if (!stats.codec.empty()) {
                oss << " " << stats.codec;
            }
            oss << (use_chinese_ ? " 帧=" : " frames=") << stats.frames_decoded;
            if (!stats.endpoint.empty()) {
                oss << " @ " << stats.endpoint;
            }
            video_control_window_->SetComponentTextColor(video_status_text_id_, 0.1f, 1.0f, 0.4f, 1.0f);
        } else if (stats.connected) {
            oss << (use_chinese_ ? "视频：已连接，等待首帧" : "Video: connected, waiting for first frame");
            if (enable_stereo_) {
                oss << " [STEREO]";
            }
            if (!stats.endpoint.empty()) {
                oss << " @ " << stats.endpoint;
            }
            video_control_window_->SetComponentTextColor(video_status_text_id_, 0.2f, 0.9f, 1.0f, 1.0f);
        } else {
            oss << (use_chinese_ ? "视频：等待发送端" : "Video: waiting for sender");
            if (enable_stereo_) {
                oss << " [STEREO]";
            }
            if (!stats.endpoint.empty()) {
                oss << " @ " << stats.endpoint;
            }
            if (!stats.last_error.empty()) {
                oss << " (" << stats.last_error << ")";
            }
            video_control_window_->SetComponentTextColor(video_status_text_id_, 1.0f, 0.7f, 0.2f, 1.0f);
        }

        video_control_window_->UpdateText(video_status_text_id_, oss.str().c_str());
    }

    void UpdateVideoStreaming() {
        ProcessPendingVideoClientAction();

        if (video_panel_open_) {
            EnsureVideoTextureInitialized();
            if (video_plane_) {
                Apply2DVideoPlaneLayout();
                const bool show_plane = !UseFullscreenStereoVideo();
                video_plane_->SetVisible(show_plane);
                video_plane_->SetSolid(show_plane);
                video_plane_->SetMovable(show_plane && !video_follow_head_);
            }
            const bool fullscreen_video = UseFullscreenStereoVideo();
            if (left_hand_video_plane_) {
                left_hand_video_plane_->SetVisible(!fullscreen_video && left_hand_video_enabled_);
                left_hand_video_plane_->SetSolid(!fullscreen_video && left_hand_video_enabled_);
            }
            if (right_hand_video_plane_) {
                right_hand_video_plane_->SetVisible(!fullscreen_video && right_hand_video_enabled_);
                right_hand_video_plane_->SetSolid(!fullscreen_video && right_hand_video_enabled_);
            }
            if (video_control_window_) {
                video_control_window_->SetRendered(!fullscreen_video);
            }
            SetFullscreenVideoExitVisible(fullscreen_video);
            UpdateVideoPanelPoseFromHead();
            UpdateHandVideoPlanePoses();
            UpdateFullscreenVideoExitButtonPoseFromHead();
        } else {
            if (video_plane_) {
                video_plane_->SetVisible(false);
                video_plane_->SetSolid(false);
                video_plane_->SetMovable(false);
            }
            if (video_control_window_) {
                video_control_window_->SetRendered(false);
            }
            SetFullscreenVideoExitVisible(false);
        }

        UpdateVideoExternalTexture();
        if (left_hand_video_renderer_ && left_hand_video_renderer_->IsRunning()) {
            left_hand_video_renderer_->Update();
            if (left_hand_video_plane_) {
                left_hand_video_plane_->SetTextureId(left_hand_video_renderer_->GetTextureId());
                left_hand_video_plane_->SetVisible(left_hand_video_enabled_);
                left_hand_video_plane_->SetSolid(left_hand_video_enabled_);
            }
        }
        if (right_hand_video_renderer_ && right_hand_video_renderer_->IsRunning()) {
            right_hand_video_renderer_->Update();
            if (right_hand_video_plane_) {
                right_hand_video_plane_->SetTextureId(right_hand_video_renderer_->GetTextureId());
                right_hand_video_plane_->SetVisible(right_hand_video_enabled_);
                right_hand_video_plane_->SetSolid(right_hand_video_enabled_);
            }
        }
        if (graphics_plugin_) {
            graphics_plugin_->SetStereoFullscreenVideoLayout(stereo_fullscreen_scale_x_,
                                                             stereo_fullscreen_scale_y_,
                                                             stereo_fullscreen_offset_x_,
                                                             stereo_fullscreen_offset_y_,
                                                             stereo_fullscreen_preserve_aspect_,
                                                             stereo_fullscreen_debug_border_);
            graphics_plugin_->SetStereoFullscreenVideo(video_texture_id_, UseFullscreenStereoVideo());
        }

        static int video_ui_frame_count = 0;
        video_ui_frame_count++;
        if (video_panel_open_ && video_ui_frame_count % 10 == 0) {
            UpdateVideoStatusText(CurrentVideoStats());
        }
    }

    std::shared_ptr<GuiWindow> CreateHandVideoStatusWindow(
            VideoPlane* plane, int& vertical_button_id, int& horizontal_button_id) {
        GuiWindow::Builder builder;
        auto window = builder.SetSize(520, 78)
                .SetBgColor(0.05f, 0.07f, 0.09f, 0.94f)
                .SetText("")
                .SetFontSize(18)
                .SetTextColor(0.86f, 0.92f, 1.0f, 1.0f)
                .NoScrollbar()
                .Build();
        AddVideoFlipButtons(window, plane, vertical_button_id, horizontal_button_id,
                            10, 10, 245);
        window->SetRendered(false);
        return window;
    }

    std::shared_ptr<GuiPlane> AttachHandVideoStatusWindow(
            const std::shared_ptr<PVRSampleFW::VideoPlane>& video_plane,
            const std::shared_ptr<GuiWindow>& status_window) {
        if (!video_plane || !status_window) {
            return nullptr;
        }
        XrPosef status_pose = {
                {0.0f, 0.0f, 0.0f, 1.0f},
                {0.0f, kHandVideoPanelHeight * 0.5f + 0.07f, 0.02f}};
        XrVector3f status_scale = {kHandVideoPanelWidth, 0.15f, 1.0f};
        auto status_plane = std::make_shared<GuiPlane>(
                status_pose, status_scale, status_window);
        status_plane->SetRenderDepthable(false);
        status_plane->SetVisible(false);
        status_plane->SetSolid(false);
        video_plane->AddChild(status_plane);
        return status_plane;
    }

    void AddVideoPlane() {
        Scene &custom_scene = scenes_.at(SAMPLE_SCENE_TYPE_CUSTOM);
        Scene &gui_scene = scenes_.at(SAMPLE_SCENE_TYPE_GUI);
        XrPosef video_pose = {
                {0.0f, 0.0f, 0.0f, 1.0f},
                {0.0f, kHeadPanelOffsetY, -kVideoPanelDistance}};
        XrVector3f video_scale = {kMainVideoPanelWidth, kMainVideoPanelHeight, 1.0f};
        video_plane_ = std::make_shared<PVRSampleFW::VideoPlane>(video_pose, video_scale);
        video_plane_->SetStereoMode(false);  // 2D plane is mono; 3D uses the fullscreen path
        video_plane_->SetVisible(false);
        video_plane_->SetSolid(false);
        video_plane_->SetMovable(false);
        video_plane_->SetRenderDepthable(false);
        custom_scene.AddObject(video_plane_);

        XrPosef left_hand_pose = video_pose;
        left_hand_pose.position.x -= kHandPanelOffsetX;
        left_hand_pose.position.y += kHandPanelOffsetY;
        left_hand_video_plane_ = std::make_shared<PVRSampleFW::VideoPlane>(
                left_hand_pose,
                XrVector3f{kHandVideoPanelWidth, kHandVideoPanelHeight, 1.0f});
        left_hand_video_plane_->SetVisible(false);
        left_hand_video_plane_->SetSolid(false);
        left_hand_video_plane_->SetMovable(false);
        left_hand_video_plane_->SetRenderDepthable(false);
        gui_scene.AddObject(left_hand_video_plane_);

        XrPosef right_hand_pose = video_pose;
        right_hand_pose.position.x += kHandPanelOffsetX;
        right_hand_pose.position.y += kHandPanelOffsetY;
        right_hand_video_plane_ = std::make_shared<PVRSampleFW::VideoPlane>(
                right_hand_pose,
                XrVector3f{kHandVideoPanelWidth, kHandVideoPanelHeight, 1.0f});
        right_hand_video_plane_->SetVisible(false);
        right_hand_video_plane_->SetSolid(false);
        right_hand_video_plane_->SetMovable(false);
        right_hand_video_plane_->SetRenderDepthable(false);
        gui_scene.AddObject(right_hand_video_plane_);

        left_hand_status_window_ = CreateHandVideoStatusWindow(
                left_hand_video_plane_.get(),
                left_hand_flip_vertical_button_id_, left_hand_flip_horizontal_button_id_);
        right_hand_status_window_ = CreateHandVideoStatusWindow(
                right_hand_video_plane_.get(),
                right_hand_flip_vertical_button_id_, right_hand_flip_horizontal_button_id_);
        left_hand_status_plane_ = AttachHandVideoStatusWindow(
                left_hand_video_plane_, left_hand_status_window_);
        right_hand_status_plane_ = AttachHandVideoStatusWindow(
                right_hand_video_plane_, right_hand_status_window_);

        PLOGI("Video plane created with stereo mode: %s", enable_stereo_ ? "enabled" : "disabled");

        GuiWindow::Builder builder;
        video_control_window_ = builder.SetSize(960, 200)
                .SetBgColor(0.06f, 0.08f, 0.11f, 0.94f)
                .SetText("")
                .SetFontSize(18)
                .SetTextColor(0.86f, 0.92f, 1.0f, 1.0f)
                .NoScrollbar()
                .Build();

        video_title_text_id_ = video_control_window_->AddText(use_chinese_ ? "主机相机" : "Host Camera", 24, 18);
        video_control_window_->SetComponentTextSize(video_title_text_id_, 24);
        video_control_window_->SetComponentTextColor(video_title_text_id_, 0.95f, 0.98f, 1.0f, 1.0f);

        video_status_text_id_ = video_control_window_->AddText(
                use_chinese_ ? "视频：等待发送端" : "Video: waiting for sender", 24, 150);
        video_control_window_->SetComponentTextSize(video_status_text_id_, 20);
        video_control_window_->SetComponentTextColor(video_status_text_id_, 1.0f, 0.7f, 0.2f, 1.0f);

        left_hand_video_button_id_ = video_control_window_->AddButton(
                LeftHandVideoButtonText(), 285, 30, [this]() { ToggleLeftHandVideo(); });
        video_control_window_->SetComponentSize(left_hand_video_button_id_, 110, 52);
        video_control_window_->SetComponentTextSize(left_hand_video_button_id_, 18);

        right_hand_video_button_id_ = video_control_window_->AddButton(
                RightHandVideoButtonText(), 405, 30, [this]() { ToggleRightHandVideo(); });
        video_control_window_->SetComponentSize(right_hand_video_button_id_, 110, 52);
        video_control_window_->SetComponentTextSize(right_hand_video_button_id_, 18);

        video_follow_button_id_ = video_control_window_->AddButton(VideoFollowButtonText(), 540, 30, [this]() {
            video_follow_head_ = !video_follow_head_;
            if (video_follow_head_) {
                video_panel_pending_center_snap_ = true;
            }
            if (video_plane_) {
                video_plane_->SetMovable(video_panel_open_ && !video_follow_head_);
            }
            UpdateVideoFollowButtonAppearance();
        });
        video_control_window_->SetComponentSize(video_follow_button_id_, 260, 52);
        video_control_window_->SetComponentTextSize(video_follow_button_id_, 22);

        const int close_button_id = video_control_window_->AddButton("X", 828, 30, [this]() {
            CloseVideoPanel();
        });
        video_control_window_->SetComponentSize(close_button_id, 90, 52);
        video_control_window_->SetComponentTextSize(close_button_id, 28);
        video_control_window_->SetComponentBgColor(close_button_id, 0.55f, 0.14f, 0.14f, 1.0f);
        video_control_window_->SetComponentTextColor(close_button_id, 1.0f, 0.94f, 0.94f, 1.0f);

        AddVideoFlipButtons(video_control_window_, video_plane_.get(),
                            head_video_flip_vertical_button_id_, head_video_flip_horizontal_button_id_,
                            24, 88, 220);

        XrPosef header_pose = {{0.0f, 0.0f, 0.0f, 1.0f},
                               {0.0f, kMainVideoPanelHeight * 0.5f + 0.16f, 0.02f}};
        XrVector3f header_scale = {kMainVideoPanelWidth, 0.28f, 1.0f};
        auto video_header_plane = std::make_shared<GuiPlane>(header_pose, header_scale, video_control_window_);
        video_header_plane->SetRenderDepthable(false);
        video_plane_->AddChild(video_header_plane);
        video_control_window_->SetRendered(false);
        AddFullscreenVideoExitButton();
        UpdateVideoFollowButtonAppearance();
        UpdateHandVideoButtonAppearance();
        UpdateVideoFlipButtonAppearance();
    }

    void AddFullscreenVideoExitButton() {
        GuiWindow::Builder builder;
        fullscreen_video_exit_window_ = builder.SetSize(180, 78)
                .SetBgColor(0.08f, 0.08f, 0.09f, 0.72f)
                .SetText("")
                .SetFontSize(18)
                .SetTextColor(1.0f, 0.92f, 0.90f, 1.0f)
                .NoScrollbar()
                .Build();

        fullscreen_video_exit_button_id_ = fullscreen_video_exit_window_->AddButton(
                FullscreenVideoExitButtonText(), 12, 12, [this]() {
                    CloseVideoPanel();
                });
        fullscreen_video_exit_window_->SetComponentSize(fullscreen_video_exit_button_id_, 156, 54);
        fullscreen_video_exit_window_->SetComponentTextSize(fullscreen_video_exit_button_id_, 22);
        fullscreen_video_exit_window_->SetComponentBgColor(fullscreen_video_exit_button_id_, 0.50f, 0.08f, 0.08f, 0.95f);
        fullscreen_video_exit_window_->SetComponentTextColor(fullscreen_video_exit_button_id_, 1.0f, 0.94f, 0.94f, 1.0f);

        Scene &guiScene = scenes_.at(SAMPLE_SCENE_TYPE_GUI);
        XrPosef exitPose = {{0.0f, 0.0f, 0.0f, 1.0f}, {0.0f, 0.62f, -1.35f}};
        XrVector3f exitScale = {0.36f, 0.16f, 1.0f};
        fullscreen_video_exit_plane_ = std::make_shared<GuiPlane>(exitPose, exitScale, fullscreen_video_exit_window_);
        fullscreen_video_exit_plane_->SetRenderDepthable(false);
        guiScene.AddObject(fullscreen_video_exit_plane_);
        SetFullscreenVideoExitVisible(false);
    }

    void TriggerHapticPulse(int hand, float amplitude) {
        if (hand < 0 || hand >= Side::COUNT) {
            return;
        }

        XrHapticVibration vibration{XR_TYPE_HAPTIC_VIBRATION};
        vibration.amplitude = amplitude;
        vibration.duration = XR_MIN_HAPTIC_DURATION;
        vibration.frequency = XR_FREQUENCY_UNSPECIFIED;

        XrHapticActionInfo hapticActionInfo{XR_TYPE_HAPTIC_ACTION_INFO};
        hapticActionInfo.action = input_.vibrate_action;
        hapticActionInfo.subactionPath = input_.controller_subaction_paths[hand];

        xrApplyHapticFeedback(
                GetXrSession(),
                &hapticActionInfo,
                reinterpret_cast<XrHapticBaseHeader *>(&vibration));
    }

    void ScheduleHapticPulseSequence(int hand, int pulse_count, float amplitude, int interval_ms) {
        if (hand < 0 || hand >= Side::COUNT || pulse_count <= 0) {
            return;
        }

        pending_haptic_pulses_[hand] = pulse_count;
        pending_haptic_amplitudes_[hand] = amplitude;
        pending_haptic_interval_ms_[hand] = interval_ms;
        next_haptic_pulse_time_[hand] = std::chrono::steady_clock::now();
    }

    void UpdateScheduledHaptics() {
        const auto now = std::chrono::steady_clock::now();
        for (int hand = 0; hand < Side::COUNT; ++hand) {
            if (pending_haptic_pulses_[hand] <= 0 || now < next_haptic_pulse_time_[hand]) {
                continue;
            }

            TriggerHapticPulse(hand, pending_haptic_amplitudes_[hand]);
            pending_haptic_pulses_[hand]--;
            if (pending_haptic_pulses_[hand] > 0) {
                next_haptic_pulse_time_[hand] =
                        now + std::chrono::milliseconds(pending_haptic_interval_ms_[hand]);
            }
        }
    }

    // ========================================
    // IP 配置相关工具函数 (IP Configuration Utilities)
    // ========================================

    /**
     * @brief 从存储文件加载上次保存的 IP 地址
     *
     * @return std::string 保存的 IP 地址，如果文件不存在则返回空字符串
     */
    std::string LoadIpFromStorage() {
        if (ip_storage_path_.empty()) {
            return {};
        }
        std::ifstream fin(ip_storage_path_);
        if (!fin.is_open()) {
            return {};
        }
        std::string line;
        std::getline(fin, line);
        return line;
    }

    /**
     * @brief 将 IP 地址保存到存储文件
     *
     * @param ip 要保存的 IP 地址
     */
    void SaveIpToStorage(const std::string &ip) {
        if (ip_storage_path_.empty()) {
            return;
        }
        // 确保目录存在
        auto pos = ip_storage_path_.find_last_of('/');
        if (pos != std::string::npos) {
            std::string dir = ip_storage_path_.substr(0, pos);
            ::mkdir(dir.c_str(), 0755);
        }
        // 写入文件
        std::ofstream fout(ip_storage_path_, std::ios::trunc);
        if (!fout.is_open()) {
            PLOGE("SaveIpToStorage: failed to open %s", ip_storage_path_.c_str());
            return;
        }
        fout << ip;
        fout.close();
    }

    /**
     * @brief 去除字符串首尾空白字符
     *
     * @param s 输入字符串
     * @return std::string 去除空白后的字符串
     */
    static std::string Trim(const std::string &s) {
        size_t start = s.find_first_not_of(" \t\r\n");
        size_t end = s.find_last_not_of(" \t\r\n");
        if (start == std::string::npos || end == std::string::npos) {
            return "";
        }
        return s.substr(start, end - start + 1);
    }

    void UpdateCurrentIpDisplay() {
        if (!main_window_ || current_ip_text_id_ < 0) {
            return;
        }
        std::string ip_display = "ROS PC IP: " + (ros_pc_ip_.empty() ? (use_chinese_ ? std::string("未设置") : std::string("Not Set")) : ros_pc_ip_);
        main_window_->UpdateText(current_ip_text_id_, ip_display.c_str());
    }

    std::string FormatChassisSpeedValue(float value) const {
        std::ostringstream oss;
        oss << std::fixed << std::setprecision(2) << value;
        return oss.str();
    }

    float ClampChassisSpeedValue(float value) const {
        if (value < 0.0f) {
            return 0.0f;
        }
        if (value > 2.0f) {
            return 2.0f;
        }
        return value;
    }

    bool TryParseChassisSpeedValue(const std::string &text, float &value) const {
        std::string trimmed = Trim(text);
        if (trimmed.empty()) {
            return false;
        }

        std::istringstream iss(trimmed);
        float parsed = 0.0f;
        char extra = '\0';
        if (!(iss >> parsed)) {
            return false;
        }
        if (iss >> extra) {
            return false;
        }
        if (!std::isfinite(parsed)) {
            return false;
        }

        value = ClampChassisSpeedValue(parsed);
        return true;
    }

    std::string GetChassisSpeedLabel(ChassisSpeedInputTarget target) const {
        if (target == ChassisSpeedInputTarget::LINEAR) {
            return use_chinese_ ? "底盘平移速度" : "Chassis Linear Speed";
        }
        return use_chinese_ ? "底盘旋转速度" : "Chassis Angular Speed";
    }

    void UpdateChassisSpeedInputWindowLabels() {
        if (!speed_input_window_) {
            return;
        }

        speed_input_window_->UpdateTitle(use_chinese_ ? "[ 手动输入 ]" : "[ Manual Input ]");
        speed_input_window_->UpdatePrimaryText(GetChassisSpeedLabel(speed_input_target_).c_str());

        if (speed_input_subtitle_id_ >= 0) {
            speed_input_window_->UpdateText(
                    speed_input_subtitle_id_,
                    use_chinese_ ? "[ 输入数值并确认 ]" : "[ Enter value and confirm ]");
        }
        if (speed_input_value_id_ >= 0) {
            speed_input_window_->UpdateText(speed_input_value_id_, speed_input_buffer_.c_str());
        }
        if (speed_input_confirm_button_id_ >= 0) {
            speed_input_window_->UpdateText(
                    speed_input_confirm_button_id_,
                    use_chinese_ ? "[ 确认 ]" : "[ Confirm ]");
        }
        if (speed_input_clear_button_id_ >= 0) {
            speed_input_window_->UpdateText(
                    speed_input_clear_button_id_,
                    use_chinese_ ? "[ 清空 ]" : "[ Clear ]");
        }
        if (speed_input_cancel_button_id_ >= 0) {
            speed_input_window_->UpdateText(
                    speed_input_cancel_button_id_,
                    use_chinese_ ? "[ 取消 ]" : "[ Cancel ]");
        }
        if (speed_input_status_text_id_ >= 0) {
            if (speed_input_status_ == ChassisSpeedInputStatus::INVALID_VALUE) {
                speed_input_window_->UpdateText(
                        speed_input_status_text_id_,
                        use_chinese_ ? "[错误] 数值无效 - 请输入 0.00~2.00"
                                     : "[ERROR] Invalid value - enter 0.00~2.00");
                speed_input_window_->SetComponentTextColor(speed_input_status_text_id_, 1.0f, 0.2f, 0.3f, 1.0f);
            } else {
                speed_input_window_->UpdateText(speed_input_status_text_id_, "");
                speed_input_window_->SetComponentTextColor(speed_input_status_text_id_, 0.5f, 0.7f, 0.8f, 1.0f);
            }
        }
    }

    void UpdateChassisSpeedControlLabels() {
        if (!main_window_) {
            return;
        }
        if (linear_speed_slider_id_ >= 0) {
            main_window_->UpdateText(linear_speed_slider_id_,
                                     use_chinese_ ? "底盘平移速度##linear_slider" : "##linear_slider");
        }
        if (angular_speed_slider_id_ >= 0) {
            main_window_->UpdateText(angular_speed_slider_id_,
                                     use_chinese_ ? "底盘旋转速度##angular_slider" : "##angular_slider");
        }
        if (linear_speed_manual_button_id_ >= 0) {
            main_window_->UpdateText(linear_speed_manual_button_id_,
                                     use_chinese_ ? "手动输入##linear" : "Manual##linear");
        }
        if (angular_speed_manual_button_id_ >= 0) {
            main_window_->UpdateText(angular_speed_manual_button_id_,
                                     use_chinese_ ? "手动输入##angular" : "Manual##angular");
        }
        if (linear_speed_manual_hint_text_id_ >= 0) {
            main_window_->UpdateText(
                    linear_speed_manual_hint_text_id_,
                    use_chinese_ ? "底盘平移速度" : "Linear Speed");
        }
        if (angular_speed_manual_hint_text_id_ >= 0) {
            main_window_->UpdateText(
                    angular_speed_manual_hint_text_id_,
                    use_chinese_ ? "底盘旋转速度" : "Angular Speed");
        }
        UpdateChassisSpeedInputWindowLabels();
    }

    void SendChassisSpeedConfig() {
        SendChassisLinearSpeedConfig(chassis_linear_speed_setting_);
        SendChassisAngularSpeedConfig(chassis_angular_speed_setting_);
    }

    void SetChassisSpeedSetting(ChassisSpeedInputTarget target, float value) {
        value = ClampChassisSpeedValue(value);
        if (target == ChassisSpeedInputTarget::LINEAR) {
            chassis_linear_speed_setting_ = value;
            SendChassisLinearSpeedConfig(value);
            if (main_window_ && linear_speed_slider_id_ >= 0) {
                main_window_->SetRendered(true);
            }
        } else {
            chassis_angular_speed_setting_ = value;
            SendChassisAngularSpeedConfig(value);
            if (main_window_ && angular_speed_slider_id_ >= 0) {
                main_window_->SetRendered(true);
            }
        }
    }

    void OpenChassisSpeedInputWindow(ChassisSpeedInputTarget target) {
        speed_input_target_ = target;
        speed_input_status_ = ChassisSpeedInputStatus::NONE;
        speed_input_buffer_ = FormatChassisSpeedValue(
                target == ChassisSpeedInputTarget::LINEAR
                        ? chassis_linear_speed_setting_
                        : chassis_angular_speed_setting_);

        if (speed_input_window_ && speed_input_plane_id_ < 0) {
            Scene &guiScene = scenes_.at(SAMPLE_SCENE_TYPE_GUI);
            XrPosef speedPose = {{0.0f, 0.0f, 0.0f, 1.0f}, {0.0f, 0.95f, -2.2f}};
            XrVector3f speedScale = {2.4f, 1.35f, 1.0f};
            auto speedPlane = std::make_shared<GuiPlane>(speedPose, speedScale, speed_input_window_);
            speed_input_plane_id_ = guiScene.AddObject(speedPlane);
        }

        UpdateChassisSpeedInputWindowLabels();
        if (speed_input_window_) {
            speed_input_window_->SetRendered(true);
        }
    }

    void CloseChassisSpeedInputWindow() {
        if (speed_input_window_) {
            speed_input_window_->SetRendered(false);
        }
        if (speed_input_plane_id_ >= 0) {
            Scene &guiScene = scenes_.at(SAMPLE_SCENE_TYPE_GUI);
            guiScene.RemoveObject(speed_input_plane_id_);
            speed_input_plane_id_ = -1;
        }
    }

    const char* CurrentPoseModeText() const {
        if (pose_source_mode_ == PoseSourceMode::GRIPPER) {
            return use_chinese_ ? "当前末端：普通夹爪" : "End Effector: Gripper";
        }
        return use_chinese_ ? "当前末端：灵巧手" : "End Effector: Dexterous Hand";
    }

    void UpdatePoseModeControls() {
        if (!main_window_) {
            return;
        }
        if (pose_mode_status_text_id_ >= 0) {
            main_window_->UpdateText(pose_mode_status_text_id_, CurrentPoseModeText());
            main_window_->SetComponentTextColor(
                    pose_mode_status_text_id_, 0.85f, 0.95f, 1.0f, 1.0f);
        }
        if (gripper_mode_button_id_ >= 0) {
            main_window_->UpdateText(
                    gripper_mode_button_id_, use_chinese_ ? "普通夹爪" : "Gripper");
            const bool active = pose_source_mode_ == PoseSourceMode::GRIPPER;
            main_window_->SetComponentBgColor(
                    gripper_mode_button_id_, active ? 0.0f : 0.12f,
                    active ? 0.48f : 0.18f, active ? 0.24f : 0.24f, 1.0f);
        }
        if (hand_mode_button_id_ >= 0) {
            main_window_->UpdateText(
                    hand_mode_button_id_, use_chinese_ ? "灵巧手" : "Hand");
            const bool active = pose_source_mode_ == PoseSourceMode::HAND;
            main_window_->SetComponentBgColor(
                    hand_mode_button_id_, active ? 0.0f : 0.12f,
                    active ? 0.42f : 0.18f, active ? 0.55f : 0.24f, 1.0f);
        }
    }

    bool AnyGripPressed() const {
        for (int hand = 0; hand < Side::COUNT; ++hand) {
            if (is_tracking_[hand] || last_grip_value_[hand] > 0.5f) {
                return true;
            }
        }
        return false;
    }

    void ResetControllerTracking() {
        for (int hand = 0; hand < Side::COUNT; ++hand) {
            is_tracking_[hand] = false;
            last_delta_position_[hand] = {0.0f, 0.0f, 0.0f};
            last_delta_rotation_[hand] = {0.0f, 0.0f, 0.0f, 1.0f};
            reference_pose_[hand] = {{0.0f, 0.0f, 0.0f, 1.0f},
                                     {0.0f, 0.0f, 0.0f}};
        }
    }

    void SetPoseSourceMode(PoseSourceMode mode) {
        if (pose_source_mode_ == mode) {
            SendPoseSourceModeConfig(mode);
            UpdatePoseModeControls();
            return;
        }
        if (AnyGripPressed()) {
            if (main_window_ && pose_mode_status_text_id_ >= 0) {
                main_window_->UpdateText(
                        pose_mode_status_text_id_,
                        use_chinese_ ? "请先松开左右握把" : "Release both grips first");
                main_window_->SetComponentTextColor(
                        pose_mode_status_text_id_, 1.0f, 0.55f, 0.15f, 1.0f);
            }
            return;
        }

        pose_source_mode_ = mode;
        ResetControllerTracking();
        SendReleaseSample('L', 0.0f, 0.0f, 1.0f);
        SendReleaseSample('R', 0.0f, 0.0f, 1.0f);
        SendPoseSourceModeConfig(mode);
        TriggerHapticPulse(Side::LEFT, 0.5f);
        TriggerHapticPulse(Side::RIGHT, 0.5f);
        UpdatePoseModeControls();
        PLOGI("Pose source mode switched to %s",
              pose_source_mode_ == PoseSourceMode::GRIPPER ? "gripper/AIM" : "hand/GRIP");
    }

    void UpdateAllUILanguage() {
        if (main_window_) {
            main_window_->UpdateTitle(use_chinese_ ? "OpenFlex-VR 控制面板" : "OpenFlex-VR Control Panel");
            main_window_->UpdatePrimaryText(use_chinese_ ? "你好，OpenFlex-VR 已就绪！" : "Hello, OpenFlex-VR is ready for you!");

            if (language_toggle_button_id_ >= 0) {
                main_window_->UpdateText(language_toggle_button_id_, "CN|EN");
                if (use_chinese_) {
                    main_window_->SetComponentBgColor(language_toggle_button_id_, 0.0f, 0.6f, 0.3f, 1.0f);
                } else {
                    main_window_->SetComponentBgColor(language_toggle_button_id_, 0.2f, 0.4f, 0.8f, 1.0f);
                }
            }

            if (ip_button_id_ >= 0) {
                main_window_->UpdateText(ip_button_id_, use_chinese_ ? "重新配置 ROS IP" : "Reconfigure ROS IP");
            }
            UpdatePoseModeControls();
            UpdateVideoPanelButtonAppearance();

            UpdateChassisSpeedControlLabels();
            UpdateCurrentIpDisplay();

            if (udp_stats_text_id_ >= 0) {
                std::ostringstream stats_oss;
                if (use_chinese_) {
                    stats_oss << "UDP：已发送=" << g_udp_sent_count << " 失败=" << g_udp_failed_count;
                } else {
                    stats_oss << "UDP: Sent=" << g_udp_sent_count << " Failed=" << g_udp_failed_count;
                }
                main_window_->UpdateText(udp_stats_text_id_, stats_oss.str().c_str());
            }
        }

        if (video_control_window_) {
            if (video_title_text_id_ >= 0) {
                video_control_window_->UpdateText(video_title_text_id_, use_chinese_ ? "主机相机" : "Host Camera");
            }
            UpdateVideoFollowButtonAppearance();
            UpdateVideoStatusText(CurrentVideoStats());
        }
        UpdateVideoFlipButtonAppearance();
        if (fullscreen_video_exit_window_ && fullscreen_video_exit_button_id_ >= 0) {
            fullscreen_video_exit_window_->UpdateText(fullscreen_video_exit_button_id_, FullscreenVideoExitButtonText());
        }

        if (video_mode_window_) {
            video_mode_window_->UpdateTitle(use_chinese_ ? "[ 视频模式 ]" : "[ Video Mode ]");
            video_mode_window_->UpdatePrimaryText(use_chinese_ ? "选择视频显示模式" : "Select video display mode");
            if (video_mode_hint_text_id_ >= 0) {
                video_mode_window_->UpdateText(
                        video_mode_hint_text_id_,
                        use_chinese_ ? "2D 使用 RealSense 单目；3D 使用 USB 双目" :
                                       "2D uses RealSense mono; 3D uses USB stereo");
            }
            if (video_mode_2d_button_id_ >= 0) {
                video_mode_window_->UpdateText(video_mode_2d_button_id_, use_chinese_ ? "2D 单目" : "2D Mono");
            }
            if (video_mode_3d_button_id_ >= 0) {
                video_mode_window_->UpdateText(video_mode_3d_button_id_, use_chinese_ ? "3D 双目" : "3D Stereo");
            }
            if (video_mode_cancel_button_id_ >= 0) {
                video_mode_window_->UpdateText(video_mode_cancel_button_id_, use_chinese_ ? "取消" : "Cancel");
            }
        }

        if (ip_window_) {
            ip_window_->UpdateTitle(use_chinese_ ? "[ 网络配置 ]" : "[ Network Config ]");
            ip_window_->UpdatePrimaryText(use_chinese_ ? ">> ROS PC IP 地址 <<" : ">> ROS PC IP Address <<");

            if (ip_subtitle_id_ >= 0) {
                ip_window_->UpdateText(ip_subtitle_id_, use_chinese_ ? "[ 输入目标IP并确认连接 ]" : "[ Enter target IP and confirm ]");
            }
            if (ip_confirm_button_id_ >= 0) {
                ip_window_->UpdateText(ip_confirm_button_id_, use_chinese_ ? "[ 确认 ]" : "[ Confirm ]");
            }
            if (ip_clear_button_id_ >= 0) {
                ip_window_->UpdateText(ip_clear_button_id_, use_chinese_ ? "[ 清除 ]" : "[ Clear ]");
            }
            if (ip_cancel_button_id_ >= 0) {
                ip_window_->UpdateText(ip_cancel_button_id_, use_chinese_ ? "[ 取消 ]" : "[ Cancel ]");
            }
        }
    }

    bool ApplyRosPcIpConfiguration(const std::string &ip,
                                   bool save_to_storage,
                                   bool update_ip_window_status) {
        const std::string trimmed_ip = Trim(ip);
        if (!IsValidRosPcIPv4(trimmed_ip)) {
            ip_confirmed_ = false;
            if (update_ip_window_status && ip_window_ && ip_status_text_id_ >= 0) {
                ip_window_->UpdateText(ip_status_text_id_, use_chinese_ ? "[错误] IP格式无效 - 请重试" : "[ERROR] Invalid IP Format - Retry");
                ip_window_->SetComponentTextColor(ip_status_text_id_, 1.0f, 0.2f, 0.3f, 1.0f);
            }
            return false;
        }

        if (!InitUdpSender(trimmed_ip, kRosPcPort)) {
            ip_confirmed_ = false;
            if (update_ip_window_status && ip_window_ && ip_status_text_id_ >= 0) {
                ip_window_->UpdateText(ip_status_text_id_, use_chinese_ ? "[失败] UDP初始化错误 - 请检查IP" : "[FAILED] UDP Init Error - Check IP");
                ip_window_->SetComponentTextColor(ip_status_text_id_, 1.0f, 0.3f, 0.2f, 1.0f);
            }
            return false;
        }

        const VideoReconnectPlan reconnect_plan = PlanVideoReconnect(
                ros_pc_ip_, trimmed_ip, video_panel_open_,
                left_hand_video_enabled_, right_hand_video_enabled_);
        ros_pc_ip_ = trimmed_ip;
        if (save_to_storage) {
            SaveIpToStorage(ros_pc_ip_);
        }

        if (reconnect_plan.restart_main) {
            RequestVideoClientRestart(requested_video_width_, requested_video_height_);
        }
        if (reconnect_plan.restart_left_hand || reconnect_plan.restart_right_hand) {
            pending_hand_video_stop_ = true;
            pending_hand_video_start_ = true;
        }
        if (reconnect_plan.restart_main || reconnect_plan.restart_left_hand ||
            reconnect_plan.restart_right_hand) {
            PLOGI("ROS PC IP changed; queued video reconnect to %s (main=%s, left=%s, right=%s)",
                  ros_pc_ip_.c_str(),
                  reconnect_plan.restart_main ? "yes" : "no",
                  reconnect_plan.restart_left_hand ? "yes" : "no",
                  reconnect_plan.restart_right_hand ? "yes" : "no");
        }

        ip_confirmed_ = true;
        UpdateCurrentIpDisplay();
        SendChassisSpeedConfig();
        SendPoseSourceModeConfig(pose_source_mode_);

        if (update_ip_window_status && ip_window_ && ip_status_text_id_ >= 0) {
            ip_window_->UpdateText(ip_status_text_id_, use_chinese_ ? "[成功] 连接已建立！" : "[SUCCESS] Connection Established!");
            ip_window_->SetComponentTextColor(ip_status_text_id_, 0.0f, 1.0f, 0.5f, 1.0f);
        }

        PLOGI("ROS PC endpoint configured: %s", ros_pc_ip_.c_str());
        return true;
    }

    // ========================================
    // IP 配置窗口构建 (IP Configuration Window)
    // ========================================

    /**
     * @brief 构建赛博朋克风格的 IP 配置窗口
     *
     * 窗口包含：
     * - IP 输入框（霓虹青色）
     * - 数字键盘（0-9, .，退格）
     * - CONFIRM 按钮（霓虹绿）
     * - CLEAR 按钮（霓虹橙）
     * - CANCEL 按钮（霓虹红）
     * - 状态提示文字（动态颜色）
     */
    void BuildIpWindow() {
        GuiWindow::Builder builder;
        ip_window_ = builder.SetTitle(use_chinese_ ? "[ 网络配置 ]" : "[ Network Config ]")
                .SetSize(780, 400)  // 控制总高，避免出现滚动条/滑块
                .SetBgColor(0.05f, 0.08f, 0.12f, 0.95f)  // 深空黑背景
                .SetText(use_chinese_ ? ">> ROS PC IP 地址 <<" : ">> ROS PC IP Address <<")
                .SetFontSize(24)
                .SetTextColor(0.0f, 0.8f, 1.0f, 1.0f)    // 霓虹蓝标题
                .Build();

        // 副标题提示文字
        ip_subtitle_id_ = ip_window_->AddText(use_chinese_ ? "[ 输入目标IP并确认连接 ]" : "[ Enter target IP and confirm ]", 40, 105);
        ip_window_->SetComponentTextSize(ip_subtitle_id_, 18);
        ip_window_->SetComponentTextColor(ip_subtitle_id_, 0.4f, 0.7f, 0.8f, 1.0f);

        // 初始化 IP 编辑缓冲区
        std::string default_ip = ros_pc_ip_.empty() ? "192.0.2.1" : ros_pc_ip_;
        ip_edit_buffer_ = default_ip;

        // IP 输入框 - 霓虹青色大字体
        ip_input_id_ = ip_window_->AddText(default_ip.c_str(), 40, 145);
        ip_window_->SetComponentTextSize(ip_input_id_, 30);
        ip_window_->SetComponentTextColor(ip_input_id_, 0.0f, 1.0f, 0.9f, 1.0f);

        // 状态提示文字（动态更新）
        ip_status_text_id_ = ip_window_->AddText("", 40, 120);
        ip_window_->SetComponentTextSize(ip_status_text_id_, 20);
        ip_window_->SetComponentTextColor(ip_status_text_id_, 0.5f, 0.7f, 0.8f, 1.0f);

        // CONFIRM 按钮回调 - 验证 IP 并初始化 UDP
        auto confirmCallback = [this]() {
            auto ip = Trim(ip_edit_buffer_);

            if (ApplyRosPcIpConfiguration(ip, true, true)) {
                // 立即关闭窗口
                if (ip_window_) {
                    ip_window_->SetRendered(false);
                }
                if (ip_plane_id_ >= 0) {
                    Scene &guiScene = scenes_.at(SAMPLE_SCENE_TYPE_GUI);
                    guiScene.RemoveObject(ip_plane_id_);
                    ip_plane_id_ = -1;
                }
            }
        };

        // 键盘辅助函数 - 追加字符
        auto append_char = [this](char c) {
            if (ip_edit_buffer_.size() < 63) {
                ip_edit_buffer_.push_back(c);
                ip_window_->UpdateText(ip_input_id_, ip_edit_buffer_.c_str());
            }
        };

        // 键盘辅助函数 - 退格
        auto backspace = [this]() {
            if (!ip_edit_buffer_.empty()) {
                ip_edit_buffer_.pop_back();
                ip_window_->UpdateText(ip_input_id_, ip_edit_buffer_.c_str());
            }
        };

        // 数字键盘布局 - 科技蓝配色（3x4 网格）
        const int baseX = 50;
        const int baseY = 190;  // 再上移键盘起点
        const int btnW = 68;    // 继续缩小按钮尺寸
        const int btnH = 38;
        const int gap = 6;

        auto addKey = [&](const char* label, int col, int row, std::function<void()> cb) {
            int id = ip_window_->AddButton(label, baseX + col * (btnW + gap), baseY + row * (btnH + gap), cb);
            ip_window_->SetComponentSize(id, btnW, btnH);
            ip_window_->SetComponentBgColor(id, 0.1f, 0.25f, 0.4f, 1.0f);   // 深蓝色背景
            ip_window_->SetComponentTextSize(id, 26);
            ip_window_->SetComponentTextColor(id, 0.0f, 0.9f, 1.0f, 1.0f);  // 青色文字
            return id;
        };

        // 数字键盘布局
        addKey("7", 0, 0, [append_char]() { append_char('7'); });
        addKey("8", 1, 0, [append_char]() { append_char('8'); });
        addKey("9", 2, 0, [append_char]() { append_char('9'); });
        addKey("4", 0, 1, [append_char]() { append_char('4'); });
        addKey("5", 1, 1, [append_char]() { append_char('5'); });
        addKey("6", 2, 1, [append_char]() { append_char('6'); });
        addKey("1", 0, 2, [append_char]() { append_char('1'); });
        addKey("2", 1, 2, [append_char]() { append_char('2'); });
        addKey("3", 2, 2, [append_char]() { append_char('3'); });
        addKey("0", 0, 3, [append_char]() { append_char('0'); });
        addKey(".", 1, 3, [append_char]() { append_char('.'); });
        addKey("<-", 2, 3, [backspace]() { backspace(); });

        // CONFIRM 按钮 - 霓虹绿（最重要，尺寸最大）
        ip_confirm_button_id_ = ip_window_->AddButton(use_chinese_ ? "[ 确认 ]" : "[ Confirm ]", 380, 190, confirmCallback);
        ip_window_->SetComponentSize(ip_confirm_button_id_, 170, 42);
        ip_window_->SetComponentBgColor(ip_confirm_button_id_, 0.0f, 0.35f, 0.2f, 1.0f);   // 深绿底
        ip_window_->SetComponentTextSize(ip_confirm_button_id_, 22);
        ip_window_->SetComponentTextColor(ip_confirm_button_id_, 0.0f, 1.0f, 0.4f, 1.0f);  // 霓虹绿文字

        // CLEAR 按钮 - 霓虹橙
        ip_clear_button_id_ = ip_window_->AddButton(use_chinese_ ? "[ 清除 ]" : "[ Clear ]", 380, 240, [this]() {
            ip_edit_buffer_ = "";
            ip_window_->UpdateText(ip_input_id_, "");
        });
        ip_window_->SetComponentSize(ip_clear_button_id_, 170, 40);
        ip_window_->SetComponentBgColor(ip_clear_button_id_, 0.35f, 0.25f, 0.0f, 1.0f);   // 深橙底
        ip_window_->SetComponentTextSize(ip_clear_button_id_, 20);
        ip_window_->SetComponentTextColor(ip_clear_button_id_, 1.0f, 0.7f, 0.0f, 1.0f);   // 霓虹橙文字

        // CANCEL 按钮 - 霓虹红
        ip_cancel_button_id_ = ip_window_->AddButton(use_chinese_ ? "[ 取消 ]" : "[ Cancel ]", 380, 290, [this]() {
            ip_window_->SetRendered(false);
            if (ip_plane_id_ >= 0) {
                Scene &guiScene = scenes_.at(SAMPLE_SCENE_TYPE_GUI);
                guiScene.RemoveObject(ip_plane_id_);
                ip_plane_id_ = -1;
            }
        });
        ip_window_->SetComponentSize(ip_cancel_button_id_, 170, 40);
        ip_window_->SetComponentBgColor(ip_cancel_button_id_, 0.3f, 0.05f, 0.05f, 1.0f);  // 深红底
        ip_window_->SetComponentTextSize(ip_cancel_button_id_, 20);
        ip_window_->SetComponentTextColor(ip_cancel_button_id_, 1.0f, 0.2f, 0.3f, 1.0f);  // 霓虹红文字
    }

    void BuildChassisSpeedInputWindow() {
        GuiWindow::Builder builder;
        speed_input_window_ = builder.SetTitle(use_chinese_ ? "[ 手动输入 ]" : "[ Manual ]")
                .SetSize(780, 420)
                .SetBgColor(0.06f, 0.07f, 0.10f, 0.95f)
                .SetText(use_chinese_ ? ">> 手动输入底盘速度 <<" : ">> Manual chassis <<")
                .SetFontSize(24)
                .SetTextColor(0.9f, 0.9f, 1.0f, 1.0f)
                .Build();

        speed_input_subtitle_id_ = speed_input_window_->AddText("", 40, 105);
        speed_input_window_->SetComponentTextSize(speed_input_subtitle_id_, 18);
        speed_input_window_->SetComponentTextColor(speed_input_subtitle_id_, 0.4f, 0.7f, 0.8f, 1.0f);

        speed_input_value_id_ = speed_input_window_->AddText("0.00", 40, 145);
        speed_input_window_->SetComponentTextSize(speed_input_value_id_, 34);
        speed_input_window_->SetComponentTextColor(speed_input_value_id_, 0.0f, 1.0f, 0.9f, 1.0f);

        speed_input_status_text_id_ = speed_input_window_->AddText("", 40, 180);
        speed_input_window_->SetComponentTextSize(speed_input_status_text_id_, 20);
        speed_input_window_->SetComponentTextColor(speed_input_status_text_id_, 0.5f, 0.7f, 0.8f, 1.0f);

        auto commitValue = [this]() {
            float parsed_value = 0.0f;
            if (!TryParseChassisSpeedValue(speed_input_buffer_, parsed_value)) {
                speed_input_status_ = ChassisSpeedInputStatus::INVALID_VALUE;
                UpdateChassisSpeedInputWindowLabels();
                if (speed_input_window_) {
                    speed_input_window_->SetRendered(true);
                }
                return;
            }

            speed_input_status_ = ChassisSpeedInputStatus::NONE;
            SetChassisSpeedSetting(speed_input_target_, parsed_value);
            if (speed_input_target_ == ChassisSpeedInputTarget::LINEAR && linear_speed_slider_id_ >= 0) {
                chassis_linear_speed_setting_ = parsed_value;
            }
            if (speed_input_target_ == ChassisSpeedInputTarget::ANGULAR && angular_speed_slider_id_ >= 0) {
                chassis_angular_speed_setting_ = parsed_value;
            }
            CloseChassisSpeedInputWindow();
            UpdateChassisSpeedControlLabels();
        };

        auto appendChar = [this](char c) {
            if (speed_input_buffer_.size() < 32) {
                speed_input_buffer_.push_back(c);
                speed_input_status_ = ChassisSpeedInputStatus::NONE;
                UpdateChassisSpeedInputWindowLabels();
            }
        };

        auto backspace = [this]() {
            if (!speed_input_buffer_.empty()) {
                speed_input_buffer_.pop_back();
                speed_input_status_ = ChassisSpeedInputStatus::NONE;
                UpdateChassisSpeedInputWindowLabels();
            }
        };

        auto clearBuffer = [this]() {
            speed_input_buffer_.clear();
            speed_input_status_ = ChassisSpeedInputStatus::NONE;
            UpdateChassisSpeedInputWindowLabels();
        };

        const int baseX = 50;
        const int baseY = 220;
        const int btnW = 68;
        const int btnH = 38;
        const int gap = 6;

        auto addKey = [&](const char* label, int col, int row, std::function<void()> cb) {
            int id = speed_input_window_->AddButton(label, baseX + col * (btnW + gap), baseY + row * (btnH + gap), cb);
            speed_input_window_->SetComponentSize(id, btnW, btnH);
            speed_input_window_->SetComponentBgColor(id, 0.10f, 0.24f, 0.38f, 1.0f);
            speed_input_window_->SetComponentTextSize(id, 26);
            speed_input_window_->SetComponentTextColor(id, 0.0f, 0.9f, 1.0f, 1.0f);
            return id;
        };

        addKey("7", 0, 0, [appendChar]() { appendChar('7'); });
        addKey("8", 1, 0, [appendChar]() { appendChar('8'); });
        addKey("9", 2, 0, [appendChar]() { appendChar('9'); });
        addKey("4", 0, 1, [appendChar]() { appendChar('4'); });
        addKey("5", 1, 1, [appendChar]() { appendChar('5'); });
        addKey("6", 2, 1, [appendChar]() { appendChar('6'); });
        addKey("1", 0, 2, [appendChar]() { appendChar('1'); });
        addKey("2", 1, 2, [appendChar]() { appendChar('2'); });
        addKey("3", 2, 2, [appendChar]() { appendChar('3'); });
        addKey("0", 0, 3, [appendChar]() { appendChar('0'); });
        addKey(".", 1, 3, [appendChar]() { appendChar('.'); });
        addKey("<-", 2, 3, [backspace]() { backspace(); });

        speed_input_confirm_button_id_ = speed_input_window_->AddButton(use_chinese_ ? "[ 确认 ]" : "[ Confirm ]", 380, 220, commitValue);
        speed_input_window_->SetComponentSize(speed_input_confirm_button_id_, 170, 42);
        speed_input_window_->SetComponentBgColor(speed_input_confirm_button_id_, 0.0f, 0.35f, 0.2f, 1.0f);
        speed_input_window_->SetComponentTextSize(speed_input_confirm_button_id_, 22);
        speed_input_window_->SetComponentTextColor(speed_input_confirm_button_id_, 0.0f, 1.0f, 0.4f, 1.0f);

        speed_input_clear_button_id_ = speed_input_window_->AddButton(use_chinese_ ? "[ 清空 ]" : "[ Clear ]", 380, 270, clearBuffer);
        speed_input_window_->SetComponentSize(speed_input_clear_button_id_, 170, 40);
        speed_input_window_->SetComponentBgColor(speed_input_clear_button_id_, 0.24f, 0.18f, 0.05f, 1.0f);
        speed_input_window_->SetComponentTextSize(speed_input_clear_button_id_, 20);
        speed_input_window_->SetComponentTextColor(speed_input_clear_button_id_, 1.0f, 0.82f, 0.15f, 1.0f);

        speed_input_cancel_button_id_ = speed_input_window_->AddButton(use_chinese_ ? "[ 取消 ]" : "[ Cancel ]", 380, 320, [this]() {
            CloseChassisSpeedInputWindow();
        });
        speed_input_window_->SetComponentSize(speed_input_cancel_button_id_, 170, 40);
        speed_input_window_->SetComponentBgColor(speed_input_cancel_button_id_, 0.3f, 0.05f, 0.05f, 1.0f);
        speed_input_window_->SetComponentTextSize(speed_input_cancel_button_id_, 20);
        speed_input_window_->SetComponentTextColor(speed_input_cancel_button_id_, 1.0f, 0.2f, 0.3f, 1.0f);
    }

    void BuildVideoModeWindow() {
        GuiWindow::Builder builder;
        video_mode_window_ = builder.SetTitle(use_chinese_ ? "[ 视频模式 ]" : "[ Video Mode ]")
                .SetSize(640, 260)
                .SetBgColor(0.05f, 0.08f, 0.12f, 0.96f)
                .SetText(use_chinese_ ? "选择视频显示模式" : "Select video display mode")
                .SetFontSize(24)
                .SetTextColor(0.90f, 0.96f, 1.0f, 1.0f)
                .NoScrollbar()
                .Build();

        video_mode_hint_text_id_ = video_mode_window_->AddText(
                use_chinese_ ? "2D 使用 RealSense 单目；3D 使用 USB 双目" :
                               "2D uses RealSense mono; 3D uses USB stereo",
                42, 88);
        video_mode_window_->SetComponentTextSize(video_mode_hint_text_id_, 18);
        video_mode_window_->SetComponentTextColor(video_mode_hint_text_id_, 0.68f, 0.82f, 0.92f, 1.0f);

        video_mode_2d_button_id_ = video_mode_window_->AddButton(
                use_chinese_ ? "2D 单目" : "2D Mono",
                55, 145,
                [this]() {
                    StartVideoWithMode(VideoOpenMode::MODE_2D);
                });
        video_mode_window_->SetComponentSize(video_mode_2d_button_id_, 220, 58);
        video_mode_window_->SetComponentTextSize(video_mode_2d_button_id_, 24);
        video_mode_window_->SetComponentBgColor(video_mode_2d_button_id_, 0.10f, 0.24f, 0.42f, 1.0f);
        video_mode_window_->SetComponentTextColor(video_mode_2d_button_id_, 0.86f, 0.94f, 1.0f, 1.0f);

        video_mode_3d_button_id_ = video_mode_window_->AddButton(
                use_chinese_ ? "3D 双目" : "3D Stereo",
                330, 145,
                [this]() {
                    StartVideoWithMode(VideoOpenMode::MODE_3D);
                });
        video_mode_window_->SetComponentSize(video_mode_3d_button_id_, 220, 58);
        video_mode_window_->SetComponentTextSize(video_mode_3d_button_id_, 24);
        video_mode_window_->SetComponentBgColor(video_mode_3d_button_id_, 0.10f, 0.42f, 0.24f, 1.0f);
        video_mode_window_->SetComponentTextColor(video_mode_3d_button_id_, 0.90f, 1.0f, 0.94f, 1.0f);

        video_mode_cancel_button_id_ = video_mode_window_->AddButton(
                use_chinese_ ? "取消" : "Cancel",
                496, 28,
                [this]() {
                    CloseVideoModeWindow();
                });
        video_mode_window_->SetComponentSize(video_mode_cancel_button_id_, 96, 42);
        video_mode_window_->SetComponentTextSize(video_mode_cancel_button_id_, 20);
        video_mode_window_->SetComponentBgColor(video_mode_cancel_button_id_, 0.34f, 0.08f, 0.08f, 1.0f);
        video_mode_window_->SetComponentTextColor(video_mode_cancel_button_id_, 1.0f, 0.88f, 0.88f, 1.0f);
    }

    // ========================================
    // 手柄姿态更新和 UDP 发送 (Controller Update & UDP Send)
    // ========================================

    /**
     * @brief 更新手柄姿态并发送 UDP 数据到 ROS PC
     *
     * 主要流程：
     * 1. 遍历左右手柄
     * 2. 更新手柄模型的位置和缩放
     * 3. 读取按键状态（A/B/X/Y/扳机/握把）
     * 4. 通过 UDP 发送姿态数据到 ROS
     */
    void updateControllers() {
        Scene &scene = scenes_.at(SAMPLE_SCENE_TYPE_CONTROLLER);
        static int frame_count = 0;
        frame_count++;
        UpdateScheduledHaptics();
        // 遍历左右手柄
        for (int i = 0; i < Side::COUNT; i++) {
            auto hand = scene.GetObject(controller_ids_[i]);
            auto ray = scene.GetObject(aim_ids_[i]);

            if (current_frame_in_.controller_actives[i]) {
                // 更新手柄模型的位置（GRIP 姿态）
                XrPosef handPose = current_frame_in_.controller_poses[i];
                if (hand != nullptr) {
                    hand->SetPose(handPose);
                }

                // 根据扳机值缩放手柄模型
                auto scale = input_.controller_scales[i] * 0.1f;
                XrVector3f handScale = {scale, scale, scale};
                if (hand != nullptr) {
                    hand->SetScale(handScale);
                }

                // 更新射线模型的位置（AIM 姿态）
                auto rayPose = current_frame_in_.controller_aim_poses[i];
                if (ray != nullptr) {
                    ray->SetPose(rayPose);
                }
                const XrPosef controlPose =
                        pose_source_mode_ == PoseSourceMode::GRIPPER ? rayPose : handPose;

                // 获取扳机和握把值
                float trigger_value = current_frame_in_.controller_trigger_value[i];
                float grip_value = current_frame_in_.controller_grip_value[i];

                // 获取摇杆值
                float joystick_x = 0.0f;
                float joystick_y = 0.0f;
                if (i == Side::LEFT) {
                    joystick_x = current_frame_in_.left_joystick_position.x;
                    joystick_y = current_frame_in_.left_joystick_position.y;
                } else {
                    joystick_x = current_frame_in_.right_joystick_position.x;
                    joystick_y = current_frame_in_.right_joystick_position.y;
                }

                char handChar = (i == 0) ? 'L' : 'R';

                // Grip 只作为控制状态发送；相对位姿由 ROS 端计算。
                bool grip_pressed = (grip_value > 0.5f);
                bool grip_just_released = !grip_pressed && (last_grip_value_[i] > 0.5f);
                // 松开 Grip 时保留一次显式 RELEASE 边沿通知。
                if (grip_just_released) {
                    is_tracking_[i] = false;
                    SendReleaseSample(handChar, trigger_value, 0.45f, 1.0f);
                    TriggerHapticPulse(i, 0.5f);
                }

                // 更新握把值记录（用于下一帧边沿检测）
                last_grip_value_[i] = grip_value;

                // 获取按键状态（优先从 controller_input_value_ 读取）
                auto input_value = GetControllerInputValue(i);
                bool button_a = false, button_b = false, button_x = false, button_y = false;

                if (i == Side::LEFT) {
                    // 左手柄：X 和 Y 键
                    button_x = (input_value.A_X_value != 0) ||
                               ((current_frame_in_.all_buttons_bitmask & PVRSampleFW::XrFrameIn::kButtonX) != 0);
                    button_y = (input_value.B_Y_value != 0) ||
                               ((current_frame_in_.all_buttons_bitmask & PVRSampleFW::XrFrameIn::kButtonY) != 0);
                    button_a = false;
                    button_b = false;
                } else {
                    // 右手柄：A 和 B 键
                    button_a = (input_value.A_X_value != 0) ||
                               ((current_frame_in_.all_buttons_bitmask & PVRSampleFW::XrFrameIn::kButtonA) != 0);
                    button_b = (input_value.B_Y_value != 0) ||
                               ((current_frame_in_.all_buttons_bitmask & PVRSampleFW::XrFrameIn::kButtonB) != 0);
                    button_x = false;
                    button_y = false;
                }

                static bool last_button_a_state[Side::COUNT] = {false, false};
                if (i == Side::RIGHT) {
                    if (button_a != last_button_a_state[i]) {
                        if (button_a) {
                            TriggerHapticPulse(i, 0.6f);
                        }
                        SendButtonState(handChar, 'A', button_a);
                    }
                }
                last_button_a_state[i] = button_a;

                // B 键每次按下切换一次头部控制；松开不改变控制状态。
                if (i == Side::RIGHT) {
                    const bool button_b_just_pressed =
                            button_b && !last_button_b_pressed_;
                    if (button_b_just_pressed) {
                        head_control_enabled_ = !head_control_enabled_;
                        TriggerHapticPulse(i, 0.6f);

                        if (head_control_enabled_) {
                            SendButtonState(handChar, 'B', true);
                            PLOGI("HEAD_CONTROL: enabled by B button");
                        } else {
                            SendButtonState(handChar, 'B', false);
                            PLOGI("HEAD_CONTROL: disabled by B button");
                        }
                    }
                    last_button_b_pressed_ = button_b;
                }

                // ========================================
                // X/Y键独立发送逻辑（不依赖握把）
                // ========================================
                // 为左手柄的X、Y键添加边沿检测和独立发送
                static bool last_button_x_state[Side::COUNT] = {false, false};
                static bool last_button_y_state[Side::COUNT] = {false, false};
                static std::chrono::steady_clock::time_point last_button_x_publish_time[Side::COUNT]{};
                static std::chrono::steady_clock::time_point last_button_y_publish_time[Side::COUNT]{};
                const auto button_publish_now = std::chrono::steady_clock::now();
                constexpr auto kButtonHeartbeat = std::chrono::milliseconds(200);

                // X键边沿检测（按下和松开）+ 按住期间的状态心跳
                const bool button_x_changed = button_x != last_button_x_state[i];
                const bool button_x_heartbeat =
                    button_x &&
                    (last_button_x_publish_time[i].time_since_epoch().count() == 0 ||
                    button_publish_now - last_button_x_publish_time[i] >= kButtonHeartbeat);
                if (button_x_changed) {
                    if (button_x) {
                        TriggerHapticPulse(i, 0.6f);
                    }
                }
                if (i == Side::LEFT && (button_x_changed || button_x_heartbeat)) {
                    SendButtonState(handChar, 'X', button_x);
                    last_button_x_publish_time[i] = button_publish_now;
                }
                last_button_x_state[i] = button_x;

                // Y键边沿检测（按下和松开）+ 按住期间的状态心跳
                const bool button_y_changed = button_y != last_button_y_state[i];
                const bool button_y_heartbeat =
                    button_y &&
                    (last_button_y_publish_time[i].time_since_epoch().count() == 0 ||
                    button_publish_now - last_button_y_publish_time[i] >= kButtonHeartbeat);
                if (button_y_changed) {
                    if (button_y) {
                        TriggerHapticPulse(i, 0.6f);
                    }
                }
                if (i == Side::LEFT && (button_y_changed || button_y_heartbeat)) {
                    SendButtonState(handChar, 'Y', button_y);
                    last_button_y_publish_time[i] = button_publish_now;
                }
                last_button_y_state[i] = button_y;

                // ========================================
                // 摇杆独立发送逻辑（不依赖握把）
                // ========================================
                // 检测摇杆是否有有效输入（阈值 > 0.05，避免漂移误触发）
                bool has_joystick_input = (std::abs(joystick_x) > 0.05f || std::abs(joystick_y) > 0.05f);

                // 记录上一帧的摇杆状态，用于检测松开回零
                static bool last_has_joystick_input[Side::COUNT] = {false, false};
                // 记录上一帧的 trigger 状态，用于在松开时补发归零
                static bool last_has_trigger_input[Side::COUNT] = {false, false};

                // ========================================
                // 食指扳机独立发送逻辑（不依赖握把）
                // ========================================
                bool has_trigger_input = (trigger_value > 0.01f);

                if (!grip_pressed) {
                    if (has_trigger_input) {
                        SendTriggerOnly(handChar, trigger_value);
                    } else if (last_has_trigger_input[i]) {
                        SendTriggerOnly(handChar, 0.0f);
                    }
                }

                last_has_trigger_input[i] = has_trigger_input;

                if (has_joystick_input) {
                    // 摇杆有输入时持续发送，保持底盘控制平滑
                    SendJoystickOnly(handChar, joystick_x, joystick_y);
                } else if (last_has_joystick_input[i]) {
                    // 摇杆刚回到中心位置（从有输入变为无输入），发送归零数据
                    SendJoystickOnly(handChar, 0.0f, 0.0f);
                }

                last_has_joystick_input[i] = has_joystick_input;

                // 每帧发送原始控制器位姿；参考位姿和坐标变换由 ROS 端处理。
                SendPoseSample(handChar,
                               controlPose.position.x,
                               controlPose.position.y,
                               controlPose.position.z,
                               controlPose.orientation.x,
                               controlPose.orientation.y,
                               controlPose.orientation.z,
                               controlPose.orientation.w,
                               trigger_value, grip_value,
                               button_a, button_b, button_x, button_y,
                               joystick_x, joystick_y,
                               1.0f);
            }
        }

        // ========================================
        // 头显数据发送 (Head Pose Data Send)
        // ========================================
        // Always transport the headset pose. ROS decides whether B has enabled
        // head motion, allowing either the VR controller or the glove to act
        // as the B-button source without affecting pose availability.
        SendHeadPose(current_frame_in_.head_pose);

        // ========================================
        // 体感追踪器数据发送 (Body Tracker Data Send)
        // ========================================
        // 当任意一只手的前端扳机（食指 trigger）按下时，读取体感追踪器（腰部、左脚、右脚）位姿并通过独立 UDP 报文发送
        if (bd_body_tracking_ != nullptr && bd_body_tracking_->body_tracker_ != XR_NULL_HANDLE) {
            bool any_trigger_pressed =
                    (current_frame_in_.controller_trigger_value[Side::LEFT] > 0.5f) ||
                    (current_frame_in_.controller_trigger_value[Side::RIGHT] > 0.5f);

            if (any_trigger_pressed) {
                XrBodyJointLocationBD joint_locations[XR_BODY_JOINT_COUNT_BD];
                XrBodyJointLocationsBD locations{XR_TYPE_BODY_JOINT_LOCATIONS_BD};
                locations.jointLocationCount = XR_BODY_JOINT_COUNT_BD;
                locations.jointLocations = joint_locations;

                XrBodyJointsLocateInfoBD locateInfo{XR_TYPE_BODY_JOINTS_LOCATE_INFO_BD};
                locateInfo.time = current_frame_in_.predicted_display_time;
                locateInfo.baseSpace = GetAppSpace();

                int ret = bd_body_tracking_->LocateBodyJoints(
                        bd_body_tracking_->body_tracker_, &locateInfo, &locations);

                if (ret == 0) {
                    const XrSpaceLocationFlags validFlags =
                            XR_SPACE_LOCATION_POSITION_VALID_BIT | XR_SPACE_LOCATION_ORIENTATION_VALID_BIT;

                    // 腰部 (PELVIS = 0)
                    auto& waist_loc = joint_locations[XR_BODY_JOINT_PELVIS_BD];
                    if ((waist_loc.locationFlags & validFlags) == validFlags) {
                        SendTrackerPose("WAIST",
                                        waist_loc.pose.position.x, waist_loc.pose.position.y, waist_loc.pose.position.z,
                                        waist_loc.pose.orientation.x, waist_loc.pose.orientation.y,
                                        waist_loc.pose.orientation.z, waist_loc.pose.orientation.w);
                    }

                    // 左脚 (LEFT_ANKLE = 7)
                    auto& left_foot_loc = joint_locations[XR_BODY_JOINT_LEFT_ANKLE_BD];
                    if ((left_foot_loc.locationFlags & validFlags) == validFlags) {
                        SendTrackerPose("LEFT_FOOT",
                                        left_foot_loc.pose.position.x, left_foot_loc.pose.position.y, left_foot_loc.pose.position.z,
                                        left_foot_loc.pose.orientation.x, left_foot_loc.pose.orientation.y,
                                        left_foot_loc.pose.orientation.z, left_foot_loc.pose.orientation.w);
                    }

                    // 右脚 (RIGHT_ANKLE = 8)
                    auto& right_foot_loc = joint_locations[XR_BODY_JOINT_RIGHT_ANKLE_BD];
                    if ((right_foot_loc.locationFlags & validFlags) == validFlags) {
                        SendTrackerPose("RIGHT_FOOT",
                                        right_foot_loc.pose.position.x, right_foot_loc.pose.position.y, right_foot_loc.pose.position.z,
                                        right_foot_loc.pose.orientation.x, right_foot_loc.pose.orientation.y,
                                        right_foot_loc.pose.orientation.z, right_foot_loc.pose.orientation.w);
                    }

                } else {
                    PLOGE("BODY_TRACKING: LocateBodyJoints failed with %d", ret);
                }
            }
        }

        // 更新UDP发送统计和增量显示（每10帧更新一次，约6次/秒）
        if (main_window_ && udp_stats_text_id_ >= 0 && frame_count % 10 == 0) {
            // 更新统计信息
            std::ostringstream stats_oss;
            if (use_chinese_) {
                stats_oss << "UDP：已发送=" << g_udp_sent_count << " 失败=" << g_udp_failed_count;
            } else {
                stats_oss << "UDP: Sent=" << g_udp_sent_count << " Failed=" << g_udp_failed_count;
            }

            // 如果有发送失败，显示警告颜色
            if (g_udp_failed_count > 0) {
                main_window_->SetComponentTextColor(udp_stats_text_id_, 1.0f, 0.5f, 0.0f, 1.0f);  // 橙色警告
            } else {
                main_window_->SetComponentTextColor(udp_stats_text_id_, 0.0f, 0.9f, 0.9f, 1.0f);  // 青色正常
            }

            main_window_->UpdateText(udp_stats_text_id_, stats_oss.str().c_str());
        }

        // 左右手相对位姿与 trigger 显示
        if (main_window_ && frame_count % 5 == 0) {
            auto updateHandPoseText = [&](int hand, int text_id) {
                if (text_id < 0) return;
                auto& delta_pos = last_delta_position_[hand];
                auto& delta_rot = last_delta_rotation_[hand];
                std::ostringstream oss;
                oss << std::fixed << std::setprecision(3);
                oss << (hand == Side::LEFT ? (use_chinese_ ? "左手 " : "Left ") : (use_chinese_ ? "右手 " : "Right "));
                oss << "P(" << delta_pos.x << "," << delta_pos.y << "," << delta_pos.z << ") ";
                oss << std::setprecision(2);
                oss << "R(" << delta_rot.x << "," << delta_rot.y << "," << delta_rot.z << "," << delta_rot.w << ")";
                main_window_->UpdateText(text_id, oss.str().c_str());
                if (is_tracking_[hand]) {
                    main_window_->SetComponentTextColor(text_id,
                                                        hand == Side::LEFT ? 0.5f : 0.3f,
                                                        hand == Side::LEFT ? 1.0f : 0.8f,
                                                        hand == Side::LEFT ? 0.6f : 1.0f,
                                                        1.0f);
                } else {
                    main_window_->SetComponentTextColor(text_id, 0.7f, 0.7f, 0.7f, 1.0f);
                }
            };

            auto updateTriggerText = [&](int hand, int text_id) {
                if (text_id < 0) return;
                float trigger_val = current_frame_in_.controller_trigger_value[hand];
                std::ostringstream oss;
                oss << (hand == Side::LEFT ? (use_chinese_ ? "左手扳机：" : "Left Trigger: ") : (use_chinese_ ? "右手扳机：" : "Right Trigger: "));
                oss << std::fixed << std::setprecision(3) << trigger_val;
                main_window_->UpdateText(text_id, oss.str().c_str());
                if (trigger_val > 0.0f) {
                    main_window_->SetComponentTextColor(text_id, 0.0f, 0.9f, 0.9f, 1.0f);
                } else {
                    main_window_->SetComponentTextColor(text_id, 0.6f, 0.6f, 0.6f, 1.0f);
                }
            };

            updateHandPoseText(Side::LEFT, relative_pose_left_text_id_);
            updateHandPoseText(Side::RIGHT, relative_pose_right_text_id_);
            updateTriggerText(Side::LEFT, trigger_left_text_id_);
            updateTriggerText(Side::RIGHT, trigger_right_text_id_);
        }
    }

    /**
     * @brief 设置手柄模型的缩放值
     *
     * @param hand  手柄索引（0=左手，1=右手）
     * @param scale 缩放值
     */
    void SetControllerScale(int hand, float scale) {
        input_.controller_scales[hand] = scale;
    }

    // ========================================
    // 场景对象添加函数 (Scene Object Adding)
    // ========================================

    /**
     * @brief 不再添加手柄方块
     *
     * 手柄可视化只保留 AIM 坐标轴，避免在 VR 中看到方块模型。
     */
    void AddCubes() {
        for (int i = 0; i < Side::COUNT; i++) {
            controller_ids_[i] = -1;
            PLOGI("Skip hand cube for side %d", i);
        }
    }

    /**
     * @brief 添加手柄坐标轴到控制器场景
     *
     * 为左右手柄各添加一个三轴坐标系，用于可视化手柄朝向（AIM 姿态）
     */
    void AddCartesianBranch() {
        Scene &scene = scenes_.at(SAMPLE_SCENE_TYPE_CONTROLLER);

        for (int i = 0; i < Side::COUNT; i++) {
            XrPosef handPose = {{0.0f, 0.0f, 0.0f, 1.0f}, {0.0f, 0.0f, -1.0f}};
            float scale = 0.1f;
            // 反转 Z 轴，符合当前数据方向（OpenXR 前方为 -Z）
            XrVector3f handScale = {scale, scale, -scale};
            auto cartesianBranch = std::make_shared<PVRSampleFW::CartesianBranch>(handPose, handScale);
            aim_ids_[i] = scene.AddObject(cartesianBranch);
            PLOGI("Add hand cartesianBranch at id %d", aim_ids_[i]);
        }
    }

    /**
     * @brief 添加世界坐标轴（固定在世界前方，易观察）
     */
    void AddWorldAxis() {
        Scene &scene = scenes_.at(SAMPLE_SCENE_TYPE_CONTROLLER);
        // 固定位置：前方 1m（OpenXR -Z 为前方），抬高 0.2m，避免被地面/模型遮挡
        XrPosef axisPose = {{0.0f, 0.0f, 0.0f, 1.0f}, {0.0f, 0.2f, -1.0f}};
        // 反转 Z 轴显示方向，与数据坐标系一致
        XrVector3f axisScale = {0.3f, 0.3f, -0.3f};
        auto world_axis = std::make_shared<PVRSampleFW::CartesianBranch>(axisPose, axisScale);
        scene.AddObject(world_axis);
        PLOGI("Add world axis at (0, 0.2, -1.0)");
    }

    /**
     * @brief 添加 GUI 平面到场景
     *
     * 主窗口包含：
     * - 标题
     * - "Reconfigure ROS IP" 按钮
     * - 设备号显示
     * - 当前 IP 地址显示
     */
    void AddGuiPlane() {
        GuiWindow::Builder builder;
        std::shared_ptr<GuiWindow> window =
                builder.SetTitle(use_chinese_ ? "OpenFlex-VR 控制面板" : "OpenFlex-VR Control Panel")
                        .SetSize(920, 760)
                        .SetBgColor(0.3f, 0.2f, 0.4f, 0.6f)
                        .SetText(use_chinese_ ? "你好，OpenFlex-VR 已就绪！" : "Hello, OpenFlex-VR is ready for you!")
                        .SetFontSize(32)
                        .SetTextColor(0.1f, 0.8f, 0.1f, 1.0f)
                        .Build();

        // 保存窗口指针，用于后续更新
        main_window_ = window;

        language_toggle_button_id_ = window->AddButton("CN|EN", 750, 82, [this]() {
            use_chinese_ = !use_chinese_;
            UpdateAllUILanguage();
        });
        window->SetComponentSize(language_toggle_button_id_, 90, 40);
        window->SetComponentTextSize(language_toggle_button_id_, 20);
        window->SetComponentTextColor(language_toggle_button_id_, 1.0f, 1.0f, 1.0f, 1.0f);
        window->SetComponentBgColor(language_toggle_button_id_, use_chinese_ ? 0.0f : 0.2f, use_chinese_ ? 0.6f : 0.4f, use_chinese_ ? 0.3f : 0.8f, 1.0f);

        ip_button_id_ = window->AddButton(use_chinese_ ? "重新配置 ROS IP" : "Reconfigure ROS IP", 30, 150, [this]() {
            if (ip_window_) {
                // 如果 IP 窗口还未添加到场景，添加它
                if (ip_plane_id_ < 0) {
                    Scene &guiScene = scenes_.at(SAMPLE_SCENE_TYPE_GUI);
                    XrPosef ipPose = {{0.0f, 0.0f, 0.0f, 1.0f}, {0.0f, 1.0f, -2.2f}};
                    XrVector3f ipScale = {2.4f, 1.2f, 1.0f};
                    auto ipPlane = std::make_shared<GuiPlane>(ipPose, ipScale, ip_window_);
                    ip_plane_id_ = guiScene.AddObject(ipPlane);
                }
                // 打开窗口时重置编辑缓冲区为当前 IP
                ip_edit_buffer_ = ros_pc_ip_.empty() ? "192.0.2.1" : ros_pc_ip_;
                ip_window_->UpdateText(ip_input_id_, ip_edit_buffer_.c_str());
                ip_window_->UpdateText(ip_status_text_id_, "");
                ip_window_->SetRendered(true);
            }
        });
        window->SetComponentSize(ip_button_id_, 320, 52);
        window->SetComponentTextSize(ip_button_id_, 24);

        video_panel_button_id_ = window->AddButton(VideoPanelButtonText(), 380, 150, [this]() {
            OnVideoEntryButtonPressed();
        });
        window->SetComponentSize(video_panel_button_id_, 250, 52);
        window->SetComponentTextSize(video_panel_button_id_, 24);
        UpdateVideoPanelButtonAppearance();

        linear_speed_slider_id_ = window->AddSlider(
                use_chinese_ ? "底盘平移速度##linear_slider" : "##linear_slider",
                30, 220,
                &chassis_linear_speed_setting_,
                0.0f, 2.0f,
                [](float value) {
                    SendChassisLinearSpeedConfig(value);
                    PLOGI("Chassis linear speed updated from UI: %.2f m/s", value);
                },
                "%.2f m/s");
        window->SetComponentSize(linear_speed_slider_id_, 420, 40);
        window->SetComponentTextSize(linear_speed_slider_id_, 22);
        window->SetComponentTextColor(linear_speed_slider_id_, 0.95f, 0.95f, 1.0f, 1.0f);
        linear_speed_manual_button_id_ = window->AddButton(use_chinese_ ? "手动输入##linear" : "Manual##linear", 460, 220, [this]() {
            OpenChassisSpeedInputWindow(ChassisSpeedInputTarget::LINEAR);
        });
        window->SetComponentSize(linear_speed_manual_button_id_, 150, 40);
        window->SetComponentTextSize(linear_speed_manual_button_id_, 18);
        window->SetComponentBgColor(linear_speed_manual_button_id_, 0.12f, 0.22f, 0.36f, 1.0f);
        window->SetComponentTextColor(linear_speed_manual_button_id_, 0.8f, 0.95f, 1.0f, 1.0f);
        linear_speed_manual_hint_text_id_ = window->AddText(use_chinese_ ? "底盘平移速度" : "Linear Speed", 620, 228);
        window->SetComponentTextSize(linear_speed_manual_hint_text_id_, 18);
        window->SetComponentTextColor(linear_speed_manual_hint_text_id_, 0.90f, 0.92f, 1.0f, 1.0f);

        angular_speed_slider_id_ = window->AddSlider(
                use_chinese_ ? "底盘旋转速度##angular_slider" : "##angular_slider",
                30, 290,
                &chassis_angular_speed_setting_,
                0.0f, 2.0f,
                [](float value) {
                    SendChassisAngularSpeedConfig(value);
                    PLOGI("Chassis angular speed updated from UI: %.2f rad/s", value);
                },
                "%.2f rad/s");
        window->SetComponentSize(angular_speed_slider_id_, 420, 40);
        window->SetComponentTextSize(angular_speed_slider_id_, 22);
        window->SetComponentTextColor(angular_speed_slider_id_, 0.95f, 0.95f, 1.0f, 1.0f);
        angular_speed_manual_button_id_ = window->AddButton(use_chinese_ ? "手动输入##angular" : "Manual##angular", 460, 290, [this]() {
            OpenChassisSpeedInputWindow(ChassisSpeedInputTarget::ANGULAR);
        });
        window->SetComponentSize(angular_speed_manual_button_id_, 150, 40);
        window->SetComponentTextSize(angular_speed_manual_button_id_, 18);
        window->SetComponentBgColor(angular_speed_manual_button_id_, 0.12f, 0.22f, 0.36f, 1.0f);
        window->SetComponentTextColor(angular_speed_manual_button_id_, 0.8f, 0.95f, 1.0f, 1.0f);
        angular_speed_manual_hint_text_id_ = window->AddText(use_chinese_ ? "底盘旋转速度" : "Angular Speed", 620, 298);
        window->SetComponentTextSize(angular_speed_manual_hint_text_id_, 18);
        window->SetComponentTextColor(angular_speed_manual_hint_text_id_, 0.90f, 0.92f, 1.0f, 1.0f);


        pose_mode_status_text_id_ = window->AddText(CurrentPoseModeText(), 30, 350);
        window->SetComponentTextSize(pose_mode_status_text_id_, 20);
        window->SetComponentTextColor(pose_mode_status_text_id_, 0.85f, 0.95f, 1.0f, 1.0f);

        gripper_mode_button_id_ = window->AddButton(
                use_chinese_ ? "普通夹爪" : "Gripper", 350, 340,
                [this]() { SetPoseSourceMode(PoseSourceMode::GRIPPER); });
        window->SetComponentSize(gripper_mode_button_id_, 200, 44);
        window->SetComponentTextSize(gripper_mode_button_id_, 20);
        window->SetComponentTextColor(gripper_mode_button_id_, 1.0f, 1.0f, 1.0f, 1.0f);

        hand_mode_button_id_ = window->AddButton(
                use_chinese_ ? "灵巧手" : "Hand", 570, 340,
                [this]() { SetPoseSourceMode(PoseSourceMode::HAND); });
        window->SetComponentSize(hand_mode_button_id_, 200, 44);
        window->SetComponentTextSize(hand_mode_button_id_, 20);
        window->SetComponentTextColor(hand_mode_button_id_, 1.0f, 1.0f, 1.0f, 1.0f);
        UpdatePoseModeControls();

        // 设备号显示（浅蓝灰色，22px）
        device_id_text_id_ = window->AddText(device_id_.c_str(), 30, 420);
        window->SetComponentTextSize(device_id_text_id_, 22);
        window->SetComponentTextColor(device_id_text_id_, 0.8f, 0.8f, 0.9f, 1.0f);

        // 当前 IP 地址显示（黄色，22px）
        std::string ip_display = "ROS PC IP: " + (ros_pc_ip_.empty() ? (use_chinese_ ? std::string("未设置") : std::string("Not Set")) : ros_pc_ip_);
        current_ip_text_id_ = window->AddText(ip_display.c_str(), 30, 450);
        window->SetComponentTextSize(current_ip_text_id_, 22);
        window->SetComponentTextColor(current_ip_text_id_, 1.0f, 0.85f, 0.2f, 1.0f);

        // UDP 发送统计显示（青色，20px）
        udp_stats_text_id_ = window->AddText(use_chinese_ ? "UDP：已发送=0 失败=0" : "UDP: Sent=0 Failed=0", 30, 480);
        window->SetComponentTextSize(udp_stats_text_id_, 20);
        window->SetComponentTextColor(udp_stats_text_id_, 0.0f, 0.9f, 0.9f, 1.0f);

        // 左右手相对位姿显示（放大字号，便于查看）
        relative_pose_left_text_id_ = window->AddText(use_chinese_ ? "左手  P(0.000,0.000,0.000) R(0.0,0.0,0.0,1.0)" : "Left  P(0.000,0.000,0.000) R(0.0,0.0,0.0,1.0)", 30, 510);
        window->SetComponentTextSize(relative_pose_left_text_id_, 28);
        window->SetComponentTextColor(relative_pose_left_text_id_, 0.7f, 0.7f, 0.7f, 1.0f);

        relative_pose_right_text_id_ = window->AddText(use_chinese_ ? "右手 P(0.000,0.000,0.000) R(0.0,0.0,0.0,1.0)" : "Right P(0.000,0.000,0.000) R(0.0,0.0,0.0,1.0)", 30, 560);
        window->SetComponentTextSize(relative_pose_right_text_id_, 28);
        window->SetComponentTextColor(relative_pose_right_text_id_, 0.7f, 0.7f, 0.7f, 1.0f);

        // 左右手 trigger 显示（放大字号）
        trigger_left_text_id_ = window->AddText(use_chinese_ ? "左手扳机：0.000" : "Left Trigger: 0.000", 30, 610);
        window->SetComponentTextSize(trigger_left_text_id_, 28);
        window->SetComponentTextColor(trigger_left_text_id_, 0.6f, 0.6f, 0.6f, 1.0f);

        trigger_right_text_id_ = window->AddText(use_chinese_ ? "右手扳机：0.000" : "Right Trigger: 0.000", 30, 650);
        window->SetComponentTextSize(trigger_right_text_id_, 28);
        window->SetComponentTextColor(trigger_right_text_id_, 0.6f, 0.6f, 0.6f, 1.0f);

        // 将主窗口添加到 GUI 场景
        Scene &guiScene = scenes_.at(SAMPLE_SCENE_TYPE_GUI);
        XrPosef guiPose = {{0.0f, 0.0f, 0.0f, 1.0f}, {0.5f, 0.5f, -3.0f}};
        XrVector3f guiScale = {2.3f, 1.9f, 1.0f};
        auto guiPlane = std::make_shared<GuiPlane>(guiPose, guiScale, window);
        guiScene.AddObject(guiPlane);
    }

    // ========================================
    // 场景对象示例函数 (Scene Object Examples)
    // 以下函数为示例代码，当前未被调用
    // ========================================

    /**
     * @brief 添加天空盒到环境场景（示例代码，未使用）
     */
    void AddSkybox() {
        Scene &customScene = scenes_.at(SAMPLE_SCENE_TYPE_ENVIRONMENT);
        auto skybox = std::make_shared<PVRSampleFW::SkyBox>();

        // 加载天空盒纹理（6个面）
        auto rightBuffer = LoadFileFromAsset("skybox/BrownStudio2k/px.png");
        skybox->SetRightTexture(rightBuffer);
        auto leftBuffer = LoadFileFromAsset("skybox/BrownStudio2k/nx.png");
        skybox->SetLeftTexture(leftBuffer);
        auto topBuffer = LoadFileFromAsset("skybox/BrownStudio2k/py.png");
        skybox->SetTopTexture(topBuffer);
        auto bottomBuffer = LoadFileFromAsset("skybox/BrownStudio2k/ny.png");
        skybox->SetBottomTexture(bottomBuffer);
        auto frontBuffer = LoadFileFromAsset("skybox/BrownStudio2k/pz.png");
        skybox->SetFrontTexture(frontBuffer);
        auto backBuffer = LoadFileFromAsset("skybox/BrownStudio2k/nz.png");
        skybox->SetBackTexture(backBuffer);

        skybox->GLLoadCubeMapTexture();
        customScene.AddObject(skybox);
    }

    /**
     * @brief 添加简单网格模型到自定义场景（示例代码，未使用）
     */
    void AddSimpleMesh() {
        Scene &customScene = scenes_.at(SAMPLE_SCENE_TYPE_CUSTOM);

        // 设置位置和缩放
        XrPosef meshLocation = {{0.0f, 0.0f, 0.0f, 1.0f}, {1.0f, -1.0f, -1.0f}};
        XrVector3f meshScale = {0.5f, 0.5f, 0.5f};
        auto mesh = std::make_shared<PVRSampleFW::Mesh>(meshLocation, meshScale);

        // 定义顶点（一个角落形状的网格）
        std::vector<XrVector3f> vertices = {
                RTB, RBB, RBF, RTB, RBF, RTF,  // 右侧面
                LBB, LBF, RBF, LBB, RBF, RBB,  // 底面
                LBB, RBB, RTB, LBB, RTB, LTB,  // 后面
        };

        // 定义索引
        std::vector<uint32_t> indices = {
                0,  1,  2,  3,  4,  5,   // 右侧面
                6,  7,  8,  9,  10, 11,  // 底面
                12, 13, 14, 15, 16, 17,  // 后面
        };

        // 设置颜色
        XrColor4f colorRgb = {XrColorGreen.r, XrColorGreen.g, XrColorGreen.b, 1.0f};
        mesh->BuildObject(vertices, indices, colorRgb);
        mesh->SetMovable(true);
        customScene.AddObject(mesh);
    }

    /**
     * @brief 加载 GLTF 模型到自定义场景（示例代码，未使用）
     */
    void SetupGltfModel() {
        Scene &customScene = scenes_.at(SAMPLE_SCENE_TYPE_CUSTOM);

        // 设置位置和缩放
        XrPosef meshLocation = {{0.0f, -0.259f, 0.0f, 0.966f}, {1.0f, 1.0f, -1.0f}};
        XrVector3f meshScale = {0.1f, 0.1f, 0.1f};
        gltf_model_obj_ = std::make_shared<PVRSampleFW::GltfModel>(meshLocation, meshScale);

        // 从 Asset 加载 GLTF 模型
        auto make_model_builder_ = [this]() -> Gltf::ModelBuilder {
            auto modelData = this->LoadFileFromAsset("gltfModel/MetalRoughSpheres.glb");
            return Gltf::ModelBuilder(LoadGLTF(modelData));
        };

        gltf_model_obj_->SetBuilderFunction(make_model_builder_, true);
        check_and_load_to_gpu_ = gltf_model_obj_->BuildObject(graphics_plugin_->GetPbrResources());
        customScene.AddObject(gltf_model_obj_);
    }

    // ========================================
    // 设备序列号获取 (Device Serial Number)
    // ========================================

    /**
     * @brief 获取 PICO 设备的真实硬件序列号
     *
     * 按优先级依次尝试读取以下系统属性：
     * 1. ro.serialno           - 标准设备序列号（最优先）
     * 2. ro.boot.serialno      - Boot 序列号
     * 3. ro.product.device + ro.build.display.id - 设备名称+构建ID组合
     * 4. ro.product.model      - 设备型号（最后备选）
     *
     * @return std::string 格式为 "PICO-{序列号}"，失败则返回 "PICO-UNKNOWN"
     */
    std::string GetDeviceSerialNumber() {
        char serial[PROP_VALUE_MAX] = {0};
        int len = 0;

        // 优先级1：标准设备序列号
        len = __system_property_get("ro.serialno", serial);
        if (len > 0 && serial[0] != '\0') {
            return "PICO-" + std::string(serial);
        }

        // 优先级2：Boot 序列号
        len = __system_property_get("ro.boot.serialno", serial);
        if (len > 0 && serial[0] != '\0') {
            return "PICO-" + std::string(serial);
        }

        // 优先级3：设备名称 + Build ID 组合
        len = __system_property_get("ro.product.device", serial);
        if (len > 0) {
            std::string device_name = serial;
            len = __system_property_get("ro.build.display.id", serial);
            if (len > 0) {
                return "PICO-" + device_name + "-" + std::string(serial);
            }
        }

        // 优先级4：设备型号
        len = __system_property_get("ro.product.model", serial);
        if (len > 0) {
            return "PICO-" + std::string(serial);
        }

        // 所有方法都失败，返回默认值
        PLOGE("Failed to get device serial number, using default");
        return "PICO-UNKNOWN";
    }

private:
    // ========================================
    // 成员变量 (Member Variables)
    // ========================================

    // 随机数生成器（示例代码使用）
    RandomGenerator random_generator_;

    // 手柄对象 ID
    int64_t controller_ids_[Side::COUNT] = {-1, -1};  ///< 手柄方块对象 ID（左/右）
    int64_t aim_ids_[Side::COUNT] = {-1, -1};         ///< 手柄坐标轴对象 ID（左/右）

    // GLTF 模型相关（示例代码使用）
    std::shared_ptr<GltfModel> gltf_model_obj_;
    std::function<void()> check_and_load_to_gpu_;

    // GUI 相关变量
    std::shared_ptr<GuiWindow> main_window_;          ///< 主窗口指针
    bool use_chinese_ = true;                         ///< 是否使用中文
    int language_toggle_button_id_ = -1;              ///< 语言切换按钮组件 ID
    int ip_button_id_ = -1;                           ///< IP 配置按钮组件 ID
    int linear_speed_slider_id_ = -1;                 ///< 底盘平移速度滑动条组件 ID
    int angular_speed_slider_id_ = -1;                ///< 底盘旋转速度滑动条组件 ID
    int linear_speed_manual_button_id_ = -1;          ///< 底盘平移速度手动输入按钮 ID
    int angular_speed_manual_button_id_ = -1;         ///< 底盘旋转速度手动输入按钮 ID
    int linear_speed_manual_hint_text_id_ = -1;       ///< 平移速度手动输入说明文字 ID
    int angular_speed_manual_hint_text_id_ = -1;      ///< 旋转速度手动输入说明文字 ID
    int device_id_text_id_ = -1;                       ///< 设备号文字组件 ID
    int current_ip_text_id_ = -1;                      ///< 当前 IP 文字组件 ID
    int udp_stats_text_id_ = -1;                       ///< UDP统计文字组件 ID
    int pose_mode_status_text_id_ = -1;                ///< 当前末端模式文字组件 ID
    int gripper_mode_button_id_ = -1;                  ///< 普通夹爪模式按钮 ID
    int hand_mode_button_id_ = -1;                     ///< 灵巧手模式按钮 ID
    int relative_pose_left_text_id_ = -1;              ///< 左手相对位姿文字组件 ID
    int relative_pose_right_text_id_ = -1;             ///< 右手相对位姿文字组件 ID
    int trigger_left_text_id_ = -1;                    ///< 左手 trigger 值文字组件 ID
    int trigger_right_text_id_ = -1;                   ///< 右手 trigger 值文字组件 ID
    int video_panel_button_id_ = -1;                   ///< 主界面打开视频按钮 ID
    int video_title_text_id_ = -1;                     ///< 视频栏标题文字 ID
    int video_status_text_id_ = -1;                    ///< 视频栏状态文字 ID
    int left_hand_video_button_id_ = -1;                ///< 左手视频显示按钮 ID
    int right_hand_video_button_id_ = -1;               ///< 右手视频显示按钮 ID
    int head_video_flip_vertical_button_id_ = -1;
    int head_video_flip_horizontal_button_id_ = -1;
    int left_hand_flip_vertical_button_id_ = -1;
    int left_hand_flip_horizontal_button_id_ = -1;
    int right_hand_flip_vertical_button_id_ = -1;
    int right_hand_flip_horizontal_button_id_ = -1;
    int video_follow_button_id_ = -1;                  ///< 视频跟随按钮 ID
    int fullscreen_video_exit_button_id_ = -1;         ///< 3D 全屏视频退出按钮 ID
    float chassis_linear_speed_setting_ = 0.3f;        ///< 底盘平移速度上限 (m/s)
    float chassis_angular_speed_setting_ = 0.3f;       ///< 底盘旋转速度上限 (rad/s)

    std::shared_ptr<PVRSampleFW::VideoPlane> video_plane_;  ///< PC 视频 2D 平面
    std::shared_ptr<PVRSampleFW::VideoPlane> left_hand_video_plane_;
    std::shared_ptr<PVRSampleFW::VideoPlane> right_hand_video_plane_;
    std::shared_ptr<GuiWindow> left_hand_status_window_;
    std::shared_ptr<GuiWindow> right_hand_status_window_;
    std::shared_ptr<GuiPlane> left_hand_status_plane_;
    std::shared_ptr<GuiPlane> right_hand_status_plane_;
    std::shared_ptr<GuiWindow> video_control_window_;       ///< 视频控制栏窗口
    std::shared_ptr<GuiWindow> fullscreen_video_exit_window_; ///< 3D 全屏视频退出按钮窗口
    std::shared_ptr<GuiPlane> fullscreen_video_exit_plane_; ///< 跟随头部的 3D 退出按钮平面
    std::shared_ptr<GuiWindow> video_mode_window_;          ///< 视频 2D/3D 模式选择窗口
    StereoVideoManager stereo_video_manager_;               ///< 视频流管理器（支持单目/双目）
    bool enable_stereo_ = false;                            ///< 是否启用双目模式
    bool stereo_side_by_side_transport_ = true;             ///< true 表示单路左右拼接双目流
    float stereo_fullscreen_scale_x_ = 0.60f;
    float stereo_fullscreen_scale_y_ = 0.60f;
    float stereo_fullscreen_offset_x_ = 0.0f;
    float stereo_fullscreen_offset_y_ = 0.0f;
    bool stereo_fullscreen_preserve_aspect_ = true;
    bool stereo_fullscreen_debug_border_ = false;
    int video_left_port_ = 5600;                            ///< 左眼视频端口
    int video_right_port_ = 5601;                           ///< 右眼视频端口
    int video_mono_port_ = 5600;                            ///< 单目视频端口
    int video_side_by_side_port_ = 5603;                    ///< SBS 双目视频端口
    std::unique_ptr<MonoVideoRenderer> left_hand_video_renderer_;
    std::unique_ptr<MonoVideoRenderer> right_hand_video_renderer_;
    bool hand_video_enabled_ = false;
    bool left_hand_video_enabled_ = false;
    bool right_hand_video_enabled_ = false;
    bool pending_hand_video_start_ = false;
    bool pending_hand_video_stop_ = false;
    VideoStreamClient video_stream_client_;                 ///< PC 视频流客户端（已弃用，保留兼容）
    uint32_t video_texture_id_ = 0;                         ///< 视频 2D 纹理 ID
    uint32_t video_surface_texture_id_ = 0;                 ///< SurfaceTexture OES 纹理 ID（单目/左眼）
    uint32_t video_surface_texture_id_right_ = 0;           ///< SurfaceTexture OES 纹理 ID（右眼）
    uint32_t video_blit_program_ = 0;                       ///< OES 到 2D 拷贝 program
    uint32_t video_blit_vao_ = 0;                           ///< OES 到 2D 拷贝 VAO
    uint32_t video_blit_vbo_ = 0;                           ///< OES 到 2D 拷贝 VBO
    uint32_t video_blit_fbo_ = 0;                           ///< OES 到 2D 拷贝 FBO
    int video_texture_width_ = 0;                           ///< 视频纹理宽度
    int video_texture_height_ = 0;                          ///< 视频纹理高度
    bool video_panel_open_ = false;                         ///< 视频面板是否打开
    bool video_stream_client_started_ = false;              ///< 视频线程是否已启动
    bool pending_video_client_start_ = false;               ///< 下帧启动视频客户端
    bool pending_video_client_stop_ = false;                ///< 下帧停止视频客户端
    bool video_follow_head_ = false;                        ///< 视频面板是否跟随头显
    bool video_panel_pending_center_snap_ = false;          ///< 是否需要吸附到头显前方
    int video_mode_plane_id_ = -1;                          ///< 视频模式选择窗口平面对象 ID
    int video_mode_hint_text_id_ = -1;                      ///< 视频模式选择说明文字 ID
    int video_mode_2d_button_id_ = -1;                      ///< 2D 模式按钮 ID
    int video_mode_3d_button_id_ = -1;                      ///< 3D 模式按钮 ID
    int video_mode_cancel_button_id_ = -1;                  ///< 视频模式取消按钮 ID
    int requested_video_width_ = 1280;                      ///< 请求视频宽度
    int requested_video_height_ = 720;                      ///< 请求视频高度
    jobject video_surface_texture_obj_ = nullptr;           ///< Java SurfaceTexture 全局引用（单目/左眼）
    jobject video_surface_texture_obj_right_ = nullptr;     ///< Java SurfaceTexture 全局引用（右眼）
    jobject video_surface_obj_ = nullptr;                   ///< Java Surface 全局引用（单目/左眼）
    jobject video_surface_obj_right_ = nullptr;             ///< Java Surface 全局引用（右眼）
    ANativeWindow* video_decoder_window_ = nullptr;         ///< MediaCodec 输出窗口（单目/左眼）
    ANativeWindow* video_decoder_window_right_ = nullptr;   ///< MediaCodec 输出窗口（右眼）
    bool video_surface_texture_attached_ = false;           ///< SurfaceTexture 是否已绑定 GL（单目/左眼）
    bool video_surface_texture_attached_right_ = false;     ///< SurfaceTexture 是否已绑定 GL（右眼）

    // IP 配置窗口相关变量
    std::shared_ptr<GuiWindow> ip_window_;             ///< IP 配置窗口指针
    int ip_subtitle_id_ = -1;                          ///< IP 窗口副标题组件 ID
    int ip_confirm_button_id_ = -1;                    ///< IP 确认按钮组件 ID
    int ip_clear_button_id_ = -1;                      ///< IP 清除按钮组件 ID
    int ip_cancel_button_id_ = -1;                     ///< IP 取消按钮组件 ID
    int ip_input_id_ = -1;                             ///< IP 输入框文字组件 ID
    int ip_status_text_id_ = -1;                       ///< 状态提示文字组件 ID
    bool ip_confirmed_ = false;                        ///< IP 是否已确认
    int ip_plane_id_ = -1;                             ///< IP 窗口平面对象 ID
    std::string ros_pc_ip_{"192.0.2.1"};              ///< ROS PC 的示例默认 IP 地址
    std::string ip_storage_path_;                      ///< IP 存储文件路径
    std::string ip_edit_buffer_;                       ///< IP 编辑缓冲区

    // 底盘速度手动输入窗口相关变量
    std::shared_ptr<GuiWindow> speed_input_window_;    ///< 底盘速度手动输入窗口指针
    int speed_input_plane_id_ = -1;                    ///< 底盘速度输入窗口平面对象 ID
    int speed_input_subtitle_id_ = -1;                 ///< 底盘速度输入副标题组件 ID
    int speed_input_value_id_ = -1;                    ///< 底盘速度输入文本组件 ID
    int speed_input_status_text_id_ = -1;              ///< 底盘速度输入状态文本组件 ID
    int speed_input_confirm_button_id_ = -1;           ///< 底盘速度输入确认按钮组件 ID
    int speed_input_clear_button_id_ = -1;             ///< 底盘速度输入清空按钮组件 ID
    int speed_input_cancel_button_id_ = -1;            ///< 底盘速度输入取消按钮组件 ID
    ChassisSpeedInputTarget speed_input_target_{ChassisSpeedInputTarget::LINEAR};
    ChassisSpeedInputStatus speed_input_status_{ChassisSpeedInputStatus::NONE};
    std::string speed_input_buffer_;                   ///< 底盘速度输入缓冲区

    // 设备标识
    std::string device_id_;                            ///< PICO 设备号（硬件序列号）

    // ========================================
    // 体感追踪相关变量 (Body Tracking)
    // ========================================
    std::shared_ptr<PVRSampleFW::BDBodyTracking> bd_body_tracking_;  ///< Body Tracking 扩展引用

    // ========================================
    // 增量追踪相关变量 (Incremental Tracking)
    // ========================================

    PoseSourceMode pose_source_mode_ = PoseSourceMode::GRIPPER;
    bool is_tracking_[Side::COUNT] = {false, false};   ///< 是否正在追踪增量运动（左/右手）
    XrPosef reference_pose_[Side::COUNT];              ///< 握把按下时记录的参考姿态（用于相对计算）
    float last_grip_value_[Side::COUNT] = {0.0f, 0.0f}; ///< 上一帧握把值（边沿检测）
    bool head_control_enabled_ = false;                ///< B 键切换的头部跟随状态
    bool last_button_b_pressed_ = false;               ///< B 键上一帧物理按下状态
    int pending_haptic_pulses_[Side::COUNT] = {0, 0};  ///< 待发送的震动脉冲数
    float pending_haptic_amplitudes_[Side::COUNT] = {0.0f, 0.0f};  ///< 待发送震动强度
    int pending_haptic_interval_ms_[Side::COUNT] = {180, 180};  ///< 连续震动脉冲间隔
    std::chrono::steady_clock::time_point next_haptic_pulse_time_[Side::COUNT];  ///< 下次震动时间

    /// 最近一次的增量数据（用于GUI显示）
    XrVector3f last_delta_position_[Side::COUNT] = {{0.0f, 0.0f, 0.0f}, {0.0f, 0.0f, 0.0f}};
    XrQuaternionf last_delta_rotation_[Side::COUNT] = {{0.0f, 0.0f, 0.0f, 1.0f}, {0.0f, 0.0f, 0.0f, 1.0f}};
};

// ============================================================================
// Android 主入口函数 (Android Main Entry Point)
// ============================================================================

/**
 * @brief Android 应用主入口函数
 *
 * @param app Android 应用结构体指针
 */
void android_main(struct android_app *app) {
    PLOGI("BasicDemo android_main()");

    // 创建配置对象
    auto config = std::make_shared<Configurations>();

    // 创建 BasicDemo 实例并运行
    auto program = std::make_shared<BasicDemo>(config);
    program->Run(app);
}
