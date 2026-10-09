#include "RosIpConfiguration.h"

#include <arpa/inet.h>

namespace {

std::string Trim(const std::string& value) {
    const std::size_t start = value.find_first_not_of(" \t\r\n");
    if (start == std::string::npos) {
        return {};
    }
    const std::size_t end = value.find_last_not_of(" \t\r\n");
    return value.substr(start, end - start + 1);
}

}  // namespace

bool IsValidRosPcIPv4(const std::string& ip) {
    in_addr address{};
    return ::inet_pton(AF_INET, ip.c_str(), &address) == 1;
}

RosIpSelection SelectRosPcIp(const std::string& asset_ip,
                             const std::string& stored_ip) {
    const std::string trimmed_stored_ip = Trim(stored_ip);
    if (IsValidRosPcIPv4(trimmed_stored_ip)) {
        return {trimmed_stored_ip, RosIpSource::Stored};
    }

    return {Trim(asset_ip), trimmed_stored_ip.empty()
                                    ? RosIpSource::AssetStoredEmpty
                                    : RosIpSource::AssetStoredInvalid};
}

VideoReconnectPlan PlanVideoReconnect(const std::string& current_ip,
                                      const std::string& new_ip,
                                      bool video_panel_open,
                                      bool left_hand_video_enabled,
                                      bool right_hand_video_enabled) {
    if (Trim(current_ip) == Trim(new_ip)) {
        return {};
    }

    return {
            video_panel_open,
            video_panel_open && left_hand_video_enabled,
            video_panel_open && right_hand_video_enabled,
    };
}
