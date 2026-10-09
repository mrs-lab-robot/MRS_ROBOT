#include "MonoVideoRenderer.h"

#include "LogUtils.h"

#include <GLES3/gl3.h>
#include <GLES2/gl2ext.h>
#include <android/native_window_jni.h>
#include <android_native_app_glue.h>

namespace {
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

GLuint CompileShader(GLenum type, const char* source) {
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
    PLOGE("MonoVideoRenderer: shader compile failed type=%u log=%s", type, log);
    glDeleteShader(shader);
    return 0;
}
}  // namespace

MonoVideoRenderer::MonoVideoRenderer(android_app* app) : app_(app) {}

MonoVideoRenderer::~MonoVideoRenderer() {
    Stop();
}

bool MonoVideoRenderer::Start(const std::string& host, int port, int width, int height) {
    if (host.empty() || port <= 0) {
        PLOGE("MonoVideoRenderer: invalid endpoint");
        return false;
    }
    if (running_) {
        Stop();
    }
    if (!EnsureTextures() || !CreateSurfaceBridge(width, height)) {
        ReleaseSurfaceBridge();
        return false;
    }

    client_.SetExpectedStreamLayout(VideoStreamClient::StreamLayout::Mono);
    client_.SetEndpoint(host, port);
    client_.SetOutputWindow(decoder_window_);
    client_.Start();
    running_ = true;
    PLOGI("Mono video started: %s:%d", host.c_str(), port);
    return true;
}

void MonoVideoRenderer::Stop() {
    client_.Stop();
    client_.SetOutputWindow(nullptr);
    running_ = false;
    ReleaseSurfaceBridge();
}

void MonoVideoRenderer::Update() {
    if (!running_ || surface_texture_obj_ == nullptr || !client_.ConsumeFrameAvailable()) {
        return;
    }

    const auto stats = client_.GetStats();
    if (stats.width <= 0 || stats.height <= 0 ||
        !EnsureTargetSize(stats.width, stats.height)) {
        return;
    }

    bool attached_thread = false;
    JNIEnv* env = GetJniEnv(&attached_thread);
    if (env == nullptr) {
        return;
    }

    jclass surface_texture_class = env->GetObjectClass(surface_texture_obj_);
    const jmethodID update_tex_image =
            env->GetMethodID(surface_texture_class, "updateTexImage", "()V");
    if (update_tex_image != nullptr) {
        ScopedGlStateRestore restore_gl_state;
        env->CallVoidMethod(surface_texture_obj_, update_tex_image);
        if (!CheckAndClearJniException(env, "SurfaceTexture.updateTexImage")) {
            BlitExternalTexture();
        }
    }
    env->DeleteLocalRef(surface_texture_class);
    ReleaseJniEnv(attached_thread);
}

bool MonoVideoRenderer::IsRunning() const {
    return running_;
}

uint32_t MonoVideoRenderer::GetTextureId() const {
    return texture_id_;
}

VideoStreamClient::Stats MonoVideoRenderer::GetStats() const {
    return client_.GetStats();
}

void MonoVideoRenderer::SetRotate180(bool rotate_180) {
    rotate_180_ = rotate_180;
}

bool MonoVideoRenderer::EnsureTextures() {
    ScopedGlStateRestore restore_gl_state;
    if (external_texture_id_ == 0) {
        glGenTextures(1, &external_texture_id_);
        glBindTexture(GL_TEXTURE_EXTERNAL_OES, external_texture_id_);
        glTexParameteri(GL_TEXTURE_EXTERNAL_OES, GL_TEXTURE_MIN_FILTER, GL_LINEAR);
        glTexParameteri(GL_TEXTURE_EXTERNAL_OES, GL_TEXTURE_MAG_FILTER, GL_LINEAR);
        glTexParameteri(GL_TEXTURE_EXTERNAL_OES, GL_TEXTURE_WRAP_S, GL_CLAMP_TO_EDGE);
        glTexParameteri(GL_TEXTURE_EXTERNAL_OES, GL_TEXTURE_WRAP_T, GL_CLAMP_TO_EDGE);
    }
    if (texture_id_ == 0) {
        glGenTextures(1, &texture_id_);
        glBindTexture(GL_TEXTURE_2D, texture_id_);
        glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MIN_FILTER, GL_LINEAR);
        glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MAG_FILTER, GL_LINEAR);
        glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_WRAP_S, GL_CLAMP_TO_EDGE);
        glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_WRAP_T, GL_CLAMP_TO_EDGE);
        glTexImage2D(GL_TEXTURE_2D, 0, GL_RGBA, 1, 1, 0, GL_RGBA,
                     GL_UNSIGNED_BYTE, nullptr);
    }
    return EnsureBlitProgram();
}

