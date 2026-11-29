# sfc-launcher: first-run / start-up screen (game files, build on this machine, play). See src/main.cpp.
#
#   cmake -S launcher -B build/launcher -DCMAKE_BUILD_TYPE=Release && cmake --build build/launcher
#
# SDL3 and Dear ImGui are fetched (the same versions the runtime uses); FETCHCONTENT_SOURCE_DIR_SDL3 / _IMGUI point at
# local copies instead. The runtime's settings code is compiled from the PS2Recomp checkout (PS2RECOMP_DIR).
cmake_minimum_required(VERSION 3.21)
project(sfc_launcher LANGUAGES C CXX)

set(CMAKE_CXX_STANDARD 20)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(PS2RECOMP_DIR "${CMAKE_CURRENT_SOURCE_DIR}/../PS2Recomp" CACHE PATH "PS2Recomp checkout (for ps2_settings)")

include(FetchContent)
set(SDL_SHARED OFF CACHE BOOL "" FORCE)
set(SDL_STATIC ON CACHE BOOL "" FORCE)
set(SDL_TEST_LIBRARY OFF CACHE BOOL "" FORCE)
FetchContent_Declare(SDL3 GIT_REPOSITORY https://github.com/libsdl-org/SDL.git GIT_TAG release-3.2.8 GIT_SHALLOW TRUE)
FetchContent_Declare(imgui GIT_REPOSITORY https://github.com/ocornut/imgui.git GIT_TAG v1.92.7-docking GIT_SHALLOW TRUE)
FetchContent_MakeAvailable(SDL3)
FetchContent_GetProperties(imgui)
if(NOT imgui_POPULATED)
    FetchContent_Populate(imgui)
endif()

add_library(launcher_imgui STATIC
    ${imgui_SOURCE_DIR}/imgui.cpp
    ${imgui_SOURCE_DIR}/imgui_draw.cpp
    ${imgui_SOURCE_DIR}/imgui_tables.cpp
    ${imgui_SOURCE_DIR}/imgui_widgets.cpp
    ${imgui_SOURCE_DIR}/backends/imgui_impl_sdl3.cpp
    ${imgui_SOURCE_DIR}/backends/imgui_impl_sdlrenderer3.cpp
)
target_include_directories(launcher_imgui PUBLIC ${imgui_SOURCE_DIR} ${imgui_SOURCE_DIR}/backends)
target_link_libraries(launcher_imgui PUBLIC SDL3::SDL3-static)

add_executable(sfc-launcher WIN32
    src/main.cpp
    src/game_files.cpp
    ${PS2RECOMP_DIR}/ps2xRuntime/src/lib/ps2_settings.cpp
)
if(WIN32)
    target_sources(sfc-launcher PRIVATE src/launcher.rc) # the program icon (data/icon.ico)
endif()
target_include_directories(sfc-launcher PRIVATE src ${PS2RECOMP_DIR}/ps2xRuntime/include)
target_link_libraries(sfc-launcher PRIVATE launcher_imgui SDL3::SDL3-static)
if(MSVC)
    target_compile_options(sfc-launcher PRIVATE /utf-8)
endif()

# The known hashes of SLPM-65967 and the window icon next to the program (data/).
add_custom_command(TARGET sfc-launcher POST_BUILD
    COMMAND ${CMAKE_COMMAND} -E make_directory $<TARGET_FILE_DIR:sfc-launcher>/data
    COMMAND ${CMAKE_COMMAND} -E copy_if_different ${CMAKE_CURRENT_SOURCE_DIR}/data/slpm_65967.sha1
            ${CMAKE_CURRENT_SOURCE_DIR}/data/icon.bmp $<TARGET_FILE_DIR:sfc-launcher>/data/)

include(CTest)
if(BUILD_TESTING)
    add_executable(launcher_tests tests/tests.cpp src/game_files.cpp ${PS2RECOMP_DIR}/ps2xRuntime/src/lib/ps2_settings.cpp)
    target_include_directories(launcher_tests PRIVATE src ${PS2RECOMP_DIR}/ps2xRuntime/include)
    add_test(NAME launcher_tests COMMAND launcher_tests)
endif()
