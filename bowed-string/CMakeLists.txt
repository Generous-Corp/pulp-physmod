# BowedString — a McIntyre-Schumacher-Woodhouse digital-waveguide bowed string
# Validates: a self-sustaining stick-slip friction junction between two
# fractional-delay string segments — a nonlinear feedback loop that holds a
# bounded Helmholtz limit cycle (sustains, does not decay) and cannot run away.
#
# The AU entry declares its class as BowedStringAU, which the component factory
# derives from this target's name — renaming the target without renaming the
# class breaks the factory symbol at load time, not at build time.

set(BOWED_STRING_FORMATS CLAP Standalone)
if(PULP_HAS_VST3)
    list(APPEND BOWED_STRING_FORMATS VST3)
endif()
if(APPLE AND PULP_HAS_AUSDK)
    list(APPEND BOWED_STRING_FORMATS AU)   # aumu (instrument), via CATEGORY Instrument below
endif()

if(PHYSMOD_VELLUM_BUNDLE)
    add_library(BowedStringImportedEditor INTERFACE)
    target_include_directories(BowedStringImportedEditor INTERFACE "${CMAKE_CURRENT_SOURCE_DIR}")
    set_target_properties(BowedStringImportedEditor PROPERTIES
        PULP_EDITOR_FACTORY_FUNCTION "pulp::examples::bowed_string_editor_factory"
        PULP_EDITOR_FACTORY_HEADER "vellum_editor.hpp")
    set(_bowed_string_ui UI BowedStringImportedEditor)
endif()

pulp_add_plugin(BowedString
    FORMATS           ${BOWED_STRING_FORMATS}
    PLUGIN_NAME       "BowedString"
    BUNDLE_ID         "com.pulp.bowed-string"
    MANUFACTURER      "Pulp"
    VERSION           "${PROJECT_VERSION}"
    CATEGORY          Instrument
    PLUGIN_CODE       "PBoS"
    MANUFACTURER_CODE "Pulp"
    ${_bowed_string_ui}
)

# The accepted Claude Design cello surface is embedded into every format
# target so the standalone and plug-in editors never depend on a build-tree
# path or the authoring project at runtime.
pulp_add_binary_data(BowedStringAssets
    SOURCES "${CMAKE_CURRENT_SOURCE_DIR}/assets/cello-physical-studio.png"
    NAMESPACE bowed_string_assets)
target_link_libraries(BowedString_Core INTERFACE BowedStringAssets)

# The voice reads the delays with the stateless Lagrange helper and snaps
# denormals — both live in core/signal — so the shared Core target carries the
# dependency.
target_link_libraries(BowedString_Core INTERFACE ${PHYSMOD_SIGNAL_TARGET})

