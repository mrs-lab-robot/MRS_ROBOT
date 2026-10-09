#ifndef PICONATIVEOPENXRSAMPLES_MONOVIDEORENDERER_H
#define PICONATIVEOPENXRSAMPLES_MONOVIDEORENDERER_H

#include "VideoStreamClient.h"

#include <cstdint>
#include <string>

#include <jni.h>

struct android_app;
struct ANativeWindow;

class MonoVideoRenderer {
public:
    explicit MonoVideoRenderer(android_app* app);
    ~MonoVideoRenderer();

    bool Start(const std::string& host, int port, int width, int height);
    void Stop();
    void Update();

    bool IsRunning() const;
    uint32_t GetTextureId() const;
    VideoStreamClient::Stats GetStats() const;
    void SetRotate180(bool rotate_180);

private:
    bool EnsureTextures();
    bool EnsureBlitProgram();
    bool EnsureTargetSize(int width, int height);
    bool CreateSurfaceBridge(int width, int height);
    void BlitExternalTexture();
    void ReleaseSurfaceBridge();
    JNIEnv* GetJniEnv(bool* attached_thread);
    void ReleaseJniEnv(bool attached_thread);
    bool CheckAndClearJniException(JNIEnv* env, const char* context);

    android_app* app_{nullptr};
    VideoStreamClient client_;
    bool running_{false};
    bool rotate_180_{false};

    uint32_t external_texture_id_{0};
    uint32_t texture_id_{0};
    uint32_t blit_program_{0};
    uint32_t blit_vao_{0};
    uint32_t blit_vbo_{0};
    uint32_t blit_fbo_{0};
    int texture_width_{0};
    int texture_height_{0};

    jobject surface_texture_obj_{nullptr};
    jobject surface_obj_{nullptr};
    ANativeWindow* decoder_window_{nullptr};
    bool surface_texture_attached_{false};
};

#endif  // PICONATIVEOPENXRSAMPLES_MONOVIDEORENDERER_H
