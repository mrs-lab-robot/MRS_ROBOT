#include "RosIpConfiguration.h"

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
    const RosIpSelection stored =
            SelectRosPcIp("192.168.0.110", "  10.42.0.7\r\n");
    Expect(stored.ip == "10.42.0.7", "valid stored IP must override asset IP");
    Expect(stored.source == RosIpSource::Stored,
           "valid stored IP must report stored source");

    const RosIpSelection empty = SelectRosPcIp("192.168.0.110", " \t\r\n");
    Expect(empty.ip == "192.168.0.110", "empty stored IP must fall back to asset IP");
    Expect(empty.source == RosIpSource::AssetStoredEmpty,
           "empty stored IP must report asset fallback source");

    const RosIpSelection invalid = SelectRosPcIp("192.168.0.110", "999.2.3.4");
    Expect(invalid.ip == "192.168.0.110", "invalid stored IP must fall back to asset IP");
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
                SelectRosPcIp("192.168.0.110", malformed_ip);
        Expect(malformed.ip == "192.168.0.110",
               "malformed stored IP must fall back to asset IP");
        Expect(malformed.source == RosIpSource::AssetStoredInvalid,
               "malformed stored IP must report invalid stored source");
    }
    Expect(!IsValidRosPcIPv4("1.2.3.4 "),
           "raw IPv4 validation must reject trailing whitespace");

    const VideoReconnectPlan changed =
            PlanVideoReconnect("192.168.0.110", "10.42.0.7", true, true, false);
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
