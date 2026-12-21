#pragma once

#include <algorithm>
#include <optional>
#include <string>
#include <string_view>
#include <utility>
#include <vector>

namespace pulp::examples::physical_studio_ui {

/// UI-only state that is stable across editor instances and independent from
/// the audio parameter store. Hosts can persist this blob alongside the
/// processor state so each instrument remembers its own presentation choices.
/// The representation is deliberately tiny and deterministic for automation
/// and preset round-trips.
struct InstrumentUiState {
    std::string instrument_id;
    std::string mode = "easy";
    std::string selected_page = "performance";
    std::vector<std::pair<std::string, bool>> visible_controls;

    bool is_visible(std::string_view id) const {
        const auto it = std::find_if(visible_controls.begin(), visible_controls.end(),
            [id](const auto& entry) { return entry.first == id; });
        return it == visible_controls.end() || it->second;
    }

    void set_visible(std::string_view id, bool visible) {
        const auto it = std::find_if(visible_controls.begin(), visible_controls.end(),
            [id](const auto& entry) { return entry.first == id; });
        if (it != visible_controls.end()) {
            it->second = visible;
            return;
        }
        visible_controls.emplace_back(std::string(id), visible);
    }

    std::string serialize() const {
        std::string out = "pulp-ui-v1|" + instrument_id + "|" + mode + "|" + selected_page + "|";
        for (std::size_t i = 0; i < visible_controls.size(); ++i) {
            if (i) out.push_back(',');
            out += visible_controls[i].first;
            out.push_back('=');
            out.push_back(visible_controls[i].second ? '1' : '0');
        }
        return out;
    }

    static std::optional<InstrumentUiState> deserialize(std::string_view blob) {
        constexpr std::string_view prefix = "pulp-ui-v1|";
        if (!blob.starts_with(prefix)) return std::nullopt;
        std::vector<std::string_view> fields;
        std::size_t begin = prefix.size();
        while (fields.size() < 4) {
            const auto end = blob.find('|', begin);
            if (end == std::string_view::npos) {
                fields.emplace_back(blob.substr(begin));
                break;
            }
            fields.emplace_back(blob.substr(begin, end - begin));
            begin = end + 1;
        }
        if (fields.size() != 4) return std::nullopt;
        InstrumentUiState state;
        state.instrument_id = std::string(fields[0]);
        state.mode = std::string(fields[1]);
        state.selected_page = std::string(fields[2]);
        auto controls = fields[3];
        while (!controls.empty()) {
            const auto comma = controls.find(',');
            const auto token = controls.substr(0, comma);
            const auto equals = token.find('=');
            if (equals == std::string_view::npos || equals == 0 || equals + 2 != token.size())
                return std::nullopt;
            state.set_visible(token.substr(0, equals), token[equals + 1] == '1');
            if (token[equals + 1] != '0' && token[equals + 1] != '1') return std::nullopt;
            if (comma == std::string_view::npos) break;
            controls.remove_prefix(comma + 1);
        }
        return state;
    }
};

} // namespace pulp::examples::physical_studio_ui