bool MonoVideoRenderer::EnsureBlitProgram() {
    if (blit_program_ != 0) {
        return true;
    }

    static const char* kVertexShader = R"glsl(#version 320 es
precision highp float;
layout(location = 0) in vec2 a_position;
layout(location = 1) in vec2 a_texcoord;
out vec2 v_texcoord;
void main() {
    gl_Position = vec4(a_position, 0.0, 1.0);
    v_texcoord = a_texcoord;
}
)glsl";
    static const char* kFragmentShader = R"glsl(#version 320 es
#extension GL_OES_EGL_image_external_essl3 : require
precision highp float;
in vec2 v_texcoord;
layout(location = 0) out vec4 out_color;
uniform samplerExternalOES u_texture;
uniform bool u_rotate_180;
void main() {
    vec2 texcoord = u_rotate_180 ? vec2(1.0) - v_texcoord : v_texcoord;
    out_color = texture(u_texture, texcoord);
}
)glsl";

    const GLuint vertex_shader = CompileShader(GL_VERTEX_SHADER, kVertexShader);
    const GLuint fragment_shader = CompileShader(GL_FRAGMENT_SHADER, kFragmentShader);
    if (vertex_shader == 0 || fragment_shader == 0) {
        if (vertex_shader != 0) glDeleteShader(vertex_shader);
        if (fragment_shader != 0) glDeleteShader(fragment_shader);
        return false;
    }

    blit_program_ = glCreateProgram();
    glAttachShader(blit_program_, vertex_shader);
    glAttachShader(blit_program_, fragment_shader);
    glBindAttribLocation(blit_program_, 0, "a_position");
    glBindAttribLocation(blit_program_, 1, "a_texcoord");
    glLinkProgram(blit_program_);
    glDeleteShader(vertex_shader);
    glDeleteShader(fragment_shader);

    GLint linked = GL_FALSE;
    glGetProgramiv(blit_program_, GL_LINK_STATUS, &linked);
    if (linked != GL_TRUE) {
        GLchar log[2048] = {};
        GLsizei log_length = 0;
        glGetProgramInfoLog(blit_program_, sizeof(log), &log_length, log);
        PLOGE("MonoVideoRenderer: program link failed log=%s", log);
        glDeleteProgram(blit_program_);
        blit_program_ = 0;
        return false;
    }

    static const GLfloat kQuad[] = {
            -1.0f, -1.0f, 0.0f, 0.0f,
             1.0f, -1.0f, 1.0f, 0.0f,
            -1.0f,  1.0f, 0.0f, 1.0f,
             1.0f,  1.0f, 1.0f, 1.0f,
    };
    glGenVertexArrays(1, &blit_vao_);
    glGenBuffers(1, &blit_vbo_);
    glBindVertexArray(blit_vao_);
    glBindBuffer(GL_ARRAY_BUFFER, blit_vbo_);
    glBufferData(GL_ARRAY_BUFFER, sizeof(kQuad), kQuad, GL_STATIC_DRAW);
    glEnableVertexAttribArray(0);
    glVertexAttribPointer(0, 2, GL_FLOAT, GL_FALSE, sizeof(GLfloat) * 4,
                          reinterpret_cast<void*>(0));
    glEnableVertexAttribArray(1);
    glVertexAttribPointer(1, 2, GL_FLOAT, GL_FALSE, sizeof(GLfloat) * 4,
                          reinterpret_cast<void*>(sizeof(GLfloat) * 2));
    glBindBuffer(GL_ARRAY_BUFFER, 0);
    glBindVertexArray(0);
    glGenFramebuffers(1, &blit_fbo_);
    return true;
}

bool MonoVideoRenderer::EnsureTargetSize(int width, int height) {
    if (texture_width_ == width && texture_height_ == height) {
        return true;
    }
    if (texture_id_ == 0 || blit_fbo_ == 0) {
        return false;
    }

    ScopedGlStateRestore restore_gl_state;
    glBindTexture(GL_TEXTURE_2D, texture_id_);
    glTexImage2D(GL_TEXTURE_2D, 0, GL_RGBA, width, height, 0, GL_RGBA,
                 GL_UNSIGNED_BYTE, nullptr);
    texture_width_ = width;
    texture_height_ = height;
    PLOGI("Mono video texture resized to %dx%d", width, height);
    return true;
}

