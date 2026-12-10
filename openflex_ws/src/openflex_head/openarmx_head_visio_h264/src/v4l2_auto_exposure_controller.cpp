#include <fcntl.h>
#include <linux/videodev2.h>
#include <sys/ioctl.h>
#include <unistd.h>

#include <algorithm>
#include <cerrno>
#include <chrono>
#include <cmath>
#include <cstdint>
#include <cstring>
#include <mutex>
#include <string>
#include <vector>

#include <opencv2/imgcodecs.hpp>
#include <opencv2/imgproc.hpp>
#include <rclcpp/rclcpp.hpp>
#include <rcl_interfaces/msg/set_parameters_result.hpp>
#include <sensor_msgs/msg/compressed_image.hpp>
#include <sensor_msgs/msg/image.hpp>

namespace {

int xioctl(int fd, unsigned long request, void* arg) {
  int result = 0;
  do {
    result = ::ioctl(fd, request, arg);
  } while (result == -1 && errno == EINTR);
  return result;
}

int get_control(int fd, std::uint32_t id, int fallback) {
  v4l2_control control{};
  control.id = id;
  if (xioctl(fd, VIDIOC_G_CTRL, &control) < 0) {
    return fallback;
  }
  return control.value;
}

bool set_control(int fd, std::uint32_t id, int value) {
  v4l2_control control{};
  control.id = id;
  control.value = value;
  return xioctl(fd, VIDIOC_S_CTRL, &control) == 0;
}

void constrain_control_range(int fd, std::uint32_t id, int& minimum, int& maximum) {
  v4l2_queryctrl query{};
  query.id = id;
  if (xioctl(fd, VIDIOC_QUERYCTRL, &query) < 0 || (query.flags & V4L2_CTRL_FLAG_DISABLED)) {
    throw std::runtime_error("Camera does not expose a required exposure/gain control");
  }
  minimum = std::max(minimum, query.minimum);
  maximum = std::min(maximum, query.maximum);
  if (minimum > maximum) {
    throw std::runtime_error("Configured exposure/gain range is outside camera limits");
  }
}

}  // namespace

