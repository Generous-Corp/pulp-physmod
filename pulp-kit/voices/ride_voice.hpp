#pragma once

#include <pulp/signal/modal_bank.hpp>
#include <array>
#include <cmath>

namespace pulp::examples {

// Striking the dome emphasizes a smaller set of longer-lived modes.
// Separate banks let the plate keep ringing through a bell accent.
class RideVoice {
public:
    void prepare(double rate, bool bell) {
        rate_ = rate;
        bell_ = bell;
        bank_.prepare(rate, 32);
        tune_ = -1;
        reset();
    }

    void configure(double tune, double decay, double tone) {
        if (tune == tune_ && decay == decay_ && tone == tone_) return;
        tune_ = tune;
        decay_ = decay;
        tone_ = tone;
        std::array<signal::ModalMode, 32> modes{};
        constexpr double ratios[] = {1, 1.37, 1.76, 2.4, 2.89, 3.31, 3.52, 4.11,
            4.32, 4.77, 5.12, 5.46, 5.93, 6.16, 6.83, 7.14,
            7.28, 7.91, 8.26, 8.59, 9.14, 9.72, 10.1, 10.81,
            11.24, 11.63, 12.17, 13.31, 14.21, 15.73, 17.39, 19.13};
        for (size_t i = 0; i < modes.size(); ++i) {
            const double ratio = ratios[i];
            const double hz = 520 * tune * ratio;
            const bool dome = i == 3 || i == 9 || i == 15;
            const double weight = bell_ ? (dome ? 0.085 : 0.006) : 0.019;
            const double brightness = 1 + (tone - 0.5) * 1.8 * (ratio - 4) / (ratio + 4);
            const double life = (1 + 6 * decay) / (1 + 0.16 * ratio);
            modes[i] = {float(hz), float(life * (bell_ && dome ? 1.4 : 1)),
                        float(hz < 0.46 * rate_ ? weight * brightness : 0)};
        }
        bank_.set_modes(modes);
    }

    void trigger(double velocity) {
        impulse_ += float(velocity);
        remaining_ = int(rate_ * (2 + 12 * decay_));
    }

    float process() {
        if (!remaining_) return 0;
        float sample = 0;
        bank_.process_add(&impulse_, &sample, 1);
        impulse_ = 0;
        if (--remaining_ == 0) bank_.reset();
        return sample;
    }

    void reset() {
        remaining_ = 0;
        impulse_ = 0;
        bank_.reset();
    }

private:
    signal::ModalBankT<float> bank_;
    double rate_ = 48000, tune_ = -1, decay_ = 0, tone_ = 0;
    bool bell_ = false;
    int remaining_ = 0;
    float impulse_ = 0;
};

} // namespace pulp::examples
