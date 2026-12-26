find_program(PHYSMOD_CARGO cargo REQUIRED)
configure_file(Cargo.toml.in Cargo.toml @ONLY)
set(woodwind_cargo_target "${CMAKE_CURRENT_BINARY_DIR}/cargo")
set(woodwind_engine "${woodwind_cargo_target}/release/libphysmod_woodwind.a")
file(GLOB_RECURSE woodwind_pms_inputs CONFIGURE_DEPENDS "${PHYSMOD_PMS_SOURCE}/src/*")
# Rust panic locations from the dependency enter the standalone binary. Keep
# the file and line diagnostics without embedding the build machine's checkout.
string(REPLACE "\\" "\\\\" woodwind_pms_rust_path "${PHYSMOD_PMS_SOURCE}")
string(REPLACE "\"" "\\\"" woodwind_pms_rust_path "${woodwind_pms_rust_path}")
set(woodwind_rust_flags
    "build.rustflags = [\"--remap-path-prefix=${woodwind_pms_rust_path}=pms-education\"]")
add_custom_command(OUTPUT "${woodwind_engine}"
    COMMAND "${PHYSMOD_CARGO}" --config "${woodwind_rust_flags}" build --release --offline --jobs 1
        --manifest-path "${CMAKE_CURRENT_BINARY_DIR}/Cargo.toml"
        --target-dir "${woodwind_cargo_target}"
    DEPENDS engine.rs "${CMAKE_CURRENT_BINARY_DIR}/Cargo.toml"
        "${PHYSMOD_PMS_SOURCE}/Cargo.toml" ${woodwind_pms_inputs}
    VERBATIM)
add_custom_target(WoodwindEngineBuild DEPENDS "${woodwind_engine}")
add_library(WoodwindEngine STATIC IMPORTED)
set_target_properties(WoodwindEngine PROPERTIES IMPORTED_LOCATION "${woodwind_engine}")
add_dependencies(WoodwindEngine WoodwindEngineBuild)

set(PHYSMOD_WOODWIND_VELLUM_BUNDLES "" CACHE PATH "Directory of verified Woodwind editor bundles")
set(woodwind_formats CLAP)
if(PHYSMOD_WOODWIND_VELLUM_BUNDLES)
    if(NOT APPLE)
        message(FATAL_ERROR "The embedded Woodwind editor requires macOS")
    endif()
    list(APPEND woodwind_formats Standalone)
    if(PULP_HAS_AUSDK)
        list(APPEND woodwind_formats AU)
    endif()
endif()

physmod_editor_package(Woodwind "${PHYSMOD_WOODWIND_VELLUM_BUNDLES}" woodwind)
pulp_add_plugin(Woodwind
    ${physmod_ui_args}
    FORMATS ${woodwind_formats}
    PLUGIN_NAME "Woodwind"
    BUNDLE_ID "com.pulp.physmod.flute"
    MANUFACTURER "Pulp"
    VERSION "${PROJECT_VERSION}"
    CATEGORY Instrument
    ACCEPTS_MIDI
    PLUGIN_CODE "PWwd"
    MANUFACTURER_CODE "Pulp")
target_link_libraries(Woodwind_Core INTERFACE WoodwindEngine)

if(PHYSMOD_WOODWIND_VELLUM_BUNDLES)
    find_package(Vellum CONFIG REQUIRED)
    set_source_files_properties(vellum_editor.mm PROPERTIES COMPILE_OPTIONS "-fobjc-arc")
    set(resources)
    foreach(profile IN ITEMS flute piccolo alto_flute bass_flute bb_clarinet bass_clarinet soprano_sax
            alto_sax tenor_sax baritone_sax oboe english_horn bassoon contrabassoon)
        foreach(suffix IN ITEMS ".js" ".js.images.json" ".js.snapshot.json")
            set(resource "${PHYSMOD_WOODWIND_VELLUM_BUNDLES}/${profile}${suffix}")
            if(NOT EXISTS "${resource}")
                message(FATAL_ERROR "Missing Woodwind editor resource: ${resource}")
            endif()
            list(APPEND resources "${resource}")
        endforeach()
    endforeach()
    target_compile_definitions(Woodwind_Standalone PRIVATE PHYSMOD_WOODWIND_STANDALONE=1)
    set(woodwind_targets Woodwind_Standalone Woodwind_CLAP)
    if(TARGET Woodwind_AU)
        list(APPEND woodwind_targets Woodwind_AU)
        target_compile_definitions(Woodwind_AU PRIVATE PHYSMOD_WOODWIND_AU=1)
    endif()
    foreach(target IN LISTS woodwind_targets)
        target_sources(${target} PRIVATE vellum_editor.mm)
        target_compile_definitions(${target} PRIVATE PHYSMOD_WOODWIND_VELLUM_EDITOR=1)
        set_target_properties(${target} PROPERTIES OBJCXX_STANDARD 20
            BUILD_WITH_INSTALL_RPATH TRUE INSTALL_RPATH "@loader_path/../Frameworks")
        target_link_libraries(${target} PRIVATE Vellum::ApplicationHost)
        target_link_options(${target} PRIVATE "$<$<CONFIG:Release>:LINKER:-S>")
        set(contents "$<TARGET_BUNDLE_DIR:${target}>/Contents")
        set_property(TARGET ${target} APPEND PROPERTY LINK_DEPENDS "${resources}")
        add_custom_command(TARGET ${target} PRE_LINK
            COMMAND ${CMAKE_COMMAND} -E make_directory "${contents}/Resources" "${contents}/Frameworks"
            COMMAND ${CMAKE_COMMAND} -E copy_directory "${Vellum_FONT_DIR}" "${contents}/Resources/vellum/fonts"
            COMMAND ${CMAKE_COMMAND} -E copy_if_different ${resources} "${contents}/Resources/"
            COMMAND ${CMAKE_COMMAND} -E copy_if_different
                "$<TARGET_FILE:Vellum::Authoring>" "$<TARGET_FILE:Vellum::Gpu>"
                "$<TARGET_FILE:Vellum::SkiaDawnProvider>" "${contents}/Frameworks"
            VERBATIM)
    endforeach()
endif()
physmod_attach_notices(Woodwind)
