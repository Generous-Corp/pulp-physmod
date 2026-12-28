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

physmod_editor_package(ModalInstrument "${PHYSMOD_MODAL_VELLUM_BUNDLE}" modal)
pulp_add_plugin(ModalInstrument
    ${physmod_ui_args}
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

physmod_attach_editor(ModalInstrument "${PHYSMOD_MODAL_VELLUM_BUNDLE}" modal-studio PHYSMOD_MODAL_USE_VELLUM)
physmod_attach_notices(ModalInstrument)
