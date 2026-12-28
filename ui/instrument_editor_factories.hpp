#pragma once

// Declarations for Pulp's generated UI package hooks. Implementations and
// artwork stay in the instrument modules and out of the shared SDK.
namespace pulp::format { class EditorFactory; }

namespace pulp::examples {
format::EditorFactory* va_drum_editor_factory();
format::EditorFactory* pulp_kit_editor_factory();
format::EditorFactory* gong_editor_factory();
format::EditorFactory* modal_editor_factory();
format::EditorFactory* prepared_piano_editor_factory();
format::EditorFactory* trumpet_editor_factory();
format::EditorFactory* woodwind_editor_factory();
} // namespace pulp::examples
