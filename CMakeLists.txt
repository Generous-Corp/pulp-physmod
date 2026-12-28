cmake_minimum_required(VERSION 3.24)
file(STRINGS "${CMAKE_CURRENT_SOURCE_DIR}/release-version.txt" PHYSMOD_VERSION LIMIT_COUNT 1)
project(PulpPhysmodInstruments VERSION "${PHYSMOD_VERSION}" LANGUAGES CXX)

set(PHYSMOD_VELLUM_BUNDLE "" CACHE FILEPATH
    "Generated Vellum application JS for the BowedString standalone editor")
set(PHYSMOD_VELLUM_STRING_BUNDLES "" CACHE PATH
    "Optional directory containing violin.js, viola.js, and double-bass.js with their sidecars")
set(PHYSMOD_TRUMPET_VELLUM_BUNDLE "" CACHE FILEPATH
    "Generated Vellum JS for the experimental Trumpet standalone")
set(PHYSMOD_TRUMPET_VARIANT_BUNDLES "" CACHE PATH
    "Directory containing the alternate brass editor bundles with image sidecars")
set(PHYSMOD_PREPARED_PIANO_VELLUM_BUNDLE "" CACHE FILEPATH
    "Generated Vellum JS for the Prepared Piano standalone")
set(PHYSMOD_MODAL_VELLUM_BUNDLE "" CACHE FILEPATH
    "Generated Vellum JS for the Modal Bars standalone")
set(PHYSMOD_KIT_VELLUM_BUNDLE "" CACHE FILEPATH
    "Generated Vellum JS for the Studio Kit standalone")
set(PHYSMOD_GONG_VELLUM_BUNDLE "" CACHE FILEPATH
    "Generated Vellum JS for the Gong-only standalone editor")
set(PHYSMOD_VA_DRUM_VELLUM_BUNDLE "" CACHE FILEPATH
    "Generated Vellum JS for VaDrum")
if(APPLE AND (PHYSMOD_VA_DRUM_VELLUM_BUNDLE OR PHYSMOD_GONG_VELLUM_BUNDLE OR PHYSMOD_KIT_VELLUM_BUNDLE OR PHYSMOD_MODAL_VELLUM_BUNDLE OR PHYSMOD_VELLUM_BUNDLE OR PHYSMOD_TRUMPET_VELLUM_BUNDLE OR PHYSMOD_PREPARED_PIANO_VELLUM_BUNDLE))
    enable_language(OBJCXX)
endif()

# One release version feeds the processor descriptors, manual VST3 factories,
# format bundle metadata, and installer. Keep host-visible versions in lockstep.
add_compile_definitions(PULP_PHYSMOD_VERSION="${PROJECT_VERSION}")

# Consumes the Pulp SDK (find_package(Pulp)); the reusable DSP primitives
# (pulp::signal modal bank, bridged-T resonator, square-osc bank, modal spec)
# live in the Pulp core and are pulled in from the installed SDK. This repo is
# the instruments only.
find_package(Pulp REQUIRED)

if(PULP_SDK_UI_FROM_VELLUM)
    add_compile_definitions(PHYSMOD_VELLUM_SDK=1)
endif()

# Installed SDKs have used both the historical lowercase target names and the
# namespaced ``Pulp::`` exports. Resolve each dependency once so the instrument
# sources remain portable across SDK generations and a stale package fails with
# a useful configure error.
function(physmod_pick_target out_var)
    foreach(candidate IN LISTS ARGN)
        if(TARGET "${candidate}")
            set(${out_var} "${candidate}" PARENT_SCOPE)
            return()
        endif()
    endforeach()
    message(FATAL_ERROR "Pulp SDK is missing a required target (${ARGN})")
endfunction()

physmod_pick_target(PHYSMOD_FORMAT_TARGET Pulp::format pulp::format)
physmod_pick_target(PHYSMOD_SIGNAL_TARGET Pulp::signal pulp::signal)
physmod_pick_target(PHYSMOD_VIEW_TARGET Pulp::view pulp::view)

option(PHYSMOD_BUILD_TESTS "Build instrument smoke tests" ON)
if(PHYSMOD_BUILD_TESTS)
    enable_testing()
endif()