class V4L2AutoExposureController : public rclcpp::Node {
public:
  V4L2AutoExposureController() : Node("v4l2_auto_exposure_controller") {
    video_device_ = declare_parameter<std::string>("video_device", "/dev/video0");
    image_topic_ = declare_parameter<std::string>("image_topic", "/image_raw");
    compressed_image_topic_ =
        declare_parameter<std::string>("compressed_image_topic", "/image_raw/compressed");
    prefer_compressed_image_ = declare_parameter<bool>("prefer_compressed_image", true);
    enabled_ = declare_parameter<bool>("enabled", false);
    target_luma_ = declare_parameter<double>("target_luma", 90.0);
    deadband_luma_ = declare_parameter<double>("deadband_luma", 8.0);
    min_exposure_ = declare_parameter<int>("min_exposure", 60);
    max_exposure_ = declare_parameter<int>("max_exposure", 360);
    min_gain_ = declare_parameter<int>("min_gain", 0);
    max_gain_ = declare_parameter<int>("max_gain", 96);
    exposure_step_ = declare_parameter<int>("exposure_step", 12);
    gain_step_ = declare_parameter<int>("gain_step", 8);
    update_interval_ = declare_parameter<double>("update_interval", 0.5);
    startup_auto_seconds_ = declare_parameter<double>("startup_auto_seconds", 1.5);
    set_sharpness_ = declare_parameter<int>("set_sharpness", 1);
    power_line_frequency_ = declare_parameter<int>("power_line_frequency", 1);
    side_by_side_ = declare_parameter<bool>("side_by_side", false);
    camera_fps_ = declare_parameter<double>("camera_fps", 0.0);
    max_white_fraction_ = declare_parameter<double>("max_white_fraction", 0.03);
    control_gain_ = declare_parameter<bool>("control_gain", true);
    exposure_mode_ = declare_parameter<std::string>("exposure_mode", "auto");
    fixed_exposure_ = declare_parameter<int>("fixed_exposure", 80);
    declare_parameter<int>("current_exposure", 0);

    if (!enabled_) {
      RCLCPP_INFO(get_logger(), "V4L2 auto exposure controller disabled");
      return;
    }

    fd_ = ::open(video_device_.c_str(), O_RDWR | O_NONBLOCK);
    if (fd_ < 0) {
      throw std::runtime_error("Failed to open " + video_device_ + ": " + std::strerror(errno));
    }

    if (camera_fps_ > 0.0) {
      // V4L2 exposure values are in 100 us units; do not exceed one frame.
      max_exposure_ = std::min(max_exposure_, static_cast<int>(10000.0 / camera_fps_));
    }
    hardware_min_exposure_ = 0;
    hardware_max_exposure_ = camera_fps_ > 0.0 ? static_cast<int>(10000.0 / camera_fps_) : 10000;
    constrain_control_range(fd_, V4L2_CID_EXPOSURE_ABSOLUTE,
                            hardware_min_exposure_, hardware_max_exposure_);
    declare_parameter<int>("hardware_min_exposure", hardware_min_exposure_);
    declare_parameter<int>("hardware_max_exposure", hardware_max_exposure_);
    constrain_control_range(fd_, V4L2_CID_EXPOSURE_ABSOLUTE, min_exposure_, max_exposure_);
    if (control_gain_) {
      constrain_control_range(fd_, V4L2_CID_GAIN, min_gain_, max_gain_);
    }

    if ((exposure_mode_ != "auto" && exposure_mode_ != "fixed") ||
        fixed_exposure_ < hardware_min_exposure_ || fixed_exposure_ > hardware_max_exposure_) {
      throw std::runtime_error("Invalid initial exposure mode or fixed exposure time");
    }
    target_callback_ = add_on_set_parameters_callback(
        std::bind(&V4L2AutoExposureController::update_parameters, this, std::placeholders::_1));

    set_control(fd_, V4L2_CID_SHARPNESS, set_sharpness_);
    set_control(fd_, V4L2_CID_POWER_LINE_FREQUENCY, power_line_frequency_);
    set_control(fd_, V4L2_CID_EXPOSURE_AUTO, V4L2_EXPOSURE_APERTURE_PRIORITY);
    startup_until_ = now() + rclcpp::Duration::from_seconds(startup_auto_seconds_);
    if (exposure_mode_ == "fixed") {
      if (!set_control(fd_, V4L2_CID_EXPOSURE_AUTO, V4L2_EXPOSURE_MANUAL) ||
          !set_control(fd_, V4L2_CID_EXPOSURE_ABSOLUTE, fixed_exposure_)) {
        throw std::runtime_error("Camera rejected fixed exposure");
      }
      manual_mode_ = true;
      exposure_ = fixed_exposure_;
    }
    publish_current_exposure();

    if (prefer_compressed_image_) {
      compressed_subscription_ = create_subscription<sensor_msgs::msg::CompressedImage>(
          compressed_image_topic_, rclcpp::QoS(1).best_effort().keep_last(1),
          std::bind(&V4L2AutoExposureController::compressed_callback, this, std::placeholders::_1));
    } else {
      image_subscription_ = create_subscription<sensor_msgs::msg::Image>(
          image_topic_, rclcpp::QoS(1).best_effort().keep_last(1),
          std::bind(&V4L2AutoExposureController::image_callback, this, std::placeholders::_1));
    }

    RCLCPP_INFO(get_logger(),
                "V4L2 auto exposure controller started: device=%s target_luma=%.1f "
                "exposure=[%d,%d] gain=[%d,%d] control_gain=%s",
                video_device_.c_str(), target_luma_, min_exposure_, max_exposure_,
                min_gain_, max_gain_, control_gain_ ? "true" : "false");
  }

