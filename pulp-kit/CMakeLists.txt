# PulpKit — a circuit-modelled analog drum machine.
#
# One polyphonic Processor owning one instance of every kit voice, each a struck
# or gated circuit model (never a sample). Voices are header-only under voices/;
# the tonal voices (kick, toms, snare bodies, rim/clave) reuse the bridged-T
# resonator from core/signal, and the membrane voice reuses VaDrum's own voice
# header — so this target needs the sibling va-drum example on its include path.
#
# The AU entry declares its class as PulpKitAU, which the component factory
# derives from this target's name — renaming the target without renaming the
# class breaks the factory symbol at load time, not at build time.

set(PULP_KIT_FORMATS CLAP Standalone)
if(PULP_HAS_VST3)
    list(APPEND PULP_KIT_FORMATS VST3)
endif()
if(APPLE AND PULP_HAS_AUSDK)
    list(APPEND PULP_KIT_FORMATS AU)   # aumu (instrument), via CATEGORY Instrument below
endif()

pulp_add_plugin(PulpKit
    FORMATS           ${PULP_KIT_FORMATS}
    PLUGIN_NAME       "PulpKit"
    BUNDLE_ID         "com.pulp.pulp-kit"
    MANUFACTURER      "Pulp"
    VERSION           "${PROJECT_VERSION}"
    CATEGORY          Instrument
    PLUGIN_CODE       "PKit"
    MANUFACTURER_CODE "Pulp"
)

# Every voice is built from pulp::signal primitives (bridged-T core, square-osc
# bank, biquad/svf), so the shared Core target carries that dependency. The
# membrane voice includes VaDrum's voice header, so the sibling example dir is
# on the interface include path too.
target_link_libraries(PulpKit_Core INTERFACE ${PHYSMOD_SIGNAL_TARGET} ${PHYSMOD_VIEW_TARGET})
target_include_directories(PulpKit_Core INTERFACE ${CMAKE_CURRENT_SOURCE_DIR}/../va-drum)

if(PULP_HAS_CLAP AND APPLE)
    add_test(
        NAME clap-dlopen-PulpKit
        COMMAND bash -c "python3 -c \"import ctypes; ctypes.CDLL('${CMAKE_BINARY_DIR}/CLAP/PulpKit.clap/Contents/MacOS/PulpKit'); print('OK')\""
    )
    set_tests_properties(clap-dlopen-PulpKit PROPERTIES LABELS "validation;clap" TIMEOUT 10)
endif()

if(PHYSMOD_KIT_VELLUM_BUNDLE)
    if(NOT APPLE)
        message(FATAL_ERROR "The Studio Kit Vellum editor requires macOS")
    endif()
    find_package(Vellum CONFIG REQUIRED)
    get_filename_component(kit_bundle "${PHYSMOD_KIT_VELLUM_BUNDLE}" ABSOLUTE)
    set(kit_resources "${kit_bundle}" "${kit_bundle}.images.json")
    if(TARGET PulpKit_AU)
        list(APPEND kit_resources "${kit_bundle}.snapshot.json")
    endif()
    foreach(resource IN LISTS kit_resources)
        if(NOT EXISTS "${resource}")
            message(FATAL_ERROR "Missing Studio Kit editor resource: ${resource}")
        endif()
    endforeach()
    set_source_files_properties(vellum_editor.mm PROPERTIES COMPILE_OPTIONS "-fobjc-arc")
    set(kit_editor_targets PulpKit_Standalone)
    if(TARGET PulpKit_AU)
        list(APPEND kit_editor_targets PulpKit_AU)
        target_compile_definitions(PulpKit_AU PRIVATE PHYSMOD_KIT_AU=1)
    endif()
    foreach(target IN LISTS kit_editor_targets)
        target_sources(${target} PRIVATE vellum_editor.mm)
        target_compile_definitions(${target} PRIVATE PHYSMOD_KIT_USE_VELLUM)
        set_target_properties(${target} PROPERTIES OBJCXX_STANDARD 20
            BUILD_WITH_INSTALL_RPATH TRUE INSTALL_RPATH "@loader_path/../Frameworks")
        target_link_libraries(${target} PRIVATE Vellum::ApplicationHost)
        set(contents "$<TARGET_BUNDLE_DIR:${target}>/Contents")
        set(snapshot_copy)
        set(editor_resources "${kit_bundle};${kit_bundle}.images.json")
        if(target STREQUAL PulpKit_AU)
            set(snapshot_copy COMMAND ${CMAKE_COMMAND} -E copy_if_different
                "${kit_bundle}.snapshot.json" "${contents}/Resources/kit-studio.snapshot.json")
            list(APPEND editor_resources "${kit_bundle}.snapshot.json")
        endif()
        add_custom_command(TARGET ${target} PRE_LINK
            COMMAND ${CMAKE_COMMAND} -E make_directory "${contents}/Resources" "${contents}/Frameworks"
            COMMAND ${CMAKE_COMMAND} -E copy_directory "${Vellum_FONT_DIR}" "${contents}/Resources/vellum/fonts"
            COMMAND ${CMAKE_COMMAND} -E copy_if_different "${kit_bundle}" "${contents}/Resources/kit-studio.js"
            COMMAND ${CMAKE_COMMAND} -E copy_if_different "${kit_bundle}.images.json" "${contents}/Resources/kit-studio.js.images.json"
            ${snapshot_copy}
            COMMAND ${CMAKE_COMMAND} -E copy_if_different
                "$<TARGET_FILE:Vellum::Authoring>" "$<TARGET_FILE:Vellum::Gpu>"
                "$<TARGET_FILE:Vellum::SkiaDawnProvider>" "${contents}/Frameworks"
            VERBATIM)
        set_property(TARGET ${target} APPEND PROPERTY LINK_DEPENDS
            "${editor_resources}")
    endforeach()
endif()
