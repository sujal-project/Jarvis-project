# Native build glue for the Whisper JNI bridge.
# Prerequisite: whisper.cpp checked out at ./whisper-cpp-src (see README.md
# in this folder — `git submodule add <repo> whisper-cpp-src`).
cmake_minimum_required(VERSION 3.22.1)
project(jarvis_whisper)

set(CMAKE_CXX_STANDARD 17)

# Pulls in whisper.cpp's own CMakeLists — it defines the `whisper` target.
add_subdirectory(${CMAKE_CURRENT_SOURCE_DIR}/whisper-cpp-src ${CMAKE_CURRENT_BINARY_DIR}/whisper-cpp-build)

add_library(jarvis_whisper_jni SHARED
    whisper_jni.cpp
)

target_include_directories(jarvis_whisper_jni PRIVATE
    ${CMAKE_CURRENT_SOURCE_DIR}/whisper-cpp-src
)

find_library(log-lib log)

target_link_libraries(jarvis_whisper_jni
    whisper
    ${log-lib}
)