if(PHYSMOD_VELLUM_BUNDLE)
    if(NOT APPLE)
        message(FATAL_ERROR "The embedded BowedString Vellum editor requires macOS")
    endif()
    find_package(Vellum CONFIG REQUIRED)
    if(NOT TARGET Vellum::ApplicationHost OR NOT IS_DIRECTORY "${Vellum_FONT_DIR}")
        message(FATAL_ERROR "Vellum SDK must provide ApplicationHost and its packaged fonts")
    endif()
    get_filename_component(_vellum_bundle "${PHYSMOD_VELLUM_BUNDLE}" ABSOLUTE)
    foreach(_resource IN ITEMS "${_vellum_bundle}" "${_vellum_bundle}.snapshot.json")
        if(NOT EXISTS "${_resource}")
            message(FATAL_ERROR "Missing Vellum editor resource: ${_resource}")
        endif()
    endforeach()
    target_compile_definitions(BowedString_Standalone PRIVATE PHYSMOD_BOWED_STRING_STANDALONE=1)
    set(_editor_targets BowedString_Standalone)
    foreach(_format IN ITEMS AU CLAP VST3)
        if(TARGET BowedString_${_format})
            list(APPEND _editor_targets BowedString_${_format})
        endif()
    endforeach()
    set_source_files_properties(vellum_editor.mm PROPERTIES COMPILE_OPTIONS "-fobjc-arc")
    foreach(_editor_target IN LISTS _editor_targets)
        target_sources(${_editor_target} PRIVATE vellum_editor.mm)
        set_target_properties(${_editor_target} PROPERTIES OBJCXX_STANDARD 20
            BUILD_WITH_INSTALL_RPATH TRUE INSTALL_RPATH "@loader_path/../Frameworks")
        target_compile_definitions(${_editor_target} PRIVATE PHYSMOD_VELLUM_EDITOR=1)
        target_link_libraries(${_editor_target} PRIVATE Vellum::ApplicationHost)
        add_custom_command(TARGET ${_editor_target} PRE_LINK
            COMMAND ${CMAKE_COMMAND} -E make_directory
                "$<TARGET_BUNDLE_DIR:${_editor_target}>/Contents/Resources"
                "$<TARGET_BUNDLE_DIR:${_editor_target}>/Contents/Frameworks"
            COMMAND ${CMAKE_COMMAND} -E copy_directory "${Vellum_FONT_DIR}"
                "$<TARGET_BUNDLE_DIR:${_editor_target}>/Contents/Resources/vellum/fonts"
            COMMAND ${CMAKE_COMMAND} -E copy_if_different "${_vellum_bundle}"
                "$<TARGET_BUNDLE_DIR:${_editor_target}>/Contents/Resources/physical-studio.js"
            COMMAND ${CMAKE_COMMAND} -E copy_if_different "${_vellum_bundle}.snapshot.json"
                "$<TARGET_BUNDLE_DIR:${_editor_target}>/Contents/Resources/physical-studio.snapshot.json"
            COMMAND ${CMAKE_COMMAND} -E copy_if_different
                "$<TARGET_FILE:Vellum::Authoring>" "$<TARGET_FILE:Vellum::Gpu>"
                "$<TARGET_FILE:Vellum::SkiaDawnProvider>"
                "$<TARGET_BUNDLE_DIR:${_editor_target}>/Contents/Frameworks"
            VERBATIM)
        if(EXISTS "${_vellum_bundle}.images.json")
            add_custom_command(TARGET ${_editor_target} POST_BUILD
                COMMAND ${CMAKE_COMMAND} -E copy_if_different "${_vellum_bundle}.images.json"
                    "$<TARGET_BUNDLE_DIR:${_editor_target}>/Contents/Resources/physical-studio.js.images.json"
                VERBATIM)
        else()
            add_custom_command(TARGET ${_editor_target} POST_BUILD
                COMMAND ${CMAKE_COMMAND} -E rm -f
                    "$<TARGET_BUNDLE_DIR:${_editor_target}>/Contents/Resources/physical-studio.js.images.json"
                VERBATIM)
        endif()
        set_property(TARGET ${_editor_target} APPEND PROPERTY LINK_DEPENDS
            "${_vellum_bundle};${_vellum_bundle}.snapshot.json")
        if(EXISTS "${_vellum_bundle}.images.json")
            set_property(TARGET ${_editor_target} APPEND PROPERTY LINK_DEPENDS
                "${_vellum_bundle}.images.json")
        endif()
        foreach(_profile IN ITEMS violin viola double-bass)
            foreach(_suffix IN ITEMS ".js" ".js.snapshot.json" ".js.images.json")
                set(_resource_suffix "${_suffix}")
                if(_suffix STREQUAL ".js.snapshot.json")
                    set(_resource_suffix ".snapshot.json")
                endif()
                set(_destination "$<TARGET_BUNDLE_DIR:${_editor_target}>/Contents/Resources/physical-studio-${_profile}${_resource_suffix}")
                if(PHYSMOD_VELLUM_STRING_BUNDLES)
                    set(_variant "${PHYSMOD_VELLUM_STRING_BUNDLES}/${_profile}${_suffix}")
                    if(NOT EXISTS "${_variant}")
                        message(FATAL_ERROR "Missing Vellum instrument resource: ${_variant}")
                    endif()
                    add_custom_command(TARGET ${_editor_target} POST_BUILD
                        COMMAND ${CMAKE_COMMAND} -E copy_if_different "${_variant}" "${_destination}"
                        VERBATIM)
                    set_property(TARGET ${_editor_target} APPEND PROPERTY LINK_DEPENDS "${_variant}")
                else()
                    add_custom_command(TARGET ${_editor_target} POST_BUILD
                        COMMAND ${CMAKE_COMMAND} -E rm -f "${_destination}" VERBATIM)
                endif()
            endforeach()
        endforeach()
    endforeach()

endif()

if(PULP_HAS_CLAP AND APPLE)
    add_test(
        NAME clap-dlopen-BowedString
        COMMAND bash -c "python3 -c \"import ctypes; ctypes.CDLL('${CMAKE_BINARY_DIR}/CLAP/BowedString.clap/Contents/MacOS/BowedString'); print('OK')\""
    )
    set_tests_properties(clap-dlopen-BowedString PROPERTIES LABELS "validation;clap" TIMEOUT 10)
endif()

option(PHYSMOD_CELLO_SECTION_AU_PREVIEW "Build a separate cello section AU for local auditions" OFF)
if(PHYSMOD_CELLO_SECTION_AU_PREVIEW)
    if(NOT APPLE OR NOT PULP_HAS_AUSDK)
        message(FATAL_ERROR "The cello section audition requires the macOS AU SDK")
    endif()
    add_subdirectory(section-preview)
endif()
physmod_attach_notices(BowedString)
