// The export supplies the three buttons but no preset actions. Capture only
// the fields the variations change, so other edits survive the round trip.
export function presetStrip(actions, variations, group = null) {
    const labels = new Set();
    const fields = [...new Set(variations.flatMap(({ values }) => Object.keys(values)))];
    function step(model, direction) {
        const values = group ? model[group] : model;
        const original = model.originalSound ?? Object.fromEntries(
            fields.filter(key => Object.hasOwn(values, key)).map(key => [key, values[key]]));
        const count = variations.length + 1;
        const sound = ((model.sound ?? 0) + direction + count) % count;
        const updated = { ...values };
        for (const key of fields) delete updated[key];
        Object.assign(updated, original, variations[sound - 1]?.values);
        return { ...(group ? { ...model, [group]: updated } : updated),
            sound, originalSound: sound ? original : null };
    }
    actions.previousSound = model => step(model, -1);
    actions.nextSound = model => step(model, 1);
    function bindings(document) {
        const result = [];
        function visit(node) {
            const buttons = node.children.filter(child => child.name === 'button');
            const label = button => button?.properties?.attributes?.['aria-label'];
            if (label(buttons[0]) === 'Previous preset' && label(buttons[2]) === 'Next preset') {
                for (const [i, button] of buttons.slice(0, 3).entries())
                    result.push({ resolvedNodeId: button.id, event: 'press',
                        action: i === 0 ? 'previousSound' : 'nextSound' });
                const text = item => item.text ?? item.children.map(text).join('');
                labels.add(text(buttons[1]));
            }
            node.children.forEach(visit);
        }
        visit(document.root);
        return result;
    }
    function paint(node, model) {
        if (!model.sound || !labels.has(node.text)) return node;
        return { ...node, text: variations[model.sound - 1].name, properties: {
            ...node.properties, text: { ...node.properties.text, textAlign: 'center' },
        } };
    }
    return { bindings, paint };
}
