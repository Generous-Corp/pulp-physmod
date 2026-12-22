# ModalInstrument — one polyphonic, spec-driven modal instrument.
# Validates the platform thesis: an instrument is a ModalSpec (modes +
# excitation + position maps), and this one Processor plays any of them. It
# ships with a tuned-marimba spec built in so it makes sound out of the box.
#
# The AU entry declares its class as ModalInstrumentAU, which the component
# factory derives from this target's name — renaming the target without
# renaming the class breaks the factory symbol at load time, not at build time.

set(MODAL_INSTRUMENT_FORMATS CLAP Standalone)
if(PULP_HAS_VST3)
    list(APPEND MODAL_INSTRUMENT_FORMATS VST3)
endif()
if(APPLE AND PULP_HAS_AUSDK)
    list(APPEND MODAL_INSTRUMENT_FORMATS AU)   # aumu (instrument), via CATEGORY Instrument below
endif()

pulp_add_plugin(ModalInstrument
    FORMATS           ${MODAL_INSTRUMENT_FORMATS}
    PLUGIN_NAME       "ModalInstrument"
    BUNDLE_ID         "com.pulp.modal-instrument"
    MANUFACTURER      "Pulp"
    VERSION           "${PROJECT_VERSION}"
    CATEGORY          Instrument
    PLUGIN_CODE       "PMod"
    MANUFACTURER_CODE "Pulp"
)

# The voice is a ModalBankT struck by a contact pulse, resolved from a
# ModalSpec — both live in core/signal — so the shared Core target carries the
# dependency.
target_link_libraries(ModalInstrument_Core INTERFACE ${PHYSMOD_SIGNAL_TARGET})

if(PULP_HAS_CLAP AND APPLE)
    add_test(
        NAME clap-dlopen-ModalInstrument
        COMMAND bash -c "python3 -c \"import ctypes; ctypes.CDLL('${CMAKE_BINARY_DIR}/CLAP/ModalInstrument.clap/Contents/MacOS/ModalInstrument'); print('OK')\""
    )
    set_tests_properties(clap-dlopen-ModalInstrument PROPERTIES LABELS "validation;clap" TIMEOUT 10)
endif()

if(PHYSMOD_MODAL_VELLUM_BUNDLE)
    if(NOT APPLE)
        message(FATAL_ERROR "The Modal Bars Vellum editor requires macOS")
    endif()
    find_package(Vellum CONFIG REQUIRED)
    get_filename_component(modal_bundle "${PHYSMOD_MODAL_VELLUM_BUNDLE}" ABSOLUTE)
    set(modal_resources "${modal_bundle}" "${modal_bundle}.images.json")
    if(TARGET ModalInstrument_AU)
        list(APPEND modal_resources "${modal_bundle}.snapshot.json")
    endif()
    foreach(resource IN LISTS modal_resources)
        if(NOT EXISTS "${resource}")
            message(FATAL_ERROR "Missing Modal Bars editor resource: ${resource}")
        endif()
    endforeach()
    set_source_files_properties(vellum_editor.mm PROPERTIES COMPILE_OPTIONS "-fobjc-arc")
    set(modal_editor_targets ModalInstrument_Standalone)
    if(TARGET ModalInstrument_AU)
        list(APPEND modal_editor_targets ModalInstrument_AU)
        target_compile_definitions(ModalInstrument_AU PRIVATE PHYSMOD_MODAL_AU=1)
    endif()
    foreach(target IN LISTS modal_editor_targets)
        target_sources(${target} PRIVATE vellum_editor.mm)
        target_compile_definitions(${target} PRIVATE PHYSMOD_MODAL_USE_VELLUM)
        set_target_properties(${target} PROPERTIES OBJCXX_STANDARD 20
            BUILD_WITH_INSTALL_RPATH TRUE INSTALL_RPATH "@loader_path/../Frameworks")
        target_link_libraries(${target} PRIVATE Vellum::ApplicationHost)
        set(contents "$<TARGET_BUNDLE_DIR:${target}>/Contents")
        set(snapshot_copy)
        set(editor_resources "${modal_bundle};${modal_bundle}.images.json")
        if(target STREQUAL ModalInstrument_AU)
            set(snapshot_copy COMMAND ${CMAKE_COMMAND} -E copy_if_different
                "${modal_bundle}.snapshot.json" "${contents}/Resources/modal-studio.snapshot.json")
            list(APPEND editor_resources "${modal_bundle}.snapshot.json")
        endif()
        add_custom_command(TARGET ${target} POST_BUILD
            COMMAND ${CMAKE_COMMAND} -E make_directory "${contents}/Resources" "${contents}/Frameworks"
            COMMAND ${CMAKE_COMMAND} -E copy_directory "${Vellum_FONT_DIR}" "${contents}/Resources/vellum/fonts"
            COMMAND ${CMAKE_COMMAND} -E copy_if_different "${modal_bundle}" "${contents}/Resources/modal-studio.js"
            COMMAND ${CMAKE_COMMAND} -E copy_if_different "${modal_bundle}.images.json" "${contents}/Resources/modal-studio.js.images.json"
            ${snapshot_copy}
            COMMAND ${CMAKE_COMMAND} -E copy_if_different
                "$<TARGET_FILE:Vellum::Authoring>" "$<TARGET_FILE:Vellum::Gpu>"
                "$<TARGET_FILE:Vellum::SkiaDawnProvider>" "${contents}/Frameworks"
            VERBATIM)
        set_property(TARGET ${target} APPEND PROPERTY LINK_DEPENDS
            "${editor_resources}")
    endforeach()
endif()
