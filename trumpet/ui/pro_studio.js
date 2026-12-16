import { buildProStudio as buildStudio } from '../../ui/pro_studio.mjs';

const clamp = value => Math.max(0, Math.min(1, value));
const mutes = ['Open', 'Straight', 'Cup', 'Harmon stem out', 'Harmon stem in', 'Bucket', 'Plunger', 'Practice', 'Solotone'];
export const trumpetMuteName = value => mutes[Math.round(clamp(value ?? 0) * (mutes.length - 1))];
const displayValue = (name, value) => name === 'Mute type' ? trumpetMuteName(value) : Math.round(value * 100) + '%';


export function buildProStudio(groups, easy, pinned, actions, geometry) {
    return buildStudio(groups, easy, pinned, actions, {
        pinTemplateName: 'Breath noise',
        pinTemplateId: 'main/parameter-Breath-Breath-noise',
        pinTemplateValue: geometry.woodwind ? displayValue('Breath noise', geometry.proDefaults['Breath noise']) : '25%',
        displayValue,
    });
}