  ~V4L2AutoExposureController() override {
    if (fd_ >= 0) {
      ::close(fd_);
      fd_ = -1;
    }
  }

private:
  rcl_interfaces::msg::SetParametersResult update_parameters(
      const std::vector<rclcpp::Parameter>& parameters) {
    rcl_interfaces::msg::SetParametersResult result;
    result.successful = false;
    result.reason = "Invalid exposure setting or range";
    auto mode = exposure_mode_;
    auto target = target_luma_;
    std::int64_t minimum = min_exposure_, maximum = max_exposure_;
    std::int64_t fixed = fixed_exposure_, step = exposure_step_;
    double interval = update_interval_;
    for (const auto& parameter : parameters) {
      const auto& name = parameter.get_name();
      if (name == "exposure_mode") {
        if (parameter.get_type() != rclcpp::ParameterType::PARAMETER_STRING) return result;
        mode = parameter.as_string();
      } else if (name == "target_luma" || name == "update_interval") {
        if (parameter.get_type() != rclcpp::ParameterType::PARAMETER_DOUBLE) return result;
        if (name == "target_luma") target = parameter.as_double();
        else interval = parameter.as_double();
      } else if (name == "min_exposure" || name == "max_exposure" ||
                 name == "fixed_exposure" || name == "exposure_step") {
        if (parameter.get_type() != rclcpp::ParameterType::PARAMETER_INTEGER) return result;
        if (name == "min_exposure") minimum = parameter.as_int();
        else if (name == "max_exposure") maximum = parameter.as_int();
        else if (name == "fixed_exposure") fixed = parameter.as_int();
        else step = parameter.as_int();
      }
    }
    if ((mode != "auto" && mode != "fixed") || !std::isfinite(target) || target < 40 || target > 160 ||
        !std::isfinite(interval) || interval < 0.1 || interval > 2.0 || step < 1 || step > 20 ||
        minimum < hardware_min_exposure_ || maximum > hardware_max_exposure_ || minimum >= maximum ||
        fixed < hardware_min_exposure_ || fixed > hardware_max_exposure_) return result;
    const bool fixed_changed = mode == "fixed" &&
        (mode != exposure_mode_ || fixed != fixed_exposure_);
    const int next_exposure = mode == "fixed" ? static_cast<int>(fixed) :
        std::clamp(exposure_, static_cast<int>(minimum), static_cast<int>(maximum));
    if (fixed_changed || (manual_mode_ && next_exposure != exposure_)) {
      if (!set_control(fd_, V4L2_CID_EXPOSURE_AUTO, V4L2_EXPOSURE_MANUAL) ||
          !set_control(fd_, V4L2_CID_EXPOSURE_ABSOLUTE, next_exposure)) {
        result.reason = "Camera rejected exposure setting";
        return result;
      }
      manual_mode_ = true;
      exposure_ = next_exposure;
    }
    exposure_mode_ = mode;
    target_luma_ = target;
    min_exposure_ = static_cast<int>(minimum);
    max_exposure_ = static_cast<int>(maximum);
    fixed_exposure_ = static_cast<int>(fixed);
    exposure_step_ = static_cast<int>(step);
    update_interval_ = interval;
    result.successful = true;
    result.reason.clear();
    return result;
  }

  void publish_current_exposure() {
    const int actual = get_control(fd_, V4L2_CID_EXPOSURE_ABSOLUTE, exposure_);
    if (get_parameter("current_exposure").as_int() != actual) {
      set_parameter(rclcpp::Parameter("current_exposure", actual));
    }
  }

  bool measurement_due() {
    const auto current_time = now();
    if (!enabled_ || (current_time - last_update_).seconds() < update_interval_) {
      return false;
    }
    last_update_ = current_time;
    if (exposure_mode_ == "fixed") {
      if (get_control(fd_, V4L2_CID_EXPOSURE_ABSOLUTE, fixed_exposure_) != fixed_exposure_) {
        set_control(fd_, V4L2_CID_EXPOSURE_ABSOLUTE, fixed_exposure_);
      }
      publish_current_exposure();
      return false;
    }
    return true;
  }

  void compressed_callback(const sensor_msgs::msg::CompressedImage::SharedPtr msg) {
    if (msg->data.empty() || !measurement_due()) {
      return;
    }
    cv::Mat encoded(1, static_cast<int>(msg->data.size()), CV_8UC1,
                    const_cast<std::uint8_t*>(msg->data.data()));
    cv::Mat image = cv::imdecode(encoded, cv::IMREAD_REDUCED_GRAYSCALE_4);
    if (!image.empty()) {
      process_frame(image);
    }
  }

