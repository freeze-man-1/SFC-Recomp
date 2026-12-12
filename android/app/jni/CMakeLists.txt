# libSDL3.so for the app. The game library the PC builds links this same SDL release as a shared library
# (PS2Recomp/ps2xRuntime/CMakeLists.txt, PS2X_ANDROID_SDL), so the process holds one SDL that both use.
cmake_minimum_required(VERSION 3.22)
project(sfc_android C CXX)

if(NOT SDL3_SOURCE_DIR)
    message(FATAL_ERROR "Pass -DSDL3_SOURCE_DIR=<SDL 3 source folder>")
endif()

set(SDL_SHARED ON CACHE BOOL "" FORCE)
set(SDL_STATIC OFF CACHE BOOL "" FORCE)
set(SDL_TEST_LIBRARY OFF CACHE BOOL "" FORCE)
set(SDL_TESTS OFF CACHE BOOL "" FORCE)
set(SDL_EXAMPLES OFF CACHE BOOL "" FORCE)
set(SDL_INSTALL OFF CACHE BOOL "" FORCE)
add_subdirectory("${SDL3_SOURCE_DIR}" SDL3)