include(tools/PhysicalStudioEditor.cmake)
add_subdirectory(va-drum)          # bass drum (shared voice header for the kit)
add_subdirectory(pulp-kit)         # 13-voice drum machine
add_subdirectory(modal-instrument) # mallets + strings
add_subdirectory(prepared-piano)   # struck string + collision preparation
add_subdirectory(bowed-string)     # waveguide + friction bow
add_subdirectory(gong)             # inharmonic plate + nonlinear bloom
set(PHYSMOD_PMS_SOURCE "" CACHE PATH "PMS source checkout for modeled wind engines")
if(PHYSMOD_PMS_SOURCE)
    add_subdirectory(trumpet)
    add_subdirectory(woodwind)
endif()


if(PHYSMOD_BUILD_TESTS)
    if(APPLE AND PHYSMOD_VELLUM_BUNDLE)
        # Test the packaged editors through the SDK's public hosting contract.
        # This executable is a test driver only. No product links the host.
        add_executable(physical-studio-host-probe tools/qa/verify_hosted_editor.mm)
        set_target_properties(physical-studio-host-probe PROPERTIES
            OBJCXX_STANDARD 20 OBJCXX_STANDARD_REQUIRED YES)
        target_compile_options(physical-studio-host-probe PRIVATE -fobjc-arc)
        target_link_libraries(physical-studio-host-probe PRIVATE Pulp::host "-framework Cocoa")
    endif()
    find_package(Python3 REQUIRED COMPONENTS Interpreter)
    include(FetchContent)
    FetchContent_Declare(Catch2
        GIT_REPOSITORY https://github.com/catchorg/Catch2.git
        GIT_TAG v3.7.1)
    FetchContent_MakeAvailable(Catch2)
    add_executable(physmod-instrument-tests test/test_instruments.cpp)
    target_include_directories(physmod-instrument-tests PRIVATE
        ${CMAKE_SOURCE_DIR} ${CMAKE_SOURCE_DIR}/va-drum ${CMAKE_SOURCE_DIR}/test)
    target_link_libraries(physmod-instrument-tests PRIVATE
        ${PHYSMOD_FORMAT_TARGET} ${PHYSMOD_SIGNAL_TARGET} ${PHYSMOD_VIEW_TARGET}
        Catch2::Catch2WithMain BowedStringAssets)
    list(APPEND CMAKE_MODULE_PATH ${catch2_SOURCE_DIR}/extras)
    include(Catch)
    catch_discover_tests(physmod-instrument-tests)
    add_test(
        NAME physmod-profile-schema
        COMMAND ${Python3_EXECUTABLE} ${CMAKE_SOURCE_DIR}/tools/validate_profiles.py
                ${CMAKE_SOURCE_DIR}/profiles)
    set_tests_properties(physmod-profile-schema PROPERTIES LABELS "validation;ui")
endif()

# Diagnostic: A/B render each instrument at a low vs default Tone setting.
add_executable(ab-tone tools/ab_tone.cpp)
target_include_directories(ab-tone PRIVATE ${CMAKE_SOURCE_DIR} ${CMAKE_SOURCE_DIR}/va-drum ${CMAKE_SOURCE_DIR}/test)
target_link_libraries(ab-tone PRIVATE ${PHYSMOD_FORMAT_TARGET} ${PHYSMOD_SIGNAL_TARGET} BowedStringAssets)

add_executable(knob-sweep tools/knob_sweep.cpp)
target_include_directories(knob-sweep PRIVATE ${CMAKE_SOURCE_DIR} ${CMAKE_SOURCE_DIR}/va-drum ${CMAKE_SOURCE_DIR}/test)
target_link_libraries(knob-sweep PRIVATE ${PHYSMOD_FORMAT_TARGET} ${PHYSMOD_SIGNAL_TARGET})

# Sample-free diagnostic for PulpKit's Classic bass-drum control response. It
# renders the Processor directly and prints numeric metrics at the same five
# normalized positions used by the licensed-reference bench sweep.
add_executable(pulpkit-parity tools/pulpkit_parity.cpp)
target_include_directories(pulpkit-parity PRIVATE
    ${CMAKE_SOURCE_DIR} ${CMAKE_SOURCE_DIR}/va-drum ${CMAKE_SOURCE_DIR}/test)
target_link_libraries(pulpkit-parity PRIVATE ${PHYSMOD_FORMAT_TARGET} ${PHYSMOD_SIGNAL_TARGET})