  void image_callback(const sensor_msgs::msg::Image::SharedPtr msg) {
    if (msg->data.empty() || msg->height == 0 || msg->width == 0 || !measurement_due()) {
      return;
    }
    const int channels = static_cast<int>(msg->step / msg->width);
    if (channels < 1) {
      return;
    }
    cv::Mat image(static_cast<int>(msg->height), static_cast<int>(msg->width),
                  channels >= 3 ? CV_8UC3 : CV_8UC1,
                  const_cast<std::uint8_t*>(msg->data.data()), msg->step);
    process_frame(image);
  }

  void process_frame(const cv::Mat& image) {
    const auto current_time = now();

    cv::Mat gray;
    if (image.channels() == 1) {
      gray = image;
    } else {
      cv::cvtColor(image, gray, cv::COLOR_BGR2GRAY);
    }

    double left_luma = robust_luma(gray);
    double right_luma = left_luma;
    double white_fraction = static_cast<double>(cv::countNonZero(gray >= 245)) / gray.total();
    if (side_by_side_) {
      // The current head camera supplies right eye first, then left eye.
      const int half = gray.cols / 2;
      const cv::Mat right = gray(cv::Rect(0, 0, half, gray.rows));
      const cv::Mat left = gray(cv::Rect(half, 0, half, gray.rows));
      left_luma = robust_luma(left);
      right_luma = robust_luma(right);
      white_fraction = std::max(
          static_cast<double>(cv::countNonZero(left >= 245)) / left.total(),
          static_cast<double>(cv::countNonZero(right >= 245)) / right.total());
    }
    const double luma = std::max(left_luma, right_luma);
    if (current_time < startup_until_) {
      RCLCPP_INFO_THROTTLE(get_logger(), *get_clock(), 1000,
                           "startup auto exposure: luma=%.1f", luma);
      return;
    }

    if (!manual_mode_) {
      exposure_ = std::clamp(get_control(fd_, V4L2_CID_EXPOSURE_ABSOLUTE, 166),
                             min_exposure_, max_exposure_);
      gain_ = std::clamp(get_control(fd_, V4L2_CID_GAIN, 32), min_gain_, max_gain_);
      if (!set_control(fd_, V4L2_CID_EXPOSURE_AUTO, V4L2_EXPOSURE_MANUAL) ||
          !set_control(fd_, V4L2_CID_EXPOSURE_ABSOLUTE, exposure_) ||
          (control_gain_ && !set_control(fd_, V4L2_CID_GAIN, gain_))) {
        RCLCPP_ERROR(get_logger(), "Camera rejected managed manual exposure; restoring automatic exposure");
        set_control(fd_, V4L2_CID_EXPOSURE_AUTO, V4L2_EXPOSURE_APERTURE_PRIORITY);
        enabled_ = false;
        set_parameter(rclcpp::Parameter("enabled", false));
        return;
      }
      manual_mode_ = true;
      RCLCPP_INFO(get_logger(), "switched to managed manual exposure: exposure=%d gain=%d",
                  exposure_, gain_);
    } else {
      const int device_exposure = get_control(fd_, V4L2_CID_EXPOSURE_ABSOLUTE, exposure_);
      const int device_gain = get_control(fd_, V4L2_CID_GAIN, gain_);
      if (device_exposure < min_exposure_ || device_exposure > max_exposure_) {
        set_control(fd_, V4L2_CID_EXPOSURE_ABSOLUTE, exposure_);
      }
      if (control_gain_ && (device_gain < min_gain_ || device_gain > max_gain_)) {
        set_control(fd_, V4L2_CID_GAIN, gain_);
      }
    }

    int next_exposure = exposure_;
    int next_gain = gain_;
    const double error = white_fraction > max_white_fraction_
        ? std::min(target_luma_ - luma, -deadband_luma_ - 1.0)
        : target_luma_ - luma;

    if (std::abs(error) > deadband_luma_) {
      if (error > 0.0) {
        if (next_exposure < max_exposure_) {
          next_exposure = std::min(max_exposure_, next_exposure + exposure_step_);
        } else if (control_gain_) {
          next_gain = std::min(max_gain_, next_gain + gain_step_);
        }
      } else {
        if (control_gain_ && next_gain > min_gain_) {
          next_gain = std::max(min_gain_, next_gain - gain_step_);
        }
        if ((!control_gain_ || next_gain <= min_gain_) && next_exposure > min_exposure_) {
          next_exposure = std::max(min_exposure_, next_exposure - exposure_step_);
        }
      }
    }

    if (next_exposure != exposure_) {
      if (set_control(fd_, V4L2_CID_EXPOSURE_ABSOLUTE, next_exposure)) {
        exposure_ = next_exposure;
      }
    }
    if (control_gain_ && next_gain != gain_) {
      if (set_control(fd_, V4L2_CID_GAIN, next_gain)) {
        gain_ = next_gain;
      }
    }

    publish_current_exposure();
    RCLCPP_INFO_THROTTLE(get_logger(), *get_clock(), 2000,
                         "managed exposure: luma=%.1f target=%.1f exposure=%d gain=%d "
                         "device_exposure=%d device_gain=%d left_luma=%.1f right_luma=%.1f white=%.2f%%",
                         luma, target_luma_, exposure_, gain_,
                         get_control(fd_, V4L2_CID_EXPOSURE_ABSOLUTE, exposure_),
                         get_control(fd_, V4L2_CID_GAIN, gain_), left_luma, right_luma,
                         white_fraction * 100.0);
  }

