#ifndef PICONATIVEOPENXRSAMPLES_VIDEOPLANE_H
#define PICONATIVEOPENXRSAMPLES_VIDEOPLANE_H

#include "Object.h"

namespace PVRSampleFW {
    class VideoPlane : public Object {
    public:
        VideoPlane(const XrPosef& pose, const XrVector3f& scale);

        void SetTextureId(uint32_t texture_id);
        void SetStereoMode(bool enabled);
        bool IsStereoMode() const;
        void SetFlipVertical(bool enabled);
        bool IsFlipVertical() const;
        void SetFlipHorizontal(bool enabled);
        bool IsFlipHorizontal() const;
        uint32_t GetColorTexId() const override;
        XrVector2f GetTexCoordScale(bool right_eye) const override;
        XrVector2f GetTexCoordOffset(bool right_eye) const override;

    private:
        void BuildObject();

        uint32_t texture_id_{0};
        bool stereo_mode_{false};
        bool flip_vertical_{false};
        bool flip_horizontal_{false};
    };
}  // namespace PVRSampleFW

#endif  // PICONATIVEOPENXRSAMPLES_VIDEOPLANE_H
