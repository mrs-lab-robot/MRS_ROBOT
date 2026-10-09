#include "VideoPlane.h"
#include "GuiPlane.h"

#include <cstring>

namespace {
    // Standard quad with vertically flipped UV coordinates.
    // This lets the renderer fix image orientation without a per-frame CPU memcpy.
    constexpr float VIDEO_PANEL_VERTICES[] = {
            -0.5f, -0.5f, 0.0f, 0.0f, 1.0f, 0.0f, 1.0f,
             0.5f, -0.5f, 0.0f, 1.0f, 1.0f, 0.0f, 1.0f,
             0.5f,  0.5f, 0.0f, 1.0f, 0.0f, 0.0f, 1.0f,
            -0.5f,  0.5f, 0.0f, 0.0f, 0.0f, 0.0f, 1.0f,
    };
}

namespace PVRSampleFW {
    VideoPlane::VideoPlane(const XrPosef& pose, const XrVector3f& scale) : Object() {
        type_ = OBJECT_TYPE_VIDEO_PLANE;
        gl_program_type_ = GL_PROGRAM_TYPE_SAMPLER_2D;
        gl_geometry_type_ = GL_GEOMETRY_TYPE_POS_SAMPLER2D_QUAD;
        pose_ = pose;
        scale_ = scale;
        BuildObject();
        SetSolid(false);
        SetClickable(false);
        SetMovable(true);
        SetRenderDepthable(false);
    }

    void VideoPlane::SetTextureId(uint32_t texture_id) {
        texture_id_ = texture_id;
    }

    void VideoPlane::SetStereoMode(bool enabled) {
        stereo_mode_ = enabled;
    }

    bool VideoPlane::IsStereoMode() const {
        return stereo_mode_;
    }

    void VideoPlane::SetRotate180(bool enabled) {
        rotate_180_ = enabled;
    }

    bool VideoPlane::IsRotate180() const {
        return rotate_180_;
    }

    void VideoPlane::SetFlipHorizontal(bool enabled) {
        flip_horizontal_ = enabled;
    }

    bool VideoPlane::IsFlipHorizontal() const {
        return flip_horizontal_;
    }

    uint32_t VideoPlane::GetColorTexId() const {
        return texture_id_;
    }

    XrVector2f VideoPlane::GetTexCoordScale(bool right_eye) const {
        (void)right_eye;
        if (!stereo_mode_) {
            const bool reverse_u = flip_horizontal_ != rotate_180_;
            return {reverse_u ? -1.0f : 1.0f,
                    rotate_180_ ? -1.0f : 1.0f};
        }
        return {0.5f, 1.0f};
    }

    XrVector2f VideoPlane::GetTexCoordOffset(bool right_eye) const {
        if (!stereo_mode_) {
            const bool reverse_u = flip_horizontal_ != rotate_180_;
            return {reverse_u ? 1.0f : 0.0f,
                    rotate_180_ ? 1.0f : 0.0f};
        }
        return right_eye ? XrVector2f{0.5f, 0.0f} : XrVector2f{0.0f, 0.0f};
    }

    void VideoPlane::BuildObject() {
        const auto vertex_size = sizeof(VIDEO_PANEL_VERTICES);
        vertex_buffer_.resize(vertex_size / sizeof(float));
        std::memcpy(vertex_buffer_.data(), VIDEO_PANEL_VERTICES, vertex_size);

        const auto index_size = sizeof(GUI_INDICES);
        index_buffer_.resize(index_size / sizeof(uint32_t));
        std::memcpy(index_buffer_.data(), GUI_INDICES, index_size);

        SetDrawMode(DRAW_MODE_TRIANGLES);
        SetDrawUsingArrays(true);
    }
}  // namespace PVRSampleFW