  double robust_luma(const cv::Mat& gray) const {
    const int width = gray.cols;
    const int height = gray.rows;
    if (width <= 0 || height <= 0) {
      return 0.0;
    }

    std::vector<std::uint8_t> samples;
    samples.reserve(static_cast<std::size_t>((width / 8 + 1) * (height / 8 + 1)));
    for (int y = 0; y < height; y += 8) {
      const auto* row = gray.ptr<std::uint8_t>(y);
      for (int x = 0; x < width; x += 8) {
        samples.push_back(row[x]);
      }
    }
    if (samples.empty()) {
      return 0.0;
    }

    const auto lower_it = samples.begin() + static_cast<std::ptrdiff_t>(samples.size() * 20 / 100);
    const auto upper_it = samples.begin() + static_cast<std::ptrdiff_t>(samples.size() * 80 / 100);
    std::nth_element(samples.begin(), lower_it, samples.end());
    const auto lower = *lower_it;
    std::nth_element(samples.begin(), upper_it, samples.end());
    const auto upper = *upper_it;

    double sum = 0.0;
    int count = 0;
    for (const auto value : samples) {
      if (value >= lower && value <= upper) {
        sum += value;
        count++;
      }
    }
    return count > 0 ? sum / static_cast<double>(count) : 0.0;
  }

  std::string video_device_;
  std::string image_topic_;
  std::string compressed_image_topic_;
  bool prefer_compressed_image_ = true;
  bool enabled_ = false;
  double target_luma_ = 90.0;
  double deadband_luma_ = 8.0;
  int min_exposure_ = 60;
  int max_exposure_ = 360;
  int min_gain_ = 0;
  int max_gain_ = 96;
  int exposure_step_ = 12;
  int gain_step_ = 8;
  double update_interval_ = 0.5;
  double startup_auto_seconds_ = 1.5;
  int set_sharpness_ = 1;
  int power_line_frequency_ = 1;
  bool side_by_side_ = false;
  double camera_fps_ = 0.0;
  double max_white_fraction_ = 0.03;
  bool control_gain_ = true;
  std::string exposure_mode_ = "auto";
  int fixed_exposure_ = 80;
  int hardware_min_exposure_ = 3;
  int hardware_max_exposure_ = 166;
  rclcpp::node_interfaces::OnSetParametersCallbackHandle::SharedPtr target_callback_;

  int fd_ = -1;
  bool manual_mode_ = false;
  int exposure_ = 166;
  int gain_ = 32;
  rclcpp::Time startup_until_{0, 0, RCL_ROS_TIME};
  rclcpp::Time last_update_{0, 0, RCL_ROS_TIME};

  rclcpp::Subscription<sensor_msgs::msg::CompressedImage>::SharedPtr compressed_subscription_;
  rclcpp::Subscription<sensor_msgs::msg::Image>::SharedPtr image_subscription_;
};

int main(int argc, char* argv[]) {
  rclcpp::init(argc, argv);
  rclcpp::spin(std::make_shared<V4L2AutoExposureController>());
  rclcpp::shutdown();
  return 0;
}
