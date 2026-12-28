// Vellum can retain the styles of immutable DesignIR nodes across gestures.
export function freezeCapture(value) {
    if (value && typeof value === 'object' && !Object.isFrozen(value)) {
        Object.freeze(value);
        for (const child of Object.values(value)) freezeCapture(child);
    }
}
