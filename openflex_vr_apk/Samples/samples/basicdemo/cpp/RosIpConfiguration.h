#ifndef ROS_IP_CONFIGURATION_H
#define ROS_IP_CONFIGURATION_H

#include <string>

enum class RosIpSource {
    Stored,
    AssetStoredEmpty,
    AssetStoredInvalid,
};

struct RosIpSelection {
    std::string ip;
    RosIpSource source;
};

struct VideoReconnectPlan {
    bool restart_main = false;
    bool restart_left_hand = false;
    bool restart_right_hand = false;
};

bool IsValidRosPcIPv4(const std::string& ip);

RosIpSelection SelectRosPcIp(const std::string& asset_ip,
                             const std::string& stored_ip);

VideoReconnectPlan PlanVideoReconnect(const std::string& current_ip,
                                      const std::string& new_ip,
                                      bool video_panel_open,
                                      bool left_hand_video_enabled,
                                      bool right_hand_video_enabled);

#endif  // ROS_IP_CONFIGURATION_H
