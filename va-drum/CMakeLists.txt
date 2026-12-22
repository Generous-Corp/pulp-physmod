# VaDrum — a circuit-faithful TR-808 bass drum
# Validates: a persistent struck resonator driven by additive excitation, with
# no per-note voice allocation anywhere in the signal path.
#
# The AU entry declares its class as VaDrumAU, which the component factory
# derives from this target's name — renaming the target without renaming the
# class breaks the factory symbol at load time, not at build time.

set(VA_DRUM_FORMATS CLAP Standalone)
if(PULP_HAS_VST3)
    list(APPEND VA_DRUM_FORMATS VST3)
endif()
if(APPLE AND PULP_HAS_AUSDK)
    list(APPEND VA_DRUM_FORMATS AU)   # aumu (instrument), via CATEGORY Instrument below
endif()

pulp_add_plugin(VaDrum
    FORMATS           ${VA_DRUM_FORMATS}
    PLUGIN_NAME       "VaDrum"
    BUNDLE_ID         "com.pulp.va-drum"
    MANUFACTURER      "Pulp"
    VERSION           "${PROJECT_VERSION}"
    CATEGORY          Instrument
    PLUGIN_CODE       "PVaD"
    MANUFACTURER_CODE "Pulp"
)

# The voice is built from pulp::signal primitives (the bridged-T core lives in
# core/signal), so the shared Core target carries the dependency.
target_link_libraries(VaDrum_Core INTERFACE ${PHYSMOD_SIGNAL_TARGET})

if(PULP_HAS_CLAP AND APPLE)
    add_test(
        NAME clap-dlopen-VaDrum
        COMMAND bash -c "python3 -c \"import ctypes; ctypes.CDLL('${CMAKE_BINARY_DIR}/CLAP/VaDrum.clap/Contents/MacOS/VaDrum'); print('OK')\""
    )
    set_tests_properties(clap-dlopen-VaDrum PROPERTIES LABELS "validation;clap" TIMEOUT 10)
endif()

if(PHYSMOD_VA_DRUM_VELLUM_BUNDLE)
    if(NOT APPLE)
        message(FATAL_ERROR "The VaDrum Vellum editor requires macOS")
    endif()
    find_package(Vellum CONFIG REQUIRED)
    get_filename_component(va_drum_bundle "${PHYSMOD_VA_DRUM_VELLUM_BUNDLE}" ABSOLUTE)
    foreach(resource IN ITEMS "${va_drum_bundle}" "${va_drum_bundle}.images.json" "${va_drum_bundle}.snapshot.json")
        if(NOT EXISTS "${resource}")
            message(FATAL_ERROR "Missing VaDrum editor resource: ${resource}")
        endif()
    endforeach()
    set_source_files_properties(vellum_editor.mm PROPERTIES COMPILE_OPTIONS "-fobjc-arc")
    set(va_drum_editor_targets VaDrum_Standalone)
    if(TARGET VaDrum_AU)
        list(APPEND va_drum_editor_targets VaDrum_AU)
    endif()
    foreach(target IN LISTS va_drum_editor_targets)
        target_sources(${target} PRIVATE vellum_editor.mm)
        target_compile_definitions(${target} PRIVATE PHYSMOD_VA_DRUM_VELLUM=1)
        set_target_properties(${target} PROPERTIES OBJCXX_STANDARD 20
            BUILD_WITH_INSTALL_RPATH TRUE INSTALL_RPATH "@loader_path/../Frameworks")
        target_link_libraries(${target} PRIVATE Vellum::ApplicationHost)
        set(contents "$<TARGET_BUNDLE_DIR:${target}>/Contents")
        add_custom_command(TARGET ${target} PRE_LINK
            COMMAND ${CMAKE_COMMAND} -E make_directory "${contents}/Resources" "${contents}/Frameworks"
            COMMAND ${CMAKE_COMMAND} -E copy_directory "${Vellum_FONT_DIR}" "${contents}/Resources/vellum/fonts"
            COMMAND ${CMAKE_COMMAND} -E copy_if_different "${va_drum_bundle}" "${contents}/Resources/va-drum-studio.js"
            COMMAND ${CMAKE_COMMAND} -E copy_if_different "${va_drum_bundle}.images.json" "${contents}/Resources/va-drum-studio.js.images.json"
            COMMAND ${CMAKE_COMMAND} -E copy_if_different "${va_drum_bundle}.snapshot.json" "${contents}/Resources/va-drum-studio.snapshot.json"
            COMMAND ${CMAKE_COMMAND} -E copy_if_different
                "$<TARGET_FILE:Vellum::Authoring>" "$<TARGET_FILE:Vellum::Gpu>"
                "$<TARGET_FILE:Vellum::SkiaDawnProvider>" "${contents}/Frameworks"
            VERBATIM)
        set_property(TARGET ${target} APPEND PROPERTY LINK_DEPENDS
            "${va_drum_bundle};${va_drum_bundle}.images.json;${va_drum_bundle}.snapshot.json")
    endforeach()
endif()
