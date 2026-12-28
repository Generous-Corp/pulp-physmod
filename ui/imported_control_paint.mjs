// Use the captured button states as a pair. Merging just the accent leaves
// the original button's raised edges and label color behind on selection.
export function segmentPainter(root, choices) {
    const labels = new Set(choices);
    const states = new Map();
    function label(node) {
        if (node.kind === 'text' && labels.has(node.text)) return node;
        for (const child of node.children) {
            const match = label(child);
            if (match) return match;
        }
    }
    function capture(node) {
        if (node.properties?.attributes?.class === 'seg') {
            const text = label(node);
            if (text) {
                const paint = node.properties.paint;
                states.set(Boolean(paint.backgroundColor), { paint, color: text.properties.text.color });
            }
        }
        for (const child of node.children) {
            if (states.size === 2) break;
            capture(child);
        }
    }
    capture(root);
    if (states.size !== 2) throw new Error('Missing selected or resting segment for ' + [...labels].join(', '));

    // Cache only the opposite state per captured button. A resized pinned
    // row has new button objects, so its own geometry is always preserved.
    const alternate = new WeakMap();
    return (button, selected) => {
        if (Boolean(button.properties.paint.backgroundColor) === selected) return button;
        if (alternate.has(button)) return alternate.get(button);
        const { paint, color } = states.get(selected);
        const recolor = node => node.kind === 'text'
            ? { ...node, properties: { ...node.properties, text: { ...node.properties.text, color } } }
            : { ...node, children: node.children.map(recolor) };
        const result = { ...button, properties: { ...button.properties, paint }, children: button.children.map(recolor) };
        alternate.set(button, result);
        return result;
    };
}

// Each Pro slider carries its family's solid tint. The authored pin uses
// that tint at 0x77 opacity with a white SVG glyph.
export function selectedPin(button, fill) {
    const accent = fill.properties.paint.backgroundColor;
    if (!/^#[0-9a-f]{6}$/i.test(accent)) throw new Error('Missing pin accent for ' + button.id);
    const glyph = node => node.kind === 'path'
        ? { ...node, properties: { ...node.properties, path: { ...node.properties.path, fill: '#ffffff' } } }
        : { ...node, children: node.children.map(glyph) };
    const paint = { ...button.properties.paint, backgroundColor: accent + '77' };
    return { ...button, properties: { ...button.properties, paint }, children: button.children.map(glyph) };
}