bool MonoVideoRenderer::CreateSurfaceBridge(int width, int height) {
    if (surface_texture_obj_ != nullptr && surface_obj_ != nullptr &&
        decoder_window_ != nullptr && surface_texture_attached_) {
        return true;
    }

    bool attached_thread = false;
    JNIEnv* env = GetJniEnv(&attached_thread);
    if (env == nullptr) {
        PLOGE("MonoVideoRenderer: failed to get JNIEnv");
        return false;
    }

    jobject activity = app_->activity->clazz;
    jclass activity_class = env->GetObjectClass(activity);
    const jmethodID create_surface_texture = env->GetMethodID(
            activity_class, "createDecoderSurfaceTexture",
            "(II)Landroid/graphics/SurfaceTexture;");
    const jmethodID create_surface = env->GetMethodID(
            activity_class, "createSurfaceFromSurfaceTexture",
            "(Landroid/graphics/SurfaceTexture;)Landroid/view/Surface;");
    if (create_surface_texture == nullptr || create_surface == nullptr) {
        CheckAndClearJniException(env, "video surface factory lookup");
        env->DeleteLocalRef(activity_class);
        ReleaseJniEnv(attached_thread);
        return false;
    }

    jobject local_surface_texture = env->CallObjectMethod(
            activity, create_surface_texture, static_cast<jint>(width),
            static_cast<jint>(height));
    if (CheckAndClearJniException(env, "createDecoderSurfaceTexture") ||
        local_surface_texture == nullptr) {
        env->DeleteLocalRef(activity_class);
        ReleaseJniEnv(attached_thread);
        return false;
    }
    jobject local_surface =
            env->CallObjectMethod(activity, create_surface, local_surface_texture);
    if (CheckAndClearJniException(env, "createSurfaceFromSurfaceTexture") ||
        local_surface == nullptr) {
        env->DeleteLocalRef(local_surface_texture);
        env->DeleteLocalRef(activity_class);
        ReleaseJniEnv(attached_thread);
        return false;
    }

    surface_texture_obj_ = env->NewGlobalRef(local_surface_texture);
    surface_obj_ = env->NewGlobalRef(local_surface);
    env->DeleteLocalRef(local_surface_texture);
    env->DeleteLocalRef(local_surface);
    env->DeleteLocalRef(activity_class);
    if (surface_texture_obj_ == nullptr || surface_obj_ == nullptr) {
        ReleaseJniEnv(attached_thread);
        return false;
    }

    jclass surface_texture_class = env->GetObjectClass(surface_texture_obj_);
    const jmethodID attach_to_gl =
            env->GetMethodID(surface_texture_class, "attachToGLContext", "(I)V");
    if (attach_to_gl == nullptr) {
        env->DeleteLocalRef(surface_texture_class);
        ReleaseJniEnv(attached_thread);
        return false;
    }
    {
        ScopedGlStateRestore restore_gl_state;
        env->CallVoidMethod(surface_texture_obj_, attach_to_gl,
                            static_cast<jint>(external_texture_id_));
    }
    const bool attach_failed =
            CheckAndClearJniException(env, "SurfaceTexture.attachToGLContext");
    env->DeleteLocalRef(surface_texture_class);
    if (attach_failed) {
        ReleaseJniEnv(attached_thread);
        return false;
    }

    decoder_window_ = ANativeWindow_fromSurface(env, surface_obj_);
    surface_texture_attached_ = decoder_window_ != nullptr;
    ReleaseJniEnv(attached_thread);
    return surface_texture_attached_;
}

void MonoVideoRenderer::BlitExternalTexture() {
    if (texture_width_ <= 0 || texture_height_ <= 0 || blit_program_ == 0) {
        return;
    }

    ScopedGlStateRestore restore_gl_state;
    glBindFramebuffer(GL_FRAMEBUFFER, blit_fbo_);
    glFramebufferTexture2D(GL_FRAMEBUFFER, GL_COLOR_ATTACHMENT0, GL_TEXTURE_2D,
                           texture_id_, 0);
    if (glCheckFramebufferStatus(GL_FRAMEBUFFER) != GL_FRAMEBUFFER_COMPLETE) {
        PLOGE("MonoVideoRenderer: incomplete video framebuffer");
        return;
    }

    glViewport(0, 0, texture_width_, texture_height_);
    glDisable(GL_BLEND);
    glDisable(GL_DEPTH_TEST);
    glDisable(GL_CULL_FACE);
    glDisable(GL_SCISSOR_TEST);
    glColorMask(GL_TRUE, GL_TRUE, GL_TRUE, GL_TRUE);
    glDepthMask(GL_FALSE);
    glUseProgram(blit_program_);
    glActiveTexture(GL_TEXTURE0);
    glBindTexture(GL_TEXTURE_EXTERNAL_OES, external_texture_id_);
    glUniform1i(glGetUniformLocation(blit_program_, "u_texture"), 0);
    glUniform1i(glGetUniformLocation(blit_program_, "u_rotate_180"),
                rotate_180_ ? 1 : 0);
    glBindVertexArray(blit_vao_);
    glDrawArrays(GL_TRIANGLE_STRIP, 0, 4);
    glBindVertexArray(0);
    glBindTexture(GL_TEXTURE_EXTERNAL_OES, 0);
    glFramebufferTexture2D(GL_FRAMEBUFFER, GL_COLOR_ATTACHMENT0, GL_TEXTURE_2D,
                           0, 0);
}

