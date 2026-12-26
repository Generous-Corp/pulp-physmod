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
    if(PULP_HAS_AUSDK)
        list(APPEND TRUMPET_FORMATS AU)
    endif()
endif()

if(PHYSMOD_TRUMPET_VELLUM_BUNDLE)
    physmod_editor_package(Trumpet "${PHYSMOD_TRUMPET_VARIANT_BUNDLES}" trumpet)
endif()
pulp_add_plugin(Trumpet
    ${physmod_ui_args}
    FORMATS ${TRUMPET_FORMATS}
    PLUGIN_NAME "Trumpet"
    BUNDLE_ID "com.pulp.physmod.trumpet"
    MANUFACTURER "Pulp"
    VERSION "${PROJECT_VERSION}"
    CATEGORY Instrument
    ACCEPTS_MIDI
    PLUGIN_CODE "PTrp"
    MANUFACTURER_CODE "Pulp")
target_link_libraries(Trumpet_Core INTERFACE TrumpetEngine)

if(PHYSMOD_TRUMPET_VELLUM_BUNDLE)
    find_package(Vellum CONFIG REQUIRED)
    get_filename_component(trumpet_bundle "${PHYSMOD_TRUMPET_VELLUM_BUNDLE}" ABSOLUTE)
    set(trumpet_targets Trumpet_Standalone)
    if(PHYSMOD_TRUMPET_VARIANT_BUNDLES)
        list(APPEND trumpet_targets Trumpet_CLAP)
        target_compile_definitions(Trumpet_CLAP PRIVATE PHYSMOD_TRUMPET_VELLUM_EDITOR=1)
    endif()
    if(TARGET Trumpet_AU)
        list(APPEND trumpet_targets Trumpet_AU)
        target_compile_definitions(Trumpet_AU PRIVATE PHYSMOD_TRUMPET_VELLUM_EDITOR=1 PHYSMOD_TRUMPET_AU=1)
    endif()
    target_compile_definitions(Trumpet_Standalone PRIVATE PHYSMOD_TRUMPET_STANDALONE=1)
    set_source_files_properties(vellum_editor.mm PROPERTIES COMPILE_OPTIONS "-fobjc-arc")

    set(variants c-trumpet piccolo-trumpet bb-flugelhorn eb-flugelhorn french-horn-f
        french-horn-bb euphonium eb-tuba bass-tuba alto-trombone tenor-trombone
        tenor-bass-trombone bass-trombone double-bass-trombone)
    set(brass_resources)
    set(stale_resources)
    foreach(suffix IN ITEMS "" ".images.json" ".snapshot.json")
        if(NOT EXISTS "${trumpet_bundle}${suffix}")
            message(FATAL_ERROR "Missing Trumpet editor resource: ${trumpet_bundle}${suffix}")
        endif()
        foreach(profile IN LISTS variants)
            set(resource "${profile}.js${suffix}")
            if(PHYSMOD_TRUMPET_VARIANT_BUNDLES)
                set(path "${PHYSMOD_TRUMPET_VARIANT_BUNDLES}/${resource}")
                if(NOT EXISTS "${path}")
                    message(FATAL_ERROR "Missing brass profile resource: ${path}")
                endif()
                list(APPEND brass_resources "${path}")
            else()
                list(APPEND stale_resources "${resource}")
            endif()
        endforeach()
    endforeach()
    foreach(target IN LISTS trumpet_targets)
        target_sources(${target} PRIVATE vellum_editor.mm)
        set_target_properties(${target} PROPERTIES OBJCXX_STANDARD 20
            BUILD_WITH_INSTALL_RPATH TRUE INSTALL_RPATH "@loader_path/../Frameworks")
        target_link_libraries(${target} PRIVATE Vellum::ApplicationHost)
        # Drop the Darwin debug map so Cargo member paths do not enter the bundle.
        target_link_options(${target} PRIVATE "$<$<CONFIG:Release>:LINKER:-S>")
        set(contents "$<TARGET_BUNDLE_DIR:${target}>/Contents")
        add_custom_command(TARGET ${target} PRE_LINK
            COMMAND ${CMAKE_COMMAND} -E make_directory "${contents}/Resources" "${contents}/Frameworks"
            COMMAND ${CMAKE_COMMAND} -E copy_directory "${Vellum_FONT_DIR}" "${contents}/Resources/vellum/fonts"
            COMMAND ${CMAKE_COMMAND} -E copy_if_different "${trumpet_bundle}" "${contents}/Resources/trumpet-studio.js"
            COMMAND ${CMAKE_COMMAND} -E copy_if_different "${trumpet_bundle}.images.json" "${contents}/Resources/trumpet-studio.js.images.json"
            COMMAND ${CMAKE_COMMAND} -E copy_if_different "${trumpet_bundle}.snapshot.json" "${contents}/Resources/trumpet-studio.js.snapshot.json"
            COMMAND ${CMAKE_COMMAND} -E copy_if_different
                "$<TARGET_FILE:Vellum::Authoring>" "$<TARGET_FILE:Vellum::Gpu>"
                "$<TARGET_FILE:Vellum::SkiaDawnProvider>" "${contents}/Frameworks"
            VERBATIM)
        set_property(TARGET ${target} APPEND PROPERTY LINK_DEPENDS
            "${trumpet_bundle};${trumpet_bundle}.images.json;${trumpet_bundle}.snapshot.json;${brass_resources}")
        if(brass_resources)
            add_custom_command(TARGET ${target} POST_BUILD
                COMMAND ${CMAKE_COMMAND} -E copy_if_different ${brass_resources} "${contents}/Resources/"
                VERBATIM)
        else()
            set(stale_paths ${stale_resources})
            list(TRANSFORM stale_paths PREPEND "${contents}/Resources/")
            add_custom_command(TARGET ${target} POST_BUILD
                COMMAND ${CMAKE_COMMAND} -E rm -f ${stale_paths}
                VERBATIM)
        endif()
    endforeach()
endif()
physmod_attach_notices(Trumpet)
