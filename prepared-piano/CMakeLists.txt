# PreparedPiano — a modal string with a movable one-sided preparation
# Validates: a struck modal string plus a single lumped point contact resolved
# in closed form each sample (no Newton iteration), exposing preparation TYPE,
# POSITION and STRENGTH as continuous per-note controls.
#
# The AU entry declares its class as PreparedPianoAU, which the component
# factory derives from this target's name — renaming the target without renaming
# the class breaks the factory symbol at load time, not at build time.

set(PREPARED_PIANO_FORMATS CLAP Standalone)
if(PULP_HAS_VST3)
    list(APPEND PREPARED_PIANO_FORMATS VST3)
endif()
if(APPLE AND PULP_HAS_AUSDK)
    list(APPEND PREPARED_PIANO_FORMATS AU)   # aumu (instrument), via CATEGORY Instrument below
endif()

pulp_add_plugin(PreparedPiano
    FORMATS           ${PREPARED_PIANO_FORMATS}
    PLUGIN_NAME       "PreparedPiano"
    BUNDLE_ID         "com.pulp.prepared-piano"
    MANUFACTURER      "Pulp"
    VERSION           "${PROJECT_VERSION}"
    CATEGORY          Instrument
    PLUGIN_CODE       "PPrP"
    MANUFACTURER_CODE "Pulp"
)

# The voice is built from pulp::signal primitives (the modal bank + denormal
# snap live in core/signal), so the shared Core target carries the dependency.
target_link_libraries(PreparedPiano_Core INTERFACE ${PHYSMOD_SIGNAL_TARGET})

if(PULP_HAS_CLAP AND APPLE)
    add_test(
        NAME clap-dlopen-PreparedPiano
        COMMAND bash -c "python3 -c \"import ctypes; ctypes.CDLL('${CMAKE_BINARY_DIR}/CLAP/PreparedPiano.clap/Contents/MacOS/PreparedPiano'); print('OK')\""
    )
    set_tests_properties(clap-dlopen-PreparedPiano PROPERTIES LABELS "validation;clap" TIMEOUT 10)
endif()

if(PHYSMOD_PREPARED_PIANO_VELLUM_BUNDLE)
    if(NOT APPLE)
        message(FATAL_ERROR "The Prepared Piano Vellum editor requires macOS")
    endif()
    find_package(Vellum CONFIG REQUIRED)
    get_filename_component(piano_bundle "${PHYSMOD_PREPARED_PIANO_VELLUM_BUNDLE}" ABSOLUTE)
    foreach(resource IN ITEMS "${piano_bundle}" "${piano_bundle}.images.json" "${piano_bundle}.snapshot.json")
        if(NOT EXISTS "${resource}")
            message(FATAL_ERROR "Missing Prepared Piano editor resource: ${resource}")
        endif()
    endforeach()
    set_source_files_properties(vellum_editor.mm PROPERTIES COMPILE_OPTIONS "-fobjc-arc")
    set(piano_editor_targets PreparedPiano_Standalone)
    if(TARGET PreparedPiano_AU)
        list(APPEND piano_editor_targets PreparedPiano_AU)
        target_compile_definitions(PreparedPiano_AU PRIVATE PHYSMOD_PREPARED_PIANO_AU=1)
    endif()
    foreach(target IN LISTS piano_editor_targets)
        target_sources(${target} PRIVATE vellum_editor.mm)
        target_compile_definitions(${target} PRIVATE PHYSMOD_PREPARED_PIANO_VELLUM=1)
        set_target_properties(${target} PROPERTIES OBJCXX_STANDARD 20
            BUILD_WITH_INSTALL_RPATH TRUE INSTALL_RPATH "@loader_path/../Frameworks")
        target_link_libraries(${target} PRIVATE Vellum::ApplicationHost)
        set(contents "$<TARGET_BUNDLE_DIR:${target}>/Contents")
        add_custom_command(TARGET ${target} POST_BUILD
            COMMAND ${CMAKE_COMMAND} -E make_directory "${contents}/Resources" "${contents}/Frameworks"
            COMMAND ${CMAKE_COMMAND} -E copy_directory "${Vellum_FONT_DIR}" "${contents}/Resources/vellum/fonts"
            COMMAND ${CMAKE_COMMAND} -E copy_if_different "${piano_bundle}" "${contents}/Resources/prepared-studio.js"
            COMMAND ${CMAKE_COMMAND} -E copy_if_different "${piano_bundle}.images.json" "${contents}/Resources/prepared-studio.js.images.json"
            COMMAND ${CMAKE_COMMAND} -E copy_if_different "${piano_bundle}.snapshot.json" "${contents}/Resources/prepared-studio.snapshot.json"
            COMMAND ${CMAKE_COMMAND} -E copy_if_different
                "$<TARGET_FILE:Vellum::Authoring>" "$<TARGET_FILE:Vellum::Gpu>"
                "$<TARGET_FILE:Vellum::SkiaDawnProvider>" "${contents}/Frameworks"
            VERBATIM)
        set_property(TARGET ${target} APPEND PROPERTY LINK_DEPENDS
            "${piano_bundle};${piano_bundle}.images.json;${piano_bundle}.snapshot.json")
    endforeach()
endif()