void MonoVideoRenderer::ReleaseSurfaceBridge() {
    bool attached_thread = false;
    JNIEnv* env = GetJniEnv(&attached_thread);
    if (env != nullptr && surface_texture_obj_ != nullptr) {
        jclass surface_texture_class = env->GetObjectClass(surface_texture_obj_);
        if (surface_texture_attached_) {
            const jmethodID detach_from_gl =
                    env->GetMethodID(surface_texture_class, "detachFromGLContext", "()V");
            if (detach_from_gl != nullptr) {
                ScopedGlStateRestore restore_gl_state;
                env->CallVoidMethod(surface_texture_obj_, detach_from_gl);
                CheckAndClearJniException(env, "SurfaceTexture.detachFromGLContext");
            }
        }
        const jmethodID release_texture =
                env->GetMethodID(surface_texture_class, "release", "()V");
        if (release_texture != nullptr) {
            env->CallVoidMethod(surface_texture_obj_, release_texture);
            CheckAndClearJniException(env, "SurfaceTexture.release");
        }
        env->DeleteLocalRef(surface_texture_class);
    }
    if (env != nullptr && surface_obj_ != nullptr) {
        jclass surface_class = env->GetObjectClass(surface_obj_);
        const jmethodID release_surface =
                env->GetMethodID(surface_class, "release", "()V");
        if (release_surface != nullptr) {
            env->CallVoidMethod(surface_obj_, release_surface);
            CheckAndClearJniException(env, "Surface.release");
        }
        env->DeleteLocalRef(surface_class);
    }
    if (decoder_window_ != nullptr) {
        ANativeWindow_release(decoder_window_);
        decoder_window_ = nullptr;
    }
    if (env != nullptr) {
        if (surface_texture_obj_ != nullptr) {
            env->DeleteGlobalRef(surface_texture_obj_);
            surface_texture_obj_ = nullptr;
        }
        if (surface_obj_ != nullptr) {
            env->DeleteGlobalRef(surface_obj_);
            surface_obj_ = nullptr;
        }
    }
    surface_texture_attached_ = false;
    ReleaseJniEnv(attached_thread);

    if (blit_vbo_ != 0) glDeleteBuffers(1, &blit_vbo_);
    if (blit_vao_ != 0) glDeleteVertexArrays(1, &blit_vao_);
    if (blit_fbo_ != 0) glDeleteFramebuffers(1, &blit_fbo_);
    if (blit_program_ != 0) glDeleteProgram(blit_program_);
    if (external_texture_id_ != 0) glDeleteTextures(1, &external_texture_id_);
    if (texture_id_ != 0) glDeleteTextures(1, &texture_id_);
    blit_vbo_ = 0;
    blit_vao_ = 0;
    blit_fbo_ = 0;
    blit_program_ = 0;
    external_texture_id_ = 0;
    texture_id_ = 0;
    texture_width_ = 0;
    texture_height_ = 0;
}

JNIEnv* MonoVideoRenderer::GetJniEnv(bool* attached_thread) {
    *attached_thread = false;
    if (app_ == nullptr || app_->activity == nullptr || app_->activity->vm == nullptr) {
        return nullptr;
    }
    JNIEnv* env = nullptr;
    const jint result =
            app_->activity->vm->GetEnv(reinterpret_cast<void**>(&env), JNI_VERSION_1_6);
    if (result == JNI_OK) {
        return env;
    }
    if (app_->activity->vm->AttachCurrentThread(&env, nullptr) != JNI_OK) {
        return nullptr;
    }
    *attached_thread = true;
    return env;
}

void MonoVideoRenderer::ReleaseJniEnv(bool attached_thread) {
    if (attached_thread && app_ != nullptr && app_->activity != nullptr &&
        app_->activity->vm != nullptr) {
        app_->activity->vm->DetachCurrentThread();
    }
}

bool MonoVideoRenderer::CheckAndClearJniException(JNIEnv* env, const char* context) {
    if (env == nullptr || !env->ExceptionCheck()) {
        return false;
    }
    PLOGE("MonoVideoRenderer: JNI exception at %s", context);
    env->ExceptionDescribe();
    env->ExceptionClear();
    return true;
}
