const addTitle = 'Add a control from Pro Studio';
const clamp = value => Math.max(0, Math.min(1, value));
const visible = node => node.children.filter(child => child.properties?.layout?.display !== 'none');
const labelOf = node => (node.text ?? node.children.map(labelOf).join('')).trim();
const attributes = node => node.properties?.attributes ?? {};
const layout = (node, delta) => ({
    ...node, properties: { ...node.properties, layout: { ...node.properties.layout, ...delta } },
});
const paint = (node, delta) => ({
    ...node, properties: { ...node.properties, paint: { ...node.properties.paint, ...delta } },
});

function point(angle, radius) {
    const radians = (angle - 90) * Math.PI / 180;
    return `${28 + radius * Math.cos(radians)} ${28 + radius * Math.sin(radians)}`;
}

function splitTrack(slider) {
    const [track] = visible(slider);
    return visible(track);
}

export function buildProStudio(groups, easy, pinned, actions, {
    pinTemplateName, pinTemplateId, pinTemplateValue,
    displayValue = (_, value) => Math.round(value * 100) + '%',
    enabled = () => true,
    parameterName = (_, label) => label,
    readValue = (model, name) => model.proValues[name],
    updateValue = (model, name, value) => ({ ...model, proValues: { ...model.proValues, [name]: value } }),
}) {
    const pinId = (name, id) => name === pinTemplateName ? id : `pin/${encodeURIComponent(name)}/${id}`;
    const templateSuffix = pinTemplateId.slice('main/parameter-'.length);
    const templates = new Map();
    const bindings = new Map();
    const parts = new Map();

    function configure(document, group) {
        const handlers = [];
        const shapes = new Map();
        bindings.set(document, handlers);
        parts.set(document, shapes);
        const bind = (nodeId, event, action, reducer) => {
            actions[action] = reducer;
            handlers.push({ resolvedNodeId: nodeId, event, action });
        };
        const mode = value => model => ({ ...model, mode: value, dragging: null });
        bind('main/studio-easy', 'press', 'showEasy', mode('easy'));
        bind('main/studio-pro', 'press', 'showPro', mode('pro'));

        let rows = 0;
        function visit(node, parentX) {
            const x = parentX + (node.properties?.layout?.x ?? 0);
            const attrs = attributes(node);
            if (attrs.title === addTitle)
                bind(node.id, 'press', 'addControl', mode('pro'));
            if (attrs.title === 'Back to Easy')
                bind(node.id, 'press', 'showEasy', mode('easy'));
            if (group && attrs['data-studio-group']) {
                const tab = attrs['data-studio-group'];
                bind(node.id, 'press', 'showProGroup:' + tab,
                    model => ({ ...model, proGroup: tab, dragging: null }));
            }

            const children = visible(node);
            if (!group || children.length !== 4 || attributes(children[3])['aria-label'] !== 'Pin to Easy') {
                for (const child of children) visit(child, x);
                return;
            }
            const [nameNode, slider, valueColumn, pin] = children;
            const name = parameterName(group, labelOf(nameNode));
            ++rows;
            if (!enabled(name)) return;
            const [fill, thumb] = splitTrack(slider);
            const [value] = visible(visible(valueColumn)[0]);
            const { x: localX = 0, width } = slider.properties.layout;
            const initial = fill.properties.layout.width / width;
            templates.set(name, { initial, label: value.text });
            for (const [part, child] of [['value', value], ['fill', fill], ['thumb', thumb], ['pin', pin]])
                shapes.set(child.id, { part, name, width });
            const key = group + '|' + name;
            const drag = (model, event) => model.dragging === key && Number.isFinite(event.x)
                ? updateValue(model, name, clamp((event.x - x - localX) / width)) : model;
            bind(slider.id, 'press', 'sliderBegin:' + key,
                (model, event) => drag({ ...model, dragging: key }, event));
            bind(slider.id, 'drag', 'sliderMove:' + key, drag);
            for (const event of ['release', 'cancel'])
                bind(slider.id, event, 'endProDrag', model => ({ ...model, dragging: null }));
            bind(pin.id, 'press', 'togglePin:' + name, model => ({
                ...model, dragging: null,
                pins: model.pins.includes(name) ? model.pins.filter(item => item !== name)
                    : model.pins.length < 3 ? [...model.pins, name] : model.pins,
            }));
        }
        visit(document.root, 0);
        if (group && rows === 0) throw new Error('Missing Pro Studio slider rows on ' + group);
    }

    configure(easy);
    if (pinned) configure(pinned);
    for (const [group, document] of Object.entries(groups)) configure(document, group);
    for (const [name, template] of templates) {
        actions['pinBegin:' + name] = model => ({ ...model, dragging: name });
        actions['pinMove:' + name] = (model, event) => model.dragging === name
            ? updateValue(model, name, clamp((readValue(model, name) ?? template.initial) - event.deltaY / 200))
            : model;
    }

    function pinDial(node, name, x, model) {
        const { initial, label } = templates.get(name);
        const value = readValue(model, name) ?? initial;
        const angle = -135 + 270 * value;
        const arcEnd = Math.max(-134.5, angle);
        const clone = child => {
            const { identity, ...visual } = child;
            let result = { ...visual, id: pinId(name, child.id), children: child.children.map(clone) };
            if (child.text === pinTemplateName || child.text === pinTemplateValue) {
                const text = child.text === pinTemplateName ? name
                : readValue(model, name) === undefined ? label : displayValue(name, value);
                result = layout({ ...result, text }, {
                    x: (child.properties.layout.width - 96) / 2, width: 96,
                });
                result.properties.text = { ...result.properties.text, textAlign: 'center' };
            }
            const path = child.properties?.path;
            let d;
            if (child.id.endsWith('_indicator-arc-' + templateSuffix))
                d = `M${point(-135, 25)}A25 25 0 ${arcEnd > 45 ? 1 : 0} 1 ${point(arcEnd, 25)}`;
            if (child.id.endsWith('_indicator-needle-' + templateSuffix))
                d = `M${point(angle, 4)}L${point(angle, 11)}`;
            if (path && d)
                result.properties = { ...result.properties, path: { ...path, d } };
            return result;
        };
        return layout(clone(node), { x });
    }

    function fitArticulation(node, delta) {
        const row = node.children.find(child => child.children.some(button => button.name === 'button'));
        if (!row) return node;
        const buttons = row.children.filter(button => button.name === 'button');
        const share = delta / buttons.length;
        const shrink = child => {
            const width = child.properties?.layout?.width;
            return Number.isFinite(width) ? layout(child, { width: width - delta }) : child;
        };
        return { ...node, children: node.children.map(child => child !== row ? shrink(child)
            : shrink({ ...row, children: row.children.map(button => {
                const index = buttons.indexOf(button);
                if (index < 0) return button;
                const box = button.properties.layout;
                return layout({ ...button, children: button.children.map(text => {
                    const x = text.properties?.layout?.x;
                    return Number.isFinite(x) ? layout(text, { x: x - share / 2 }) : text;
                }) }, { x: box.x - index * share, width: box.width - share });
            }) }),
        ) };
    }

    function materialize(document, model, inPro, inPinned) {
        const handlers = [...bindings.get(document)];
        const shapes = parts.get(document);
        const slotsFull = model.pins.length === 3;
        function update(node) {
            const part = shapes.get(node.id);
            if (part) {
                const value = readValue(model, part.name);
                if (part.part === 'pin')
                    return model.pins.includes(part.name) ? paint(node, { backgroundColor: '#f2b54477' }) : node;
                if (value === undefined) return node;
                if (part.part === 'value') return { ...node, text: displayValue(part.name, value) };
                const position = value * part.width;
                return part.part === 'fill' ? layout(node, { width: position })
                    : layout(node, { x: position - node.properties.layout.width / 2 });
            }
            const [hint, count] = node.children;
            if (inPro && node.children.length === 2 &&
                hint.text === 'Pin a control to keep it on the Easy screen · ' &&
                count.children.length === 1 && count.children[0].text === '0 of 3 pinned') {
                // Shape the authored hint and count together so the separator fits.
                const text = hint.text + model.pins.length + ' of 3 pinned';
                return { ...node, children: [
                    layout({ ...hint, text }, { width: node.properties.layout.width }),
                ] };
            }
            if (inPro && node.text === '0 of 3 pinned')
                return { ...node, text: model.pins.length + ' of 3 pinned' };
            const template = inPinned && node.children.find(child => child.id === pinTemplateId);
            if (!template) {
                const visibleChildren = inPinned ? node.children.filter(child =>
                    !(attributes(child).style?.includes('backdrop-filter:') &&
                      labelOf(child) === `Pinned ${pinTemplateName} to Easy`)) : node.children;
                const children = visibleChildren.map(update);
                return children.length === node.children.length &&
                    children.every((child, index) => child === node.children[index])
                    ? node : { ...node, children };
            }

            const add = node.children.find(child => attributes(child).title === addTitle);
            const addX = add.properties.layout.x;
            const pinX = template.properties.layout.x;
            const step = addX - pinX;
            const delta = (model.pins.length - 1) * step - (slotsFull ? add.properties.layout.width + 4 : 0);
            if (slotsFull) {
                const addBinding = handlers.findIndex(handler => handler.resolvedNodeId === add.id);
                if (addBinding >= 0) handlers.splice(addBinding, 1);
            }
            const children = node.children.flatMap(child => {
                if (child === template) return model.pins.map((name, index) => {
                    const id = pinId(name, template.id);
                    handlers.push(
                        { resolvedNodeId: id, event: 'press', action: 'pinBegin:' + name },
                        { resolvedNodeId: id, event: 'drag', action: 'pinMove:' + name },
                        ...['release','cancel'].map(event => ({ resolvedNodeId: id, event, action: 'endProDrag' })),
                    );
                    return pinDial(template, name, pinX + index * step, model);
                });
                if (child === add && slotsFull) return [];
                const box = child.properties?.layout;
                if (!Number.isFinite(box?.x) || box.x < addX) return [child];
                const fitted = fitArticulation(child, delta);
                return [layout(fitted, { x: box.x + delta, width: fitted === child ? box.width : box.width - delta })];
            });
            return { ...node, children };
        }
        return { root: update(document.root), bindings: handlers };
    }

    return { groups, materialize };
}
