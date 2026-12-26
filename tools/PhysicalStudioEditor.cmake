# Single-instrument editors share the same hosted processor factory and resources
# in every format. Multi-profile families supply their own per-profile sidecars.
function(physmod_attach_editor product script resource standalone_define)
    if(NOT script)
        return()
    endif()
    if(NOT APPLE)
        message(FATAL_ERROR "The ${product} Vellum editor requires macOS")
    endif()
    find_package(Vellum CONFIG REQUIRED)
    get_filename_component(script "${script}" ABSOLUTE)
    set(inputs "${script}" "${script}.images.json" "${script}.snapshot.json")
    foreach(input IN LISTS inputs)
        if(NOT EXISTS "${input}")
            message(FATAL_ERROR "Missing ${product} editor resource: ${input}")
        endif()
    endforeach()
    set_source_files_properties(vellum_editor.mm PROPERTIES COMPILE_OPTIONS "-fobjc-arc")
    foreach(format IN ITEMS Standalone AU CLAP VST3)
        set(target "${product}_${format}")
        if(NOT TARGET "${target}")
            continue()
        endif()
        target_sources(${target} PRIVATE vellum_editor.mm)
        if(format STREQUAL "Standalone")
            target_compile_definitions(${target} PRIVATE ${standalone_define}=1)
        else()
            target_compile_definitions(${target} PRIVATE PHYSMOD_HOSTED_VELLUM=1)
        endif()
        set_target_properties(${target} PROPERTIES OBJCXX_STANDARD 20
            BUILD_WITH_INSTALL_RPATH TRUE INSTALL_RPATH "@loader_path/../Frameworks")
        target_link_libraries(${target} PRIVATE Vellum::ApplicationHost)
        set(contents "$<TARGET_BUNDLE_DIR:${target}>/Contents")
        add_custom_command(TARGET ${target} PRE_LINK
            COMMAND ${CMAKE_COMMAND} -E make_directory "${contents}/Resources" "${contents}/Frameworks"
            COMMAND ${CMAKE_COMMAND} -E copy_directory "${Vellum_FONT_DIR}" "${contents}/Resources/vellum/fonts"
            COMMAND ${CMAKE_COMMAND} -E copy_if_different "${script}" "${contents}/Resources/${resource}.js"
            COMMAND ${CMAKE_COMMAND} -E copy_if_different "${script}.images.json" "${contents}/Resources/${resource}.js.images.json"
            COMMAND ${CMAKE_COMMAND} -E copy_if_different "${script}.snapshot.json" "${contents}/Resources/${resource}.snapshot.json"
            COMMAND ${CMAKE_COMMAND} -E copy_if_different
                "$<TARGET_FILE:Vellum::Authoring>" "$<TARGET_FILE:Vellum::Gpu>"
                "$<TARGET_FILE:Vellum::SkiaDawnProvider>" "${contents}/Frameworks"
            VERBATIM)
        set_property(TARGET ${target} APPEND PROPERTY LINK_DEPENDS "${inputs}")
    endforeach()
endfunction()

# Ship the attribution in the original bundles, including locally tested builds.
function(physmod_attach_notices product)
    if(NOT APPLE)
        return()
    endif()
    set(files "${PROJECT_SOURCE_DIR}/notices/PMS-NOTICE.txt" "${PROJECT_SOURCE_DIR}/notices/PMS-Apache-2.0.txt")
    set_source_files_properties(${files} PROPERTIES MACOSX_PACKAGE_LOCATION Resources)
    foreach(format IN ITEMS Standalone AU CLAP VST3)
        if(TARGET ${product}_${format})
            target_sources(${product}_${format} PRIVATE ${files})
        endif()
    endforeach()
endfunction()
