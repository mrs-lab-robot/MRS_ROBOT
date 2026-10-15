#include "RosIpConfiguration.h"
#include "VideoConfig.h"

#include <cstdlib>
#include <iostream>
#include <string>

namespace {

void Expect(bool condition, const char* message) {
    if (!condition) {
        std::cerr << "FAIL: " << message << '\n';
        std::exit(1);
    }
}

}  // namespace

int main() {
    const std::string asset_default = "192.0.2.1";
    const VideoConfig default_config;
    Expect(default_config.ros_host == asset_default,
           "sample default ROS host must use a documentation-only address");

    const RosIpSelection stored =
            SelectRosPcIp(asset_default, "  10.42.0.7\r\n");
    Expect(stored.ip == "10.42.0.7", "valid stored IP must override asset IP");
    Expect(stored.source == RosIpSource::Stored,
           "valid stored IP must report stored source");

    const RosIpSelection empty = SelectRosPcIp(asset_default, " \t\r\n");
    Expect(empty.ip == asset_default, "empty stored IP must fall back to asset IP");
    Expect(empty.source == RosIpSource::AssetStoredEmpty,
           "empty stored IP must report asset fallback source");

    const RosIpSelection invalid = SelectRosPcIp(asset_default, "999.2.3.4");
    Expect(invalid.ip == asset_default, "invalid stored IP must fall back to asset IP");
    Expect(invalid.source == RosIpSource::AssetStoredInvalid,
           "invalid stored IP must report asset fallback source");

    const char* malformed_ips[] = {
            "+1.2.3.4",
            "-1.2.3.4",
            "1. 2.3.4",
            "1.2. 3.4",
            "1.2.3. 4",
    };
    for (const char* malformed_ip : malformed_ips) {
        Expect(!IsValidRosPcIPv4(malformed_ip),
               "IPv4 validation must reject signs and whitespace inside an address");
        const RosIpSelection malformed =
                SelectRosPcIp(asset_default, malformed_ip);
        Expect(malformed.ip == asset_default,
               "malformed stored IP must fall back to asset IP");
        Expect(malformed.source == RosIpSource::AssetStoredInvalid,
               "malformed stored IP must report invalid stored source");
    }
    Expect(!IsValidRosPcIPv4("1.2.3.4 "),
           "raw IPv4 validation must reject trailing whitespace");

    const VideoReconnectPlan changed =
            PlanVideoReconnect(asset_default, "10.42.0.7", true, true, false);
    Expect(changed.restart_main, "changed IP must restart an open main video panel");
    Expect(changed.restart_left_hand,
           "changed IP must restart an enabled left-hand video");
    Expect(!changed.restart_right_hand,
           "changed IP must not start a disabled right-hand video");

    const VideoReconnectPlan unchanged =
            PlanVideoReconnect("10.42.0.7", "10.42.0.7", true, true, true);
    Expect(!unchanged.restart_main && !unchanged.restart_left_hand &&
                   !unchanged.restart_right_hand,
           "unchanged IP must not restart any video stream");

    std::cout << "PASS: ros_ip_configuration_test\n";
    return 0;
}
