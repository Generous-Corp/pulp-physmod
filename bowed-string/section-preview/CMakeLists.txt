# A distinct MusicDevice identity keeps saved solo cello tracks on their original voice.
pulp_add_plugin(CelloSectionPreview
    FORMATS AU
    PLUGIN_NAME "CelloSectionPreview"
    BUNDLE_ID "com.pulp.bowed-string.cello-section.preview"
    MANUFACTURER "Pulp"
    VERSION "${PROJECT_VERSION}"
    CATEGORY Instrument
    PLUGIN_CODE "PCsp"
    MANUFACTURER_CODE "Pulp"
)
target_link_libraries(CelloSectionPreview_Core INTERFACE BowedStringAssets ${PHYSMOD_SIGNAL_TARGET})
