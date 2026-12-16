if(NOT EXISTS "${PHYSMOD_PMS_SOURCE}/Cargo.toml")
    message(FATAL_ERROR "PHYSMOD_PMS_SOURCE must name the PMS source checkout")
endif()
find_program(PHYSMOD_CARGO cargo REQUIRED)
configure_file(Cargo.toml.in Cargo.toml @ONLY)
set(trumpet_rust_target "${CMAKE_CURRENT_BINARY_DIR}/cargo")
set(trumpet_engine "${trumpet_rust_target}/release/libphysmod_trumpet.a")
file(GLOB_RECURSE trumpet_pms_inputs CONFIGURE_DEPENDS
    "${PHYSMOD_PMS_SOURCE}/src/*")
add_custom_command(OUTPUT "${trumpet_engine}"
    COMMAND "${PHYSMOD_CARGO}" build --release --offline --jobs 1
        --manifest-path "${CMAKE_CURRENT_BINARY_DIR}/Cargo.toml"
        --target-dir "${trumpet_rust_target}"
    DEPENDS engine.rs "${CMAKE_CURRENT_BINARY_DIR}/Cargo.toml"
        "${PHYSMOD_PMS_SOURCE}/Cargo.toml" ${trumpet_pms_inputs}
    VERBATIM)
add_custom_target(TrumpetEngineBuild DEPENDS "${trumpet_engine}")
add_library(TrumpetEngine STATIC IMPORTED)
set_target_properties(TrumpetEngine PROPERTIES IMPORTED_LOCATION "${trumpet_engine}")
add_dependencies(TrumpetEngine TrumpetEngineBuild)

set(TRUMPET_FORMATS CLAP)
if(PHYSMOD_TRUMPET_VELLUM_BUNDLE)
    if(NOT APPLE)
        message(FATAL_ERROR "The embedded Trumpet Vellum editor requires macOS")
    endif()
    list(APPEND TRUMPET_FORMATS Standalone)
endif()

pulp_add_plugin(Trumpet
    FORMATS ${TRUMPET_FORMATS}
    PLUGIN_NAME "Trumpet"
    BUNDLE_ID "com.pulp.physmod.trumpet"
    MANUFACTURER "Pulp"
    VERSION "${PROJECT_VERSION}"
    CATEGORY Instrument
    PLUGIN_CODE "PTrp"
    MANUFACTURER_CODE "Pulp")
target_link_libraries(Trumpet_Core INTERFACE TrumpetEngine)

if(PHYSMOD_TRUMPET_VELLUM_BUNDLE)
    find_package(Vellum CONFIG REQUIRED)
    get_filename_component(trumpet_bundle "${PHYSMOD_TRUMPET_VELLUM_BUNDLE}" ABSOLUTE)
    foreach(resource IN ITEMS "${trumpet_bundle}" "${trumpet_bundle}.images.json")
        if(NOT EXISTS "${resource}")
            message(FATAL_ERROR "Missing Trumpet editor resource: ${resource}")
        endif()
    endforeach()
    target_sources(Trumpet_Standalone PRIVATE vellum_editor.mm)
    set_source_files_properties(vellum_editor.mm PROPERTIES COMPILE_OPTIONS "-fobjc-arc")
    set_target_properties(Trumpet_Standalone PROPERTIES OBJCXX_STANDARD 20
        BUILD_WITH_INSTALL_RPATH TRUE INSTALL_RPATH "@executable_path/../Frameworks")
    target_link_libraries(Trumpet_Standalone PRIVATE Vellum::ApplicationHost)
    # The Darwin linker can keep absolute Cargo member paths in its debug map.
    # Drop that map from the distributable standalone.
    target_link_options(Trumpet_Standalone PRIVATE "$<$<CONFIG:Release>:LINKER:-S>")
    set(contents "$<TARGET_BUNDLE_DIR:Trumpet_Standalone>/Contents")
    add_custom_command(TARGET Trumpet_Standalone POST_BUILD
        COMMAND ${CMAKE_COMMAND} -E make_directory "${contents}/Resources" "${contents}/Frameworks"
        COMMAND ${CMAKE_COMMAND} -E copy_directory "${Vellum_FONT_DIR}" "${contents}/Resources/vellum/fonts"
        COMMAND ${CMAKE_COMMAND} -E copy_if_different "${trumpet_bundle}" "${contents}/Resources/trumpet-studio.js"
        COMMAND ${CMAKE_COMMAND} -E copy_if_different "${trumpet_bundle}.images.json" "${contents}/Resources/trumpet-studio.js.images.json"
        COMMAND ${CMAKE_COMMAND} -E copy_if_different
            "$<TARGET_FILE:Vellum::Authoring>" "$<TARGET_FILE:Vellum::Gpu>"
            "$<TARGET_FILE:Vellum::SkiaDawnProvider>" "${contents}/Frameworks"
        VERBATIM)
    set_property(TARGET Trumpet_Standalone APPEND PROPERTY LINK_DEPENDS
        "${trumpet_bundle};${trumpet_bundle}.images.json")
    foreach(profile IN ITEMS c-trumpet piccolo-trumpet bb-flugelhorn eb-flugelhorn french-horn-f french-horn-bb euphonium eb-tuba bass-tuba alto-trombone tenor-trombone tenor-bass-trombone bass-trombone double-bass-trombone)
        set(script "${PHYSMOD_TRUMPET_VARIANT_BUNDLES}/${profile}.js")
        set(images "${script}.images.json")
        if(PHYSMOD_TRUMPET_VARIANT_BUNDLES)
            if(NOT EXISTS "${script}")
                message(FATAL_ERROR "Missing brass profile resource: ${script}")
            endif()
            if(NOT EXISTS "${images}")
                message(FATAL_ERROR "Missing brass profile resource: ${images}")
            endif()
            add_custom_command(TARGET Trumpet_Standalone POST_BUILD
                COMMAND ${CMAKE_COMMAND} -E copy_if_different "${script}" "${images}" "${contents}/Resources/"
                VERBATIM)
            set_property(TARGET Trumpet_Standalone APPEND PROPERTY LINK_DEPENDS "${script};${images}")
        else()
            add_custom_command(TARGET Trumpet_Standalone POST_BUILD
                COMMAND ${CMAKE_COMMAND} -E rm -f
                    "${contents}/Resources/${profile}.js" "${contents}/Resources/${profile}.js.images.json"
                VERBATIM)
        endif()
    endforeach()
endif()
