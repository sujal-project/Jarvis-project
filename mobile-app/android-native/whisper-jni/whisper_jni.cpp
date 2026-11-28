// JNI glue between Kotlin (WhisperBridge.kt) and the whisper.cpp C API.
// This mirrors the shape of whisper.cpp's own Android example bridge —
// I'm writing this from training knowledge of that project's structure,
// not a live fetch, so diff it against the actual repo's jni.c/cpp before
// trusting exact symbol names (whisper_full_default_params, etc. have
// changed signature before across whisper.cpp versions).
#include <jni.h>
#include <string>
#include <vector>
#include "whisper.h"

extern "C" JNIEXPORT jlong JNICALL
Java_com_jarvismobile_WhisperBridge_initContext(JNIEnv *env, jobject /* this */, jstring modelPath) {
    const char *path = env->GetStringUTFChars(modelPath, nullptr);
    struct whisper_context_params cparams = whisper_context_default_params();
    struct whisper_context *ctx = whisper_init_from_file_with_params(path, cparams);
    env->ReleaseStringUTFChars(modelPath, path);
    return reinterpret_cast<jlong>(ctx);
}

extern "C" JNIEXPORT jstring JNICALL
Java_com_jarvismobile_WhisperBridge_transcribe(JNIEnv *env, jobject /* this */, jlong contextPtr, jfloatArray audioSamples) {
    auto *ctx = reinterpret_cast<struct whisper_context *>(contextPtr);
    if (!ctx) return env->NewStringUTF("");

    jsize numSamples = env->GetArrayLength(audioSamples);
    jfloat *samples = env->GetFloatArrayElements(audioSamples, nullptr);

    struct whisper_full_params params = whisper_full_default_params(WHISPER_SAMPLING_GREEDY);
    params.language = "en";
    params.n_threads = 4;
    params.print_progress = false;
    params.print_special = false;

    whisper_full(ctx, params, samples, numSamples);
    env->ReleaseFloatArrayElements(audioSamples, samples, JNI_ABORT);

    std::string result;
    const int n_segments = whisper_full_n_segments(ctx);
    for (int i = 0; i < n_segments; i++) {
        result += whisper_full_get_segment_text(ctx, i);
    }
    return env->NewStringUTF(result.c_str());
}

extern "C" JNIEXPORT void JNICALL
Java_com_jarvismobile_WhisperBridge_freeContext(JNIEnv *env, jobject /* this */, jlong contextPtr) {
    auto *ctx = reinterpret_cast<struct whisper_context *>(contextPtr);
    if (ctx) whisper_free(ctx);
}
