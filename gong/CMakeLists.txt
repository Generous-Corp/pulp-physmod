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
    foreach(resource IN ITEMS "${gong_bundle}" "${gong_bundle}.images.json")
        if(NOT EXISTS "${resource}")
            message(FATAL_ERROR "Missing Gong and Drum editor resource: ${resource}")
        endif()
    endforeach()
    target_sources(Gong_Standalone PRIVATE vellum_editor.mm)
    target_compile_definitions(Gong_Standalone PRIVATE PHYSMOD_GONG_USE_VELLUM)
    set_source_files_properties(vellum_editor.mm PROPERTIES COMPILE_OPTIONS "-fobjc-arc")
    set_target_properties(Gong_Standalone PROPERTIES OBJCXX_STANDARD 20
        BUILD_WITH_INSTALL_RPATH TRUE INSTALL_RPATH "@executable_path/../Frameworks")
    target_link_libraries(Gong_Standalone PRIVATE Vellum::ApplicationHost)
    set(contents "$<TARGET_BUNDLE_DIR:Gong_Standalone>/Contents")
    add_custom_command(TARGET Gong_Standalone POST_BUILD
        COMMAND ${CMAKE_COMMAND} -E make_directory "${contents}/Resources" "${contents}/Frameworks"
        COMMAND ${CMAKE_COMMAND} -E copy_directory "${Vellum_FONT_DIR}" "${contents}/Resources/vellum/fonts"
        COMMAND ${CMAKE_COMMAND} -E copy_if_different "${gong_bundle}" "${contents}/Resources/gong-studio.js"
        COMMAND ${CMAKE_COMMAND} -E copy_if_different "${gong_bundle}.images.json" "${contents}/Resources/gong-studio.js.images.json"
        COMMAND ${CMAKE_COMMAND} -E copy_if_different
            "$<TARGET_FILE:Vellum::Authoring>" "$<TARGET_FILE:Vellum::Gpu>"
            "$<TARGET_FILE:Vellum::SkiaDawnProvider>" "${contents}/Frameworks"
        VERBATIM)
    set_property(TARGET Gong_Standalone APPEND PROPERTY LINK_DEPENDS
        "${gong_bundle};${gong_bundle}.images.json")
endif()
