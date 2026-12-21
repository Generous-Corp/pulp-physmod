#pragma once

#include <memory>

namespace pulp::audio {
class RollingAudioCaptureBuffer;
}

namespace pulp::format {
class EditorFactory;
class Processor;
}

namespace pulp::examples {
format::EditorFactory* bowed_string_editor_factory();
std::unique_ptr<format::Processor> create_vellum_bowed_string(
    audio::RollingAudioCaptureBuffer* capture = nullptr);
}
