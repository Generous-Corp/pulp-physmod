# Gong — a struck thin-plate modal cloud with a bounded nonlinear bloom.
# Validates: a dense inharmonic modal bank (hundreds of modes) plus a block-rate,
# energy-conserving three-wave coupling that reproduces the amplitude-dependent
# spectral bloom of a tam-tam — the one nonlinearity no FFT pipeline can express.
#
# The AU entry declares its class as GongAU, which the component factory derives
# from this target's name — renaming the target without renaming the class breaks
# the factory symbol at load time, not at build time.

set(GONG_FORMATS CLAP Standalone)
if(PULP_HAS_VST3)
    list(APPEND GONG_FORMATS VST3)
endif()
if(APPLE AND PULP_HAS_AUSDK)
    list(APPEND GONG_FORMATS AU)   # aumu (instrument), via CATEGORY Instrument below
endif()

pulp_add_plugin(Gong
    FORMATS           ${GONG_FORMATS}
    PLUGIN_NAME       "Gong"
    BUNDLE_ID         "com.pulp.gong"
    MANUFACTURER      "Pulp"
    VERSION           "${PROJECT_VERSION}"
    CATEGORY          Instrument
    PLUGIN_CODE       "PGng"
    MANUFACTURER_CODE "Pulp"
)

# The plate is built from pulp::signal primitives (ModalBankT's coupled-form
# core lives in core/signal), so the shared Core target carries the dependency.
target_link_libraries(Gong_Core INTERFACE ${PHYSMOD_SIGNAL_TARGET})

if(PULP_HAS_CLAP AND APPLE)
    add_test(
        NAME clap-dlopen-Gong
        COMMAND bash -c "python3 -c \"import ctypes; ctypes.CDLL('${CMAKE_BINARY_DIR}/CLAP/Gong.clap/Contents/MacOS/Gong'); print('OK')\""
    )
    set_tests_properties(clap-dlopen-Gong PROPERTIES LABELS "validation;clap" TIMEOUT 10)
endif()

if(PHYSMOD_GONG_VELLUM_BUNDLE)
    if(NOT APPLE)
        message(FATAL_ERROR "The Gong and Drum Vellum editor requires macOS")
    endif()
    find_package(Vellum CONFIG REQUIRED)
    get_filename_component(gong_bundle "${PHYSMOD_GONG_VELLUM_BUNDLE}" ABSOLUTE)
    set(gong_resources "${gong_bundle}" "${gong_bundle}.images.json")
    if(TARGET Gong_AU)
        list(APPEND gong_resources "${gong_bundle}.snapshot.json")
    endif()
    foreach(resource IN LISTS gong_resources)
        if(NOT EXISTS "${resource}")
            message(FATAL_ERROR "Missing Gong and Drum editor resource: ${resource}")
        endif()
    endforeach()
    set_source_files_properties(vellum_editor.mm PROPERTIES COMPILE_OPTIONS "-fobjc-arc")
    set(gong_editor_targets Gong_Standalone)
    if(TARGET Gong_AU)
        list(APPEND gong_editor_targets Gong_AU)
        target_compile_definitions(Gong_AU PRIVATE PHYSMOD_GONG_AU=1)
    endif()
    foreach(target IN LISTS gong_editor_targets)
        target_sources(${target} PRIVATE vellum_editor.mm)
        target_compile_definitions(${target} PRIVATE PHYSMOD_GONG_USE_VELLUM)
        set_target_properties(${target} PROPERTIES OBJCXX_STANDARD 20
            BUILD_WITH_INSTALL_RPATH TRUE INSTALL_RPATH "@loader_path/../Frameworks")
        target_link_libraries(${target} PRIVATE Vellum::ApplicationHost)
        set(contents "$<TARGET_BUNDLE_DIR:${target}>/Contents")
        set(snapshot_copy)
        set(editor_resources "${gong_bundle};${gong_bundle}.images.json")
        if(target STREQUAL Gong_AU)
            set(snapshot_copy COMMAND ${CMAKE_COMMAND} -E copy_if_different
                "${gong_bundle}.snapshot.json" "${contents}/Resources/gong-studio.snapshot.json")
            list(APPEND editor_resources "${gong_bundle}.snapshot.json")
        endif()
        add_custom_command(TARGET ${target} PRE_LINK
            COMMAND ${CMAKE_COMMAND} -E make_directory "${contents}/Resources" "${contents}/Frameworks"
            COMMAND ${CMAKE_COMMAND} -E copy_directory "${Vellum_FONT_DIR}" "${contents}/Resources/vellum/fonts"
            COMMAND ${CMAKE_COMMAND} -E copy_if_different "${gong_bundle}" "${contents}/Resources/gong-studio.js"
            COMMAND ${CMAKE_COMMAND} -E copy_if_different "${gong_bundle}.images.json" "${contents}/Resources/gong-studio.js.images.json"
            ${snapshot_copy}
            COMMAND ${CMAKE_COMMAND} -E copy_if_different
                "$<TARGET_FILE:Vellum::Authoring>" "$<TARGET_FILE:Vellum::Gpu>"
                "$<TARGET_FILE:Vellum::SkiaDawnProvider>" "${contents}/Frameworks"
            VERBATIM)
        set_property(TARGET ${target} APPEND PROPERTY LINK_DEPENDS
            "${editor_resources}")
    endforeach()
endif()
